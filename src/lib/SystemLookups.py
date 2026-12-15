"""EDSM and Spansh lookups for the local system cache."""
from __future__ import annotations

import asyncio
import threading
from concurrent.futures import Future
from contextlib import asynccontextmanager
from functools import partial
from typing import TYPE_CHECKING, Any, Callable

import aiohttp

from .Logger import log

if TYPE_CHECKING:
    from .SystemDatabase import SystemDatabase


ROUTE_CONCURRENCY = 3


class SystemLookups:
    """Reserve each system once across single and route requests."""

    def __init__(self):
        self._lock = threading.Lock()
        self._fetching: dict[str, Future[None]] = {}
        self._dispatch: Callable | None = self._standalone

    @asynccontextmanager
    async def session(self, submit, on_bodies_ready=None):
        """Share connections during Chat and finish cancellation before closing them."""
        loop = asyncio.get_running_loop()
        tasks = set()
        # At most three pairs of route detail requests share the 12 connections.
        route_slots = asyncio.Semaphore(ROUTE_CONCURRENCY)

        def start(fetch):
            if self._dispatch is None:
                return
            task = asyncio.create_task(fetch(http, submit, on_bodies_ready, route_slots))
            tasks.add(task)
            task.add_done_callback(tasks.discard)

        async with aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(limit=12),
            timeout=aiohttp.ClientTimeout(total=None, sock_connect=30, sock_read=30),
        ) as http:
            with self._lock:
                if self._dispatch is not self._standalone:
                    raise RuntimeError("System lookups already attached to a Chat session")
                self._dispatch = partial(loop.call_soon_threadsafe, start)
            try:
                yield http
            finally:
                with self._lock:
                    self._dispatch = None
                    self._finish(list(self._fetching))
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    async def wait_for(self, name: str, timeout: float) -> None:
        """Wait for metadata or completion without cancelling shared enrichment."""
        with self._lock:
            pending = self._fetching.get(name)
        if pending is not None:
            await asyncio.wait([asyncio.wrap_future(pending)], timeout=timeout)

    def metadata_ready(self, name):
        # Wake prompt readers but keep the reservation until details finish.
        with self._lock:
            pending = self._fetching.get(name)
            if pending is not None and not pending.done():
                pending.set_result(None)

    def _finish(self, names):
        # Called under the reservation lock, including for queued work at shutdown.
        for name in names:
            pending = self._fetching.pop(name, None)
            if pending is not None and not pending.done():
                pending.set_result(None)

    def schedule(self, cache: SystemDatabase, names: list[str], chunk_size: int | None = None):
        def complete(name):
            with self._lock:
                if name in remaining:
                    remaining.remove(name)
                    self._finish([name])

        async def fetch(http, submit=None, on_bodies_ready=None, route_slots=None):
            client = SystemClient(cache, http, submit, on_bodies_ready, route_slots)
            try:
                if chunk_size is None:
                    await client.single(fresh[0])
                else:
                    await client.bulk(fresh, chunk_size, complete)
            except Exception as error:
                log("error", "System lookup failed", error)
            finally:
                with self._lock:
                    self._finish(remaining)

        with self._lock:
            fresh = [n for n in dict.fromkeys(names) if n and n not in self._fetching]
            if not fresh or self._dispatch is None:
                return
            remaining = set(fresh)
            self._fetching.update((name, Future()) for name in fresh)
            try:
                self._dispatch(fetch)
            except BaseException:
                self._finish(remaining)
                raise

    @staticmethod
    def _standalone(fetch):
        async def run():
            async with aiohttp.ClientSession() as http:
                await fetch(http)

        threading.Thread(target=lambda: asyncio.run(run()), daemon=True).start()


