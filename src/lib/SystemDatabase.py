import json
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Protocol, TypeVar

from .Database import ConnectionProvider, default_connection_provider
from .Logger import log
from .SystemLookups import SystemLookups


_DatabaseResult = TypeVar("_DatabaseResult")


class DatabaseOperationRunner(Protocol):
    def __call__(self, operation: Callable[[], _DatabaseResult], /) -> _DatabaseResult: ...


class SystemDatabase:
    """Local system records shared by journal updates and remote lookups."""

    def __init__(
        self,
        *,
        connection_provider: ConnectionProvider = default_connection_provider,
        run_database_operation: DatabaseOperationRunner | None = None,
        lookups: SystemLookups | None = None,
    ):
        self.connection_provider = connection_provider
        self._run_database_operation = run_database_operation
        self.table_name = "systems_v2"
        self._run_local(self._initialize_store)

        self._merge_lock = threading.Lock()
        self.lookups = lookups if lookups is not None else SystemLookups()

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
                    last_failed FLOAT DEFAULT 0,
                    inserted_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            columns = {row[1] for row in conn.execute(f"PRAGMA table_info({self.table_name})")}
            if "last_failed" not in columns:
                conn.execute(f"ALTER TABLE {self.table_name} ADD COLUMN last_failed FLOAT DEFAULT 0")
                # Legacy timestamps recorded starts, including cancelled and failed attempts.
                conn.execute(f"""UPDATE {self.table_name} SET last_updated = 0
                    WHERE fetch_attempted = 0 OR system_info IS NULL OR NOT json_valid(system_info)
                    OR json_extract(system_info, '$.error') IS NOT NULL
                    OR json_type(system_info, '$.name') IS NULL
                    OR json_type(system_info, '$.stations') IS NULL
                    OR json_type(system_info, '$.bodies') IS NULL""")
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
            SELECT name, star_address, system_info, fetch_attempted, last_updated, last_failed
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
            'last_failed': row[5] or 0,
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
            if star_address is not None:
                update_fields["star_address"] = star_address
            self._write_system_fields(system_name, update_fields)

    def get_cached_system_info(self, system_name: str) -> Dict[str, Any]:
        """Read the local cache without starting a remote fetch."""
        return self._read_info(system_name, refresh=False)

    def get_system_info(self, system_name: str, async_fetch: bool = True) -> Dict[str, Any]:
        """Return the cache immediately. The legacy async_fetch flag is accepted for compatibility."""
        return self._read_info(system_name, refresh=True)

    def _read_info(self, system_name: str, *, refresh: bool) -> dict[str, Any]:
        try:
            record = self._get_system_record(system_name) or {}
        except Exception as error:
            log("error", f"Error reading system info for {system_name}", error)
            return {}
        if refresh and self._needs_refresh(record.get("last_updated", 0), record.get("last_failed", 0)):
            try:
                self.fetch_system_data_nonblocking(system_name)
            except Exception as error:
                log("error", f"Error scheduling system lookup for {system_name}", error)
        info = record.get("system_info")
        return info if isinstance(info, dict) else {}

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
        return self._get_entries(system_name, "stations")

    def get_bodies(self, system_name: str) -> List[Dict[str, Any]]:
        return self._get_entries(system_name, "bodies")

    def _get_entries(self, name: str, field: str) -> list[dict[str, Any]]:
        entries = self.get_system_info(name).get(field)
        return entries if isinstance(entries, list) else []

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
                'last_updated': 0
            })
            return {}
        except Exception as e:
            log('error', f"Error initializing system record for {system_name}: {e}")
            return {}

    def fetch_system_data_nonblocking(self, system_name: str) -> None:
        self.lookups.schedule(self, [system_name])

    def fetch_multiple_systems_nonblocking(self, system_names: List[str], chunk_size: int = 50) -> None:
        names = list(dict.fromkeys(system_names))
        stale = self._run_local(lambda: self._stale_names(names))
        if stale:
            self.lookups.schedule(self, stale, chunk_size)

    @staticmethod
    def _needs_refresh(updated: float, failed: float) -> bool:
        now = time.time()
        return now - updated >= 7 * 86400 and now - failed >= 60

    def _stale_names(self, names: list[str]) -> list[str]:
        conn = self.connection_provider.get_connection()
        skip = set()
        for start in range(0, len(names), 400):
            batch = names[start:start + 400]
            rows = conn.execute(f"""SELECT name, last_updated, last_failed FROM {self.table_name}
                WHERE name IN ({",".join("?" for _ in batch)})""", batch)
            skip.update(name for name, updated, failed in rows if not self._needs_refresh(updated, failed))
        return [name for name in names if name not in skip]

    def _finish_refresh(self, name: str, success: bool):
        fields = {"last_updated": time.time(), "last_failed": 0} if success else {"last_failed": time.time()}
        self._upsert_system_fields(name, {"fetch_attempted": 1, **fields})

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
