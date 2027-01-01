from __future__ import annotations
import sys
import traceback
import time
from typing import Callable, Literal, final

from .EDKeys import EDKeys
from .Logger import log
from .ScreenReader import ScreenReader, ScreenReadResult
from .Config import get_ed_appdata_path, load_config, load_hud_color_matrix


class SystemMapTargetNotConfirmed(Exception):
    pass


@final
class SystemMap:
    def __init__(self, screen_reader: ScreenReader, ed_keys: EDKeys):
        self.screen_reader = screen_reader
        self.ed_keys = ed_keys
        self.categories = ["ORBITAL PORTS", "INSTALLATIONS", "LANDFALL PLANETS", "PLANETARY PORTS", "SURFACE SETTLEMENTS", "ODYSSEY SETTLEMENTS", "FLEET CARRIERS"]
        self.wait_time = 0.2

    @staticmethod
    def _normalize_search_text(value: str) -> str:
        return "".join(value.upper().split())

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

    @classmethod
    def selection_matches_entry(cls, selection: ScreenReadResult, entry: str) -> bool:
        if len(selection.ocr_lines) < 2:
            return False

        target = cls._normalize_search_text(entry)
        candidate = cls._normalize_search_text(selection.ocr_lines[1].text)
        if not target or not candidate:
            return False
        if target in candidate:
            return True

        max_distance = max(1, len(target) // 8)
        return cls._levenshtein_distance(target, candidate) <= max_distance

    def open_category(self, category: str, verify_start: bool = True) -> None:
        if category not in self.categories:
            raise ValueError(f"Unknown system map category: {category}")
        if not verify_start:
            self.ed_keys.send("UI_Down")
            time.sleep(self.wait_time)
        else:
            # The map remembers its selection between runs. Find the exit anchor
            # instead of assuming that a single Down always lands on it.
            for step in range(21):
                try:
                    back = self.screen_reader.read_selected_area()
                except Exception as error:
                    if str(error) != "No selected area detected":
                        raise
                    back = ScreenReadResult(detection=None, ocr_lines=[])
                log("debug", "System map exit anchor", step, back)
                if back.detection and back.detection.icon_template == "exit":
                    break
                if step == 20:
                    raise Exception(f"Could not find system map exit anchor: {back}")
                self.ed_keys.send("UI_Down")
                time.sleep(self.wait_time)

        self._enter_category(category)

    def _enter_category(self, category: str) -> None:
        if category not in self.categories:
            raise ValueError(f"Unknown system map category: {category}")
        self.ed_keys.send("UI_Up")
        time.sleep(self.wait_time)
        self.ed_keys.send("UI_Up")
        time.sleep(self.wait_time)
        self.ed_keys.send("UI_Select")
        time.sleep(self.wait_time)
        self.ed_keys.send("UI_Right")
        time.sleep(self.wait_time)
        for cat in self.categories:
            if category == cat:
                break
            self.ed_keys.send("UI_Down")
            time.sleep(self.wait_time)

        self.ed_keys.send("UI_Select")
        time.sleep(self.wait_time)

    def run(self, category: str = "LANDFALL PLANETS", entry: str = "HIP 58412 8 D") -> ScreenReadResult:
        log("debug", "Navigating system map", category, entry)
        self.open_category(category)
        return self._scan_for_entry(entry)

    def run_auto(
        self,
        category: str,
        entry: str,
        blind_index: Callable[[], int],
        is_target: Callable[[], bool],
    ) -> Literal["ocr", "blind"]:
        """Select `entry` with OCR, or by list position when the map cannot be captured (VR).

        Expects a freshly opened system map: nothing is selected and one Down lands on the exit icon.
        """
        log("debug", "Navigating system map", category, entry)
        self.ed_keys.send("UI_Down")
        time.sleep(self.wait_time)
        try:
            probe: ScreenReadResult | None = self.screen_reader.read_selected_area()
        except Exception as error:
            if str(error) not in ("No selected area detected", "Unable to capture screen for OCR"):
                raise
            probe = None

        # In VR the capture shows the 3D map: a coloured marker can look like a highlighted row,
        # so only a recognised icon or text proves the menu is readable.
        readable = probe is not None and probe.detection is not None and (
            probe.detection.icon_template is not None or any(line.text.strip() for line in probe.ocr_lines)
        )
        if readable:
            assert probe is not None and probe.detection is not None
            if probe.detection.icon_template != "exit":
                # Readable map but unexpected start: let the OCR anchor search recover.
                self.open_category(category, verify_start=True)
            else:
                self._enter_category(category)
            self._scan_for_entry(entry)
            return "ocr"

        log("info", "System map not readable on screen, selecting by list position", category, entry)
        index = blind_index()
        self._enter_category(category)
        self._select_by_index(index, entry, is_target)
        return "blind"

    def _select_by_index(self, index: int, entry: str, is_target: Callable[[], bool]) -> None:
        # Names sharing their first word are not strictly alphabetical, and Spansh may miss an
        # entry: the target can be one row away from the computed position.
        position = 0
        for candidate in (index, index + 1, index - 1):
            if candidate < 0:
                continue
            key = "UI_Down" if candidate > position else "UI_Up"
            for _ in range(abs(candidate - position)):
                self.ed_keys.send(key)
                time.sleep(self.wait_time)
            position = candidate
            time.sleep(self.wait_time)
            self.ed_keys.send("UI_Select", hold=2)
            if is_target():
                log("info", "System map target confirmed by Status.json", entry, candidate)
                return
        raise SystemMapTargetNotConfirmed(
            f"{entry!r} could not be selected in the system map without screen reading "
            f"(tried list rows {index}, {index + 1} and {index - 1})."
        )

    def _scan_for_entry(self, entry: str) -> ScreenReadResult:
        match = None
        seen_entries: set[str] = set()
        unreadable = 0
        for _ in range(100):
            selection = self.screen_reader.read_selected_area()
            log("info", selection)
            if not selection.detection or selection.detection.icon_template == 'exit':
                raise Exception(f"Unexpected ScreenReader Result Exit: {str(selection)}")
            if self.selection_matches_entry(selection, entry):
                match = selection
                break
            if len(selection.ocr_lines) >= 2:
                name = self._normalize_search_text(selection.ocr_lines[1].text)
                if name in seen_entries:
                    raise Exception(f"System map target {entry!r} not found; selection repeated: {selection}")
                seen_entries.add(name)
                unreadable = 0
            else:
                unreadable += 1
                if unreadable >= 3:
                    raise Exception(f"Cannot read system map target list: {selection}")
            self.ed_keys.send("UI_Down")
            time.sleep(self.wait_time)
        if match is None:
            raise Exception(f"System map target {entry!r} not found after 100 selections")
        log("info", "System map target matched", match)
        time.sleep(self.wait_time)
        self.ed_keys.send("UI_Select", hold=2)

        return match

if __name__ == "__main__":
    try:
        config = load_config()
        hud_color_matrix = load_hud_color_matrix(config)
        screen_reader = ScreenReader(hud_color_matrix=hud_color_matrix)
        ed_keys = EDKeys(
            get_ed_appdata_path(config),
            prefer_primary_bindings=config.get("prefer_primary_bindings", False),
        )

        ed_keys.send("SystemMapOpen")
        time.sleep(3)
        system_map = SystemMap(screen_reader, ed_keys)
        res = system_map.run()
        log("info", res)
    except Exception as e:
        log("error", e, traceback.format_exc())
        sys.exit(1)
