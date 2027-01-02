import json
import math
import re
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from time import sleep
from typing import Any, Callable, Literal

import requests

from ..Logger import log
from ..Projections import ProjectedStates, get_state_dict
from ..Screenshot import set_game_window_active
from ..HudColorMatrix import HudColorMatrix


SPANSH_SYSTEMS_URL = "https://spansh.co.uk/api/systems/search"
SPANSH_STATIONS_URL = "https://spansh.co.uk/api/stations/search"
SPANSH_BODIES_URL = "https://spansh.co.uk/api/bodies/search"
SPANSH_DUMP_URL = "https://spansh.co.uk/api/dump"
PLOT_TARGET_SEARCH_SIZE = 10

STATION_TYPE_SYSTEM_MAP_CATEGORY = {
    "Asteroid base": "ORBITAL PORTS",
    "Coriolis Starport": "ORBITAL PORTS",
    "Dockable Planet Station": "PLANETARY PORTS",
    "Dodec Starport": "ORBITAL PORTS",
    "Drake-Class Carrier": "FLEET CARRIERS",
    "Mega ship": "INSTALLATIONS",
    "Ocellus Starport": "ORBITAL PORTS",
    "Orbis Starport": "ORBITAL PORTS",
    "Outpost": "ORBITAL PORTS",
    "Planetary Construction Depot": "PLANETARY PORTS",
    "Planetary Port": "PLANETARY PORTS",
    "Settlement": "ODYSSEY SETTLEMENTS",
    "Space Construction Depot": "ORBITAL PORTS",
    "Surface Settlement": "SURFACE SETTLEMENTS",
}


@dataclass(frozen=True)
class ResolvedPlotTarget:
    target_type: Literal["system", "station", "body"]
    name: str
    system_name: str
    system_map_category: str | None
    distance: float | None
    match_score: float
    details: dict[str, Any]
    is_landable: bool | None = None


