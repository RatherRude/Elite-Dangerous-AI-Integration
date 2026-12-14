from .Runtime import NotifyingQueue
import json
import os
import threading
import time
import traceback
from time import sleep
from typing import Any, Literal, Optional
from typing import TypedDict

from .Logger import log


class BaseFlags(TypedDict):
    Docked: bool
    Landed: bool
    LandingGearDown: bool
    ShieldsUp: bool
    Supercruise: bool
    FlightAssistOff: bool
    HardpointsDeployed: bool
    InWing: bool
    LightsOn: bool
    CargoScoopDeployed: bool
    SilentRunning: bool
    ScoopingFuel: bool
    SrvHandbrake: bool
    SrvUsingTurretView: bool
    SrvTurretRetracted: bool
    SrvDriveAssist: bool
    FsdMassLocked: bool
    FsdCharging: bool
    FsdCooldown: bool
    LowFuel: bool
    OverHeating: bool
    HasLatLong: bool
    InDanger: bool
    BeingInterdicted: bool
    InMainShip: bool
    InFighter: bool
    InSRV: bool
    HudInAnalysisMode: bool
    NightVision: bool
    AltitudeFromAverageRadius: bool
    FsdJump: bool
    SrvHighBeam: bool

def parse_status_flags(value: int) -> BaseFlags:
    return BaseFlags(
        Docked=bool(value & 1),
        Landed=bool(value & 2),
        LandingGearDown=bool(value & 4),
        ShieldsUp=bool(value & 8),
        Supercruise=bool(value & 16),
        FlightAssistOff=bool(value & 32),
        HardpointsDeployed=bool(value & 64),
        InWing=bool(value & 128),
        LightsOn=bool(value & 256),
        CargoScoopDeployed=bool(value & 512),
        SilentRunning=bool(value & 1024),
        ScoopingFuel=bool(value & 2048),
        SrvHandbrake=bool(value & 4096),
        SrvUsingTurretView=bool(value & 8192),
        SrvTurretRetracted=bool(value & 16384),
        SrvDriveAssist=bool(value & 32768),
        FsdMassLocked=bool(value & 65536),
        FsdCharging=bool(value & 131072),
        FsdCooldown=bool(value & 262144),
        LowFuel=bool(value & 524288),
        OverHeating=bool(value & 1048576),
        HasLatLong=bool(value & 2097152),
        InDanger=bool(value & 4194304),
        BeingInterdicted=bool(value & 8388608),
        InMainShip=bool(value & 16777216),
        InFighter=bool(value & 33554432),
        InSRV=bool(value & 67108864),
        HudInAnalysisMode=bool(value & 134217728),
        NightVision=bool(value & 268435456),
        AltitudeFromAverageRadius=bool(value & 536870912),
        FsdJump=bool(value & 1073741824),
        SrvHighBeam=bool(value & 2147483648),
    )


class OdysseyFlags(TypedDict):
    OnFoot: bool
    InTaxi: bool
    InMultiCrew: bool
    OnFootInStation: bool
    OnFootOnPlanet: bool
    AimDownSight: bool
    LowOxygen: bool
    LowHealth: bool
    Cold: bool
    Hot: bool
    VeryCold: bool
    VeryHot: bool
    GlideMode: bool
    OnFootInHangar: bool
    OnFootSocialSpace: bool
    OnFootExterior: bool
    BreathableAtmosphere: bool
    TelepresenceMulticrew: bool
    PhysicalMulticrew: bool
    FsdHyperdriveCharging: bool
    ActiveSCO: bool
    ActiveSCA: bool

