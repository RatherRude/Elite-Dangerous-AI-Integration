from typing import Optional, cast

from typing_extensions import override
from pydantic import BaseModel, Field

from ..Event import Event, GameEvent, ProjectedEvent
from ..EventModels import ShipTargetedEvent
from ..EventManager import Projection

TARGET_PENALTIES = {
    "GlobalBounty": "global bounty",
    "GlobalFine": "global fine",
    "LocalUnconfirmedFactionBounty": "unconfirmed local faction bounty",
    "LocalUnconfirmedFactionFine": "unconfirmed local faction fine",
    "LocalUnconfirmedPowerBounty": "unconfirmed local power bounty",
    "LocalUnconfirmedPowerFine": "unconfirmed local power fine",
}


class TargetStateModel(BaseModel):
    """Information about the currently targeted ship or entity."""
    EventID: Optional[str] = Field(default=None, description="Event identifier")
    Ship: Optional[str] = Field(default=None, description="Target ship type")
    ScanStage: Optional[int] = Field(default=None, description="Scan completion stage (0-3)")
    PilotName: Optional[str] = Field(default=None, description="Target pilot name")
    PilotRank: Optional[str] = Field(default=None, description="Target pilot combat rank")
    Faction: Optional[str] = Field(default=None, description="Target's faction")
    LegalStatus: Optional[str] = Field(default=None, description="Target's legal status")
    Power: Optional[str] = None
    GlobalBounty: Optional[int] = None
    GlobalFine: Optional[int] = None
    LocalUnconfirmedFactionBounty: Optional[int] = None
    LocalUnconfirmedFactionFine: Optional[int] = None
    LocalUnconfirmedPowerBounty: Optional[int] = None
    LocalUnconfirmedPowerFine: Optional[int] = None
    ShieldHealth: Optional[float] = Field(default=None, description="Target shield health percentage")
    HullHealth: Optional[float] = Field(default=None, description="Target hull health percentage")
    SubsystemHealth: Optional[float] = Field(default=None, description="Targeted subsystem health percentage")
    Subsystem: Optional[str] = Field(default=None, description="Currently targeted subsystem name")


class Target(Projection[TargetStateModel]):
    StateModel = TargetStateModel

    def __init__(self, minimum_bounty: int = 1):
        super().__init__()
        try:
            self.minimum_bounty = max(1, int(minimum_bounty))
        except (TypeError, ValueError):
            self.minimum_bounty = 1

    def _reset_state(self) -> None:
        self.state = TargetStateModel()

    @override
    def process(self, event: Event) -> list[ProjectedEvent]:
        projected_events: list[ProjectedEvent] = []

        if isinstance(event, GameEvent) and event.content.get("event") in [
            "LoadGame", "Shutdown", "Died", "DockSRV", "LaunchSRV", "SRVDestroyed",
            "SupercruiseEntry", "Disembark", "Embark", "LaunchFighter", "DockFighter", "ShipDestroyed"
        ]:
            self._reset_state()
        if isinstance(event, GameEvent) and event.content.get("event") == "ShipTargeted":
            payload = cast(ShipTargetedEvent, event.content)
            if not payload.get("TargetLocked", False):
                self._reset_state()
            else:
                self._reset_state()
                ship_name = payload.get("Ship_Localised", payload.get("Ship", ""))
                if isinstance(ship_name, str):
                    self.state.Ship = ship_name
                scan_stage = payload.get("ScanStage", 0)
                if isinstance(scan_stage, int):
                    self.state.ScanStage = scan_stage

                pilot_name_value = payload.get("PilotName_Localised") or payload.get("PilotName")
                if isinstance(pilot_name_value, str) and pilot_name_value:
                    self.state.PilotName = pilot_name_value

                if "PilotRank" in payload:
                    pilot_rank = payload.get("PilotRank", "")
                    if isinstance(pilot_rank, str):
                        self.state.PilotRank = pilot_rank

                if "Faction" in payload:
                    faction = payload.get("Faction", "")
                    if isinstance(faction, str):
                        self.state.Faction = faction

                if "LegalStatus" in payload:
                    legal_status = payload.get("LegalStatus", "")
                    if isinstance(legal_status, str):
                        self.state.LegalStatus = legal_status

                self.state.Power = payload.get("Power")
                penalties: dict[str, int] = {}
                for key in TARGET_PENALTIES:
                    amount = payload.get(key)
                    if isinstance(amount, int):
                        setattr(self.state, key, amount)
                        if amount > 0:
                            penalties[key] = amount
                if not payload.get("Subsystem") and max(penalties.values(), default=0) >= self.minimum_bounty:
                    projected_events.append(ProjectedEvent(content={
                        "event": "BountyScanned",
                        "LegalStatus": self.state.LegalStatus,
                        **penalties,
                    }))

                if "ShieldHealth" in payload:
                    shield_value = payload.get("ShieldHealth", 0.0)
                    if isinstance(shield_value, (int, float)):
                        self.state.ShieldHealth = float(shield_value)

                if "HullHealth" in payload:
                    hull_value = payload.get("HullHealth", 0.0)
                    if isinstance(hull_value, (int, float)):
                        self.state.HullHealth = float(hull_value)

                if "SubsystemHealth" in payload:
                    subsystem_health = payload.get("SubsystemHealth", 0.0)
                    if isinstance(subsystem_health, (int, float)):
                        self.state.SubsystemHealth = float(subsystem_health)

                subsystem_value = payload.get("Subsystem_Localised", payload.get("Subsystem", ""))
                if isinstance(subsystem_value, str) and subsystem_value:
                    self.state.Subsystem = subsystem_value
            event_id = event.content.get("id")
            if event_id is not None:
                self.state.EventID = str(event_id)
        return projected_events