class Plotter:
    def __init__(
        self,
        *,
        keys: Any = None,
        event_manager: Any = None,
        screen_reader_hud_color_matrix: HudColorMatrix | None = None,
        prepare_system_request: Callable[[dict[str, Any], Any], dict[str, Any]] | None = None,
        prepare_station_request: Callable[[dict[str, Any], Any], dict[str, Any]] | None = None,
        prepare_body_request: Callable[[dict[str, Any], Any], dict[str, Any]] | None = None,
        spansh_post: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
        spansh_get: Callable[[str], dict[str, Any]] | None = None,
        enable_in_system_navigation: bool = False,
        screen_reader_debug_directory: str | Path | None = None,
    ) -> None:
        self.keys = keys
        self.event_manager = event_manager
        self.screen_reader_hud_color_matrix = screen_reader_hud_color_matrix
        self.prepare_system_request = prepare_system_request
        self.prepare_station_request = prepare_station_request
        self.prepare_body_request = prepare_body_request
        self.spansh_post = spansh_post or self._spansh_post
        self.spansh_get = spansh_get or self._spansh_get
        self.enable_in_system_navigation = enable_in_system_navigation
        self.screen_reader_debug_directory = screen_reader_debug_directory

    def _screen_reader(self):
        from ..ScreenReader import ScreenReader

        options: dict[str, Any] = {"hud_color_matrix": self.screen_reader_hud_color_matrix}
        if self.screen_reader_debug_directory is not None:
            options["debug_directory"] = self.screen_reader_debug_directory
        return ScreenReader(**options)

    @staticmethod
    def normalize_plot_name(name: str) -> str:
        return "".join(str(name).upper().split())

    @classmethod
    def is_plot_name_exact_match(cls, query: str, candidate: str) -> bool:
        query_normalized = cls.normalize_plot_name(query)
        candidate_normalized = cls.normalize_plot_name(candidate)
        return bool(query_normalized and query_normalized == candidate_normalized)

    @classmethod
    def plot_name_match_score(cls, query: str, candidate: str) -> float:
        query_normalized = cls.normalize_plot_name(query)
        candidate_normalized = cls.normalize_plot_name(candidate)
        if not query_normalized or not candidate_normalized:
            return 0.0
        if query_normalized == candidate_normalized:
            return 1.0
        if candidate_normalized.startswith(query_normalized) or query_normalized.startswith(candidate_normalized):
            return 0.9

        max_distance = max(1, len(query_normalized) // 3)
        distance = cls._levenshtein_distance(query_normalized, candidate_normalized)
        if distance > max_distance:
            return 0.0

        max_len = max(len(query_normalized), len(candidate_normalized), 1)
        return 0.8 * (1 - distance / max_len)

    @staticmethod
    def _levenshtein_distance(a: str, b: str) -> int:
        if len(a) < len(b):
            a, b = b, a
        previous = list(range(len(b) + 1))
        for i, char_a in enumerate(a, start=1):
            current = [i]
            for j, char_b in enumerate(b, start=1):
                insertions = previous[j] + 1
                deletions = current[j - 1] + 1
                substitutions = previous[j - 1] + (char_a != char_b)
                current.append(min(insertions, deletions, substitutions))
            previous = current
        return previous[-1]

    @staticmethod
    def system_map_category_for_station(station: dict[str, Any]) -> str | None:
        station_type = str(station.get("type") or "").strip()
        normalized_type = station_type.casefold()
        if normalized_type == "planetary outpost":
            government = str(station.get("government") or "").strip()
            return "SURFACE SETTLEMENTS" if government.casefold() == "engineer" else "PLANETARY PORTS"
        if normalized_type == "unknown" and station.get("is_planetary") is True:
            return "SURFACE SETTLEMENTS"
        if station_type in STATION_TYPE_SYSTEM_MAP_CATEGORY:
            return STATION_TYPE_SYSTEM_MAP_CATEGORY[station_type]
        for known_type, category in STATION_TYPE_SYSTEM_MAP_CATEGORY.items():
            if known_type.casefold() == normalized_type:
                return category
        return None

    @staticmethod
    def ensure_in_system_plot_target(resolved: ResolvedPlotTarget) -> None:
        if resolved.target_type == "station":
            if not resolved.system_map_category:
                station_type = resolved.details.get("station_type", "unknown")
                raise Exception(
                    f"Station {resolved.name!r} has unknown type {station_type!r} and cannot be selected in the system map."
                )
            return

        if resolved.target_type != "body":
            return

        if resolved.is_landable is False:
            raise Exception(
                f"Body {resolved.name!r} is not landable and cannot be selected from the landfall planets list."
            )

    @staticmethod
    def _spansh_post(url: str, request_body: dict[str, Any]) -> dict[str, Any]:
        response = requests.post(url, json=request_body, timeout=15)
        response.raise_for_status()
        return response.json()

    @staticmethod
    def _spansh_get(url: str) -> dict[str, Any]:
        response = requests.get(url, timeout=15)
        response.raise_for_status()
        return response.json()

    @staticmethod
    def _system_map_body_key(body: dict[str, Any]) -> tuple[float, ...]:
        # Depth-first with moons before their parent: compare the chain of body ids from the star
        # down, ending with +inf so a body sorts after everything orbiting it.
        parents = body.get("parents") or []
        ancestors = [float(next(iter(parent.values()))) for parent in reversed(parents) if isinstance(parent, dict) and parent]
        return (*ancestors, float(body.get("bodyId") or 0), float("inf"))

    @classmethod
    def system_map_list(cls, system_dump: dict[str, Any], category: str) -> list[str]:
        """Entries of a system map category in the order Elite displays them.

        Calibrated in game: landfall planets follow the orbit tree (siblings by body id, moons
        listed before their parent, unexplored bodies keep their place), every station list is
        alphabetical (names sharing their first word may be one row off).
        """
        system = system_dump.get("system", system_dump)
        if category == "LANDFALL PLANETS":
            planets = [
                body for body in system.get("bodies", [])
                if body.get("type") == "Planet" and body.get("isLandable") and body.get("name")
            ]
            planets.sort(key=cls._system_map_body_key)
            return [str(body["name"]) for body in planets]

        stations = list(system.get("stations", []))
        for body in system.get("bodies", []):
            stations.extend(body.get("stations", []))
        names = [
            str(station["name"]) for station in stations
            if station.get("name") and cls.system_map_category_for_station(station) == category
        ]
        return sorted(names, key=str.casefold)

    def _system_map_index(self, resolved_target: ResolvedPlotTarget, category: str, projected_states: Any) -> int:
        if category == "FLEET CARRIERS":
            raise Exception(
                f"Fleet carriers cannot be selected without screen reading (VR). Do not retry plotToTarget for "
                f"{resolved_target.name}: tell the commander to select it manually in the system map."
            )
        system_address = get_state_dict(projected_states, 'Location').get('SystemAddress')
        if not system_address:
            raise Exception("Current system address is unknown")
        try:
            system_dump = self.spansh_get(f"{SPANSH_DUMP_URL}/{system_address}")
        except (requests.RequestException, ValueError) as error:
            raise Exception(
                f"Spansh data for the current system is unavailable ({error}), so {resolved_target.name!r} cannot be "
                "selected without screen reading (VR). Do not retry plotToTarget for this target: tell the commander "
                "to select it manually in the system map."
            ) from error
        names = self.system_map_list(system_dump, category)
        target = self.normalize_plot_name(resolved_target.name)
        for index, name in enumerate(names):
            if self.normalize_plot_name(name) == target:
                return index
        raise Exception(
            f"{resolved_target.name!r} is missing from the Spansh {category} list of this system, so it cannot be "
            "selected without screen reading (VR). Do not retry plotToTarget for this target: tell the commander "
            "to select it manually in the system map."
        )

    def _destination_matches(self, name: str, timeout: float = 3) -> bool:
        target = self.normalize_plot_name(name)

        def matches(status: Any) -> bool:
            destination = getattr(status, 'Destination', None)
            if destination is None:
                return False
            names = (getattr(destination, 'Name', None), getattr(destination, 'Name_Localised', None))
            return any(value and self.normalize_plot_name(value) == target for value in names)

        try:
            self.event_manager.wait_for_condition('CurrentStatus', matches, timeout)
            return True
        except TimeoutError:
            return False

    @staticmethod
    def _plot_target_details(
        target_type: Literal["system", "station", "body"],
        name: str,
        system_name: str,
        distance: float | None,
        *,
        station_type: str | None = None,
        is_landable: bool | None = None,
    ) -> dict[str, Any]:
        details = {
            "query_type": target_type,
            "name": name,
            "system_name": system_name,
            "distance": distance,
        }
        if station_type is not None:
            details["station_type"] = station_type
        if is_landable is not None:
            details["is_landable"] = is_landable
        return details

    @staticmethod
    def spansh_plot_search_name(query: str) -> str:
        query = str(query).strip()
        if not query:
            return query
        return query[:-1] + "?"

    @classmethod
    def _plot_search_obj(cls, query: str) -> dict[str, Any]:
        return {"name": cls.spansh_plot_search_name(query), "size": PLOT_TARGET_SEARCH_SIZE}

    def _apply_plot_request_routing(self, request_body: dict[str, Any], projected_states: Any) -> dict[str, Any]:
        location = get_state_dict(projected_states, 'Location')
        star_pos = location.get('StarPos')

        request_body["sort"] = [{"distance": {"direction": "asc"}}]
        request_body["size"] = PLOT_TARGET_SEARCH_SIZE
        request_body.pop("reference_route", None)
        filters = request_body.get("filters", {})
        filters.pop("type", None)
        filters.pop("has_large_pad", None)

        if isinstance(star_pos, list) and len(star_pos) >= 3:
            request_body.pop("reference_system", None)
            request_body["reference_coords"] = {
                "x": star_pos[0],
                "y": star_pos[1],
                "z": star_pos[2],
            }
        else:
            request_body.pop("reference_coords", None)
            request_body["reference_system"] = location.get('StarSystem', 'Sol')

        return request_body

    @classmethod
    def _plot_candidate_score(cls, query: str, candidate_name: str) -> float:
        if cls.is_plot_name_exact_match(query, candidate_name):
            return 1.0
        return cls.plot_name_match_score(query, candidate_name)

    def _plot_candidates_from_systems(self, query: str, projected_states: Any) -> list[ResolvedPlotTarget]:
        if self.prepare_system_request is None:
            raise Exception("prepare_system_request is required")
        request_body = self.prepare_system_request(self._plot_search_obj(query), projected_states)
        self._apply_plot_request_routing(request_body, projected_states)
        data = self.spansh_post(SPANSH_SYSTEMS_URL, request_body)
        candidates: list[ResolvedPlotTarget] = []

        for system in data.get("results", [])[:PLOT_TARGET_SEARCH_SIZE]:
            name = str(system.get("name") or "").strip()
            if not name:
                continue
            distance = system.get("distance")
            distance_value = float(distance) if distance is not None else None
            candidates.append(ResolvedPlotTarget(
                target_type="system",
                name=name,
                system_name=name,
                system_map_category=None,
                distance=distance_value,
                match_score=self._plot_candidate_score(query, name),
                details=self._plot_target_details("system", name, name, distance_value),
            ))

        return candidates

    def _plot_candidates_from_stations(
        self, query: str, projected_states: Any, *, system_name: str | None = None,
    ) -> list[ResolvedPlotTarget]:
        if self.prepare_station_request is None:
            raise Exception("prepare_station_request is required")
        request_body = self.prepare_station_request(self._plot_search_obj(query), projected_states)
        self._apply_plot_request_routing(request_body, projected_states)
        if system_name is not None:
            request_body.setdefault("filters", {})["system_name"] = {"value": system_name}
        log('debug', 'Plot station lookup request', request_body)
        data = self.spansh_post(SPANSH_STATIONS_URL, request_body)
        candidates: list[ResolvedPlotTarget] = []

        for station in data.get("results", [])[:PLOT_TARGET_SEARCH_SIZE]:
            name = str(station.get("name") or "").strip()
            candidate_system = str(station.get("system_name") or "").strip()
            station_type = str(station.get("type") or "").strip()
            if not name or not candidate_system:
                continue
            if system_name is not None and not self._systems_match(candidate_system, system_name):
                continue
            distance = station.get("distance")
            distance_value = float(distance) if distance is not None else None
            candidates.append(ResolvedPlotTarget(
                target_type="station",
                name=name,
                system_name=candidate_system,
                system_map_category=self.system_map_category_for_station(station),
                distance=distance_value,
                match_score=self._plot_candidate_score(query, name),
                details=self._plot_target_details(
                    "station",
                    name,
                    candidate_system,
                    distance_value,
                    station_type=station_type or None,
                ),
            ))

        return candidates

    def _plot_candidates_from_bodies(
        self, query: str, projected_states: Any, *, system_name: str | None = None,
    ) -> list[ResolvedPlotTarget]:
        if self.prepare_body_request is None:
            raise Exception("prepare_body_request is required")
        search_name = re.sub(r"(?<=\d)([A-Za-z])(?=(?:\s+[A-Za-z])*\Z)", r" \1", query)
        request_body = self.prepare_body_request(self._plot_search_obj(search_name), projected_states)
        self._apply_plot_request_routing(request_body, projected_states)
        if system_name is not None:
            request_body.pop("reference_coords", None)
            request_body["reference_system"] = system_name
            request_body.setdefault("filters", {})["distance"] = {"min": "0", "max": "1"}
            request_body.setdefault("filters", {})["system_name"] = {"value": system_name}
        log('debug', 'Plot body lookup request', request_body)
        data = self.spansh_post(SPANSH_BODIES_URL, request_body)
        candidates: list[ResolvedPlotTarget] = []

        for body in data.get("results", [])[:PLOT_TARGET_SEARCH_SIZE]:
            if body.get("type") != "Planet":
                continue
            name = str(body.get("name") or "").strip()
            candidate_system = str(body.get("system_name") or "").strip()
            if not name or not candidate_system:
                continue
            if system_name is not None and not self._systems_match(candidate_system, system_name):
                continue
            distance = body.get("distance")
            distance_value = float(distance) if distance is not None else None
            is_landable = body.get("is_landable")
            landable_value = is_landable if isinstance(is_landable, bool) else None
            candidates.append(ResolvedPlotTarget(
                target_type="body",
                name=name,
                system_name=candidate_system,
                system_map_category="LANDFALL PLANETS",
                distance=distance_value,
                match_score=self._plot_candidate_score(query, name),
                details=self._plot_target_details(
                    "body",
                    name,
                    candidate_system,
                    distance_value,
                    is_landable=landable_value,
                ),
                is_landable=landable_value,
            ))

        return candidates

    @classmethod
    def _select_best_plot_target(cls, candidates: list[ResolvedPlotTarget], query: str) -> ResolvedPlotTarget | None:
        candidates = [candidate for candidate in candidates if candidate.match_score > 0]
        if not candidates:
            return None

        exact_matches = [candidate for candidate in candidates if cls.is_plot_name_exact_match(query, candidate.name)]
        if exact_matches:
            return min(
                exact_matches,
                key=lambda candidate: candidate.distance if candidate.distance is not None else float("inf"),
            )

        def sort_key(candidate: ResolvedPlotTarget) -> tuple[float, float]:
            distance = candidate.distance if candidate.distance is not None else float("inf")
            return (-candidate.match_score, distance)

        return sorted(candidates, key=sort_key)[0]

    @staticmethod
    def plot_search_query(
        *,
        system: str | None = None,
        station: str | None = None,
        body: str | None = None,
    ) -> str | None:
        for value in (station, body, system):
            if value and str(value).strip():
                return str(value).strip()
        return None

    def _resolve_body_system(self, system: str, projected_states: Any) -> str | None:
        current = get_state_dict(projected_states, "Location").get("StarSystem", "")
        if self.is_plot_name_exact_match(system, current):
            return current
        for candidate in self._plot_candidates_from_systems(system, projected_states):
            if self.is_plot_name_exact_match(system, candidate.name):
                return candidate.name
        if self.is_plot_name_exact_match(system, "Desiat") and self.is_plot_name_exact_match(current, "Deciat"):
            return current
        return None

    def lookup_plot_target(
        self,
        *,
        system: str | None = None,
        station: str | None = None,
        body: str | None = None,
        projected_states: Any,
    ) -> ResolvedPlotTarget | None:
        system, station, body = self._parse_plot_target_args({"system": system, "station": station, "body": body})
        query = self.plot_search_query(system=system, station=station, body=body)
        if not query:
            return None
        if body and not station:
            if system:
                try:
                    canonical_system = self._resolve_body_system(system, projected_states)
                except Exception as error:
                    log("warn", "Body system lookup failed", f"{system!r}: {error}")
                    return None
                if canonical_system is None:
                    return None
                if self.normalize_plot_name(query).startswith(self.normalize_plot_name(system)):
                    prefix = r"\s*".join(re.escape(char) for char in system if not char.isspace())
                    query = re.sub("^" + prefix, lambda _: canonical_system, query, count=1, flags=re.IGNORECASE)
                elif query[0].isdigit():
                    query = f"{canonical_system} {query}"
                system = canonical_system
            return self.resolve_plot_target(query, projected_states, target_type="body", system_name=system)
        if system and station:
            return self.resolve_plot_target(query, projected_states, target_type="station", system_name=system)
        return self.resolve_plot_target(query, projected_states)

    def resolve_plot_target(
        self, query: str, projected_states: Any, *,
        target_type: Literal["system", "station", "body"] | None = None,
        system_name: str | None = None,
    ) -> ResolvedPlotTarget | None:
        query = str(query or "").strip()
        if not query:
            return None

        search_jobs = {
            "system": self._plot_candidates_from_systems,
            "station": self._plot_candidates_from_stations,
            "body": self._plot_candidates_from_bodies,
        }
        if target_type is not None:
            search_jobs = {target_type: search_jobs[target_type]}
        log("debug", "Plot target lookup", {"query": query, "target_type": target_type, "system": system_name})
        candidates: list[ResolvedPlotTarget] = []

        with ThreadPoolExecutor(max_workers=len(search_jobs)) as executor:
            futures = {
                executor.submit(
                    search_fn, query, projected_states,
                    **({"system_name": system_name} if system_name is not None and search_type != "system" else {}),
                ): search_type
                for search_type, search_fn in search_jobs.items()
            }
            for future in as_completed(futures):
                target_type = futures[future]
                try:
                    candidates.extend(future.result())
                except Exception as error:
                    log("warn", "Plot target lookup failed", f"{target_type}: {error}")

        log("debug", "Plot target candidates", [
            {"type": candidate.target_type, "name": candidate.name, "system": candidate.system_name,
             "distance": candidate.distance, "score": candidate.match_score}
            for candidate in candidates
        ])
        best_match = self._select_best_plot_target(candidates, query)
        if best_match:
            log(
                "info",
                "Resolved plot target",
                f"{query!r} -> {best_match.target_type} {best_match.name!r} in {best_match.system_name!r}",
            )
        else:
            log("warn", "Could not resolve plot target", query)
        return best_match

    def plot_to_target(self, args: dict[str, Any], projected_states: ProjectedStates, galaxymap_key: str = "GalaxyMapOpen") -> str:
        set_game_window_active()
        system, station, body = self._parse_plot_target_args(args)
        clear_nav_route = bool(args.get('clear_nav_route'))

        nav_route = get_state_dict(projected_states, 'NavInfo').get('NavRoute', [])
        if clear_nav_route and nav_route:
            final_stop = self._nav_route_item_system(nav_route[-1])
            if not final_stop:
                raise Exception("Could not determine final stop in the current navigation route.")
            return self._plot_galaxy_route(
                final_stop,
                None,
                projected_states,
                galaxymap_key,
                clear_nav_route=True,
            )

        if clear_nav_route and not any((system, station, body)):
            return "Navigation route is already clear."

        if not any((system, station, body)):
            raise Exception("At least one of system, station, or body must be provided.")

        resolved = self.lookup_plot_target(
            system=system,
            station=station,
            body=body,
            projected_states=projected_states,
        )
        current_system = get_state_dict(projected_states, 'Location').get('StarSystem', 'Unknown')

        if resolved:
            if resolved.target_type == 'system' and self._systems_match(resolved.system_name, current_system):
                return f"Already in {resolved.system_name}."

            if resolved.target_type in ('station', 'body') and self._systems_match(resolved.system_name, current_system):
                if resolved.target_type == 'body' and resolved.is_landable is False:
                    return (
                        f"Best location found: {json.dumps(resolved.details)}. "
                        f"Already in {resolved.system_name}; {resolved.name} is not landable and cannot be selected "
                        "from the landfall planets list."
                    )
                if not self.enable_in_system_navigation:
                    return (
                        f"Best location found: {json.dumps(resolved.details)}. "
                        f"{resolved.name} is in the current system already."
                    )
                return self._plot_in_system(resolved, projected_states)

            return self._plot_galaxy_route(
                resolved.system_name,
                resolved.details,
                projected_states,
                galaxymap_key,
                resolved_target=resolved,
            )

        if system and not (station or body):
            if self._systems_match(system, current_system):
                return f"Already in {system}."
            return self._plot_galaxy_route(system, None, projected_states, galaxymap_key)

        raise Exception(
            f"Could not resolve plot target from station={station!r}, body={body!r}, system={system!r}."
        )

    @staticmethod
    def _parse_plot_target_args(args: dict[str, Any]) -> tuple[str | None, str | None, str | None]:
        def clean(value: Any) -> str | None:
            if value is None:
                return None
            text = str(value).strip()
            return text or None

        return clean(args.get('system')), clean(args.get('station')), clean(args.get('body'))

    @staticmethod
    def _systems_match(system_a: str, system_b: str) -> bool:
        return system_a.strip().casefold() == system_b.strip().casefold()

    @staticmethod
    def _nav_route_item_system(nav_route_item: Any) -> str | None:
        if isinstance(nav_route_item, dict):
            system = nav_route_item.get('StarSystem')
        else:
            system = getattr(nav_route_item, 'StarSystem', None)
        if system is None:
            return None
        system = str(system).strip()
        return system or None

    def _navigate_system_map_target(self, resolved_target: ResolvedPlotTarget, projected_states: Any) -> None:
        from ..SystemMap import SystemMap, SystemMapTargetNotConfirmed

        self._require_ui_dependencies()
        self.ensure_in_system_plot_target(resolved_target)
        category = resolved_target.system_map_category or "LANDFALL PLANETS"
        try:
            SystemMap(self._screen_reader(), self.keys).run_auto(
                category=category,
                entry=resolved_target.name,
                blind_index=lambda: self._system_map_index(resolved_target, category, projected_states),
                is_target=lambda: self._destination_matches(resolved_target.name),
            )
        except SystemMapTargetNotConfirmed as error:
            raise Exception(
                f"{error} Status.json never showed it as the destination. Do not retry plotToTarget for this "
                "target: tell the commander to select it manually in the system map."
            ) from error

    def _select_orrery_from_galaxy_map(self, screen_reader: Any, max_steps: int = 30) -> None:
        self._require_ui_dependencies()
        self.keys.send('UI_Right')
        sleep(0.1)
        self.keys.send('UI_Right')
        sleep(0.1)

        selection = screen_reader.read_selected_area()
        detection = selection.detection
        if detection is not None and detection.icon_template != 'info':
            raise Exception(f"Unexpected ScreenReader Result: {str(selection)}")

        for _ in range(8):
            self.keys.send('UI_Down')
            sleep(0.1)

        for _ in range(10):
            selection = screen_reader.read_selected_area()
            detection = selection.detection
            if detection is not None and detection.icon_template == 'orrery':
                self.keys.send('UI_Select')
                sleep(0.1)
                return
            if detection is not None and detection.icon_template == 'target':
                self.keys.send('UI_Up')
                sleep(0.1)
                self.keys.send('UI_Up')
                sleep(0.1)
                self.keys.send('UI_Select')
                sleep(0.1)
                return
            self.keys.send('UI_Down')
            sleep(0.1)

        raise Exception("Could not find orrery icon in galaxy map system list")

    def _plot_in_system_from_galaxy_map(self, resolved_target: ResolvedPlotTarget, projected_states: ProjectedStates) -> None:
        self._require_ui_dependencies()
        screen_reader = self._screen_reader()
        sleep(1)
        self._select_orrery_from_galaxy_map(screen_reader)

        try:
            self.event_manager.wait_for_condition('CurrentStatus', lambda s: s.GuiFocus == "SystemMap", 4)
        except TimeoutError:
            raise Exception("Failed to open system map from galaxy map orrery view")

        sleep(1)
        self._navigate_system_map_target(resolved_target, projected_states)

    def _plot_in_system(
        self,
        resolved_target: ResolvedPlotTarget,
        projected_states: ProjectedStates,
        sys_map_key: str = "SystemMapOpen",
    ) -> str:
        destination = get_state_dict(projected_states, 'CurrentStatus').get('Destination') or {}
        if any(
            value and self.normalize_plot_name(value) == self.normalize_plot_name(resolved_target.name)
            for value in (destination.get('Name'), destination.get('Name_Localised'))
        ):
            return (
                f"Best location found: {json.dumps(resolved_target.details)}. "
                f"{resolved_target.name} is already the current destination."
            )

        current_gui = self._ensure_system_map_open(projected_states, sys_map_key)
        sleep(3)

        self._navigate_system_map_target(resolved_target, projected_states)

        if current_gui != "SystemMap":
            self.keys.send(sys_map_key)

        return (
            f"Best location found: {json.dumps(resolved_target.details)}. "
            f"In-system navigation to {resolved_target.name} completed."
        )

    def _ensure_system_map_open(self, projected_states: ProjectedStates, sys_map_key: str = "SystemMapOpen") -> str:
        self._require_ui_dependencies()
        current_gui = get_state_dict(projected_states, 'CurrentStatus').get('GuiFocus', '')

        if current_gui in ['SAA', 'FSS', 'Codex']:
            raise Exception('System map can not be opened currently, the active GUI needs to be closed first')

        if current_gui in ('SystemMap', 'GalaxyMap'):
            close_key = sys_map_key if current_gui == 'SystemMap' else 'GalaxyMapOpen'
            log("debug", "Resetting map UI before in-system plotting", current_gui)
            self.keys.send(close_key)
            try:
                self.event_manager.wait_for_condition('CurrentStatus', lambda s: s.GuiFocus not in ('SystemMap', 'GalaxyMap'), 4)
            except TimeoutError:
                raise Exception(f"Failed to close the {current_gui} before opening a fresh system map")

        self.keys.send(sys_map_key)
        try:
            self.event_manager.wait_for_condition('CurrentStatus', lambda s: s.GuiFocus == "SystemMap", 4)
        except TimeoutError:
            self.keys.send("UI_Back", repeat=10, repeat_delay=0.05)
            self.keys.send(sys_map_key)
            try:
                self.event_manager.wait_for_condition('CurrentStatus', lambda s: s.GuiFocus == "SystemMap", 4)
            except TimeoutError:
                raise Exception("System map can not be opened currently, the current GUI needs to be closed first")

        return current_gui

    def _ensure_galaxy_map_open(self, projected_states: ProjectedStates, galaxymap_key: str) -> str:
        self._require_ui_dependencies()
        current_gui = get_state_dict(projected_states, 'CurrentStatus').get('GuiFocus', '')

        if current_gui in ['SAA', 'FSS', 'Codex']:
            raise Exception('Galaxy map can not be opened currently, the active GUI needs to be closed first')

        if current_gui == 'GalaxyMap':
            return current_gui

        if current_gui == 'SystemMap':
            self.keys.send('SystemMapOpen')
            try:
                self.event_manager.wait_for_condition(
                    'CurrentStatus',
                    lambda s: s.GuiFocus not in ('SystemMap', 'GalaxyMap'),
                    4,
                )
            except TimeoutError:
                raise Exception('Failed to close the system map before opening the galaxy map')

        self.keys.send(galaxymap_key)
        try:
            self.event_manager.wait_for_condition('CurrentStatus', lambda s: s.GuiFocus == "GalaxyMap", 4)
        except TimeoutError:
            self.keys.send("UI_Back", repeat=10, repeat_delay=0.05)
            self.keys.send(galaxymap_key)
            try:
                self.event_manager.wait_for_condition('CurrentStatus', lambda s: s.GuiFocus == "GalaxyMap", 5)
            except TimeoutError:
                raise Exception("Galaxy map can not be opened currently, the current GUI needs to be closed first")

        return current_gui

    def _plot_galaxy_route(
        self,
        system_name: str,
        details: dict[str, Any] | None,
        projected_states: ProjectedStates,
        galaxymap_key: str = "GalaxyMapOpen",
        resolved_target: ResolvedPlotTarget | None = None,
        clear_nav_route: bool = False,
    ) -> str:
        self._require_ui_dependencies()
        nav_route = get_state_dict(projected_states, 'NavInfo').get('NavRoute', [])
        route_destination = self._nav_route_item_system(nav_route[-1]) if nav_route else None
        route_already_set = (
            not clear_nav_route
            and route_destination is not None
            and self._systems_match(route_destination, system_name)
        )
        current_gui = self._ensure_galaxy_map_open(projected_states, galaxymap_key)
        keep_galaxy_map_open = (
            self.enable_in_system_navigation
            and resolved_target is not None
            and resolved_target.target_type in ('station', 'body')
            and not (resolved_target.target_type == 'body' and resolved_target.is_landable is False)
        )

        collisions = self.keys.get_collisions('UI_Up')
        if 'CamTranslateForward' in collisions:
            raise Exception(
                "Unable to enter system name due to a collision between the 'UI Panel Up' and 'Galaxy Cam Translate Forward' keys. "
                + "Please change the keybinding for 'Galaxy Cam Translate' to Shift + WASD under General Controls > Galaxy Map."
            )

        collisions = self.keys.get_collisions('UI_Right')
        if 'CamTranslateRight' in collisions:
            raise Exception(
                "Unable to enter system name due to a collision between the 'UI Panel Right' and 'Galaxy Cam Translate Right' keys. "
                + "Please change the keybinding for 'Galaxy Cam Translate' to Shift + WASD under General Controls > Galaxy Map."
            )

        self.keys.send('CamZoomIn')
        sleep(0.05)

        self.keys.send('UI_Up')
        sleep(.05)
        if current_gui == "GalaxyMap":
            self.keys.send('UI_Left', repeat=3)
            sleep(.05)
            self.keys.send('UI_Right')
            sleep(.05)
            self.keys.send('UI_Up')
            sleep(.05)
        self.keys.send('UI_Select')
        sleep(.05)

        self.keys.send_text(system_name.split('+', 1)[0])
        sleep(0.05)

        self.keys.send_key('Down', 'Key_Enter')
        sleep(0.05)
        self.keys.send_key('Up', 'Key_Enter')

        sleep(0.05)
        self.keys.send('UI_Right')
        sleep(.5)
        self.keys.send('UI_Select')

        current_system = get_state_dict(projected_states, 'Location').get('StarSystem', 'Unknown')
        distance_ly, zoom_wait_time = self.calculate_navigation_distance_and_timing(current_system, system_name)
        log('info', 'zoom_wait_time', zoom_wait_time)

        sleep(0.05)
        self.keys.send('CamZoomOut')
        sleep(zoom_wait_time)
        if route_already_set:
            log('debug', 'Route already set; skipping hold-to-plot and continuing map navigation', system_name)
        else:
            self.keys.send('UI_Select', hold=1)
        sleep(0.05)

        try:
            data = self.event_manager.wait_for_condition(
                'NavInfo',
                lambda s: (
                    not s.NavRoute or len(s.NavRoute) == 0
                    if clear_nav_route
                    else s.NavRoute and len(s.NavRoute) > 0 and s.NavRoute[-1].StarSystem.lower() == system_name.lower()
                ),
                zoom_wait_time,
            )
            jump_amount = len(data.NavRoute) if data else 0

            if not keep_galaxy_map_open and current_gui != "GalaxyMap":
                self.keys.send(galaxymap_key)

            if clear_nav_route:
                return "Navigation route successfully cleared"

            prefix = f"Best location found: {json.dumps(details)}. " if details else ""
            distance_text = f"Distance: {distance_ly} LY, " if distance_ly > 0 else ""
            route_status = "is already set" if route_already_set else "successfully plotted"
            message = prefix + f"Route to {system_name} {route_status} ({distance_text}Jumps: {jump_amount})"

            if resolved_target is not None and resolved_target.target_type == 'body' and resolved_target.is_landable is False:
                message += f" {resolved_target.name} is not landable; in-system body selection was skipped."

            if keep_galaxy_map_open and resolved_target is not None:
                self._plot_in_system_from_galaxy_map(resolved_target, projected_states)
                message += f" In-system navigation to {resolved_target.name} configured."

            return message
        except TimeoutError:
            if clear_nav_route:
                return "Failed to clear navigation route"
            return f"Failed to plot a route to {system_name}"

    @staticmethod
    def calculate_navigation_distance_and_timing(current_system: str, target_system: str) -> tuple[float, int]:
        distance_ly = 0.0

        if current_system != 'Unknown' and target_system:
            try:
                edsm_url = "https://www.edsm.net/api-v1/systems"
                params = {
                    'systemName[]': [current_system, target_system],
                    'showCoordinates': 1,
                }

                log('debug', 'Distance Calculation', f"Requesting coordinates for {current_system} -> {target_system}")
                response = requests.get(edsm_url, params=params, headers={'User-Agent': 'COVAS:NEXT'}, timeout=5)

                if response.status_code == 200:
                    systems_data = response.json()

                    if len(systems_data) >= 2:
                        current_coords = None
                        target_coords = None

                        for system in systems_data:
                            if system.get('name', '').lower() == current_system.lower():
                                current_coords = system.get('coords')
                            elif system.get('name', '').lower() == target_system.lower():
                                target_coords = system.get('coords')

                        if current_coords and target_coords:
                            x1, y1, z1 = current_coords['x'], current_coords['y'], current_coords['z']
                            x2, y2, z2 = target_coords['x'], target_coords['y'], target_coords['z']

                            distance_ly = math.sqrt((x2 - x1) ** 2 + (y2 - y1) ** 2 + (z2 - z1) ** 2)
                            distance_ly = round(distance_ly, 2)

                            if distance_ly > 20000:
                                raise Exception(f"Distance of {distance_ly} LY from {current_system} to {target_system} is too far to plot (max 20000 LY)")
                        else:
                            log('warn', 'Distance Calculation', f"Could not find coordinates for one or both systems: {current_system}, {target_system}")
                    else:
                        log('warn', 'Distance Calculation', f"EDSM API returned insufficient data for systems: {current_system}, {target_system}")
                else:
                    log('warn', 'Distance Calculation', f"EDSM API request failed with status {response.status_code}")

            except requests.RequestException as e:
                log('error', 'Distance Calculation', f"Failed to request system coordinates from EDSM API: {str(e)}")
            except Exception as e:
                if "too far to plot" in str(e):
                    raise
                log('error', 'Distance Calculation', f"Unexpected error during distance calculation: {str(e)}")

        zoom_wait_time = 3

        if distance_ly > 0:
            additional_time = int(distance_ly / 1000)
            zoom_wait_time += additional_time

        if distance_ly == 0:
            zoom_wait_time += 2
            log('warn', 'Navigation Timing', "Distance could not be determined, adding 2 extra seconds to wait time")

        return distance_ly, zoom_wait_time

    def _require_ui_dependencies(self) -> None:
        if self.keys is None or self.event_manager is None:
            raise Exception("Plotter UI dependencies are not configured")