def parse_odyssey_flags(value: int) -> OdysseyFlags:
    return OdysseyFlags(
        OnFoot=bool(value & 1),
        InTaxi=bool(value & 2),
        InMultiCrew=bool(value & 4),
        OnFootInStation=bool(value & 8),
        OnFootOnPlanet=bool(value & 16),
        AimDownSight=bool(value & 32),
        LowOxygen=bool(value & 64),
        LowHealth=bool(value & 128),
        Cold=bool(value & 256),
        Hot=bool(value & 512),
        VeryCold=bool(value & 1024),
        VeryHot=bool(value & 2048),
        GlideMode=bool(value & 4096),
        OnFootInHangar=bool(value & 8192),
        OnFootSocialSpace=bool(value & 16384),
        OnFootExterior=bool(value & 32768),
        BreathableAtmosphere=bool(value & 65536),
        TelepresenceMulticrew=bool(value & 131072),
        PhysicalMulticrew=bool(value & 262144),
        FsdHyperdriveCharging=bool(value & 524288),
        ActiveSCO=bool(value & 1048576),
        ActiveSCA=bool(value & 2097152),
    )


class Pips(TypedDict):
    system: float
    engine: float
    weapons: float
    
def parse_pips_flags(value: list[int]) -> Pips:
    return Pips(
        system=value[0] / 2,
        engine=value[1] / 2,
        weapons=value[2] / 2
    )


class Fuel(TypedDict):
    FuelMain: float
    FuelReservoir: float


class Destination(TypedDict):
    System: int
    Body: int
    Name: str
    Name_Localised: Optional[str]


class Status(TypedDict):
    event: Literal["Status"]
    flags: BaseFlags
    flags2: Optional[OdysseyFlags]
    Pips: Optional[Pips]
    FireGroup: Optional[int]
    GuiFocus: Optional[Literal[
        'NoFocus',
        'InternalPanel',
        'ExternalPanel',
        'CommsPanel',
        'RolePanel',
        'StationServices',
        'GalaxyMap',
        'SystemMap',
        'Orrery',
        'FSS',
        'SAA',
        'Codex',
    ]]
    Fuel: Optional[Fuel]
    Cargo: Optional[float]
    LegalState: Optional[Literal[
        "Clean",
        "IllegalCargo",
        "Speeding",
        "Wanted",
        "Hostile",
        "PassengerWanted",
        "Warrant",
        "Thargoid",
        "Allied",
    ]]
    Latitude: Optional[float]
    Altitude: Optional[float]
    Longitude: Optional[float]
    Heading: Optional[float]
    BodyName: Optional[str]
    PlanetRadius: Optional[float]
    Balance: Optional[float]
    Destination: Optional[Destination]

    Oxygen: Optional[float]
    Health: Optional[float]
    Temperature: Optional[float]
    SelectedWeapon: Optional[str]
    Gravity: Optional[float]

def parse_status_json(value: dict[str, Any]) -> Status:
    """Converts the status file data to a Status object. All fields are optional."""
    GuiPanels = [
            'NoFocus',
            'InternalPanel',
            'ExternalPanel',
            'CommsPanel',
            'RolePanel',
            'StationServices',
            'GalaxyMap',
            'SystemMap',
            'Orrery',
            'FSS',
            'SAA',
            'Codex',
    ]
    return Status(
        event='Status',
        flags=parse_status_flags(value.get('Flags', 0)),
        flags2=parse_odyssey_flags(value.get('Flags2', 0)) if 'Flags2' in value else None,
        Pips=parse_pips_flags(value.get('Pips', [0,0,0])) if 'Pips' in value else None,
        FireGroup=value.get('FireGroup') if 'FireGroup' in value else None,
        GuiFocus=GuiPanels[value.get('GuiFocus', 0)] if 'GuiFocus' in value else None,
        Fuel=Fuel(**value.get('Fuel', {})) if 'Fuel' in value else None,
        Cargo=value.get('Cargo', None),
        LegalState=value.get('LegalState', None),
        Latitude=value.get('Latitude', None),
        Altitude=value.get('Altitude', None),
        Longitude=value.get('Longitude', None),
        Heading=value.get('Heading', None),
        BodyName=value.get('BodyName', None),
        PlanetRadius=value.get('PlanetRadius', None),
        Balance=value.get('Balance', None),
        Destination=Destination(**value.get('Destination', {})) if 'Destination' in value else None,

        Oxygen=value.get('Oxygen', None),
        Health=value.get('Health', None),
        Temperature=value.get('Temperature', None),
        SelectedWeapon=value.get('SelectedWeapon', None),
        Gravity=value.get('Gravity', None),
    )


