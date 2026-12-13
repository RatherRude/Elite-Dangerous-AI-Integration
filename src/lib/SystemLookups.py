"""EDSM and Spansh lookups for the local system cache."""
from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from functools import partial
from typing import TYPE_CHECKING, Any, Callable

import aiohttp

from .Logger import log

if TYPE_CHECKING:
    from .SystemDatabase import SystemDatabase


class SystemLookups:
    """Reserve each system once across single and route requests."""

    def __init__(self):
        self._lock = threading.Lock()
        self._fetching: set[str] = set()
        self._dispatch: Callable | None = self._standalone

    @asynccontextmanager
    async def session(self, submit):
        """Share connections during Chat and finish cancellation before closing them."""
        loop = asyncio.get_running_loop()
        tasks = set()

        def start(fetch):
            if self._dispatch is None:
                return
            task = asyncio.create_task(fetch(http, submit))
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
                    self._fetching.clear()
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    def schedule(self, cache: SystemDatabase, names: list[str], chunk_size: int | None = None):
        async def fetch(http, submit=None):
            client = SystemClient(cache, http, submit)
            try:
                if chunk_size is None:
                    await client.single(fresh[0])
                else:
                    await client.bulk(fresh, chunk_size)
            except Exception as error:
                log("error", "System lookup failed", error)
            finally:
                with self._lock:
                    self._fetching.difference_update(fresh)

        with self._lock:
            fresh = [n for n in dict.fromkeys(names) if n and n not in self._fetching]
            if not fresh or self._dispatch is None:
                return
            self._fetching.update(fresh)
            try:
                self._dispatch(fetch)
            except BaseException:
                self._fetching.difference_update(fresh)
                raise

    @staticmethod
    def _standalone(fetch):
        async def run():
            async with aiohttp.ClientSession() as http:
                await fetch(http)

        threading.Thread(target=lambda: asyncio.run(run()), daemon=True).start()

    @staticmethod
    def fetch_blocking(cache: SystemDatabase, name: str):
        """Legacy synchronous reads must not wait on Chat's own worker."""
        async def run(submit=None):
            async with aiohttp.ClientSession() as http:
                await SystemClient(cache, http, submit, blocking=True).single(name)

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(run())

        # A caller already running an event loop cannot nest asyncio.run.
        # Apply writes back on the caller's SQLite-owning thread.
        writes = []

        async def defer(write):
            writes.append(write)

        with ThreadPoolExecutor(max_workers=1) as worker:
            worker.submit(asyncio.run, run(defer)).result()
        for write in writes:
            write()


class SystemClient:
    """One HTTP implementation for blocking, standalone and Chat lookups."""

    def __init__(self, cache: SystemDatabase, http: aiohttp.ClientSession, submit=None, *, blocking=False):
        self.cache = cache
        self.http = http
        self.submit = submit
        self.blocking = blocking

    async def _write(self, operation, *args):
        if self.submit is None:
            operation(*args)
        else:
            await self.submit(partial(operation, *args))

    async def _request(self, method, url, **kwargs):
        if self.blocking:
            kwargs["timeout"] = 1 if method == "GET" else 5
        async with self.http.request(method, url, headers={"User-Agent": "COVAS:NEXT"}, **kwargs) as response:
            response.raise_for_status()
            return await response.json()

    async def _mark_attempt(self, name):
        await self._write(self.cache._upsert_system_fields, name, {
            "fetch_attempted": 1, "last_updated": time.time(),
        })

    async def single(self, name):
        await self._mark_attempt(name)
        async with asyncio.TaskGroup() as group:
            group.create_task(self._metadata(name))
            group.create_task(self._stations(name))
            group.create_task(self._bodies(name))

    async def bulk(self, names, chunk_size):
        for name in names:
            try:
                await self._mark_attempt(name)
            except Exception as error:
                log("error", f"Error initializing record for {name}", error)
        async with asyncio.TaskGroup() as group:
            for index in range(0, len(names), chunk_size):
                group.create_task(self._chunk(names[index:index + chunk_size]))

    async def _chunk(self, names):
        try:
            systems = await self._request("GET", "https://www.edsm.net/api-v1/systems", params={
                "systemName[]": names, "showInformation": 1, "showPrimaryStar": 1,
            })
        except Exception as error:
            log("error", "Error fetching systems", error)
            for name in names:
                await self._failure(name, str(error))
            return

        async with asyncio.TaskGroup() as group:
            for data in systems:
                name = data.get("name")
                if not name:
                    continue
                try:
                    await self._write(self.cache._merge_metadata, name, data)
                except Exception as error:
                    log("error", f"Error saving bulk system data for {name}", error)
                    continue
                group.create_task(self._stations(name))
                group.create_task(self._bodies(name))

    async def _failure(self, name, message):
        await self._write(self.cache._record_lookup_failure, name, lambda info: info.update(error=message))

    async def _metadata(self, name):
        try:
            data = await self._request("GET", "https://www.edsm.net/api-v1/system", params={
                "systemName": name, "showInformation": 1, "showPrimaryStar": 1,
            })
            if data:
                await self._write(self.cache._merge_metadata, name, data)
        except Exception as error:
            log("error", f"Error fetching system info for {name}", error)
            await self._failure(name, str(error))

    async def _stations(self, name):
        await self._details(name, "stations", self.cache._merge_stations,
                            self._build_spansh_stations_request, self.cache._merge_spansh_stations)

    async def _bodies(self, name):
        await self._details(name, "bodies", self.cache._merge_bodies,
                            self._build_spansh_bodies_request, self.cache._merge_spansh_bodies)

    async def _details(self, name, kind, merge, build_request, merge_spansh):
        try:
            data = await self._request("GET", f"https://www.edsm.net/api-system-v1/{kind}",
                                       params={"systemName": name})
            entries = _parse_stations(data) if kind == "stations" else data.get("bodies", [])
            await self._write(self.cache._merge_system_info, name, data.get("id64"), lambda info: merge(info, entries))
        except Exception as error:
            log("error", f"Error fetching {kind} for {name}", error)
            await self._write(self.cache._record_lookup_failure, name, lambda info: info.setdefault(kind, []))

        try:
            data = await self._request("POST", f"https://spansh.co.uk/api/{kind}/search", json=build_request(name))
            await self._write(merge_spansh, name, data.get("results", []))
        except Exception as error:
            log("error", f"Error fetching Spansh {kind} for {name}", error)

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
