from contextlib import asynccontextmanager, nullcontext
from functools import partial
import json
import time
import urllib.parse
import traceback
import requests
from typing import Any, Callable, Dict, List, Optional, Protocol, TypeVar
import asyncio
import aiohttp
import threading

from .Database import ConnectionProvider, default_connection_provider
from .Event import Event, GameEvent
from .Logger import log

# User agent for all EDSM API requests
EDSM_USER_AGENT = "COVAS:NEXT"


_DatabaseResult = TypeVar("_DatabaseResult")


class DatabaseOperationRunner(Protocol):
    def __call__(self, operation: Callable[[], _DatabaseResult], /) -> _DatabaseResult: ...


class SystemDatabase:
    """A local systems cache and the remote services used to populate it."""

    def __init__(
        self,
        *,
        connection_provider: ConnectionProvider = default_connection_provider,
        run_database_operation: DatabaseOperationRunner | None = None,
    ):
        self.connection_provider = connection_provider
        self._run_database_operation = run_database_operation
        self.table_name = "systems_v2"
        self._run_local(self._initialize_store)

        self._loop: asyncio.AbstractEventLoop | None = None
        self._session: aiohttp.ClientSession | None = None
        self._submit: Callable[[Callable[[], None]], asyncio.Future[None]] | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._closed = False
        self._fetching: set[str] = set()
        self._merge_lock = threading.Lock()
        self._fetch_locks_lock = threading.Lock()

    def _run_local(self, operation: Callable[[], _DatabaseResult]) -> _DatabaseResult:
        if self._run_database_operation is not None:
            return self._run_database_operation(operation)
        return operation()

    def _initialize_store(self) -> None:
        with self.connection_provider.write() as conn:
            conn.execute(f'''
                CREATE TABLE IF NOT EXISTS {self.table_name} (
                    name TEXT PRIMARY KEY,
                    star_address INTEGER,
                    system_info TEXT,
                    fetch_attempted INTEGER DEFAULT 0,
                    last_updated FLOAT DEFAULT 0,
                    inserted_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            conn.execute(f'''
                CREATE INDEX IF NOT EXISTS {self.table_name}_star_address_idx
                ON {self.table_name} (star_address)
            ''')

    def _serialize_value(self, value: Any) -> Optional[str]:
        if value is None:
            return None
        return json.dumps(value)

    def _deserialize_value(self, raw: Optional[str]) -> Any:
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return None

    def _read_system_record(self, key: str, value: str | int) -> Optional[Dict[str, Any]]:
        conn = self.connection_provider.get_connection()
        row = conn.execute(f'''
            SELECT name, star_address, system_info, fetch_attempted, last_updated
            FROM {self.table_name}
            WHERE {key} = ?
            LIMIT 1
        ''', (value,)).fetchone()
        if not row:
            return None
        return {
            'name': row[0],
            'star_address': row[1],
            'system_info': self._deserialize_value(row[2]),
            'fetch_attempted': row[3] or 0,
            'last_updated': row[4] or 0,
        }

    def _get_system_record(self, system_name: str) -> Optional[Dict[str, Any]]:
        return self._run_local(lambda: self._read_system_record("name", system_name))

    def _get_system_record_by_address(self, star_address: int) -> Optional[Dict[str, Any]]:
        return self._run_local(lambda: self._read_system_record("star_address", star_address))

    def _write_system_fields(self, system_name: str, fields: Dict[str, Any]) -> None:
        if not fields:
            return
        normalized_fields = {
            key: self._serialize_value(value) if key == 'system_info' else value
            for key, value in fields.items()
        }
        set_clause = ", ".join(f"{key} = ?" for key in normalized_fields)
        with self.connection_provider.write() as conn:
            conn.execute(f'''
                INSERT INTO {self.table_name} (name)
                VALUES (?)
                ON CONFLICT(name) DO NOTHING
            ''', (system_name,))
            conn.execute(f'''
                UPDATE {self.table_name}
                SET {set_clause}
                WHERE name = ?
            ''', (*normalized_fields.values(), system_name))

    def _upsert_system_fields(self, system_name: str, fields: Dict[str, Any]) -> None:
        self._run_local(lambda: self._write_system_fields(system_name, fields))

    def _with_system_info(
        self,
        system_name: Optional[str],
        star_address: Optional[int],
        updater: Callable[[Dict[str, Any]], None]
    ) -> None:
        self._run_local(lambda: self._update_system_info(system_name, star_address, updater))

    def _update_system_info(
        self,
        system_name: Optional[str],
        star_address: Optional[int],
        updater: Callable[[Dict[str, Any]], None],
    ) -> None:
        with self.connection_provider.write():
            if not system_name and star_address is not None:
                record_by_address = self._read_system_record("star_address", star_address)
                system_name = record_by_address["name"] if record_by_address else f"Unknown-{star_address}"
            if not system_name:
                return

            record = self._read_system_record("name", system_name)
            existing_info = record.get("system_info") if record else None
            system_info = dict(existing_info) if isinstance(existing_info, dict) else {}
            updater(system_info)
            update_fields: Dict[str, Any] = {"system_info": system_info}
            if record is None:
                update_fields["last_updated"] = time.time()
            if star_address is not None:
                update_fields["star_address"] = star_address
            self._write_system_fields(system_name, update_fields)

    def get_cached_system_info(self, system_name: str) -> Dict[str, Any]:
        """Read the local cache without starting a remote fetch."""
        record = self._get_system_record(system_name)
        system_info = record.get("system_info") if record else None
        return system_info if isinstance(system_info, dict) else {}

    def get_system_info(self, system_name: str, async_fetch: bool = False) -> Dict[str, Any]:
        """Get system information (including EDSM data if available)"""
        try:
            system_data = self._get_system_record(system_name)

            if async_fetch:
                # A partially populated record can come from the journal before the first remote lookup.
                record = system_data or {}
                if not record.get("fetch_attempted") or time.time() - record.get("last_updated", 0) > 604800:
                    self.fetch_system_data_nonblocking(system_name)
                info = record.get("system_info")
                return info if isinstance(info, dict) else {}

            if not system_data:
                return self._init_system_record(system_name)

            # If we have system info, return it
            if 'system_info' in system_data and system_data['system_info']:
                if isinstance(system_data['system_info'], dict):
                    return system_data['system_info']

            # If we haven't attempted to fetch or it's been a while, fetch the data
            fetch_attempted = bool(system_data.get('fetch_attempted', 0))
            last_updated = system_data.get('last_updated', 0)
            if not fetch_attempted or (time.time() - last_updated) > 604800:  # 7 days
                self._fetch_system_data(system_name)
                # Get fresh data
                system_data = self._get_system_record(system_name)
                if system_data and 'system_info' in system_data and system_data['system_info']:
                    if isinstance(system_data['system_info'], dict):
                        return system_data['system_info']

            # Return empty dict if nothing found or error
            return {}
        except Exception as e:
            log('error', f"Error getting system info for {system_name}: {e}")
            return {}

    def get_system_by_address(self, star_address: int) -> Optional[Dict[str, Any]]:
        """Get system record by star address (id64)."""
        try:
            return self._get_system_record_by_address(star_address)
        except Exception as e:
            log('error', f"Error getting system by address {star_address}: {e}")
            return None

    def has_system(self, system_name: str) -> bool:
        """Return True if we already have a record for the system name."""
        try:
            return self._get_system_record(system_name) is not None
        except Exception as e:
            log('error', f"Error checking system record for {system_name}: {e}")
            return False

    def get_stations(self, system_name: str) -> List[Dict[str, Any]]:
        """Get stations in a system"""
        try:
            system_data = self._get_system_record(system_name)
            if not system_data:
                return []

            # If we have stations info, return it
            system_info = system_data.get('system_info') or {}
            if isinstance(system_info, dict) and system_info.get('stations'):
                if isinstance(system_info['stations'], list):
                    return system_info['stations']

            # If we haven't fetched yet, trigger a fetch
            fetch_attempted = bool(system_data.get('fetch_attempted', 0))
            last_updated = system_data.get('last_updated', 0)
            if not fetch_attempted or (time.time() - last_updated) > 604800:  # 7 days
                self._fetch_system_data(system_name)
                # Get fresh data
                system_data = self._get_system_record(system_name)
                if system_data:
                    system_info = system_data.get('system_info') or {}
                    if isinstance(system_info, dict) and system_info.get('stations'):
                        if isinstance(system_info['stations'], list):
                            return system_info['stations']

            # Return empty list if nothing found or error
            return []
        except Exception as e:
            log('error', f"Error getting stations for {system_name}: {e}")
            return []

    def get_bodies(self, system_name: str) -> List[Dict[str, Any]]:
        """Get bodies in a system"""
        try:
            system_data = self._get_system_record(system_name)
            if not system_data:
                return []

            # If we have bodies info, return it
            system_info = system_data.get('system_info') or {}
            if isinstance(system_info, dict) and system_info.get('bodies'):
                if isinstance(system_info['bodies'], list):
                    return system_info['bodies']

            # If we haven't fetched yet, trigger a fetch
            fetch_attempted = bool(system_data.get('fetch_attempted', 0))
            last_updated = system_data.get('last_updated', 0)
            if not fetch_attempted or (time.time() - last_updated) > 604800:  # 7 days
                self._fetch_system_data(system_name)
                # Get fresh data
                system_data = self._get_system_record(system_name)
                if system_data:
                    system_info = system_data.get('system_info') or {}
                    if isinstance(system_info, dict) and system_info.get('bodies'):
                        if isinstance(system_info['bodies'], list):
                            return system_info['bodies']

            # Return empty list if nothing found or error
            return []
        except Exception as e:
            log('error', f"Error getting bodies for {system_name}: {e}")
            return []

    # Event-driven updates (game-reported data) ---------------------------------
    def record_discovery_scan(self, event: Dict[str, Any]) -> None:
        system_name = event.get("SystemName")
        system_address = event.get("SystemAddress")
        if system_address is None:
            return
        body_count = int(event.get("BodyCount", 0))
        non_body_count = int(event.get("NonBodyCount", 0))
        progress = event.get("Progress")

        def updater(system_info: Dict[str, Any]) -> None:
            totals = system_info.get("totals")
            if not isinstance(totals, dict):
                totals = {}
            system_info["totals"] = totals
            totals["bodies"] = body_count
            totals["non_bodies"] = non_body_count
            if progress is not None:
                totals["progress"] = progress

        self._merge_system_info(system_name, system_address, updater)

    def record_fsd_target(self, event: Dict[str, Any]) -> None:
        system_name = event.get("Name")
        system_address = event.get("SystemAddress")
        if system_address is None:
            return
        star_class = event.get("StarClass")
        if not star_class:
            return

        def updater(system_info: Dict[str, Any]) -> None:
            system_info["star_class"] = star_class

        self._merge_system_info(system_name, system_address, updater)

    def record_scan(self, event: Dict[str, Any]) -> None:
        system_name = event.get("StarSystem")
        system_address = event.get("SystemAddress")
        body_id = event.get("BodyID")
        body_name = event.get("BodyName")
        if system_address is None or body_id is None or body_name is None:
            return

        scan_type = event.get("ScanType", "Unknown")
        planet_class = event.get("PlanetClass", "Unknown")
        was_discovered = bool(event.get("WasDiscovered", False))
        was_mapped = bool(event.get("WasMapped", False))
        was_footfalled = bool(event.get("WasFootfalled", False))
        timestamp = event.get("timestamp")
        parents = event.get("Parents")

        def updater(system_info: Dict[str, Any]) -> None:
            bodies = system_info.setdefault("bodies", [])
            body_entry = None
            for body in bodies:
                if body.get("bodyId") == body_id or body.get("body_id") == body_id:
                    body_entry = body
                    break
            if body_entry is None:
                body_entry = {
                    "bodyId": body_id,
                    "name": body_name,
                    "type": planet_class,
                }
                bodies.append(body_entry)

            body_entry.setdefault("signals", [])
            body_entry.setdefault("genuses", [])
            if body_name and (not body_entry.get("name") or body_entry.get("name") == "Unknown"):
                body_entry["name"] = body_name
            if planet_class and (not body_entry.get("type") or body_entry.get("type") == "Unknown"):
                body_entry["type"] = planet_class
            body_entry["scanType"] = scan_type
            body_entry["wasDiscovered"] = was_discovered
            body_entry["wasMapped"] = was_mapped
            body_entry["wasFootfalled"] = was_footfalled
            if timestamp is not None:
                body_entry["timestamp"] = timestamp
            if parents is not None:
                body_entry["parents"] = parents

        self._merge_system_info(system_name, system_address, updater)

    def record_signal(self, event: Dict[str, Any]) -> None:
        system_name = event.get("SystemName")
        system_address = event.get("SystemAddress")
        if system_address is None:
            return
        signal_name = event.get("SignalName_Localised", event.get("SignalName", 'Unknown'))
        signal_type = event.get("SignalType", "Unknown")
        is_station = bool(event.get("IsStation", False))

        if signal_type in ("FleetCarrier", "SquadronCarrier", "SquadCarrier"):
            return

        def updater(system_info: Dict[str, Any]) -> None:
            stations = system_info.setdefault("stations", [])
            station_names = {s.get("name") for s in stations if isinstance(s, dict)}
            if is_station:
                if signal_name not in station_names:
                    stations.append({
                        "name": signal_name,
                        "type": signal_type or "Station"
                    })
                return

            if signal_name in station_names:
                return

            signals = system_info.setdefault("signals", [])
            if any(isinstance(s, dict) and s.get("name") == signal_name for s in signals):
                return
            signals.append({
                "name": signal_name,
                "type": signal_type
            })

        self._merge_system_info(system_name, system_address, updater)

    def record_saa_signals_found(self, event: Dict[str, Any]) -> None:
        system_name = None
        system_address = event.get("SystemAddress")
        body_id = event.get("BodyID")
        body_name = event.get("BodyName")
        if system_address is None or body_id is None:
            return

        signals = event.get("Signals") or []
        genuses = event.get("Genuses") or []

        def updater(system_info: Dict[str, Any]) -> None:
            bodies = system_info.setdefault("bodies", [])
            body_entry = None
            ring_entry = None
            for body in bodies:
                if body.get("bodyId") == body_id or body.get("body_id") == body_id:
                    body_entry = body
                    break
            if body_entry is None and body_name:
                for body in bodies:
                    rings = body.get("rings")
                    if isinstance(rings, list):
                        for ring in rings:
                            if isinstance(ring, dict) and ring.get("name") == body_name:
                                ring_entry = ring
                                break
                    if ring_entry is not None:
                        break
            if body_entry is None:
                body_entry = {"bodyId": body_id, "name": body_name}
                # bodies.append(body_entry)

            target_entry = ring_entry if ring_entry is not None else body_entry
            current_signals = target_entry.get("signals") or []
            existing_signals = {s.get("Type"): s for s in current_signals if isinstance(s, dict) and s.get("Type")}
            for sig in signals:
                sig_type = sig.get("Type") if isinstance(sig, dict) else None
                if sig_type in existing_signals:
                    existing_signals[sig_type].update(sig)
                else:
                    if sig_type:
                        existing_signals[sig_type] = dict(sig)
            target_entry["signals"] = list(existing_signals.values())

            if target_entry is body_entry:
                current_genuses = body_entry.get("genuses") or []
                existing_genus = {
                    g.get("Genus"): g
                    for g in current_genuses
                    if isinstance(g, dict) and g.get("Genus")
                }
                for g in genuses:
                    genus_key = g.get("Genus") if isinstance(g, dict) else None
                    if genus_key in existing_genus:
                        existing = existing_genus[genus_key]
                        scanned = existing.get("scanned", False)
                        existing.update(g)
                        existing["scanned"] = scanned
                    else:
                        if genus_key:
                            entry = dict(g)
                            entry.setdefault("scanned", False)
                            existing_genus[genus_key] = entry
                body_entry["genuses"] = list(existing_genus.values())

        self._merge_system_info(system_name, system_address, updater)

    def record_fss_body_signals(self, event: Dict[str, Any]) -> None:
        system_name = None
        system_address = event.get("SystemAddress")
        body_id = event.get("BodyID")
        body_name = event.get("BodyName")
        if system_address is None or body_id is None:
            return

        signals = event.get("Signals") or []

        def updater(system_info: Dict[str, Any]) -> None:
            bodies = system_info.setdefault("bodies", [])
            body_entry = None
            for body in bodies:
                if body.get("bodyId") == body_id or body.get("body_id") == body_id:
                    body_entry = body
                    break
            if body_entry is None:
                body_entry = {"bodyId": body_id, "name": body_name}
                bodies.append(body_entry)

            current_signals = body_entry.get("signals") or []
            existing_signals = {s.get("Type"): s for s in current_signals if isinstance(s, dict) and s.get("Type")}
            for sig in signals:
                sig_type = sig.get("Type") if isinstance(sig, dict) else None
                if sig_type in existing_signals:
                    existing_signals[sig_type].update(sig)
                else:
                    if sig_type:
                        existing_signals[sig_type] = dict(sig)
            body_entry["signals"] = list(existing_signals.values())

        self._merge_system_info(system_name, system_address, updater)

    def record_scan_organic(self, event: Dict[str, Any]) -> None:
        if event.get("ScanType") != "Analyse":
            return
        system_address = event.get("SystemAddress")
        if system_address is None:
            return
        body_id = event.get("Body")
        if body_id is None:
            return
        system_name = None
        genus = event.get("Genus")
        genus_localised = event.get("Genus_Localised")
        species = event.get("Species")
        species_localised = event.get("Species_Localised")

        def updater(system_info: Dict[str, Any]) -> None:
            bodies = system_info.setdefault("bodies", [])
            body_entry = None
            for body in bodies:
                if body.get("bodyId") == body_id or body.get("body_id") == body_id:
                    body_entry = body
                    break
            if body_entry is None:
                body_entry = {"bodyId": body_id}
                bodies.append(body_entry)

            genuses_list = body_entry.get("genuses") or []
            genus_map = {g.get("Genus"): g for g in genuses_list if isinstance(g, dict) and g.get("Genus")}

            if genus in genus_map:
                genus_entry = genus_map[genus]
            else:
                genus_entry = {"Genus": genus, "Genus_Localised": genus_localised, "scanned": False}
                genuses_list.append(genus_entry)

            if genus_localised:
                genus_entry["Genus_Localised"] = genus_localised
            genus_entry["scanned"] = True
            if species:
                genus_entry["Species"] = species
            if species_localised:
                genus_entry["Species_Localised"] = species_localised

            body_entry["genuses"] = genuses_list

        self._merge_system_info(system_name, system_address, updater)

    def _merge_system_info(self, name, address, update):
        # Serialize just the cache read-modify-write, never a network request.
        with self._merge_lock:
            self._with_system_info(name, address, update)

    @staticmethod
    def _merge_genuses(existing, fetched):
        # Journal names may be identifiers while Spansh uses localized names.
        merged = [dict(g) for g in existing or [] if isinstance(g, dict)]
        for genus in fetched:
            names = {genus.get("Genus"), genus.get("Genus_Localised")} - {None, ""}
            if not any(names.intersection((g.get("Genus"), g.get("Genus_Localised"))) for g in merged):
                merged.append(genus)
        return merged

    def _record_lookup_failure(self, name, update):
        # A failed cache write must not suppress a fallback lookup or cancel sibling requests.
        try:
            self._merge_system_info(name, None, update)
        except Exception as error:
            log("error", f"Could not cache lookup failure for {name}", error)

    @staticmethod
    def _merge_signals(existing, fetched):
        merged = [dict(signal) for signal in existing or [] if isinstance(signal, dict)]
        for signal in fetched or []:
            if not isinstance(signal, dict):
                continue
            names = {signal.get("Type"), signal.get("Type_Localised")} - {None, ""}
            local = next((entry for entry in merged if names.intersection(
                (entry.get("Type"), entry.get("Type_Localised"))
            )), None)
            if local is None:
                merged.append(dict(signal))
            else:
                # The journal may already have newer counts and localized identifiers.
                for key, value in signal.items():
                    local.setdefault(key, value)
        return merged

    @staticmethod
    def _named_entries(existing, fetched):
        """Yield matching entries and append newly discovered stations or rings."""
        by_name = {item["name"].casefold(): item for item in existing
                   if isinstance(item, dict) and isinstance(item.get("name"), str)}
        for remote in fetched or []:
            if not isinstance(remote, dict) or not isinstance(remote.get("name"), str):
                continue
            key = remote["name"].casefold()
            if key not in by_name:
                by_name[key] = {"name": remote["name"]}
                existing.append(by_name[key])
            yield by_name[key], remote

    def _merge_stations(self, info, fetched):
        stations = list(info.get("stations") or [])
        for local, remote in self._named_entries(stations, fetched):
            for key, value in remote.items():
                if key == "services":
                    services = list(local.get("services") or [])
                    for service in value or []:
                        if service not in services:
                            services.append(service)
                    local[key] = services
                elif key not in local or value not in (None, "Unknown", "None", ""):
                    local[key] = value
        info["stations"] = stations

    def _merge_rings(self, existing, fetched):
        rings = list(existing or [])
        for local, remote in self._named_entries(rings, fetched):
            for key, value in remote.items():
                local[key] = self._merge_signals(local.get(key), value) if key == "signals" else value
        return rings

    def _body_id(self, body):
        raw = body.get("bodyId")
        return self._normalize_body_id(body.get("body_id") if raw is None else raw)

    def _merge_bodies(self, info, fetched):
        # Read the latest journal data inside the merge lock, after the HTTP response.
        bodies = list(info.get("bodies") or [])
        by_id = {}
        by_name = {}

        def index(body):
            body_id = self._body_id(body)
            if body_id is not None:
                by_id[body_id] = body
            if body.get("name"):
                by_name[body["name"].casefold()] = body

        for body in bodies:
            if isinstance(body, dict):
                index(body)
        for remote in fetched:
            body_id = self._body_id(remote)
            local = by_id.get(body_id)
            if local is None and remote.get("name"):
                candidate = by_name.get(remote["name"].casefold())
                if candidate is not None and (body_id is None or self._body_id(candidate) is None):
                    local = candidate
            if local is None:
                local = {}
                bodies.append(local)
            if body_id is not None:
                local["bodyId"] = body_id
            for key, value in remote.items():
                if key == "genuses":
                    local[key] = self._merge_genuses(local.get(key), value or [])
                elif key == "signals":
                    local[key] = self._merge_signals(local.get(key), value)
                elif key == "rings":
                    local[key] = self._merge_rings(local.get(key), value)
                elif key not in ("bodyId", "body_id"):
                    local[key] = value
            index(local)
        info["bodies"] = bodies

    def _merge_metadata(self, name, metadata):
        def update(info):
            info.pop("error", None)
            info.update({k: v for k, v in metadata.items() if k not in ("stations", "bodies")})

        self._merge_system_info(name, metadata.get("id64"), update)

    def _init_system_record(self, system_name: str) -> Dict[str, Any]:
        """Initialize a system record in the store"""
        try:
            self._upsert_system_fields(system_name, {
                'fetch_attempted': 0,
                'last_updated': time.time()
            })
            return {}
        except Exception as e:
            log('error', f"Error initializing system record for {system_name}: {e}")
            return {}

    def _fetch_system_data(self, system_name: str) -> None:
        """Fetch system, station, and body data from EDSM API"""
        # Mark that we've attempted to fetch data
        try:
            self._upsert_system_fields(system_name, {
                'fetch_attempted': 1,
                'last_updated': time.time()
            })
        except Exception as e:
            log('error', f"Error updating fetch status for {system_name}: {e}")
            return

        # Fetch system info from EDSM
        try:
            url = "https://www.edsm.net/api-v1/system"
            params = {
                "systemName": system_name,
                "showInformation": 1,
                "showPrimaryStar": 1,
            }
            headers = {
                "User-Agent": EDSM_USER_AGENT
            }

            response = requests.get(url, params=params, headers=headers, timeout=1)
            response.raise_for_status()
            system_info = response.json()

            if system_info:
                self._merge_metadata(system_name, system_info)

        except Exception as e:
            error_msg = str(e)
            log('error', f"Error fetching system info for {system_name}: {error_msg}", traceback.format_exc())

            self._record_lookup_failure(system_name, lambda info: info.update(error=error_msg))

        # Fetch station info from EDSM
        try:
            url = "https://www.edsm.net/api-system-v1/stations"
            params = {
                "systemName": system_name,
            }
            headers = {
                "User-Agent": EDSM_USER_AGENT
            }

            response = requests.get(url, params=params, headers=headers, timeout=1)
            response.raise_for_status()
            data = response.json()
            star_address = data.get("id64")

            stations = [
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
                    "services": [],
                    **(
                        {"body": station["body"]["name"]}
                        if "body" in station and "name" in station["body"]
                        else {}
                    ),
                }
                for station in data.get("stations", [])
                if station.get("type") != "Fleet Carrier"
            ]

            self._merge_system_info(system_name, star_address, lambda info: self._merge_stations(info, stations))

        except Exception as e:
            error_msg = str(e)
            log('error', f"Error fetching station info for {system_name}: {error_msg}", traceback.format_exc())

            self._record_lookup_failure(system_name, lambda info: info.setdefault("stations", []))

        try:
            self._update_stations_from_spansh(system_name)
        except Exception as e:
            error_msg = str(e)
            log('error', f"Error fetching Spansh stations for {system_name}: {error_msg}", traceback.format_exc())

        # Fetch bodies info from EDSM
        try:
            url = "https://www.edsm.net/api-system-v1/bodies"
            params = {
                "systemName": system_name,
            }
            headers = {
                "User-Agent": EDSM_USER_AGENT
            }

            response = requests.get(url, params=params, headers=headers, timeout=1)
            response.raise_for_status()
            data = response.json()
            star_address = data.get("id64")
            bodies = data.get("bodies", [])

            self._merge_system_info(system_name, star_address, lambda info: self._merge_bodies(info, bodies))

        except Exception as e:
            error_msg = str(e)
            log('error', f"Error fetching bodies for {system_name}: {error_msg}", traceback.format_exc())

            self._record_lookup_failure(system_name, lambda info: info.setdefault("bodies", []))

        try:
            self._update_bodies_from_spansh(system_name)
        except Exception as e:
            error_msg = str(e)
            log('error', f"Error fetching Spansh bodies for {system_name}: {error_msg}", traceback.format_exc())

    def _list_system_info(self) -> list[tuple[str, str | None]]:
        conn = self.connection_provider.get_connection()
        return conn.execute(f"SELECT name, system_info FROM {self.table_name}").fetchall()

    def dump_database_contents(self) -> None:
        """Log a summary of the systems stored in the database"""
        try:
            rows = self._run_local(self._list_system_info)
            total_systems = len(rows)

            # Count systems with info, stations, and bodies
            systems_with_info = sum(1 for row in rows if row[1])
            systems_with_stations = 0
            systems_with_bodies = 0
            for row in rows:
                system_info = self._deserialize_value(row[1])
                if isinstance(system_info, dict):
                    if system_info.get('stations'):
                        systems_with_stations += 1
                    if system_info.get('bodies'):
                        systems_with_bodies += 1

            log('info',
                f"SystemDatabase summary: {total_systems} total systems, {systems_with_info} with system info, {systems_with_stations} with station data, {systems_with_bodies} with body data")

        except Exception as e:
            log('error', f"Error dumping database contents: {e}")

    def process_event(self, event_type: str, content: dict) -> None:
        """Process an event directly and update the database accordingly"""
        # Get current system from different event types
        current_system = "Unknown"
        if event_type == 'FSDJump' or event_type == 'Location':
            current_system = content.get('StarSystem', 'Unknown')
        elif event_type == 'FSDTarget':
            # For FSDTarget, we need the current system from somewhere else, but content includes target
            # Use the current system if one was passed in
            current_system = content.get('CurrentSystem', 'Unknown')
            # If we have an unknown current system, we can't save properly
            if current_system == 'Unknown':
                log('warn', f"Cannot process {event_type} event properly - current system is unknown")
        else:
            # For other events, try to get current system
            current_system = content.get('CurrentSystem', content.get('StarSystem', 'Unknown'))

        # Process FSDJump or Location to update the system record
        if event_type == 'FSDJump' or event_type == 'Location':
            # Just update the current system record if it doesn't exist
            system_data = self._get_system_record(current_system)
            if not system_data:
                self._init_system_record(current_system)

    async def _fetch_system_data_async(self, system_name: str) -> None:
        """Fetch system, station, and body data from EDSM API asynchronously"""
        # Mark that we've attempted to fetch data
        try:
            await self._cache_write(self._upsert_system_fields, system_name, {
                'fetch_attempted': 1,
                'last_updated': time.time()
            })
        except Exception as e:
            log('error', f"Error updating fetch status for {system_name}: {e}")
            return

        # Start API calls concurrently
        try:
            async with self._http_session() as session:
                async with asyncio.TaskGroup() as group:
                    group.create_task(self._fetch_system_info_async(session, system_name))
                    group.create_task(self._fetch_stations_async(session, system_name))
                    group.create_task(self._fetch_bodies_async(session, system_name))
        except Exception as e:
            error_msg = str(e)
            log('error', f"Error in async fetch for {system_name}: {error_msg}", traceback.format_exc())

    async def _fetch_system_info_async(self, session: aiohttp.ClientSession, system_name: str) -> None:
        """Fetch system info from EDSM API asynchronously"""
        try:
            url = "https://www.edsm.net/api-v1/system"
            params = {
                "systemName": system_name,
                "showInformation": 1,
                "showPrimaryStar": 1,
            }
            headers = {
                "User-Agent": EDSM_USER_AGENT
            }

            async with session.get(url, params=params, headers=headers) as response:
                response.raise_for_status()
                system_info = await response.json()

                if system_info:
                    await self._cache_write(self._merge_metadata, system_name, system_info)

        except Exception as e:
            error_msg = str(e)
            log('error', f"Error fetching system info async for {system_name}: {error_msg}", traceback.format_exc())

            await self._cache_write(self._record_lookup_failure, system_name, lambda info: info.update(error=error_msg))

    async def _fetch_stations_async(self, session: aiohttp.ClientSession, system_name: str) -> None:
        """Fetch station info from EDSM API asynchronously"""
        try:
            url = "https://www.edsm.net/api-system-v1/stations"
            params = {
                "systemName": system_name,
            }
            headers = {
                "User-Agent": EDSM_USER_AGENT
            }

            async with session.get(url, params=params, headers=headers) as response:
                response.raise_for_status()
                data = await response.json()
                star_address = data.get("id64")

                stations = [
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

                await self._cache_write(
                    self._merge_system_info, system_name, star_address,
                    lambda info: self._merge_stations(info, stations),
                )

        except Exception as e:
            error_msg = str(e)
            log('error', f"Error fetching station info async for {system_name}: {error_msg}", traceback.format_exc())

            await self._cache_write(self._record_lookup_failure, system_name, lambda info: info.setdefault("stations", []))

        try:
            await self._update_stations_from_spansh_async(session, system_name)
        except Exception as e:
            error_msg = str(e)
            log('error', f"Error fetching Spansh stations async for {system_name}: {error_msg}", traceback.format_exc())

    async def _fetch_bodies_async(self, session: aiohttp.ClientSession, system_name: str) -> None:
        """Fetch bodies info from EDSM API asynchronously"""
        try:
            url = "https://www.edsm.net/api-system-v1/bodies"
            params = {
                "systemName": system_name,
            }
            headers = {
                "User-Agent": EDSM_USER_AGENT
            }

            async with session.get(url, params=params, headers=headers) as response:
                response.raise_for_status()
                data = await response.json()
                star_address = data.get("id64")
                bodies = data.get("bodies", [])

                await self._cache_write(
                    self._merge_system_info, system_name, star_address,
                    lambda info: self._merge_bodies(info, bodies),
                )

        except Exception as e:
            error_msg = str(e)
            log('error', f"Error fetching bodies async for {system_name}: {error_msg}", traceback.format_exc())

            await self._cache_write(self._record_lookup_failure, system_name, lambda info: info.setdefault("bodies", []))

        try:
            await self._update_bodies_from_spansh_async(session, system_name)
        except Exception as e:
            error_msg = str(e)
            log('error', f"Error fetching Spansh bodies async for {system_name}: {error_msg}", traceback.format_exc())

    def _build_spansh_bodies_request(self, system_name: str) -> Dict[str, Any]:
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

    def _build_spansh_stations_request(self, system_name: str) -> Dict[str, Any]:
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

    @staticmethod
    def _map_spansh_services(services: Any) -> Optional[List[str]]:
        if not isinstance(services, list):
            return None
        mapped: List[str] = []
        for service in services:
            if isinstance(service, str):
                name = service
            elif isinstance(service, dict):
                name = service.get("name") or service.get("service")
            else:
                name = None
            if isinstance(name, str) and name and name not in mapped:
                mapped.append(name)
        return mapped

    def _merge_spansh_stations(self, system_name: str, spansh_stations: Any) -> None:
        with self._merge_lock:
            self._apply_spansh_stations(system_name, spansh_stations)

    def _apply_spansh_stations(self, system_name: str, spansh_stations: Any) -> None:
        if not isinstance(spansh_stations, list) or not spansh_stations:
            return

        existing_data = self._get_system_record(system_name) or {}
        system_info = existing_data.get('system_info')
        if not isinstance(system_info, dict):
            system_info = {}

        stations = system_info.get('stations')
        if not isinstance(stations, list):
            stations = []
            system_info['stations'] = stations

        station_index = {
            str(station.get("name", "")).casefold(): station
            for station in stations
            if isinstance(station, dict) and station.get("name")
        }

        updated = False
        for spansh_station in spansh_stations:
            if not isinstance(spansh_station, dict):
                continue
            station_name = spansh_station.get("name")
            if not isinstance(station_name, str) or not station_name:
                continue

            station_key = station_name.casefold()
            station_entry = station_index.get(station_key)
            if station_entry is None:
                station_entry = {"name": station_name}
                stations.append(station_entry)
                station_index[station_key] = station_entry
                updated = True

            field_map = {
                "type": "type",
                "distance_to_arrival": "orbit",
                "allegiance": "allegiance",
                "government": "government",
                "economy": "economy",
                "second_economy": "secondEconomy",
                "is_planetary": "isPlanetary",
                "has_large_pad": "hasLargePad",
                "material_trader": "materialTrader",
                "technology_broker": "technologyBroker",
            }
            for source_key, target_key in field_map.items():
                value = spansh_station.get(source_key)
                if value is not None:
                    station_entry[target_key] = value
                    updated = True

            controlling_faction = spansh_station.get("controlling_faction")
            if isinstance(controlling_faction, dict):
                faction_name = controlling_faction.get("name")
                if faction_name:
                    station_entry["controllingFaction"] = faction_name
                    updated = True
            elif isinstance(controlling_faction, str):
                station_entry["controllingFaction"] = controlling_faction
                updated = True

            body = spansh_station.get("body")
            if isinstance(body, dict) and body.get("name"):
                station_entry["body"] = body["name"]
                updated = True
            elif isinstance(spansh_station.get("body_name"), str):
                station_entry["body"] = spansh_station["body_name"]
                updated = True

            mapped_services = self._map_spansh_services(spansh_station.get("services"))
            if mapped_services is not None:
                current_services = station_entry.get("services")
                if not isinstance(current_services, list):
                    current_services = []
                merged_services = list(current_services)
                for service in mapped_services:
                    if service not in merged_services:
                        merged_services.append(service)
                station_entry["services"] = merged_services
                updated = True

        if updated:
            self._upsert_system_fields(system_name, {'system_info': system_info})

    def _update_stations_from_spansh(self, system_name: str) -> None:
        url = "https://spansh.co.uk/api/stations/search"
        payload = self._build_spansh_stations_request(system_name)
        headers = {
            "User-Agent": EDSM_USER_AGENT
        }
        response = requests.post(url, json=payload, headers=headers, timeout=5)
        response.raise_for_status()
        data = response.json()
        spansh_stations = data.get("results", [])
        self._merge_spansh_stations(system_name, spansh_stations)

    async def _update_stations_from_spansh_async(self, session: aiohttp.ClientSession, system_name: str) -> None:
        url = "https://spansh.co.uk/api/stations/search"
        payload = self._build_spansh_stations_request(system_name)
        headers = {
            "User-Agent": EDSM_USER_AGENT
        }
        async with session.post(url, json=payload, headers=headers) as response:
            response.raise_for_status()
            data = await response.json()
            spansh_stations = data.get("results", [])
            await self._cache_write(self._merge_spansh_stations, system_name, spansh_stations)

    @staticmethod
    def _normalize_body_id(body_id: Any) -> Any:
        if body_id is None:
            return None
        try:
            return int(body_id)
        except (TypeError, ValueError):
            return body_id

    @staticmethod
    def _map_spansh_signals(signals: Any) -> Optional[List[Dict[str, Any]]]:
        if not isinstance(signals, list):
            return None
        mapped: List[Dict[str, Any]] = []
        for signal in signals:
            if not isinstance(signal, dict):
                continue
            name = signal.get("name") or signal.get("type")
            if not name:
                continue
            entry: Dict[str, Any] = {
                "Type": name,
                "Type_Localised": name
            }
            if "count" in signal:
                entry["Count"] = signal.get("count")
            mapped.append(entry)
        return mapped

    @staticmethod
    def _map_spansh_genuses(genuses: Any) -> Optional[List[Dict[str, Any]]]:
        if not isinstance(genuses, list):
            return None
        mapped: List[Dict[str, Any]] = []
        for genus in genuses:
            if not isinstance(genus, dict):
                continue
            name = genus.get("name")
            if not name:
                continue
            mapped.append({
                "Genus": name,
                "Genus_Localised": name,
                "scanned": False
            })
        return mapped

    @staticmethod
    def _extract_spansh_system_id64(spansh_bodies: Any) -> Optional[int]:
        if not isinstance(spansh_bodies, list):
            return None
        for body in spansh_bodies:
            if not isinstance(body, dict):
                continue
            value = body.get("system_id64")
            if value is None:
                continue
            try:
                return int(value)
            except (TypeError, ValueError):
                return None
        return None

    def _merge_spansh_bodies(self, system_name: str, spansh_bodies: Any) -> None:
        with self._merge_lock:
            self._apply_spansh_bodies(system_name, spansh_bodies)

    def _apply_spansh_bodies(self, system_name: str, spansh_bodies: Any) -> None:
        if not isinstance(spansh_bodies, list) or not spansh_bodies:
            return

        existing_data = self._get_system_record(system_name) or {}
        if not existing_data.get('star_address'):
            spansh_system_id64 = self._extract_spansh_system_id64(spansh_bodies)
            if spansh_system_id64 is not None:
                self._upsert_system_fields(system_name, {'star_address': spansh_system_id64})
        system_info = existing_data.get('system_info')
        if not isinstance(system_info, dict):
            return
        bodies = system_info.get('bodies')
        if not isinstance(bodies, list):
            return

        body_index: Dict[Any, Dict[str, Any]] = {}
        for body in bodies:
            if not isinstance(body, dict):
                continue
            raw_body_id = body.get("bodyId")
            if raw_body_id is None:
                raw_body_id = body.get("body_id")
            normalized_id = self._normalize_body_id(raw_body_id)
            if normalized_id is not None:
                body_index[normalized_id] = body

        updated = False
        for spansh_body in spansh_bodies:
            if not isinstance(spansh_body, dict):
                continue
            spansh_body_id = spansh_body.get("body_id")
            normalized_id = self._normalize_body_id(spansh_body_id)
            if normalized_id is None:
                continue
            body_entry = body_index.get(normalized_id)
            if body_entry is None:
                continue

            if "signals" in spansh_body:
                mapped_signals = self._map_spansh_signals(spansh_body.get("signals"))
                if mapped_signals is not None:
                    body_entry["signals"] = self._merge_signals(body_entry.get("signals"), mapped_signals)
                    updated = True

            if "genuses" in spansh_body:
                mapped_genuses = self._map_spansh_genuses(spansh_body.get("genuses"))
                if mapped_genuses is not None:
                    body_entry["genuses"] = self._merge_genuses(body_entry.get("genuses"), mapped_genuses)
                    updated = True

            if "landmarks" in spansh_body:
                landmarks = spansh_body.get("landmarks")
                if isinstance(landmarks, list):
                    body_entry["landmarks"] = landmarks
                    updated = True

            if "rings" in spansh_body and isinstance(spansh_body.get("rings"), list):
                target_rings = body_entry.get("rings")
                if isinstance(target_rings, list):
                    for spansh_ring in spansh_body.get("rings", []):
                        if not isinstance(spansh_ring, dict):
                            continue
                        if "signals" not in spansh_ring:
                            continue
                        ring_name = spansh_ring.get("name")
                        if not ring_name:
                            continue
                        for ring in target_rings:
                            if not isinstance(ring, dict):
                                continue
                            if ring.get("name") != ring_name:
                                continue
                            mapped_signals = self._map_spansh_signals(spansh_ring.get("signals"))
                            if mapped_signals is not None:
                                ring["signals"] = self._merge_signals(ring.get("signals"), mapped_signals)
                                updated = True
                            break

        if updated:
            self._upsert_system_fields(system_name, {'system_info': system_info})

    def _update_bodies_from_spansh(self, system_name: str) -> None:
        url = "https://spansh.co.uk/api/bodies/search"
        payload = self._build_spansh_bodies_request(system_name)
        headers = {
            "User-Agent": EDSM_USER_AGENT
        }
        response = requests.post(url, json=payload, headers=headers, timeout=5)
        response.raise_for_status()
        data = response.json()
        spansh_bodies = data.get("results", [])
        self._merge_spansh_bodies(system_name, spansh_bodies)

    async def _update_bodies_from_spansh_async(self, session: aiohttp.ClientSession, system_name: str) -> None:
        url = "https://spansh.co.uk/api/bodies/search"
        payload = self._build_spansh_bodies_request(system_name)
        headers = {
            "User-Agent": EDSM_USER_AGENT
        }
        async with session.post(url, json=payload, headers=headers) as response:
            response.raise_for_status()
            data = await response.json()
            spansh_bodies = data.get("results", [])
            await self._cache_write(self._merge_spansh_bodies, system_name, spansh_bodies)

    async def _fetch_multiple_systems_async(self, system_names: List[str], chunk_size: int = 50) -> None:
        """
        Fetch information for multiple systems in a single API call asynchronously

        Args:
            system_names: List of system names to fetch
            chunk_size: Size of chunks to split the request into (default: 50)
        """
        if not system_names:
            return

        # Process systems in chunks to avoid URL length issues
        system_chunks = [system_names[i:i + chunk_size] for i in range(0, len(system_names), chunk_size)]

        # Initialize empty records for all systems we're about to fetch
        # This avoids having to read before write in the processing methods
        current_time = time.time()
        for system_name in system_names:
            try:
                await self._cache_write(self._upsert_system_fields, system_name, {
                    'fetch_attempted': 1,
                    'last_updated': current_time
                })
            except Exception as e:
                log('error', f"Error initializing record for {system_name}: {e}")

        # Process chunks concurrently
        async with self._http_session() as session:
            async with asyncio.TaskGroup() as group:
                for index, chunk in enumerate(system_chunks):
                    group.create_task(self._process_systems_chunk_async(session, index, chunk))

    async def _process_systems_chunk_async(self, session: aiohttp.ClientSession, chunk_index: int,
                                           chunk: List[str]) -> None:
        """Process a chunk of systems asynchronously"""
        try:
            url = "https://www.edsm.net/api-v1/systems"
            params = {
                "showInformation": 1,
                "showPrimaryStar": 1,
                "systemName[]": chunk  # Pass the entire chunk as a list - aiohttp will format it properly
            }
            headers = {
                "User-Agent": EDSM_USER_AGENT
            }

            async with session.get(url, params=params, headers=headers) as response:
                response.raise_for_status()
                systems_data = await response.json()

            async with asyncio.TaskGroup() as group:
                for system_data in systems_data:
                    system_name = system_data.get("name")
                    if not system_name:
                        continue
                    try:
                        await self._cache_write(self._merge_metadata, system_name, system_data)
                    except Exception as e:
                        log("error", f"Error saving bulk system data for {system_name}: {e}", traceback.format_exc())
                        continue
                    group.create_task(self._fetch_stations_async(session, system_name))
                    group.create_task(self._fetch_bodies_async(session, system_name))

        except Exception as e:
            error_msg = str(e)
            log('error', f"Error fetching systems chunk {chunk_index + 1} async: {error_msg}", traceback.format_exc())

            # Mark systems with error
            for system_name in chunk:
                await self._cache_write(self._record_lookup_failure, system_name, lambda info: info.update(error=error_msg))

    @asynccontextmanager
    async def background_lookups(self, submit: Callable[[Callable[[], None]], asyncio.Future[None]]):
        """Own all background HTTP work for one Chat session."""
        loop = asyncio.get_running_loop()
        async with aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(limit=12),
            # Waiting for a pool slot on a long route should not consume the read timeout.
            timeout=aiohttp.ClientTimeout(total=None, sock_connect=30, sock_read=30),
        ) as session:
            with self._fetch_locks_lock:
                if self._closed or self._loop is not None:
                    raise RuntimeError("System lookups already attached to a Chat session")
                self._session = session
                self._submit = submit
                self._loop = loop
            try:
                yield
            finally:
                with self._fetch_locks_lock:
                    self._closed = True
                    self._fetching.clear()
                for task in self._tasks:
                    task.cancel()
                await asyncio.gather(*self._tasks, return_exceptions=True)
                self._session = self._submit = self._loop = None

    def _http_session(self):
        if self._session is not None and asyncio.get_running_loop() is self._loop:
            return nullcontext(self._session)
        return aiohttp.ClientSession()

    async def _cache_write(self, operation, *args):
        # Standalone lookups already run on a private thread. Chat must keep
        # SQLite waits and cache merges off its event loop.
        if self._submit is None or asyncio.get_running_loop() is not self._loop:
            operation(*args)
        else:
            await self._submit(partial(operation, *args))

    def _schedule_fetch(self, names: list[str], chunk_size: int | None) -> None:
        with self._fetch_locks_lock:
            if self._closed:
                return
            fresh = [n for n in dict.fromkeys(names) if n and n not in self._fetching]
            if not fresh:
                return
            self._fetching.update(fresh)

        def release():
            with self._fetch_locks_lock:
                self._fetching.difference_update(fresh)

        async def fetch():
            try:
                if chunk_size is None:
                    await self._fetch_system_data_async(fresh[0])
                else:
                    await self._fetch_multiple_systems_async(fresh, chunk_size)
            except Exception:
                log("error", "System lookup failed", traceback.format_exc())
            finally:
                release()

        def start():
            if self._closed:
                return
            task = asyncio.create_task(fetch())
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

        try:
            with self._fetch_locks_lock:
                if self._closed:
                    return
                if self._loop is not None:
                    self._loop.call_soon_threadsafe(start)
                    return
            # Synchronous standalone callers have no application loop.
            threading.Thread(target=lambda: asyncio.run(fetch()), daemon=True).start()
        except BaseException:
            release()
            raise

    def fetch_system_data_nonblocking(self, system_name: str) -> None:
        self._schedule_fetch([system_name], None)

    def fetch_multiple_systems_nonblocking(self, system_names: List[str], chunk_size: int = 50) -> None:
        self._schedule_fetch(system_names, chunk_size)