class SystemClient:
    """EDSM and Spansh requests for single systems and routes."""

    def __init__(self, cache: SystemDatabase, http: aiohttp.ClientSession, submit=None, on_bodies_ready=None, route_slots=None):
        self.route_slots = route_slots or asyncio.Semaphore(ROUTE_CONCURRENCY)
        self.cache = cache
        self.http = http
        self.submit = submit
        self.on_bodies_ready = on_bodies_ready

    async def _write(self, operation, *args):
        if self.submit is None:
            operation(*args)
        else:
            await self.submit(partial(operation, *args))

    async def _request(self, method, url, **kwargs):
        async with self.http.request(method, url, headers={"User-Agent": "COVAS:NEXT"}, **kwargs) as response:
            response.raise_for_status()
            return await response.json()

    async def single(self, name):
        async with asyncio.TaskGroup() as group:
            metadata = group.create_task(self._metadata(name))
            stations = group.create_task(self._stations(name))
            bodies = group.create_task(self._bodies(name))
        await self._write(self.cache._finish_refresh, name, metadata.result() and stations.result() and bodies.result())

    async def bulk(self, names, chunk_size, complete):
        for index in range(0, len(names), chunk_size):
            await self._chunk(names[index:index + chunk_size], complete)

    async def _route_worker(self, queue, complete):
        for name in queue:
            async with self.route_slots:
                async with asyncio.TaskGroup() as group:
                    stations = group.create_task(self._stations(name))
                    bodies = group.create_task(self._bodies(name))
                await self._write(self.cache._finish_refresh, name, stations.result() and bodies.result())
            complete(name)

    async def _chunk(self, names, complete):
        try:
            async with self.route_slots:
                systems = await self._request("GET", "https://www.edsm.net/api-v1/systems", params={
                    "systemName[]": names, "showInformation": 1, "showPrimaryStar": 1,
                })
        except Exception as error:
            log("error", "Error fetching systems", error)
            systems = []

        # EDSM may return systems in a different order than the plotted route.
        metadata = {data.get("name"): data for data in systems}
        ready = []
        for name in names:
            try:
                if name in metadata:
                    await self._write(self.cache._merge_metadata, name, metadata[name])
                    self.cache.lookups.metadata_ready(name)
                    ready.append(name)
                    continue
                await self._write(self.cache._finish_refresh, name, False)
            except Exception as error:
                log("error", f"Error saving bulk system data for {name}", error)
            complete(name)
        queue = iter(ready)
        async with asyncio.TaskGroup() as group:
            for _ in range(min(ROUTE_CONCURRENCY, len(ready))):
                group.create_task(self._route_worker(queue, complete))

    async def _failure(self, name, message):
        await self._write(self.cache._record_lookup_failure, name, lambda info: info.update(error=message))

    async def _metadata(self, name):
        try:
            data = await self._request("GET", "https://www.edsm.net/api-v1/system", params={
                "systemName": name, "showInformation": 1, "showPrimaryStar": 1,
            })
            if data:
                await self._write(self.cache._merge_metadata, name, data)
                self.cache.lookups.metadata_ready(name)
                return True
        except Exception as error:
            log("error", f"Error fetching system info for {name}", error)
            await self._failure(name, str(error))
        return False

    async def _stations(self, name):
        return await self._details(name, "stations", self.cache._merge_stations,
                            self._build_spansh_stations_request, self.cache._merge_spansh_stations)

    async def _bodies(self, name):
        success = await self._details(name, "bodies", self.cache._merge_bodies,
                            self._build_spansh_bodies_request, self.cache._merge_spansh_bodies)
        if self.on_bodies_ready:
            try:
                await self._write(self.on_bodies_ready, name)
            except Exception as error:
                log("error", f"Error notifying body update for {name}", error)

        return success

    async def _details(self, name, kind, merge, build_request, merge_spansh):
        success = True
        try:
            data = await self._request("GET", f"https://www.edsm.net/api-system-v1/{kind}",
                                       params={"systemName": name})
            entries = _parse_stations(data) if kind == "stations" else data.get("bodies", [])
            await self._write(self.cache._merge_system_info, name, data.get("id64"), lambda info: merge(info, entries))
        except Exception as error:
            success = False
            log("error", f"Error fetching {kind} for {name}", error)
            await self._write(self.cache._record_lookup_failure, name, lambda info: info.setdefault(kind, []))

        try:
            data = await self._request("POST", f"https://spansh.co.uk/api/{kind}/search", json=build_request(name))
            await self._write(merge_spansh, name, data.get("results", []))
        except Exception as error:
            log("error", f"Error fetching Spansh {kind} for {name}", error)
            return False
        return success

    @staticmethod
    def _build_spansh_bodies_request(system_name: str) -> dict[str, Any]:
        return {
            "filters": {
                "type": {
                    "value": [
                        "Planet",
                        "Star"
                    ]
                },
                "distance": {
                    "min": "0",
                    "max": "1"
                }
            },
            "sort": [
                {
                    "distance_to_arrival": {
                        "direction": "asc"
                    }
                }
            ],
            "size": 99,
            "page": 0,
            "reference_system": system_name
        }

    @staticmethod
    def _build_spansh_stations_request(system_name: str) -> dict[str, Any]:
        return {
            "filters": {
                "system_name":{
                    "value": system_name
                },
                "type": {
                    "value": [
                        "Asteroid base",
                        "Coriolis Starport",
                        "Dockable Planet Station",
                        "Dodec Starport",
                        "Mega ship",
                        "Ocellus Starport",
                        "Orbis Starport",
                        "Outpost",
                        "Planetary Construction Depot",
                        "Planetary Outpost",
                        "Planetary Port",
                        "Settlement",
                        "Space Construction Depot",
                        "Surface Settlement"
                    ]
                }
            },
            "sort": [
                {
                    "distance_to_arrival": {
                        "direction": "asc"
                    }
                }
            ],
            "size": 999,
            "page": 0
        }


def _parse_stations(data):
    return [
        {
            "name": station.get("name", "Unknown"),
            "type": station.get("type", "Unknown"),
            "orbit": station.get("distanceToArrival", "Unknown"),
            "allegiance": station.get("allegiance", "None"),
            "government": station.get("government", "None"),
            "economy": station.get("economy", "None"),
            "secondEconomy": station.get("secondEconomy", "None"),
            "controllingFaction": station.get("controllingFaction", {}).get(
                "name", "Unknown"
            ),
            "services": [
                service
                for service, has_service in {
                    "market": station.get("haveMarket", False),
                    "shipyard": station.get("haveShipyard", False),
                    "outfitting": station.get("haveOutfitting", False),
                }.items()
                if has_service
            ],
            **(
                {"body": station["body"]["name"]}
                if "body" in station and "name" in station["body"]
                else {}
            ),
        }
        for station in data.get("stations", [])
        if station.get("type") != "Fleet Carrier"
    ]