class StatusParser:
    def __init__(self, journals_path: str):
        self.file_path = os.path.join(journals_path, "Status.json")

        current_status_raw = self._read_status_file()
        self.current_status = parse_status_json(current_status_raw)
        self.status_queue = NotifyingQueue[dict]()
        self._stop = threading.Event()
        self.watch_thread = threading.Thread(target=self._watch_file_thread, daemon=True)
        self.watch_thread.start()

        
    def close(self) -> None:
        self._stop.set()
        self.watch_thread.join()

    def _watch_file_thread(self):
        backoff = 1
        while not self._stop.is_set():
            try: 
                self._watch_file()
            except Exception as e:
                log('error', 'An error occurred when reading status file', e, traceback.format_exc())
                self._stop.wait(backoff)
                log('info', 'Attempting to restart status file reader after failure')
                backoff *= 2

    def _watch_file(self):
        """Detects changes in the Status.json file."""
        while not self._stop.is_set():
            status_raw = self._read_status_file()
            status = parse_status_json(status_raw)
        
            if status != self.current_status:
                log('debug', 'Status changed', status)
                self.status_queue.put({"event": "Status", **status})
                events = self._create_delta_events(self.current_status, status)
                for event in events:
                    self.status_queue.put(event)
                self.current_status = status
            self._stop.wait(1)

    def _read_status_file(self) -> dict:
        """Loads data from the JSON file and returns a cleaned version"""
        try:
            with open(self.file_path, 'r', encoding='utf-8') as file:
                raw = file.read()
                if not raw.strip():
                    return {}
                data = json.loads(raw)
        except json.JSONDecodeError:
            sleep(0.1)
            with open(self.file_path, 'r', encoding='utf-8') as file:
                raw = file.read()
                if not raw.strip():
                    return {}
                data = json.loads(raw)

        return data

    def _create_delta_events(self, old_status: Status, new_status: Status):
        """Creates events specific field that has changed."""
        events = []

        flags_old = old_status.get("flags") or {}
        flags_new = new_status.get("flags") or {}
        flags2_old = old_status.get("flags2") or {}
        flags2_new = new_status.get("flags2") or {}

        # Only emit status events when the mode is unchanged and keys exist.
        mode_checks = [
            (flags_old, flags_new, "InMainShip"),
            (flags_old, flags_new, "InFighter"),
            (flags_old, flags_new, "InSRV"),
        ]
        # Only check OnFoot if flags2 exists in both statuses
        if old_status.get("flags2") is not None and new_status.get("flags2") is not None:
            mode_checks.append((flags2_old, flags2_new, "OnFoot"))

        for old_dict, new_dict, key in mode_checks:
            if key not in old_dict or key not in new_dict:
                return events
            if old_dict[key] != new_dict[key]:
                return events

        # Only in mainship
        if new_status["flags"]["InMainShip"]:
            if old_status["flags"]["LandingGearDown"] and new_status["flags"]["LandingGearDown"] == False:
                events.append({"event": "LandingGearUp"})
            if old_status["flags"]["LandingGearDown"] == False and new_status["flags"]["LandingGearDown"]:
                events.append({"event": "LandingGearDown"})

            if old_status["flags"]["FlightAssistOff"] and new_status["flags"]["FlightAssistOff"] == False:
                events.append({"event": "FlightAssistOn"})
            if old_status["flags"]["FlightAssistOff"] == False and new_status["flags"]["FlightAssistOff"]:
                events.append({"event": "FlightAssistOff"})

            if old_status["flags"]["HardpointsDeployed"] and new_status["flags"]["HardpointsDeployed"] == False:
                events.append({"event": "HardpointsRetracted"})
            if old_status["flags"]["HardpointsDeployed"] == False and new_status["flags"]["HardpointsDeployed"]:
                events.append({"event": "HardpointsDeployed"})

            if old_status["flags"]["SilentRunning"] and new_status["flags"]["SilentRunning"] == False:
                events.append({"event": "SilentRunningOff"})
            if old_status["flags"]["SilentRunning"] == False and new_status["flags"]["SilentRunning"]:
                events.append({"event": "SilentRunningOn"})

            if old_status["flags"]["ScoopingFuel"] and new_status["flags"]["ScoopingFuel"] == False:
                events.append({"event": "FuelScoopEnded"})
            if old_status["flags"]["ScoopingFuel"] == False and new_status["flags"]["ScoopingFuel"]:
                events.append({"event": "FuelScoopStarted"})

            if old_status["flags"]["LightsOn"] and new_status["flags"]["LightsOn"] == False:
                events.append({"event": "LightsOff"})
            if old_status["flags"]["LightsOn"] == False and new_status["flags"]["LightsOn"]:
                events.append({"event": "LightsOn"})

            if old_status["flags"]["CargoScoopDeployed"] and new_status["flags"]["CargoScoopDeployed"] == False:
                events.append({"event": "CargoScoopRetracted"})
            if old_status["flags"]["CargoScoopDeployed"] == False and new_status["flags"]["CargoScoopDeployed"]:
                events.append({"event": "CargoScoopDeployed"})

            if old_status["flags"]["FsdMassLocked"] and new_status["flags"]["FsdMassLocked"] == False:
                events.append({"event": "FsdMassLockEscaped"})
            if old_status["flags"]["FsdMassLocked"] == False and new_status["flags"]["FsdMassLocked"]:
                events.append({"event": "FsdMassLocked"})

            if old_status["flags2"] and new_status["flags2"]:
                if old_status["flags2"]["GlideMode"] and new_status["flags2"]["GlideMode"] == False:
                    events.append({"event": "GlideModeExited"})
                if old_status["flags2"]["GlideMode"] == False and new_status["flags2"]["GlideMode"]:
                    events.append({"event": "GlideModeEntered"})

                if old_status["flags2"]["ActiveSCO"] and new_status["flags2"]["ActiveSCO"] == False:
                    events.append({"event": "SCODeactivated"})
                if old_status["flags2"]["ActiveSCO"] == False and new_status["flags2"]["ActiveSCO"]:
                    events.append({"event": "SCOActivated"})

                if old_status["flags2"]["ActiveSCA"] and new_status["flags2"]["ActiveSCA"] == False:
                    events.append({"event": "SCADeactivated"})
                if old_status["flags2"]["ActiveSCA"] == False and new_status["flags2"]["ActiveSCA"]:
                    events.append({"event": "SCAActivated"})

            if old_status["flags"]["LowFuel"] and new_status["flags"]["LowFuel"] == False:
                events.append({"event": "LowFuelWarningCleared"})
            if old_status["flags"]["LowFuel"] == False and new_status["flags"]["LowFuel"]:
                events.append({"event": "LowFuelWarning"})

            if old_status["flags"]["FsdCharging"] == False and new_status["flags"]["FsdCharging"]:
                events.append({"event": "FsdCharging"})

        # Only SRV
        if new_status["flags"]["InSRV"]:
            if old_status["flags"]["SrvHandbrake"] and new_status["flags"]["SrvHandbrake"] == False:
                events.append({"event": "SrvHandbrakeOff"})
            if old_status["flags"]["SrvHandbrake"] == False and new_status["flags"]["SrvHandbrake"]:
                events.append({"event": "SrvHandbrakeOn"})

            if old_status["flags"]["SrvUsingTurretView"] and new_status["flags"]["SrvUsingTurretView"] == False:
                events.append({"event": "SrvTurretViewDisconnected"})
            if old_status["flags"]["SrvUsingTurretView"] == False and new_status["flags"]["SrvUsingTurretView"]:
                events.append({"event": "SrvTurretViewConnected"})

            if old_status["flags"]["SrvDriveAssist"] and new_status["flags"]["SrvDriveAssist"] == False:
                events.append({"event": "SrvDriveAssistOff"})
            if old_status["flags"]["SrvDriveAssist"] == False and new_status["flags"]["SrvDriveAssist"]:
                events.append({"event": "SrvDriveAssistOn"})

        # Only Suit
        if old_status["flags2"] and new_status["flags2"] and new_status["flags2"]["OnFoot"]:
            if old_status["flags2"]["LowOxygen"] and new_status["flags2"]["LowOxygen"] == False:
                events.append({"event": "LowOxygenWarningCleared"})
            if old_status["flags2"]["LowOxygen"] == False and new_status["flags2"]["LowOxygen"]:
                events.append({"event": "LowOxygenWarning"})

            if old_status["flags2"]["LowHealth"] and new_status["flags2"]["LowHealth"] == False:
                events.append({"event": "LowHealthWarningCleared"})
            if old_status["flags2"]["LowHealth"] == False and new_status["flags2"]["LowHealth"]:
                events.append({"event": "LowHealthWarning"})

            if old_status["flags2"]["BreathableAtmosphere"] and new_status["flags2"]["BreathableAtmosphere"] == False:
                events.append({"event": "BreathableAtmosphereExited"})
            if old_status["flags2"]["BreathableAtmosphere"] == False and new_status["flags2"]["BreathableAtmosphere"]:
                events.append({"event": "BreathableAtmosphereEntered"})

            if old_status["SelectedWeapon"] and old_status["SelectedWeapon"] != new_status["SelectedWeapon"]:
                events.append({"event": "WeaponSelected", "SelectedWeapon": new_status["SelectedWeapon"]})

        # Always
        if (new_status["flags"]["InMainShip"] or new_status["flags"]["InFighter"] or new_status["flags"]["InSRV"] or
                new_status["flags2"] and new_status["flags2"]["OnFoot"]):
            if old_status["flags"]["InDanger"] and new_status["flags"]["InDanger"] == False:
                events.append({"event": "OutofDanger"})
            if old_status["flags"]["InDanger"] == False and new_status["flags"]["InDanger"]:
                events.append({"event": "InDanger"})

            if old_status["flags"]["NightVision"] and new_status["flags"]["NightVision"] == False:
                events.append({"event": "NightVisionOff"})
            if old_status["flags"]["NightVision"] == False and new_status["flags"]["NightVision"]:
                events.append({"event": "NightVisionOn"})

            if old_status["flags"]["HudInAnalysisMode"] and new_status["flags"]["HudInAnalysisMode"] == False:
                events.append({"event": "HudSwitchedToCombatMode"})
            if old_status["flags"]["HudInAnalysisMode"] == False and new_status["flags"]["HudInAnalysisMode"]:
                events.append({"event": "HudSwitchedToAnalysisMode"})

            if (
                old_status["LegalState"] and new_status["LegalState"]
                and old_status["LegalState"] != new_status["LegalState"]
                and (
                    old_status["LegalState"] not in ["Clean", "Speeding", "Allied"]
                    or new_status["LegalState"] not in ["Clean", "Speeding", "Allied"]
                )
            ):
                events.append({"event": "LegalStateChanged", "LegalState": new_status["LegalState"]})

            # Handle gravity warnings
            if old_status["Gravity"] is None and new_status["Gravity"] is not None and new_status["Gravity"] > 2:
                events.append({"event": "HighGravityWarning"})
        
        return events



# Usage Example
if __name__ == "__main__":
    while True:
        parser = StatusParser()
        cleaned_data_raw = parser._read_status_file()
        cleaned_data = parse_status_json(cleaned_data_raw)
        print(json.dumps(cleaned_data, indent=4))
        time.sleep(1)
        print("\n"*10)
