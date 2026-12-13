from copy import deepcopy
from datetime import timedelta, datetime, timezone
from functools import lru_cache
from typing import Any, Callable, cast, Dict, Union, List, Optional
from pathlib import Path
import random
import math

from openai.types.chat import ChatCompletionMessageParam
from pydantic import BaseModel
import yaml
import requests
import humanize
import json

from .Projections import get_state_dict, ProjectedStates
from .projections.loadout import VOICE_DAMAGE_THRESHOLD
from .CharacterManager import CharacterManager
from .Database import QuestDatabase

from .EventModels import (
    ApproachBodyEvent, ApproachSettlementEvent, BookTaxiEvent, BountyEvent, BuyExplorationDataEvent, CommanderEvent, CommitCrimeEvent,
    CrewAssignEvent, CrewLaunchFighterEvent, CrewMemberJoinsEvent, CrewMemberQuitsEvent, CrewMemberRoleChangeEvent,
    DataScannedEvent, DatalinkScanEvent, DiedEvent, DisembarkEvent, DiscoveryScanEvent, DockedEvent, DockFighterEvent,
    DockingCancelledEvent, DockingDeniedEvent, DockingGrantedEvent, DockingRequestedEvent, DockingTimeoutEvent, DockSRVEvent, EjectCargoEvent, EmbarkEvent,
    EndCrewSessionEvent, FactionKillBondEvent, FighterDestroyedEvent, FighterRebuiltEvent, FriendsEvent,
    FSSAllBodiesFoundEvent, FSSBodySignalsEvent, FSSDiscoveryScanEvent, FSSSignalDiscoveredEvent, FSDJumpEvent, FSDTargetEvent, HullDamageEvent, InterdictedEvent,
    LaunchDroneEvent, LaunchFighterEvent, LaunchSRVEvent, LeaveBodyEvent, LiftoffEvent, LoadGameEvent, LocationEvent,
    MaterialCollectedEvent, MaterialDiscardedEvent, MaterialDiscoveredEvent, MissionAbandonedEvent, MissionAcceptedEvent, MissionCompletedEvent, MissionFailedEvent, MissionRedirectedEvent,
    MiningRefinedEvent, MissionsEvent, MultiSellExplorationDataEvent, NavBeaconScanEvent, OutfittingEvent, PayFinesEvent, PowerplayJoinEvent,
    PromotionEvent, ProspectedAsteroidEvent, ReceiveTextEvent, RebootRepairEvent, RedeemVoucherEvent, ResurrectEvent,
    SAASignalsFoundEvent, SAAScanCompleteEvent, ScanBaryCentreEvent, ScanEvent, ScreenshotEvent, SellExplorationDataEvent, SendTextEvent, ShieldStateEvent, ShipTargetedEvent, ShipyardBuyEvent,
    ShipyardSellEvent, ShipyardSwapEvent, ShipyardTransferEvent, SRVDestroyedEvent, StartJumpEvent,
    SupercruiseDestinationDropEvent, SupercruiseEntryEvent, SupercruiseExitEvent, SuitLoadoutEvent,
    SwitchSuitLoadoutEvent, TouchdownEvent, UnderAttackEvent, UndockedEvent, UseConsumableEvent, WingAddEvent,
    WingJoinEvent, WingLeaveEvent, ColonisationConstructionDepotEvent
)

from .Projections import LocationState, MissionsState, ShipInfoState, NavInfo, TargetState, CurrentStatus, CargoState
from .SystemDatabase import SystemDatabase

from .EDJournal import *
from .Event import (
    GameEvent,
    Event,
    ConversationEvent,
    PluginEvent,
    MemoryEvent,
    StatusEvent,
    ToolEvent,
    ExternalEvent,
    ProjectedEvent,
    QuestEvent,
)
from .GenerationContext import (
    CharacterPrompt,
    ContextAssembler,
    LLMRequest,
    QuestSnapshot,
    SystemSnapshot,
    json_value,
)
from .Logger import log, observe, PromptUsageStats

# Add these new type definitions along with the other existing types
DockingCancelledEvent = dict
DockingTimeoutEvent = dict
LocationEvent = dict
NavRouteEvent = dict

class PromptGenerator:
    previous_prompt_json = ''

    @staticmethod
    def format_hull_health(health: Any) -> str:
        """Journal hull updates only establish a 20-percentage-point range."""
        if isinstance(health, bool) or not isinstance(health, (int, float)) or not math.isfinite(health) or not 0 <= health <= 1:
            return "unknown"
        lower = min(80, math.floor(health * 5) * 20)
        return f"between {lower}% and {lower + 20}% (journal updates in 20% steps; exact current value unavailable)"
    
    def __init__(
        self,
        commander_name: str,
        character_prompt: str | CharacterManager,
        important_game_events: list[str],
        system_db: SystemDatabase,
        weapon_types: list[dict] | None = None,
        disabled_game_events: list[str] | None = None,
        *,
        quest_db: QuestDatabase | None = None,
    ):
        self.registered_prompt_event_handlers: list[Callable[[Event], str|None]] = []
        self.registered_status_generators: list[Callable[[ProjectedStates], list[tuple[str, Any]]]] = []
        self.commander_name = commander_name
        self.character_prompt = character_prompt
        self.important_game_events = important_game_events
        self.disabled_game_events = disabled_game_events if disabled_game_events is not None else []
        self.system_db = system_db
        self.weapon_types: list[dict] = weapon_types if weapon_types is not None else []
        self.quest_db = quest_db if quest_db is not None else QuestDatabase()

    # Pad map for station docking positions
    pad_map = {
        "1":  {"clock": 6, "depth": "very front"},
        "2":  {"clock": 6, "depth": "front"},
        "3":  {"clock": 6, "depth": "back"},
        "4":  {"clock": 6, "depth": "very back"},
        "5":  {"clock": 7, "depth": "very front"},
        "6":  {"clock": 7, "depth": "front"},
        "7":  {"clock": 7, "depth": "back"},
        "8":  {"clock": 7, "depth": "very back"},
        "9":  {"clock": 8, "depth": "front"},
        "10": {"clock": 8, "depth": "back"},
        "11": {"clock": 9, "depth": "very front"},
        "12": {"clock": 9, "depth": "front"},
        "13": {"clock": 9, "depth": "center"},
        "14": {"clock": 9, "depth": "back"},
        "15": {"clock": 9, "depth": "very back"},
        "16": {"clock": 10, "depth": "very front"},
        "17": {"clock": 10, "depth": "front"},
        "18": {"clock": 10, "depth": "back"},
        "19": {"clock": 10, "depth": "very back"},
        "20": {"clock": 11, "depth": "very front"},
        "21": {"clock": 11, "depth": "front"},
        "22": {"clock": 11, "depth": "back"},
        "23": {"clock": 11, "depth": "very back"},
        "24": {"clock": 12, "depth": "front"},
        "25": {"clock": 12, "depth": "back"},
        "26": {"clock": 1, "depth": "very front"},
        "27": {"clock": 1, "depth": "front"},
        "28": {"clock": 1, "depth": "center"},
        "29": {"clock": 1, "depth": "back"},
        "30": {"clock": 1, "depth": "very back"},
        "31": {"clock": 2, "depth": "very front"},
        "32": {"clock": 2, "depth": "front"},
        "33": {"clock": 2, "depth": "back"},
        "34": {"clock": 2, "depth": "very back"},
        "35": {"clock": 3, "depth": "very front"},
        "36": {"clock": 3, "depth": "front"},
        "37": {"clock": 3, "depth": "center"},
        "38": {"clock": 3, "depth": "back"},
        "39": {"clock": 4, "depth": "front"},
        "40": {"clock": 4, "depth": "back"},
        "41": {"clock": 5, "depth": "very front"},
        "42": {"clock": 5, "depth": "front"},
        "43": {"clock": 5, "depth": "center"},
        "44": {"clock": 5, "depth": "back"},
        "45": {"clock": 5, "depth": "very back"}
    }

    def announce_pad(self, pad_number):
        """Generate a detailed description of the landing pad location."""
        pad = self.pad_map.get(str(pad_number))
        if not pad:
            return f"location unknown (Pad {pad_number})"

        clock = pad['clock']
        depth = pad['depth']
        return f"{clock} o'clock, {depth} (Pad {pad_number}, clock orientation: mail slot entry with green on right)"

    def get_event_template(self, event: Union[GameEvent, ProjectedEvent, ExternalEvent, QuestEvent], projected_states: ProjectedStates | None = None):
        content: Any = event.content
        event_name = content.get('event')
        
        # System events
        if event_name == 'Materials':
            return None
        if event_name == 'LoadGame':
            load_game_event = cast(LoadGameEvent, content)
            return f"{self.commander_name} is logging into the game in {load_game_event.get('GameMode', 'unknown')} mode."
        if event_name == 'Shutdown':
            return f"{self.commander_name} is shutting down the game."
        if event_name == 'NewCommander':
            return f"{self.commander_name} is starting a new career as  {content.get('Name')}"
        if event_name == 'Missions':
            return None
        
        # Message events
        if event_name == 'ReceiveText':
            receive_text_event = cast(ReceiveTextEvent, content)
            # Ignore system-entered channel messages
            if (receive_text_event.get('Channel', '') == 'npc' and receive_text_event.get('From', '') == ''
                and receive_text_event.get('Message', '').startswith('$COMMS_entered:#name=')):
                return None
            return f'Message received from {receive_text_event.get("From_Localised", receive_text_event.get("From"))} on channel {receive_text_event.get("Channel")}: "{receive_text_event.get("Message_Localised", receive_text_event.get("Message"))}"'
        if event_name == 'SendText':
            send_text_event = cast(SendTextEvent, content)
            return f'{self.commander_name} sent a message to {send_text_event.get("To")}: "{send_text_event.get("Message")}"'
        
        # Jump events
        if event_name == 'StartJump':
            start_jump_event = cast(StartJumpEvent, content)
            if start_jump_event.get('JumpType') == 'Hyperspace':
                taxi_info = " (in a taxi)" if start_jump_event.get('Taxi') else ""
                return f"{self.commander_name} is charging FSD for hyperspace jump to {start_jump_event.get('StarSystem')} [{start_jump_event.get('StarClass')} class star]{taxi_info}."
            else:
                return f"{self.commander_name} is preparing to enter supercruise."
                
        if event_name == 'FSDJump':
            fsd_jump_event = cast(FSDJumpEvent, content)
            jump_details = []
            if fsd_jump_event.get('JumpDist'):
                jump_details.append(f"jump distance: {fsd_jump_event.get('JumpDist'):.2f} ly")
            if fsd_jump_event.get('BoostUsed'):
                jump_details.append(f"FSD boost used")
            
            details_str = ", ".join(jump_details)
            details_str = f" ({details_str})" if details_str else ""
            
            population = f", population: {fsd_jump_event.get('Population'):,}" if fsd_jump_event.get('Population') else ""
            
            system_details = []
            if fsd_jump_event.get('SystemAllegiance'):
                system_details.append(f"allegiance: {fsd_jump_event.get('SystemAllegiance')}")
            if fsd_jump_event.get('SystemEconomy'):
                economy = fsd_jump_event.get('SystemEconomy_Localised', fsd_jump_event.get('SystemEconomy'))
                system_details.append(f"economy: {economy}")
            if fsd_jump_event.get('SystemGovernment'):
                government = fsd_jump_event.get('SystemGovernment_Localised', fsd_jump_event.get('SystemGovernment'))
                system_details.append(f"government: {government}")
            if fsd_jump_event.get('SystemSecurity'):
                security = fsd_jump_event.get('SystemSecurity_Localised', fsd_jump_event.get('SystemSecurity'))
                system_details.append(f"security: {security}")
            
            system_details_str = ", ".join(system_details)
            system_details_str = f" ({system_details_str})" if system_details_str else ""
            
            faction_info = ""
            if fsd_jump_event.get('SystemFaction'):
                faction_name = fsd_jump_event.get('SystemFaction', {}).get('Name', '')
                faction_state = fsd_jump_event.get('SystemFaction', {}).get('FactionState', '')
                if faction_name and faction_state:
                    faction_info = f" Controlling faction: {faction_name} ({faction_state})"
                elif faction_name:
                    faction_info = f" Controlling faction: {faction_name}"
            
            return f"{self.commander_name} has arrived at {fsd_jump_event.get('StarSystem')}{details_str}{system_details_str}{population}{faction_info}"

        if event_name == 'FSDTarget':
            fsd_target_event = cast(FSDTargetEvent, content)
            remaining = ""
            if fsd_target_event.get('RemainingJumpsInRoute') is not None:
                remaining = f" (Remaining jumps in route: {fsd_target_event.get('RemainingJumpsInRoute')})"
            return f"{self.commander_name} is targeting the next jump to {fsd_target_event.get('Name')} [{fsd_target_event.get('StarClass')} class star]{remaining}"
            
        if event_name == 'SupercruiseEntry':
            supercruise_entry_event = cast(SupercruiseEntryEvent, content)
            return f"{self.commander_name} has entered supercruise in the {supercruise_entry_event.get('StarSystem')} system."
            
        if event_name == 'SupercruiseExit':
            supercruise_exit_event = cast(SupercruiseExitEvent, content)
            body_type = f" ({supercruise_exit_event.get('BodyType')})" if supercruise_exit_event.get('BodyType') else ""
            return f"{self.commander_name} has dropped from supercruise near {supercruise_exit_event.get('Body')}{body_type}."
            
        if event_name == 'SupercruiseDestinationDrop':
            supercruise_destination_drop_event = cast(SupercruiseDestinationDropEvent, content)
            threat = ""
            if supercruise_destination_drop_event.get('Threat') is not None:
                threat_level = int(supercruise_destination_drop_event.get('Threat', 0))
                if threat_level > 2:
                    threat = f" WARNING: Threat level {threat_level}!"
                elif threat_level > 0:
                    threat = f" (Threat level: {threat_level})"
            
            destination = supercruise_destination_drop_event.get('Type_Localised', supercruise_destination_drop_event.get('Type'))
            return f"{self.commander_name} is dropping from supercruise at {destination}{threat}"
        
        # Station events

        if event_name == "StoredModules":
            return None
        if event_name == "StoredShips":
            return None
        if event_name == "ColonisationConstructionDepot":
            return None

        if event_name == 'Docked':
            docked_event = cast(DockedEvent, content)
            
            station_services = []
            if docked_event.get('StationServices'):
                important_services = ['Shipyard', 'Outfitting', 'BlackMarket', 'Commodities', 'Refuel', 'Repair', 'Rearm']
                available_services = [service for service in important_services if service in docked_event.get('StationServices', [])]
                if available_services:
                    station_services.append(f"Services: {', '.join(available_services)}")
            
            station_economy = ""
            if docked_event.get('StationEconomy_Localised'):
                station_economy = f", Economy: {docked_event.get('StationEconomy_Localised')}"
            
            faction_info = ""
            if docked_event.get('StationFaction'):
                faction_name = docked_event.get('StationFaction', {}).get('Name', '')
                faction_state = docked_event.get('StationFaction', {}).get('FactionState', '')
                if faction_name and faction_state:
                    faction_info = f", Faction: {faction_name} ({faction_state})"
                elif faction_name:
                    faction_info = f", Faction: {faction_name}"
            
            status_info = ""
            if docked_event.get('Wanted'):
                status_info = " WARNING: You are wanted at this station!"
            elif docked_event.get('ActiveFine'):
                status_info = " You have active fines at this station."
            elif docked_event.get('CockpitBreach'):
                status_info = " WARNING: Your cockpit is breached!"
            
            service_str = f" {', '.join(station_services)}" if station_services else ""
            
            return f"Now docked at {docked_event.get('StationType')} {docked_event.get('StationName')} in {docked_event.get('StarSystem')}{station_economy}{faction_info}{service_str}{status_info}"
            
        if event_name == 'Undocked':
            undocked_event = cast(UndockedEvent, content)
            return f"{self.commander_name} has undocked from {undocked_event.get('StationName')}."
            
        if event_name == 'DockingDenied':
            docking_denied_event = cast(DockingDeniedEvent, content)
            reason_map = {
                'NoSpace': 'no landing pads available',
                'TooLarge': 'ship too large for available pads',
                'Hostile': 'station is hostile',
                'Offences': 'pilot has active offences',
                'Distance': 'ship is too far away',
                'ActiveFighter': 'active fighter deployed',
                'NoReason': 'no reason provided'
            }
            reason = reason_map.get(docking_denied_event.get('Reason'), docking_denied_event.get('Reason'))
            return f"Docking request denied at {docking_denied_event.get('StationName')}. Reason: {reason}"
            
        if event_name == 'DockingGranted':
            docking_granted_event = cast(DockingGrantedEvent, content)
            station_type = docking_granted_event.get('StationType')
            
            # Only provide detailed pad info for standard station types with known layouts
            if station_type in ['Coriolis', 'Orbis', 'Ocellus']:
                pad_info = self.announce_pad(docking_granted_event.get('LandingPad'))
                return f"Docking request granted at {docking_granted_event.get('StationName')}, pad located at {pad_info}"
            else:
                return f"Docking request granted at {docking_granted_event.get('StationName')} on landing pad {docking_granted_event.get('LandingPad')}"
            
        if event_name == 'DockingRequested':
            docking_requested_event = cast(DockingRequestedEvent, content)
            pads_info = ""
            if docking_requested_event.get('LandingPads'):
                pads = docking_requested_event.get('LandingPads', {})
                pads_details = []
                if 'Small' in pads:
                    pads_details.append(f"Small: {pads.get('Small')}")
                if 'Medium' in pads:
                    pads_details.append(f"Medium: {pads.get('Medium')}")
                if 'Large' in pads:
                    pads_details.append(f"Large: {pads.get('Large')}")
                if pads_details:
                    pads_info = f" (Available pads: {', '.join(pads_details)})"
            return f"{self.commander_name} has requested docking at {docking_requested_event.get('StationName')}{pads_info}."
            
        if event_name == 'DockingCancelled':
            docking_cancelled_event = cast(DockingCancelledEvent, content)
            return f"{self.commander_name} has cancelled the docking request at {docking_cancelled_event.get('StationName')}."
            
        if event_name == 'DockingTimeout':
            docking_timeout_event = cast(DockingTimeoutEvent, content)
            return f"{self.commander_name}'s docking request at {docking_timeout_event.get('StationName')} has timed out."
            
        # Planetary events
        if event_name == 'ApproachBody':
            approach_body_event = cast(ApproachBodyEvent, content)
            return f"{self.commander_name} is approaching {approach_body_event.get('Body')} and entering orbital cruise zone."
            
        if event_name == 'LeaveBody':
            leave_body_event = cast(LeaveBodyEvent, content)
            return f"{self.commander_name} is leaving the orbital cruise zone of {leave_body_event.get('Body')}."
            
        if event_name == 'Touchdown':
            touchdown_event = cast(TouchdownEvent, content)
            coordinates = ""
            if touchdown_event.get('Latitude') is not None and touchdown_event.get('Longitude') is not None:
                coordinates = f" at coordinates {touchdown_event.get('Latitude'):.4f}, {touchdown_event.get('Longitude'):.4f}"
            
            station_info = ""
            if touchdown_event.get('OnStation'):
                station_info = " on a planetary station"
            elif touchdown_event.get('NearestDestination'):
                dest = touchdown_event.get('NearestDestination_Localised', touchdown_event.get('NearestDestination'))
                station_info = f" near {dest}"
            
            if touchdown_event.get('PlayerControlled'):
                return f"{self.commander_name} has landed on {touchdown_event.get('Body')}{coordinates}{station_info}."
            else:
                return f"{self.commander_name}'s ship has auto-landed on {touchdown_event.get('Body')}{station_info}."
            
        if event_name == 'Liftoff':
            liftoff_event = cast(LiftoffEvent, content)
            coordinates = ""
            if liftoff_event.get('Latitude') is not None and liftoff_event.get('Longitude') is not None:
                coordinates = f" from coordinates {liftoff_event.get('Latitude'):.4f}, {liftoff_event.get('Longitude'):.4f}"
            
            station_info = ""
            if liftoff_event.get('OnStation'):
                station_info = " from a planetary station"
            elif liftoff_event.get('NearestDestination'):
                dest = liftoff_event.get('NearestDestination_Localised', liftoff_event.get('NearestDestination'))
                station_info = f" near {dest}"
            
            if liftoff_event.get('PlayerControlled'):
                return f"{self.commander_name} has lifted off from {liftoff_event.get('Body')}{coordinates}{station_info}."
            else:
                return f"{self.commander_name}'s ship has auto-lifted off from {liftoff_event.get('Body')}{station_info}."

        if event_name == 'Location':
            return None

        if event_name == 'NavRoute':
            nav_route_event = cast(NavRouteEvent, content)
            if nav_route_event.get('Route'):
                route_count = len(nav_route_event.get('Route', [])) - 1  # jump count is 1 less than systems in route
                if route_count > 0:
                    start = nav_route_event.get('Route', [])[0].get('StarSystem', 'Unknown')
                    end = nav_route_event.get('Route', [])[-1].get('StarSystem', 'Unknown') 
                    return f"{self.commander_name} has plotted a {route_count}-jump route from {start} to {end}."
            return f"{self.commander_name} has plotted a new route."
            
        if event_name == 'NavRouteClear':
            return f"{self.commander_name} has cleared the current navigation route."
        
        # Mission events
        if event_name == 'MissionAccepted':
            mission_accepted_event = cast(MissionAcceptedEvent, content)
            return f"{self.commander_name} has accepted mission: {mission_accepted_event.get('LocalisedName')} from {mission_accepted_event.get('Faction')}."
        if event_name == 'MissionCompleted':
            mission_completed_event = cast(MissionCompletedEvent, content)
            if mission_completed_event.get('Reward'):
                return f"{self.commander_name} has completed mission: {mission_completed_event.get('LocalisedName')} for {mission_completed_event.get('Faction')}. Reward: {mission_completed_event.get('Reward'):,} credits."
            else:
                return f"{self.commander_name} has completed mission: {mission_completed_event.get('LocalisedName')} for {mission_completed_event.get('Faction')}."
        if event_name == 'MissionFailed':
            mission_failed_event = cast(MissionFailedEvent, content)
            return f"{self.commander_name} has failed mission: {mission_failed_event.get('LocalisedName')}."
        if event_name == 'MissionAbandoned':
            mission_abandoned_event = cast(MissionAbandonedEvent, content)
            return f"{self.commander_name} has abandoned mission: {mission_abandoned_event.get('LocalisedName')}."
        if event_name == 'MissionRedirected':
            mission_redirected_event = cast(MissionRedirectedEvent, content)
            return f"{self.commander_name}'s mission '{mission_redirected_event.get('LocalisedName')}' has completed at least one target and been redirected to {mission_redirected_event.get('NewDestinationSystem')} - {mission_redirected_event.get('NewDestinationStation')}, check active mission states for details."
        
        # Financial events
        if event_name == 'RedeemVoucher':
            redeem_voucher_event = cast(RedeemVoucherEvent, content)
            return f"{self.commander_name} has redeemed a {redeem_voucher_event.get('Type')} voucher for {redeem_voucher_event.get('Amount'):,} credits."
        if event_name == 'PayFines':
            pay_fines_event = cast(PayFinesEvent, content)
            return f"{self.commander_name} has paid {pay_fines_event.get('Amount'):,} credits in fines."
        if event_name == 'PayLegacyFines':
            return f"{self.commander_name} has paid off legacy fines."
        if event_name == 'PayBounties':
            return f"{self.commander_name} has paid off their bounties."
        
        # Social events
        if event_name == 'CrewAssign':
            crew_assign_event = cast(CrewAssignEvent, content)
            return f"{self.commander_name} has assigned {crew_assign_event.get('Name')} to {crew_assign_event.get('Role')} role."
        if event_name == 'CrewHire':
            return f"{self.commander_name} has hired a new crew member."
        if event_name == 'CrewFire':
            return f"{self.commander_name} has fired a crew member."
        if event_name == 'CrewMemberJoins':
            crew_member_joins_event = cast(CrewMemberJoinsEvent, content)
            return f"{crew_member_joins_event.get('Crew')} has joined {self.commander_name}'s crew."
        if event_name == 'CrewMemberQuits':
            crew_member_quits_event = cast(CrewMemberQuitsEvent, content)
            return f"{crew_member_quits_event.get('Crew')} has left {self.commander_name}'s crew."
        if event_name == 'CrewMemberRoleChange':
            crew_member_role_change_event = cast(CrewMemberRoleChangeEvent, content)
            return f"{crew_member_role_change_event.get('Crew')} has changed role to {crew_member_role_change_event.get('Role')}."
        if event_name == 'EndCrewSession':
            end_crew_session_event = cast(EndCrewSessionEvent, content)
            return f"{self.commander_name} has ended their crew session."
        if event_name == 'JoinACrew':
            return f"{self.commander_name} has joined another commander's crew."
        if event_name == 'QuitACrew':
            return f"{self.commander_name} has left the crew they were part of."
        if event_name == 'KickCrewMember':
            return f"{self.commander_name} has kicked a member from their crew."
        if event_name == 'WingAdd':
            wing_add_event = cast(WingAddEvent, content)
            return f"{wing_add_event.get('Name')} has joined {self.commander_name}'s wing."
        if event_name == 'WingJoin':
            wing_join_event = cast(WingJoinEvent, content)
            return f"{self.commander_name} has joined a wing."
        if event_name == 'WingLeave':
            wing_leave_event = cast(WingLeaveEvent, content)
            return f"{self.commander_name} has left their wing."
        if event_name == 'WingInvite':
            return f"{self.commander_name} has invited someone to join their wing."
        if event_name == 'Friends':
            friends_event = cast(FriendsEvent, content)
            return f"Friend status update: {friends_event.get('Name')} is now {friends_event.get('Status')}."

        # Squadron events
        if event_name == 'AppliedToSquadron':
            return f"{self.commander_name} has applied to join a squadron."
        if event_name == 'DisbandedSquadron':
            if content.get('SquadronName'):
                return f"{self.commander_name} has disbanded the squadron '{content.get('SquadronName')}'."
            else:
                return f"{self.commander_name} has disbanded their squadron."
        if event_name == 'InvitedToSquadron':
            if content.get('SquadronName'):
                return f"{self.commander_name} has been invited to join the squadron '{content.get('SquadronName')}'."
            else:
                return f"{self.commander_name} has been invited to join a squadron."
        if event_name == 'JoinedSquadron':
            if content.get('SquadronName'):
                return f"{self.commander_name} has joined the squadron '{content.get('SquadronName')}' with callsign {content.get('SquadronID', 'Unknown')}."
            else:
                return f"{self.commander_name} has joined a squadron."
        if event_name == 'KickedFromSquadron':
            if content.get('SquadronName'):
                return f"{self.commander_name} has been kicked from the squadron '{content.get('SquadronName')}'."
            else:
                return f"{self.commander_name} has been kicked from their squadron."
        if event_name == 'LeftSquadron':
            if content.get('SquadronName'):
                return f"{self.commander_name} has left the squadron '{content.get('SquadronName')}'."
            else:
                return f"{self.commander_name} has left their squadron."
        if event_name == 'SharedBookmarkToSquadron':
            bookmark_type = content.get('BookmarkType', 'Unknown')
            system_name = content.get('SystemName', 'Unknown system')
            if bookmark_type and system_name:
                return f"{self.commander_name} has shared a {bookmark_type} bookmark in {system_name} with their squadron."
            else:
                return f"{self.commander_name} has shared a bookmark with their squadron."
        if event_name == 'SquadronCreated':
            if content.get('SquadronName'):
                return f"{self.commander_name} has created a new squadron called '{content.get('SquadronName')}' with callsign {content.get('SquadronID', 'Unknown')}."
            else:
                return f"{self.commander_name} has created a new squadron."
        if event_name == 'SquadronDemotion':
            old_rank = content.get('OldRank', 'Unknown')
            new_rank = content.get('NewRank', 'Unknown')
            if content.get('SquadronName') and old_rank and new_rank:
                return f"{self.commander_name} has been demoted from {old_rank} to {new_rank} in the squadron '{content.get('SquadronName')}'."
            elif old_rank and new_rank:
                return f"{self.commander_name} has been demoted from {old_rank} to {new_rank} in their squadron."
            else:
                return f"{self.commander_name} has been demoted in their squadron."
        if event_name == 'SquadronPromotion':
            old_rank = content.get('OldRank', 'Unknown')
            new_rank = content.get('NewRank', 'Unknown')
            if content.get('SquadronName') and old_rank and new_rank:
                return f"{self.commander_name} has been promoted from {old_rank} to {new_rank} in the squadron '{content.get('SquadronName')}'."
            elif old_rank and new_rank:
                return f"{self.commander_name} has been promoted from {old_rank} to {new_rank} in their squadron."
            else:
                return f"{self.commander_name} has been promoted in their squadron."
        if event_name == 'WonATrophyForSquadron':
            if content.get('SquadronName') and content.get('TrophyName'):
                return f"{self.commander_name} has won a '{content.get('TrophyName')}' trophy for their squadron '{content.get('SquadronName')}'."
            elif content.get('TrophyName'):
                return f"{self.commander_name} has won a '{content.get('TrophyName')}' trophy for their squadron."
            else:
                return f"{self.commander_name} has won a trophy for their squadron."

        # Promotion events
        if event_name == 'Rank':
            return None
        if event_name == 'Promotion':
            promotion_event = cast(PromotionEvent, content)
            ranks = []
            if promotion_event.get('Combat') is not None:
                ranks.append(f"Combat: {promotion_event.get('Combat')}")
            if promotion_event.get('Trade') is not None:
                ranks.append(f"Trade: {promotion_event.get('Trade')}")
            if promotion_event.get('Explore') is not None:
                ranks.append(f"Exploration: {promotion_event.get('Explore')}")
            if promotion_event.get('Soldier') is not None:
                ranks.append(f"Mercenary: {promotion_event.get('Soldier')}")
            if promotion_event.get('Exobiologist') is not None:
                ranks.append(f"Exobiologist: {promotion_event.get('Exobiologist')}")
            if promotion_event.get('Empire') is not None:
                ranks.append(f"Empire: {promotion_event.get('Empire')}")
            if promotion_event.get('Federation') is not None:
                ranks.append(f"Federation: {promotion_event.get('Federation')}")
            return f"{self.commander_name} has been promoted. New ranks: {', '.join(ranks)}"
        
        # Powerplay events
        if event_name == 'Powerplay':
            return None
        if event_name == 'PowerplayJoin':
            powerplay_join_event = cast(PowerplayJoinEvent, content)
            return f"{self.commander_name} has pledged allegiance to {powerplay_join_event.get('Power')}."
        if event_name == 'PowerplayLeave':
            return f"{self.commander_name} has withdrawn their allegiance from {content.get('Power')}."
        if event_name == 'PowerplayDefect':
            return f"{self.commander_name} has defected from {content.get('FromPower')} to {content.get('ToPower')}."
        if event_name == 'PowerplayCollect':
            return f"{self.commander_name} has collected {content.get('Count')} units of {content.get('Type')} for {content.get('Power')}'s powerplay efforts."
        if event_name == 'PowerplayDeliver':
            return f"{self.commander_name} has delivered {content.get('Count')} units of {content.get('Type')} for {content.get('Power')}'s powerplay objectives."
        if event_name == 'PowerplayFastTrack':
            return f"{self.commander_name} has paid {content.get('Cost'):,} credits to fast-track allocation of powerplay commodities for {content.get('Power')}."
        if event_name == 'PowerplaySalary':
            return f"{self.commander_name} has received a salary payment of {content.get('Amount'):,} credits from {content.get('Power')}."
        if event_name == 'PowerplayVote':
            return f"{self.commander_name} has cast {content.get('Votes')} votes for {content.get('Power')}'s expansion into the {content.get('System')} system."
        if event_name == 'PowerplayVoucher':
            if content.get('Systems'):
                systems_list = ', '.join(content.get('Systems', []))
                return f"{self.commander_name} has received payment from {content.get('Power')} for combat operations in {systems_list}."
            else:
                return f"{self.commander_name} has received payment from {content.get('Power')} for powerplay combat operations."

        # Carrier events
        if event_name == 'CarrierJump':
            carrier_jump_event = cast(Dict[str, Any], content)
            star_system = carrier_jump_event.get('StarSystem', 'Unknown System')
            station_name = carrier_jump_event.get('StationName', 'Unknown Station')
            
            system_details = []
            if carrier_jump_event.get('SystemAllegiance'):
                system_details.append(f"allegiance: {carrier_jump_event.get('SystemAllegiance')}")
            if carrier_jump_event.get('SystemEconomy'):
                economy = carrier_jump_event.get('SystemEconomy_Localised', carrier_jump_event.get('SystemEconomy'))
                system_details.append(f"economy: {economy}")
            if carrier_jump_event.get('SystemGovernment'):
                government = carrier_jump_event.get('SystemGovernment_Localised', carrier_jump_event.get('SystemGovernment'))
                system_details.append(f"government: {government}")
            if carrier_jump_event.get('SystemSecurity'):
                security = carrier_jump_event.get('SystemSecurity_Localised', carrier_jump_event.get('SystemSecurity'))
                system_details.append(f"security: {security}")
            
            system_details_str = ", ".join(system_details)
            system_details_str = f" ({system_details_str})" if system_details_str else ""
            
            population = f", population: {carrier_jump_event.get('Population'):,}" if carrier_jump_event.get('Population') else ""
            
            body_info = ""
            if carrier_jump_event.get('Body'):
                body_type = f" ({carrier_jump_event.get('BodyType')})" if carrier_jump_event.get('BodyType') else ""
                body_info = f" near {carrier_jump_event.get('Body')}{body_type}"
            
            if 'Docked' in carrier_jump_event and carrier_jump_event.get('Docked'):
                return f"{self.commander_name} is docked at Fleet Carrier {station_name} which has jumped to the {star_system} system{body_info}{system_details_str}{population}."
            else:
                return f"Fleet Carrier {station_name} has jumped to the {star_system} system{body_info}{system_details_str}{population}."
            
        if event_name == 'CarrierBuy':
            carrier_buy_event = cast(Dict[str, Any], content)
            carrier_id = carrier_buy_event.get('CarrierID', 'Unknown ID')
            price = carrier_buy_event.get('Price', 0)
            location = carrier_buy_event.get('Location', 'an undisclosed location')
            variant = carrier_buy_event.get('Variant', 'Unknown Type')
            callsign = carrier_buy_event.get('Callsign', 'Unknown Callsign')
            return f"{self.commander_name} has purchased a Fleet Carrier with callsign {callsign} ({variant}) for {price:,} credits at {location}."
            
        if event_name == 'CarrierStats':
            carrier_stats_event = cast(Dict[str, Any], content)
            callsign = carrier_stats_event.get('Callsign', 'Unknown Callsign')
            carrier_name = carrier_stats_event.get('Name', callsign)
            balance = carrier_stats_event.get('Balance', 0)
            fuel = carrier_stats_event.get('Fuel', 0)
            reserve_percent = carrier_stats_event.get('ReservePercent', 0)
            services = carrier_stats_event.get('Services', [])
            
            service_str = ""
            if services:
                # Show just the first few services to avoid too long a message
                service_list = [s.get('Name', '') for s in services if s.get('Status') == 'Activated']
                if service_list:
                    service_str = f" Active services: {', '.join(service_list[:3])}"
                    if len(service_list) > 3:
                        service_str += f" and {len(service_list) - 3} more"
                
            return f"{self.commander_name}'s Fleet Carrier '{carrier_name}' ({callsign}) status update: {balance:,} credits balance, {fuel} tons of tritium, {reserve_percent}% reserve.{service_str}"
            
        if event_name == 'CarrierJumpRequest':
            carrier_jump_request_event = cast(Dict[str, Any], content)
            system_name = carrier_jump_request_event.get('SystemName', 'an unknown destination')
            
            body_info = ""
            if carrier_jump_request_event.get('Body'):
                body_info = f" near {carrier_jump_request_event.get('Body')}"
            
            departure_time = ""
            if carrier_jump_request_event.get('DepartureTime'):
                departure_time_str = carrier_jump_request_event.get('DepartureTime')
                try:
                    # Try to convert the time string to a more readable format
                    dt = datetime.fromisoformat(departure_time_str.replace('Z', '+00:00'))
                    departure_time = f", departing at {dt.strftime('%H:%M:%S')}"
                except:
                    departure_time = f", departing at {departure_time_str}"
            
            return f"{self.commander_name} has requested their Fleet Carrier to jump to {system_name}{body_info}{departure_time}."
            
        if event_name == 'CarrierDecommission':
            carrier_decommission_event = cast(Dict[str, Any], content)
            refund = carrier_decommission_event.get('ScrapRefund', 0)
            
            scrap_time_info = ""
            if carrier_decommission_event.get('ScrapTime'):
                scrap_time = carrier_decommission_event.get('ScrapTime')
                if scrap_time is not None:
                    try:
                        # Try to convert the timestamp to a readable time
                        dt = datetime.fromtimestamp(float(scrap_time))
                        scrap_time_info = f" The carrier will be decommissioned on {dt.strftime('%Y-%m-%d at %H:%M:%S')}."
                    except (ValueError, TypeError):
                        pass
                
            return f"{self.commander_name} has initiated the decommissioning process for their Fleet Carrier. Expected refund: {refund:,} credits.{scrap_time_info}"
            
        if event_name == 'CarrierCancelDecommission':
            return f"{self.commander_name} has cancelled the decommissioning process for their Fleet Carrier."
            
        if event_name == 'CarrierBankTransfer':
            carrier_bank_event = cast(Dict[str, Any], content)
            deposit = carrier_bank_event.get('Deposit', 0)
            withdraw = carrier_bank_event.get('Withdraw', 0)
            player_balance = carrier_bank_event.get('PlayerBalance', 0)
            carrier_balance = carrier_bank_event.get('CarrierBalance', 0)
            
            if deposit > 0:
                return f"{self.commander_name} has deposited {deposit:,} credits to their Fleet Carrier account. Carrier balance: {carrier_balance:,} credits. Commander's balance: {player_balance:,} credits."
            else:
                return f"{self.commander_name} has withdrawn {withdraw:,} credits from their Fleet Carrier account. Carrier balance: {carrier_balance:,} credits. Commander's balance: {player_balance:,} credits."
            
        if event_name == 'CarrierDepositFuel':
            carrier_fuel_event = cast(Dict[str, Any], content)
            amount = carrier_fuel_event.get('Amount', 0)
            total = carrier_fuel_event.get('Total', 0)
            return f"{self.commander_name} has deposited {amount} tons of tritium fuel to their Fleet Carrier. Total fuel: {total} tons."
            
        if event_name == 'CarrierCrewServices':
            carrier_crew_event = cast(Dict[str, Any], content)
            operation = carrier_crew_event.get('Operation', 'Unknown')
            crew_role = carrier_crew_event.get('CrewRole', 'Unknown')
            crew_name = carrier_crew_event.get('CrewName', 'a crew member')
            
            operation_str = str(operation).lower()
            if operation_str == 'activate':
                return f"{self.commander_name} has activated the {crew_role} service on their Fleet Carrier, hiring {crew_name}."
            elif operation_str == 'deactivate':
                return f"{self.commander_name} has deactivated the {crew_role} service on their Fleet Carrier, dismissing {crew_name}."
            elif operation_str == 'pause':
                return f"{self.commander_name} has temporarily paused the {crew_role} service on their Fleet Carrier, operated by {crew_name}."
            elif operation_str == 'resume':
                return f"{self.commander_name} has resumed the {crew_role} service on their Fleet Carrier, operated by {crew_name}."
            elif operation_str == 'replace':
                return f"{self.commander_name} has replaced the crew member for the {crew_role} service on their Fleet Carrier, hiring {crew_name}."
            else:
                return f"{self.commander_name} has made changes to the {crew_role} service on their Fleet Carrier, affecting {crew_name}."
            
        if event_name == 'CarrierFinance':
            carrier_finance_event = cast(Dict[str, Any], content)
            tax_rate = carrier_finance_event.get('TaxRate', 0)
            carrier_balance = carrier_finance_event.get('CarrierBalance', 0)
            reserve_balance = carrier_finance_event.get('ReserveBalance', 0)
            available_balance = carrier_finance_event.get('AvailableBalance', 0)
            reserve_percent = carrier_finance_event.get('ReservePercent', 0)
            
            return f"{self.commander_name} has updated their Fleet Carrier finances. Tax rate: {tax_rate}%, Available balance: {available_balance:,} credits, Reserve: {reserve_balance:,} credits ({reserve_percent}%), Total balance: {carrier_balance:,} credits."
            
        if event_name == 'CarrierShipPack':
            carrier_ship_pack_event = cast(Dict[str, Any], content)
            operation = carrier_ship_pack_event.get('Operation', 'Unknown')
            pack_theme = carrier_ship_pack_event.get('PackTheme', 'Unknown')
            pack_tier = carrier_ship_pack_event.get('PackTier', '')
            
            tier_str = f" Tier {pack_tier}" if pack_tier else ""
            
            operation_str = str(operation).lower()
            if operation_str == 'buypack':
                cost = carrier_ship_pack_event.get('Cost', 0)
                return f"{self.commander_name} has purchased the {pack_theme}{tier_str} ship pack for their Fleet Carrier for {cost:,} credits."
            elif operation_str == 'sellpack':
                refund = carrier_ship_pack_event.get('Refund', 0)
                return f"{self.commander_name} has sold the {pack_theme}{tier_str} ship pack from their Fleet Carrier for {refund:,} credits."
            elif operation_str == 'restockpack':
                cost = carrier_ship_pack_event.get('Cost', 0)
                return f"{self.commander_name} has restocked the {pack_theme}{tier_str} ship pack on their Fleet Carrier for {cost:,} credits."
            else:
                return f"{self.commander_name} has modified the {pack_theme}{tier_str} ship pack on their Fleet Carrier."
                
        if event_name == 'CarrierModulePack':
            carrier_module_pack_event = cast(Dict[str, Any], content)
            operation = carrier_module_pack_event.get('Operation', 'Unknown')
            pack_theme = carrier_module_pack_event.get('PackTheme', 'Unknown')
            pack_tier = carrier_module_pack_event.get('PackTier', '')
            
            tier_str = f" Tier {pack_tier}" if pack_tier else ""
            
            operation_str = str(operation).lower()
            if operation_str == 'buypack':
                cost = carrier_module_pack_event.get('Cost', 0)
                return f"{self.commander_name} has purchased the {pack_theme}{tier_str} module pack for their Fleet Carrier for {cost:,} credits."
            elif operation_str == 'sellpack':
                refund = carrier_module_pack_event.get('Refund', 0)
                return f"{self.commander_name} has sold the {pack_theme}{tier_str} module pack from their Fleet Carrier for {refund:,} credits."
            elif operation_str == 'restockpack':
                cost = carrier_module_pack_event.get('Cost', 0)
                return f"{self.commander_name} has restocked the {pack_theme}{tier_str} module pack on their Fleet Carrier for {cost:,} credits."
            else:
                return f"{self.commander_name} has modified the {pack_theme}{tier_str} module pack on their Fleet Carrier."
            
        if event_name == 'CarrierTradeOrder':
            carrier_trade_event = cast(Dict[str, Any], content)
            black_market = " on the black market" if carrier_trade_event.get('BlackMarket') else ""
            
            if 'CancelTrade' in carrier_trade_event and carrier_trade_event.get('CancelTrade'):
                commodity = carrier_trade_event.get('Commodity_Localised', carrier_trade_event.get('Commodity', 'commodities'))
                return f"{self.commander_name} has cancelled trade orders for {commodity}{black_market} on their Fleet Carrier."
            elif 'PurchaseOrder' in carrier_trade_event:
                commodity = carrier_trade_event.get('Commodity_Localised', carrier_trade_event.get('Commodity', 'commodities'))
                quantity = carrier_trade_event.get('PurchaseOrder', 0)
                price = carrier_trade_event.get('Price', 0)
                return f"{self.commander_name} has set up a buy order for {quantity} units of {commodity}{black_market} at {price:,} credits per unit on their Fleet Carrier."
            elif 'SaleOrder' in carrier_trade_event:
                commodity = carrier_trade_event.get('Commodity_Localised', carrier_trade_event.get('Commodity', 'commodities'))
                quantity = carrier_trade_event.get('SaleOrder', 0)
                price = carrier_trade_event.get('Price', 0)
                return f"{self.commander_name} has set up a sell order for {quantity} units of {commodity}{black_market} at {price:,} credits per unit on their Fleet Carrier."
            else:
                return f"{self.commander_name} has modified trade orders on their Fleet Carrier."
            
        if event_name == 'CarrierDockingPermission':
            carrier_docking_event = cast(Dict[str, Any], content)
            access = carrier_docking_event.get('DockingAccess', 'Unknown')
            allow_notorious = carrier_docking_event.get('AllowNotorious', False)
            
            access_map = {
                'all': 'all pilots',
                'none': 'no pilots',
                'friends': 'friends only',
                'squadron': 'squadron members only',
                'squadronfriends': 'squadron members and friends'
            }
            
            access_str = access_map.get(str(access).lower(), access)
            notorious_str = " including those with notorious status" if allow_notorious else ""
            
            return f"{self.commander_name} has updated their Fleet Carrier docking permissions to allow {access_str}{notorious_str}."
            
        if event_name == 'CarrierNameChanged':
            carrier_name_event = cast(Dict[str, Any], content)
            callsign = carrier_name_event.get('Callsign', 'Unknown Callsign')
            name = carrier_name_event.get('Name', 'Unknown Name')
            return f"{self.commander_name} has changed their Fleet Carrier's name to '{name}' (callsign: {callsign})."
            
        if event_name == 'CarrierJumpCancelled':
            return f"{self.commander_name} has cancelled the pending jump of their Fleet Carrier."
            
        if event_name == 'FCMaterials':
            fc_materials_event = cast(Dict[str, Any], content)
            carrier_name = fc_materials_event.get('CarrierName', 'their Fleet Carrier')
            return f"{self.commander_name} has accessed the materials bartender on {carrier_name}."

        # Exploration events
        if event_name == 'CodexEntry':
            codex_entry_event = cast(Dict[str, Any], content)
            codex_details = [
                f"name: {codex_entry_event.get('Name_Localised') or codex_entry_event.get('Name') or 'Unknown discovery'}"
            ]
            optional_details = [
                ('subcategory', codex_entry_event.get('SubCategory_Localised') or codex_entry_event.get('SubCategory')),
                ('category', codex_entry_event.get('Category_Localised') or codex_entry_event.get('Category')),
                ('region', codex_entry_event.get('Region_Localised') or codex_entry_event.get('Region')),
                ('nearest destination', codex_entry_event.get('NearestDestination_Localised') or codex_entry_event.get('NearestDestination')),
            ]
            codex_details.extend(f"{label}: {value}" for label, value in optional_details if value)

            is_new_entry = 'yes' if codex_entry_event.get('IsNewEntry', False) else 'no'
            new_traits_discovered = bool(codex_entry_event.get('NewTraitsDiscovered', False))
            if new_traits_discovered:
                traits = codex_entry_event.get('Traits', [])
                trait_details = f" New traits discovered: {', '.join(str(trait) for trait in traits) if traits else 'traits not provided'}."
            else:
                trait_details = ''

            return f"{self.commander_name} has discovered a codex entry: {'; '.join(codex_details)}. New entry: {is_new_entry}.{trait_details}"
            
        if event_name == 'DiscoveryScan':
            discovery_scan_event = cast(DiscoveryScanEvent, content)
            bodies_count = discovery_scan_event.get('Bodies', 0)
            return f"{self.commander_name} performed a discovery scan and found {bodies_count} new astronomical bodies."
            
        if event_name == 'Scan':
            scan_event = cast(ScanEvent, content)
            body_name = scan_event.get('BodyName', 'Unknown body')
            body_type = None
            
            if scan_event.get('StarType'):
                star_type = scan_event.get('StarType', '')
                luminosity = scan_event.get('Luminosity', '')
                stellar_mass = scan_event.get('StellarMass', 0)
                body_type = f"star (Type: {star_type}, Mass: {stellar_mass} solar masses, Luminosity: {luminosity})"
            elif scan_event.get('PlanetClass'):
                planet_class = scan_event.get('PlanetClass', '')
                atmosphere = scan_event.get('Atmosphere', 'None')
                terraform_state = scan_event.get('TerraformState', 'Not terraformable')
                is_landable = 'Landable' if scan_event.get('Landable') else 'Not landable'
                body_type = f"{planet_class} ({terraform_state}, Atmosphere: {atmosphere}, {is_landable})"
            
            scan_type = scan_event.get('ScanType', 'Unknown scan')
            
            if body_type:
                return f"{self.commander_name} performed a {scan_type} scan of {body_name}: {body_type}."
            else:
                return f"{self.commander_name} performed a {scan_type} scan of {body_name}."
                
        if event_name == 'FSSAllBodiesFound':
            fss_all_bodies_event = cast(FSSAllBodiesFoundEvent, content)
            system_name = fss_all_bodies_event.get('SystemName', 'current system')
            body_count = fss_all_bodies_event.get('Count', 0)
            return f"{self.commander_name} has discovered all {body_count} bodies in the {system_name} system."
            
        if event_name == 'FSSDiscoveryScan':
            fss_discovery_scan_event = cast(FSSDiscoveryScanEvent, content)
            progress = fss_discovery_scan_event.get('Progress', 0) * 100
            body_count = fss_discovery_scan_event.get('BodyCount', 0)
            non_body_count = fss_discovery_scan_event.get('NonBodyCount', 0)
            return f"{self.commander_name} performed an FSS discovery scan. Progress: {progress:.1f}%, Bodies detected: {body_count}, Non-body signals: {non_body_count}."
            
        if event_name == 'FSSSignalDiscovered':
            return None

        if event_name == 'FleetCarrierDiscovered':
            return f"{self.commander_name} discovered a fleet carrier signal: {content.get('SignalName', 'unknown signal')}."
        if event_name == 'ResourceExtractionDiscovered':
            return f"{self.commander_name} discovered a resource extraction signal: {content.get('SignalName', 'unknown signal')}."
        if event_name == 'InstallationDiscovered':
            return f"{self.commander_name} discovered an installation signal: {content.get('SignalName', 'unknown signal')}."
        if event_name == 'NavBeaconDiscovered':
            return f"{self.commander_name} discovered a navigation beacon signal: {content.get('SignalName', 'unknown signal')}."
        if event_name == 'TouristBeaconDiscovered':
            return f"{self.commander_name} discovered a tourist beacon signal: {content.get('SignalName', 'unknown signal')}."
        if event_name == 'MegashipDiscovered':
            return f"{self.commander_name} discovered a megaship signal: {content.get('SignalName', 'unknown signal')}."
        if event_name == 'GenericDiscovered':
            return f"{self.commander_name} discovered a signal: {content.get('SignalName', 'unknown signal')}."
        if event_name == 'OutpostDiscovered':
            return f"{self.commander_name} discovered an outpost signal: {content.get('SignalName', 'unknown signal')}."
        if event_name == 'CombatDiscovered':
            return f"{self.commander_name} discovered a combat signal: {content.get('SignalName', 'unknown signal')}."
        if event_name == 'StationDiscovered':
            return f"{self.commander_name} discovered a station signal: {content.get('SignalName', 'unknown signal')}."
        if event_name == 'UnknownSignalDiscovered':
            return f"{self.commander_name} discovered an unknown signal: {content.get('SignalName', 'unknown signal')}."
            
        if event_name == 'FSSBodySignals':
            fss_body_signals_event = cast(FSSBodySignalsEvent, content)
            body_name = fss_body_signals_event.get('BodyName', 'a body')
            signal_count = sum(signal.get('Count', 0) for signal in fss_body_signals_event.get('Signals', []))
            return f"{self.commander_name} detected {signal_count} signals on {body_name}."
            
        if event_name == 'SAASignalsFound':
            saa_signals_event = cast(SAASignalsFoundEvent, content)
            body_name = saa_signals_event.get('BodyName', 'the current body')
            
            signals_info = []
            for signal in saa_signals_event.get('Signals', []):
                sig_type = signal.get('Type_Localised', signal.get('Type', 'Unknown'))
                count = signal.get('Count', 0)
                signals_info.append(f"{count} {sig_type}")
            
            if 'Genuses' in saa_signals_event:
                genus_info = []
                for genus in saa_signals_event.get('Genuses', []):
                    genus_name = genus.get('Genus_Localised', genus.get('Genus', 'Unknown species'))
                    genus_info.append(genus_name)
                
                if genus_info:
                    return f"{self.commander_name} scanned {body_name} and found: {', '.join(signals_info)}. Biological genuses detected: {', '.join(genus_info)}."
            
            if signals_info:
                return f"{self.commander_name} scanned {body_name} and found: {', '.join(signals_info)}."
            else:
                return f"{self.commander_name} scanned {body_name} but found no significant signals."
            
        if event_name == 'SAAScanComplete':
            saa_scan_complete_event = cast(SAAScanCompleteEvent, content)
            body_name = saa_scan_complete_event.get('BodyName', 'the current body')
            probes_used = saa_scan_complete_event.get('ProbesUsed', 0)
            efficiency_target = saa_scan_complete_event.get('EfficiencyTarget', 0)
            efficiency_text = f" (Efficiency target was {efficiency_target})" if efficiency_target else ""
            
            return f"{self.commander_name} has completed a full surface scan of {body_name} using {probes_used} probes{efficiency_text}."
            
        if event_name == 'ScanBaryCentre':
            scan_bary_event = cast(ScanBaryCentreEvent, content)
            system_name = scan_bary_event.get('StarSystem', 'current system')
            return f"{self.commander_name} has scanned the barycenter in the {system_name} system."
            
        if event_name == 'MaterialCollected':
            material_collected_event = cast(MaterialCollectedEvent, content)
            material_name = material_collected_event.get('Name_Localised', material_collected_event.get('Name', 'unknown material'))
            material_count = material_collected_event.get('Count', 1)
            material_category = material_collected_event.get('Category', '')
            
            return f"{self.commander_name} has collected {material_count} units of {material_name} ({material_category})."
            
        if event_name == 'MaterialDiscarded':
            material_discarded_event = cast(MaterialDiscardedEvent, content)
            material_name = material_discarded_event.get('Name_Localised', material_discarded_event.get('Name', 'unknown material'))
            material_count = material_discarded_event.get('Count', 1)
            
            return f"{self.commander_name} has discarded {material_count} units of {material_name}."
            
        if event_name == 'MaterialDiscovered':
            material_discovered_event = cast(MaterialDiscoveredEvent, content)
            material_name = material_discovered_event.get('Name_Localised', material_discovered_event.get('Name', 'unknown material'))
            category = material_discovered_event.get('Category', '')
            discovery_number = material_discovered_event.get('DiscoveryNumber', 0)
            
            return f"{self.commander_name} has discovered a new material: {material_name} ({category}). This is discovery #{discovery_number}."
            
        if event_name == 'BuyExplorationData':
            buy_exploration_data_event = cast(BuyExplorationDataEvent, content)
            system_name = buy_exploration_data_event.get('System', 'Unknown system')
            cost = buy_exploration_data_event.get('Cost', 0)
            
            return f"{self.commander_name} has purchased exploration data for the {system_name} system for {cost:,} credits."
            
        if event_name == 'SellExplorationData':
            sell_exploration_data_event = cast(SellExplorationDataEvent, content)
            systems = sell_exploration_data_event.get('Systems', [])
            systems_text = ', '.join(systems[:3])
            if len(systems) > 3:
                systems_text += f" and {len(systems) - 3} more"
                
            discovered_bodies = sell_exploration_data_event.get('Discovered', [])
            discovered_count = len(discovered_bodies)
            
            base_value = sell_exploration_data_event.get('BaseValue', 0)
            bonus = sell_exploration_data_event.get('Bonus', 0)
            total = sell_exploration_data_event.get('TotalEarnings', 0)
            
            return f"{self.commander_name} has sold exploration data for {systems_text} ({discovered_count} bodies) for {total:,} credits (base: {base_value:,}, bonus: {bonus:,})."
            
        if event_name == 'MultiSellExplorationData':
            multi_sell_event = cast(MultiSellExplorationDataEvent, content)
            discovered_systems = multi_sell_event.get('Discovered', [])
            system_count = len(discovered_systems)
            body_count = sum(system.get('NumBodies', 0) for system in discovered_systems)
            
            base_value = multi_sell_event.get('BaseValue', 0)
            bonus = multi_sell_event.get('Bonus', 0)
            total = multi_sell_event.get('TotalEarnings', 0)
            
            return f"{self.commander_name} has sold exploration data for {system_count} systems ({body_count} bodies) for {total:,} credits (base: {base_value:,}, bonus: {bonus:,})."
            
        if event_name == 'NavBeaconScan':
            nav_beacon_scan_event = cast(NavBeaconScanEvent, content)
            body_count = nav_beacon_scan_event.get('NumBodies', 0)
            
            return f"{self.commander_name} has scanned a navigation beacon, revealing data for {body_count} bodies in the system."

        if event_name == 'Screenshot':
            screenshot_event = cast(ScreenshotEvent, content)

            system = screenshot_event.get('System') or 'current system'
            body = screenshot_event.get('Body') or ''
            body_text = f" near {body}" if body else ""

            location_text = ""
            if screenshot_event.get('Latitude') is not None and screenshot_event.get('Longitude') is not None and screenshot_event.get('Altitude') is not None:
                lat = screenshot_event.get('Latitude', 0)
                lon = screenshot_event.get('Longitude', 0)
                alt = screenshot_event.get('Altitude', 0)
                location_text = f" at coordinates {lat}, {lon}, altitude: {alt}m"

            return f"{self.commander_name} took a screenshot in {system}{body_text}{location_text}."

        # Station Services events
        if event_name == 'BuyAmmo':
            buy_ammo_event = cast(Dict[str, Any], content)
            return f"{self.commander_name} has purchased ammunition for {buy_ammo_event.get('Cost', 0):,} credits."
            
        if event_name == 'BuyDrones':
            buy_drones_event = cast(Dict[str, Any], content)
            drone_type = buy_drones_event.get('Type', 'drones')
            count = buy_drones_event.get('Count', 0)
            total_cost = buy_drones_event.get('TotalCost', 0)
            return f"{self.commander_name} has purchased {count} {drone_type} for {total_cost:,} credits."
            
        if event_name == 'SellDrones':
            sell_drones_event = cast(Dict[str, Any], content)
            count = sell_drones_event.get('Count', 0)
            sell_price = sell_drones_event.get('SellPrice', 0)
            total_sale = sell_drones_event.get('TotalSale', 0)
            return f"{self.commander_name} has sold {count} drones for {total_sale:,} credits (at {sell_price:,} each)."
            
        if event_name == 'CommunityGoalJoin':
            cg_join_event = cast(Dict[str, Any], content)
            name = cg_join_event.get('Name', 'a community goal')
            system = f" in {cg_join_event.get('System')}" if cg_join_event.get('System') else ""
            return f"{self.commander_name} has signed up for the community goal: {name}{system}."
            
        if event_name == 'CommunityGoalDiscard':
            cg_discard_event = cast(Dict[str, Any], content)
            name = cg_discard_event.get('Name', 'a community goal')
            system = f" in {cg_discard_event.get('System')}" if cg_discard_event.get('System') else ""
            return f"{self.commander_name} has opted out of the community goal: {name}{system}."
            
        if event_name == 'CommunityGoalReward':
            cg_reward_event = cast(Dict[str, Any], content)
            name = cg_reward_event.get('Name', 'a community goal')
            system = f" in {cg_reward_event.get('System')}" if cg_reward_event.get('System') else ""
            reward = cg_reward_event.get('Reward', 0)
            return f"{self.commander_name} has received a reward of {reward:,} credits for participation in community goal: {name}{system}."
            
        if event_name == 'RefuelAll':
            refuel_all_event = cast(Dict[str, Any], content)
            cost = refuel_all_event.get('Cost', 0)
            amount = refuel_all_event.get('Amount', 0)
            return f"{self.commander_name} has refueled the ship with {amount:.2f} tons of fuel for {cost:,} credits."
            
        if event_name == 'RefuelPartial':
            refuel_partial_event = cast(Dict[str, Any], content)
            cost = refuel_partial_event.get('Cost', 0)
            amount = refuel_partial_event.get('Amount', 0)
            return f"{self.commander_name} has partially refueled the ship with {amount:.2f} tons of fuel for {cost:,} credits."
            
        if event_name == 'Repair':
            repair_event = cast(Dict[str, Any], content)
            item = repair_event.get('Item', 'hull')
            cost = repair_event.get('Cost', 0)
            return f"{self.commander_name} has repaired the ship's {item} for {cost:,} credits."
            
        if event_name == 'RepairAll':
            repair_all_event = cast(Dict[str, Any], content)
            cost = repair_all_event.get('Cost', 0)
            return f"{self.commander_name} has repaired all ship damage for {cost:,} credits."
            
        if event_name == 'RestockVehicle':
            restock_vehicle_event = cast(Dict[str, Any], content)
            vehicle = restock_vehicle_event.get('Type', 'vehicle')
            cost = restock_vehicle_event.get('Cost', 0)
            count = restock_vehicle_event.get('Count', 1)
            return f"{self.commander_name} has restocked {count} {vehicle}(s) for {cost:,} credits."
            
        if event_name == 'ModuleBuy':
            module_buy_event = cast(Dict[str, Any], content)
            slot = module_buy_event.get('Slot', 'a slot')
            module = module_buy_event.get('BuyItem_Localised', module_buy_event.get('BuyItem', 'a module'))
            cost = module_buy_event.get('BuyPrice', 0)
            return f"{self.commander_name} has purchased a {module} for {slot} for {cost:,} credits."
            
        if event_name == 'ModuleSell':
            module_sell_event = cast(Dict[str, Any], content)
            slot = module_sell_event.get('Slot', 'a slot')
            module = module_sell_event.get('SellItem_Localised', module_sell_event.get('SellItem', 'a module'))
            price = module_sell_event.get('SellPrice', 0)
            return f"{self.commander_name} has sold a {module} from {slot} for {price:,} credits."
            
        if event_name == 'ModuleStore':
            module_store_event = cast(Dict[str, Any], content)
            slot = module_store_event.get('Slot', 'a slot')
            module = module_store_event.get('Module_Localised', module_store_event.get('Module', 'a module'))
            cost = module_store_event.get('Cost', 0)
            cost_text = f" for {cost:,} credits" if cost > 0 else ""
            return f"{self.commander_name} has stored a {module} from {slot}{cost_text}."
            
        if event_name == 'ModuleRetrieve':
            module_retrieve_event = cast(Dict[str, Any], content)
            slot = module_retrieve_event.get('Slot', 'a slot')
            module = module_retrieve_event.get('Module_Localised', module_retrieve_event.get('Module', 'a module'))
            cost = module_retrieve_event.get('Cost', 0)
            cost_text = f" for {cost:,} credits" if cost > 0 else ""
            return f"{self.commander_name} has retrieved a {module} to {slot}{cost_text}."
            
        if event_name == 'ModuleSwap':
            module_swap_event = cast(Dict[str, Any], content)
            from_slot = module_swap_event.get('FromSlot', 'a slot')
            to_slot = module_swap_event.get('ToSlot', 'another slot')
            from_module = module_swap_event.get('FromItem_Localised', module_swap_event.get('FromItem', 'a module'))
            to_module = module_swap_event.get('ToItem_Localised', module_swap_event.get('ToItem', 'another module'))
            return f"{self.commander_name} has swapped {from_module} in {from_slot} with {to_module} in {to_slot}."

        if event_name == 'ShipyardBuy':
            shipyard_buy_event = cast(Dict[str, Any], content)
            ship_type = shipyard_buy_event.get('ShipType_Localised', shipyard_buy_event.get('ShipType', 'a ship'))
            price = shipyard_buy_event.get('ShipPrice', 0)
            sold_ship = shipyard_buy_event.get('SellOldShip', '')
            sold_price = shipyard_buy_event.get('SellPrice', 0)
            
            if sold_ship:
                sold_ship_name = shipyard_buy_event.get('SellShipId', sold_ship)
                return f"{self.commander_name} has purchased a {ship_type} for {price:,} credits and traded in their {sold_ship_name} for {sold_price:,} credits."
            else:
                return f"{self.commander_name} has purchased a {ship_type} for {price:,} credits."
                
        if event_name == 'ShipyardSell':
            shipyard_sell_event = cast(Dict[str, Any], content)
            ship_type = shipyard_sell_event.get('ShipType_Localised', shipyard_sell_event.get('ShipType', 'a ship'))
            ship_id = shipyard_sell_event.get('SellShipId', '')
            price = shipyard_sell_event.get('ShipPrice', 0)
            return f"{self.commander_name} has sold their {ship_type} ({ship_id}) for {price:,} credits."
            
        if event_name == 'ShipyardTransfer':
            shipyard_transfer_event = cast(Dict[str, Any], content)
            ship_type = shipyard_transfer_event.get('ShipType_Localised', shipyard_transfer_event.get('ShipType', 'a ship'))
            ship_id = shipyard_transfer_event.get('ShipID', '')
            system = shipyard_transfer_event.get('System', 'another system')
            transfer_price = shipyard_transfer_event.get('TransferPrice', 0)
            transfer_time = shipyard_transfer_event.get('TransferTime', 0)
            
            if transfer_time > 0:
                time_str = f", arriving in {transfer_time} seconds"
            else:
                time_str = ", arriving immediately"
                
            return f"{self.commander_name} has requested a transfer of their {ship_type} ({ship_id}) from {system} for {transfer_price:,} credits{time_str}."
            
        if event_name == 'ShipyardSwap':
            shipyard_swap_event = cast(Dict[str, Any], content)
            ship_type = shipyard_swap_event.get('ShipType_Localised', shipyard_swap_event.get('ShipType', 'a ship'))
            ship_id = shipyard_swap_event.get('ShipID', '')
            store_old_ship = shipyard_swap_event.get('StoreOldShip', 0)
            store_ship_type = shipyard_swap_event.get('StoreShipType', '')
            
            if store_old_ship:
                return f"{self.commander_name} has swapped to their {ship_type} ({ship_id}) and stored their previous {store_ship_type}."
            else:
                return f"{self.commander_name} has swapped to their {ship_type} ({ship_id})."
                
        if event_name == 'MaterialTrade':
            material_trade_event = cast(Dict[str, Any], content)
            trader_type = material_trade_event.get('TraderType', 'material trader')
            paid_material = material_trade_event.get('Paid_Localised', material_trade_event.get('Paid', 'materials'))
            paid_quantity = material_trade_event.get('Paid_Quantity', 0)
            received_material = material_trade_event.get('Received_Localised', material_trade_event.get('Received', 'materials'))
            received_quantity = material_trade_event.get('Received_Quantity', 0)
            
            return f"{self.commander_name} has traded {paid_quantity} {paid_material} for {received_quantity} {received_material} at a {trader_type}."
            
        if event_name == 'EngineerProgress':
            engineer_progress_event = cast(Dict[str, Any], content)
            engineer = engineer_progress_event.get('Engineer', 'an engineer')
            progress = engineer_progress_event.get('Progress', '')
            rank = engineer_progress_event.get('Rank')
            
            if progress == 'Unlocked':
                return f"{self.commander_name} has unlocked {engineer}."
            elif progress == 'Invited':
                return f"{self.commander_name} has been invited to meet {engineer}."
            elif rank is not None:
                return f"{self.commander_name} has reached rank {rank} with {engineer}."
            else:
                return f"{self.commander_name} has made progress with {engineer}: {progress}."
                
        if event_name == 'EngineerCraft':
            engineer_craft_event = cast(Dict[str, Any], content)
            engineer = engineer_craft_event.get('Engineer', 'an engineer')
            blueprint = engineer_craft_event.get('Blueprint', 'a blueprint')
            level = engineer_craft_event.get('Level', 0)
            quality = engineer_craft_event.get('Quality', 0)
            
            return f"{self.commander_name} has crafted a level {level} {blueprint} modification with {engineer} (quality: {quality:.2f})."
            
        if event_name == 'EngineerApply':
            engineer_apply_event = cast(Dict[str, Any], content)
            engineer = engineer_apply_event.get('Engineer', 'an engineer')
            blueprint = engineer_apply_event.get('Blueprint', 'a blueprint')
            level = engineer_apply_event.get('Level', 0)
            
            return f"{self.commander_name} has applied a level {level} {blueprint} experimental effect with {engineer}."
            
        if event_name == 'PayBounties':
            pay_bounties_event = cast(Dict[str, Any], content)
            amount = pay_bounties_event.get('Amount', 0)
            faction = pay_bounties_event.get('Faction', 'a faction')
            
            return f"{self.commander_name} has paid off {amount:,} credits in bounties to {faction}."

        if event_name == 'ClearImpound':
            clear_impound_event = cast(Dict[str, Any], content)
            amount = clear_impound_event.get('Cost', 0)
            ship_type = clear_impound_event.get('ShipType_Localised', clear_impound_event.get('ShipType', 'a ship'))
            return f"{self.commander_name} has paid {amount:,} credits to reclaim their impounded {ship_type}."

        if event_name == 'SearchAndRescue':
            sar_event = cast(Dict[str, Any], content)
            item = sar_event.get('Name_Localised', sar_event.get('Name', 'items'))
            count = sar_event.get('Count', 0)
            reward = sar_event.get('Reward', 0)
            return f"{self.commander_name} has turned in {count} {item} for search and rescue, receiving a reward of {reward:,} credits."

        if event_name == 'SetUserShipName':
            set_ship_name_event = cast(Dict[str, Any], content)
            ship_type = set_ship_name_event.get('Ship_Localised', set_ship_name_event.get('Ship', 'a ship'))
            ship_name = set_ship_name_event.get('UserShipName', 'a name')
            ship_ident = set_ship_name_event.get('UserShipId', '')
            
            if ship_ident:
                return f"{self.commander_name} has renamed their {ship_type} to '{ship_name}' with ID '{ship_ident}'."
            else:
                return f"{self.commander_name} has renamed their {ship_type} to '{ship_name}'."

        if event_name == 'Loadout':
            return None

        # If we don't have a specific handler for this event
        # Trade events
        if event_name == 'AsteroidCracked':
            asteroid_cracked_event = cast(Dict[str, Any], content)
            body = asteroid_cracked_event.get('Body', 'an unknown body')
            return f"{self.commander_name} has cracked a motherlode asteroid near {body} for mining."
            
        if event_name == 'BuyTradeData':
            buy_trade_data_event = cast(Dict[str, Any], content)
            system = buy_trade_data_event.get('System', 'Unknown system')
            cost = buy_trade_data_event.get('Cost', 0)
            return f"{self.commander_name} has purchased trade data for the {system} system for {cost:,} credits."
            
        if event_name == 'CollectCargo':
            collect_cargo_event = cast(Dict[str, Any], content)
            cargo_type = collect_cargo_event.get('Type_Localised', collect_cargo_event.get('Type', 'unknown cargo'))
            stolen = " (stolen)" if collect_cargo_event.get('Stolen', False) else ""
            mission_related = " for a mission" if collect_cargo_event.get('MissionID') else ""
            return f"{self.commander_name} has collected {cargo_type}{stolen}{mission_related}."
            
        if event_name == 'EjectCargo':
            eject_cargo_event = cast(Dict[str, Any], content)
            cargo_type = eject_cargo_event.get('Type_Localised', eject_cargo_event.get('Type', 'unknown cargo'))
            count = eject_cargo_event.get('Count', 1)
            abandoned = "abandoned" if eject_cargo_event.get('Abandoned', False) else "ejected"
            mission_related = " from a mission" if eject_cargo_event.get('MissionID') else ""
            
            powerplay_info = ""
            if eject_cargo_event.get('PowerplayOrigin'):
                powerplay_info = f" (from {eject_cargo_event.get('PowerplayOrigin')})"
            
            return f"{self.commander_name} has {abandoned} {count} units of {cargo_type}{mission_related}{powerplay_info}."
            
        if event_name == 'MarketBuy':
            market_buy_event = cast(Dict[str, Any], content)
            item_type = market_buy_event.get('Type_Localised', market_buy_event.get('Type', 'unknown goods'))
            count = market_buy_event.get('Count', 0)
            buy_price = market_buy_event.get('BuyPrice', 0)
            total_cost = market_buy_event.get('TotalCost', 0)
            
            return f"{self.commander_name} has purchased {count} units of {item_type} for {buy_price:,} credits each (total: {total_cost:,} credits)."
            
        if event_name == 'MarketSell':
            market_sell_event = cast(Dict[str, Any], content)
            item_type = market_sell_event.get('Type_Localised', market_sell_event.get('Type', 'unknown goods'))
            count = market_sell_event.get('Count', 0)
            sell_price = market_sell_event.get('SellPrice', 0)
            total_sale = market_sell_event.get('TotalSale', 0)
            avg_price_paid = market_sell_event.get('AvgPricePaid', 0)
            
            special_flags = []
            if market_sell_event.get('IllegalGoods'):
                special_flags.append("illegal goods")
            if market_sell_event.get('StolenGoods'):
                special_flags.append("stolen goods")
            if market_sell_event.get('BlackMarket'):
                special_flags.append("using black market")
                
            special_info = f" ({', '.join(special_flags)})" if special_flags else ""
            profit_info = ""
            if avg_price_paid > 0:
                profit = total_sale - (avg_price_paid * count)
                profit_info = f", profit: {profit:,} credits"
            
            return f"{self.commander_name} has sold {count} units of {item_type} for {sell_price:,} credits each (total: {total_sale:,} credits{profit_info}){special_info}."
            
        if event_name == 'MiningRefined':
            mining_refined_event = cast(Dict[str, Any], content)
            material_type = mining_refined_event.get('Type_Localised', mining_refined_event.get('Type', 'unknown material'))
            
            return f"{self.commander_name} has refined mining fragments into 1 ton of {material_type}."

        # Odyssey events
        if event_name == 'Backpack':
            # This is primarily for the backpack.json file, but we'll report it in the journal too
            return f"{self.commander_name}'s backpack contents have been updated."
            
        if event_name == 'BackpackChange':
            backpack_event = cast(Dict[str, Any], content)
            if backpack_event.get('Added'):
                item_list = backpack_event.get('Added', [])
                item_names = [item.get('Name_Localised', item.get('Name', 'unknown item')) for item in item_list]
                if len(item_names) == 1:
                    return f"{self.commander_name} has added {item_names[0]} to their backpack."
                else:
                    return f"{self.commander_name} has added multiple items to their backpack: {', '.join(item_names)}."
            elif backpack_event.get('Removed'):
                item_list = backpack_event.get('Removed', [])
                item_names = [item.get('Name_Localised', item.get('Name', 'unknown item')) for item in item_list]
                if len(item_names) == 1:
                    return f"{self.commander_name} has removed {item_names[0]} from their backpack."
                else:
                    return f"{self.commander_name} has removed multiple items from their backpack: {', '.join(item_names)}."
            return f"{self.commander_name}'s backpack contents have changed."
            
        if event_name == 'BookDropship':
            return f"{self.commander_name} has booked a combat dropship."
            
        if event_name == 'BookTaxi':
            taxi_event = cast(Dict[str, Any], content)
            cost = taxi_event.get('Cost', 0)
            dest_sys = taxi_event.get('DestinationSystem', 'unknown system')
            dest_loc = taxi_event.get('DestinationLocation', 'unknown location')
            retreat = " to retreat from a combat zone" if taxi_event.get('Retreat') else ""
            return f"{self.commander_name} has booked a taxi to {dest_loc} in {dest_sys} for {cost:,} credits{retreat}."
            
        if event_name == 'BuyMicroResources':
            buy_event = cast(Dict[str, Any], content)
            if buy_event.get('MicroResources'):
                # New format with multiple items
                total_cost = buy_event.get('Price', 0)
                total_count = buy_event.get('TotalCount', 0)
                resources = buy_event.get('MicroResources', [])
                if len(resources) == 1:
                    item = resources[0]
                    item_name = item.get('Name_Localised', item.get('Name', 'unknown item'))
                    count = item.get('Count', 0)
                    return f"{self.commander_name} has purchased {count} units of {item_name} for {total_cost:,} credits."
                else:
                    return f"{self.commander_name} has purchased {total_count} units of various microresources for {total_cost:,} credits."
            else:
                # Old format with single item
                name = buy_event.get('Name_Localised', buy_event.get('Name', 'unknown item'))
                count = buy_event.get('Count', 0)
                price = buy_event.get('Price', 0)
                return f"{self.commander_name} has purchased {count} units of {name} for {price:,} credits."
                
        if event_name == 'BuySuit':
            suit_event = cast(Dict[str, Any], content)
            suit_name = suit_event.get('Name_Localised', suit_event.get('Name', 'unknown suit'))
            price = suit_event.get('Price', 0)
            return f"{self.commander_name} has purchased a {suit_name} for {price:,} credits."
            
        if event_name == 'BuyWeapon':
            weapon_event = cast(Dict[str, Any], content)
            weapon_name = weapon_event.get('Name_Localised', weapon_event.get('Name', 'unknown weapon'))
            price = weapon_event.get('Price', 0)
            return f"{self.commander_name} has purchased a {weapon_name} for {price:,} credits."
            
        if event_name == 'CancelDropship':
            return f"{self.commander_name} has cancelled their combat dropship journey."
            
        if event_name == 'CancelTaxi':
            taxi_event = cast(Dict[str, Any], content)
            refund = taxi_event.get('Refund', 0)
            return f"{self.commander_name} has cancelled their taxi journey and received a refund of {refund:,} credits."
            
        if event_name == 'CollectItems':
            collect_event = cast(Dict[str, Any], content)
            item_name = collect_event.get('Name_Localised', collect_event.get('Name', 'unknown item'))
            count = collect_event.get('Count', 1)
            stolen = " (stolen)" if collect_event.get('Stolen') else ""
            if count == 1:
                return f"{self.commander_name} has collected 1 {item_name}{stolen}."
            else:
                return f"{self.commander_name} has collected {count} {item_name}s{stolen}."
            
        if event_name == 'CreateSuitLoadout':
            loadout_event = cast(Dict[str, Any], content)
            loadout_name = loadout_event.get('LoadoutName', 'new loadout')
            suit_name = loadout_event.get('SuitName_Localised', loadout_event.get('SuitName', 'unknown suit'))
            return f"{self.commander_name} has created a new suit loadout named '{loadout_name}' for their {suit_name}."
            
        if event_name == 'DeleteSuitLoadout':
            loadout_event = cast(Dict[str, Any], content)
            loadout_name = loadout_event.get('LoadoutName', 'loadout')
            suit_name = loadout_event.get('SuitName_Localised', loadout_event.get('SuitName', 'unknown suit'))
            return f"{self.commander_name} has deleted the suit loadout named '{loadout_name}' for their {suit_name}."
            
        if event_name == 'Disembark':
            disembark_event = cast(Dict[str, Any], content)
            if disembark_event.get('SRV'):
                vehicle = "SRV"
            elif disembark_event.get('Taxi'):
                vehicle = "taxi"
            elif disembark_event.get('Multicrew'):
                vehicle = "another commander's vessel"
            else:
                vehicle = "ship"
            
            if disembark_event.get('OnStation'):
                location = f"at {disembark_event.get('StationName', 'a station')}"
            elif disembark_event.get('OnPlanet'):
                location = f"on {disembark_event.get('Body', 'a planet')}"
            else:
                location = ""
                
            return f"{self.commander_name} has disembarked from their {vehicle} {location}."
            
        if event_name == 'DropItems':
            drop_event = cast(Dict[str, Any], content)
            item_name = drop_event.get('Name_Localised', drop_event.get('Name', 'unknown item'))
            count = drop_event.get('Count', 1)
            if count == 1:
                return f"{self.commander_name} has dropped 1 {item_name}."
            else:
                return f"{self.commander_name} has dropped {count} {item_name}s."
            
        if event_name == 'DropShipDeploy':
            return f"{self.commander_name} has deployed from a dropship to a conflict zone."
            
        if event_name == 'Embark':
            embark_event = cast(Dict[str, Any], content)
            if embark_event.get('SRV'):
                vehicle = "SRV"
            elif embark_event.get('Taxi'):
                vehicle = "taxi"
            elif embark_event.get('Multicrew'):
                vehicle = "another commander's vessel"
            else:
                vehicle = "ship"
                
            if embark_event.get('OnStation'):
                location = f"at {embark_event.get('StationName', 'a station')}"
            elif embark_event.get('OnPlanet'):
                location = f"on {embark_event.get('Body', 'a planet')}"
            else:
                location = ""
                
            return f"{self.commander_name} has boarded their {vehicle} {location}."
            
        if event_name == 'FCMaterials':
            fc_event = cast(Dict[str, Any], content)
            carrier_name = fc_event.get('CarrierName', 'a Fleet Carrier')
            return f"{self.commander_name} has accessed the materials bartender on {carrier_name}."
            
        if event_name == 'LoadoutEquipModule':
            equip_event = cast(Dict[str, Any], content)
            slot = equip_event.get('SlotName', 'a slot')
            module = equip_event.get('ModuleName_Localised', equip_event.get('ModuleName', 'an item'))
            loadout = equip_event.get('LoadoutName', 'loadout')
            suit = equip_event.get('SuitName_Localised', equip_event.get('SuitName', 'suit'))
            return f"{self.commander_name} has equipped {module} to {slot} on their {suit} loadout '{loadout}'."
            
        if event_name == 'LoadoutRemoveModule':
            remove_event = cast(Dict[str, Any], content)
            slot = remove_event.get('SlotName', 'a slot')
            module = remove_event.get('ModuleName_Localised', remove_event.get('ModuleName', 'an item'))
            loadout = remove_event.get('LoadoutName', 'loadout')
            suit = remove_event.get('SuitName_Localised', remove_event.get('SuitName', 'suit'))
            return f"{self.commander_name} has removed {module} from {slot} on their {suit} loadout '{loadout}'."
            
        if event_name == 'RenameSuitLoadout':
            rename_event = cast(Dict[str, Any], content)
            loadout = rename_event.get('LoadoutName', 'loadout')
            suit = rename_event.get('SuitName_Localised', rename_event.get('SuitName', 'suit'))
            return f"{self.commander_name} has renamed a loadout to '{loadout}' for their {suit}."
            
        if event_name == 'ScanOrganic':
            scan_event = cast(Dict[str, Any], content)
            scan_type = scan_event.get('ScanType', 'unknown')
            species = scan_event.get('Species_Localised', scan_event.get('Species', 'unknown species'))
            variant = scan_event.get('Variant_Localised', scan_event.get('Variant', ''))
            if variant and variant != species:
                life_form = f"{variant} ({species})"
            else:
                life_form = species
                
            if scan_type == 'Log':
                action = "logged"
            elif scan_type == 'Sample':
                action = "taken a sample from"
            elif scan_type == 'Analyse':
                action = "analyzed"
            else:
                action = "scanned"
                
            return f"{self.commander_name} has {action} a {life_form} on planet {scan_event.get('Body', 'unknown body')}. {' The scan data can now be sold at the next station featuing a Vista Genomics.' if scan_type == 'Analyse' else ''}"
            
        if event_name == 'SellMicroResources':
            sell_event = cast(Dict[str, Any], content)
            resources = sell_event.get('MicroResources', [])
            price = sell_event.get('Price', 0)
            
            if len(resources) == 1:
                item = resources[0]
                item_name = item.get('Name_Localised', item.get('Name', 'unknown item'))
                count = item.get('Count', 0)
                return f"{self.commander_name} has sold {count} units of {item_name} for {price:,} credits."
            else:
                item_names = [r.get('Name_Localised', r.get('Name', 'unknown item')) for r in resources]
                return f"{self.commander_name} has sold various microresources ({', '.join(item_names)}) for {price:,} credits."
                
        if event_name == 'SellOrganicData':
            data_event = cast(Dict[str, Any], content)
            biodata = data_event.get('BioData', [])
            total_value = sum(data.get('Value', 0) for data in biodata)
            total_bonus = sum(data.get('Bonus', 0) for data in biodata)
            
            if len(biodata) == 1:
                species = biodata[0].get('Species_Localised', biodata[0].get('Species', 'unknown species'))
                variant = biodata[0].get('Variant_Localised', biodata[0].get('Variant', ''))
                if variant and variant != species:
                    life_form = f"{variant} ({species})"
                else:
                    life_form = species
                    
                value = biodata[0].get('Value', 0)
                bonus = biodata[0].get('Bonus', 0)
                total = value + bonus
                return f"{self.commander_name} has sold organic data for {life_form} for {total:,} credits (base: {value:,}, bonus: {bonus:,})."
            else:
                total = total_value + total_bonus
                return f"{self.commander_name} has sold organic data for {len(biodata)} species for a total of {total:,} credits (base: {total_value:,}, bonus: {total_bonus:,})."
                
        if event_name == 'SellSuit':
            suit_event = cast(Dict[str, Any], content)
            suit_name = suit_event.get('Name_Localised', suit_event.get('Name', 'unknown suit'))
            price = suit_event.get('Price', 0)
            return f"{self.commander_name} has sold their {suit_name} for {price:,} credits."
            
        if event_name == 'SellWeapon':
            weapon_event = cast(Dict[str, Any], content)
            weapon_name = weapon_event.get('Name_Localised', weapon_event.get('Name', 'unknown weapon'))
            price = weapon_event.get('Price', 0)
            return f"{self.commander_name} has sold their {weapon_name} for {price:,} credits."
            
        if event_name == 'ShipLocker':
            return None
            
        if event_name == 'SuitLoadout':
            loadout_event = cast(Dict[str, Any], content)
            suit_name = loadout_event.get('SuitName_Localised', loadout_event.get('SuitName', 'unknown suit'))
            loadout_name = loadout_event.get('LoadoutName', 'loadout')
            return f"{self.commander_name} is using the '{loadout_name}' loadout for their {suit_name}."
            
        if event_name == 'SwitchSuitLoadout':
            loadout_event = cast(Dict[str, Any], content)
            suit_name = loadout_event.get('SuitName_Localised', loadout_event.get('SuitName', 'unknown suit'))
            loadout_name = loadout_event.get('LoadoutName', 'loadout')
            return f"{self.commander_name} has switched to the '{loadout_name}' loadout for their {suit_name}."
            
        if event_name == 'TransferMicroResources':
            transfer_event = cast(Dict[str, Any], content)
            transfers = transfer_event.get('Transfers', [])
            
            if len(transfers) == 1:
                item = transfers[0]
                item_name = item.get('Name_Localised', item.get('Name', 'unknown item'))
                count = item.get('Count', 0)
                direction = item.get('Direction', '')
                
                if direction == 'ToBackpack':
                    return f"{self.commander_name} has transferred {count} units of {item_name} from their ship locker to their backpack."
                else:
                    return f"{self.commander_name} has transferred {count} units of {item_name} from their backpack to their ship locker."
            else:
                to_backpack = any(t.get('Direction') == 'ToBackpack' for t in transfers)
                if to_backpack:
                    return f"{self.commander_name} has transferred multiple items from their ship locker to their backpack."
                else:
                    return f"{self.commander_name} has transferred multiple items from their backpack to their ship locker."
        
        if event_name == 'TradeMicroResources':
            trade_event = cast(Dict[str, Any], content)
            offered = trade_event.get('Offered', [])
            received = trade_event.get('Received_Localised', trade_event.get('Received', 'unknown resource'))
            count_received = trade_event.get('Count', 0)
            
            if len(offered) == 1:
                offered_name = offered[0].get('Name_Localised', offered[0].get('Name', 'unknown item'))
                offered_count = offered[0].get('Count', 0)
                return f"{self.commander_name} has traded {offered_count} units of {offered_name} for {count_received} units of {received}."
            else:
                offered_names = [o.get('Name_Localised', o.get('Name', 'unknown item')) for o in offered]
                return f"{self.commander_name} has traded multiple resources ({', '.join(offered_names)}) for {count_received} units of {received}."
        
        if event_name == 'UpgradeSuit':
            upgrade_event = cast(Dict[str, Any], content)
            suit_name = upgrade_event.get('Name_Localised', upgrade_event.get('Name', 'unknown suit'))
            class_level = upgrade_event.get('Class', 0)
            cost = upgrade_event.get('Cost', 0)
            resources = upgrade_event.get('Resources', [])
            resource_names = [r.get('Name_Localised', r.get('Name', 'unknown material')) for r in resources]
            
            if resource_names:
                material_info = f" using {', '.join(resource_names)}"
            else:
                material_info = ""
                
            return f"{self.commander_name} has upgraded their {suit_name} to class {class_level} for {cost:,} credits{material_info}."
        
        if event_name == 'UpgradeWeapon':
            upgrade_event = cast(Dict[str, Any], content)
            weapon_name = upgrade_event.get('Name_Localised', upgrade_event.get('Name', 'unknown weapon'))
            class_level = upgrade_event.get('Class', 0)
            cost = upgrade_event.get('Cost', 0)
            resources = upgrade_event.get('Resources', [])
            resource_names = [r.get('Name_Localised', r.get('Name', 'unknown material')) for r in resources]
            
            if resource_names:
                material_info = f" using {', '.join(resource_names)}"
            else:
                material_info = ""
                
            return f"{self.commander_name} has upgraded their {weapon_name} to class {class_level} for {cost:,} credits{material_info}."
        
        if event_name == 'UseConsumable':
            use_event = cast(Dict[str, Any], content)
            item_name = use_event.get('Name_Localised', use_event.get('Name', 'unknown consumable'))
            return f"{self.commander_name} has used a {item_name}."

        # Adding handlers for "Other Events" from the Journal documentation
        if event_name == 'AfmuRepairs':
            afmu_event = cast(Dict[str, Any], content)
            module = afmu_event.get('Module_Localised', afmu_event.get('Module', 'a module'))
            fully_repaired = "fully" if afmu_event.get('FullyRepaired') else "partially"
            health = afmu_event.get('Health', 0) * 100
            return f"{self.commander_name} has {fully_repaired} repaired {module} to {health:.1f}% health using the AFMU."

        if event_name == 'ApproachSettlement':
            approach_event = cast(Dict[str, Any], content)
            name = approach_event.get('Name', 'a settlement')
            body_name = approach_event.get('BodyName', '')
            body_details = f" on {body_name}" if body_name else ""
            return f"{self.commander_name} is approaching {name} settlement{body_details}."

        if event_name == 'ChangeCrewRole':
            crew_role_event = cast(Dict[str, Any], content)
            role = crew_role_event.get('Role', 'Unknown')
            telepresence = " via telepresence" if crew_role_event.get('Telepresence') else ""
            return f"{self.commander_name} has switched to {role} crew role{telepresence}."

        if event_name == 'CockpitBreached':
            return f"{self.commander_name}'s ship cockpit has been breached! Emergency oxygen engaged."

        if event_name == 'CommitCrime':
            crime_event = cast(Dict[str, Any], content)
            crime_type = crime_event.get('CrimeType', 'unknown crime')
            faction = crime_event.get('Faction', 'local authorities')

            details = ""
            if crime_event.get('Victim'):
                details += f" against {crime_event.get('Victim')}"

            punishment = ""
            if crime_event.get('Bounty'):
                punishment = f" A bounty of {crime_event.get('Bounty'):,} credits has been issued."
            elif crime_event.get('Fine'):
                punishment = f" A fine of {crime_event.get('Fine'):,} credits has been issued."

            return f"{self.commander_name} has committed a crime: {crime_type}{details} against {faction}.{punishment}"

        # if event_name == 'Continued':
        #     continued_event = cast(Dict[str, Any], content)
        #     part = continued_event.get('Part', '?')
        #     return f"Journal file continued in part {part}."

        if event_name == 'CrewLaunchFighter':
            crew_launch_event = cast(Dict[str, Any], content)
            crew = crew_launch_event.get('Crew', 'A crew member')
            telepresence = " via telepresence" if crew_launch_event.get('Telepresence') else ""
            return f"{crew} has launched a fighter from {self.commander_name}'s ship{telepresence}."

        if event_name == 'DatalinkScan':
            datalink_event = cast(Dict[str, Any], content)
            message = datalink_event.get('Message', 'No message received')
            return f"{self.commander_name} has scanned a datalink and received: \"{message}\""

        if event_name == 'DatalinkVoucher':
            voucher_event = cast(Dict[str, Any], content)
            reward = voucher_event.get('Reward', 0)
            victim = voucher_event.get('VictimFaction', 'unknown faction')
            payee = voucher_event.get('PayeeFaction', 'unknown faction')
            return f"{self.commander_name} has received a datalink voucher worth {reward:,} credits from {payee} for data about {victim}."

        if event_name == 'DataScanned':
            data_scan_event = cast(Dict[str, Any], content)
            scan_type = data_scan_event.get('Type', 'unknown data')
            return f"{self.commander_name} has scanned a {scan_type}."

        if event_name == 'DockFighter':
            return f"{self.commander_name} has docked their fighter with the mothership."

        if event_name == 'DockSRV':
            srv_event = cast(Dict[str, Any], content)
            srv_type = srv_event.get('SRVType_Localised')
            return f"{self.commander_name} has docked their {srv_type} SRV with the ship."

        if event_name == 'EndCrewSession':
            end_crew_event = cast(Dict[str, Any], content)
            reason = ""
            if end_crew_event.get('OnCrime'):
                reason = " due to criminal activity"
            telepresence = " telepresence" if end_crew_event.get('Telepresence') else ""
            return f"{self.commander_name} has ended the{telepresence} multicrew session{reason}."

        if event_name == 'FighterRebuilt':
            rebuild_event = cast(Dict[str, Any], content)
            loadout = rebuild_event.get('Loadout', 'a fighter')
            return f"{self.commander_name}'s {loadout} fighter has been rebuilt in the hangar."

        if event_name == 'FuelScoop':
            fuel_event = cast(Dict[str, Any], content)
            scooped = fuel_event.get('Scooped', 0)
            total = fuel_event.get('Total', 0)
            return f"{self.commander_name} has scooped {scooped:.2f} tons of fuel. Tank now contains {total:.2f} tons."

        if event_name == 'JetConeBoost':
            boost_event = cast(Dict[str, Any], content)
            boost = boost_event.get('BoostValue', 0)
            return f"{self.commander_name} has received a {boost:.1f}x FSD boost from a jet cone."

        if event_name == 'JetConeDamage':
            damage_event = cast(Dict[str, Any], content)
            module = damage_event.get('Module', 'a module')
            return f"{self.commander_name}'s ship has suffered damage to {module} while flying through a jet cone."

        if event_name == 'LaunchDrone':
            drone_event = cast(Dict[str, Any], content)
            drone_type = drone_event.get('Type', 'unknown drone')
            type_map = {
                'Prospector': 'a prospector drone',
                'Collection': 'a collector drone',
                'Hatchbreaker': 'a hatchbreaker drone',
                'Recon': 'a recon limpet',
                'Research': 'a research limpet',
                'Decontamination': 'a decontamination limpet',
                'Repair': 'a repair limpet',
                'Fuel': 'a fuel transfer limpet'
            }
            drone_name = type_map.get(drone_type, f"a {drone_type} drone")
            return f"{self.commander_name} has launched {drone_name}."

        if event_name == 'LaunchFighter':
            fighter_event = cast(Dict[str, Any], content)
            return f"{self.commander_name if fighter_event.get('PlayerControlled') else 'An NPC crew'} has launched in a fighter."

        if event_name == 'LaunchSRV':
            srv_event = cast(Dict[str, Any], content)
            srv_type = srv_event.get('SRVType_Localised')
            return f"{self.commander_name} has launched their {srv_type} SRV."

        if event_name == 'ModuleInfo':
            return f"{self.commander_name} has viewed their module information."

        if event_name == 'Music':
            return None

        if event_name == 'NpcCrewPaidWage':
            wage_event = cast(Dict[str, Any], content)
            name = wage_event.get('NpcCrewName', 'An NPC crew member')
            amount = wage_event.get('Amount', 0)
            if amount == 0:
                return None
            return f"{self.commander_name} has paid {name} a wage of {amount:,} credits."

        if event_name == 'NpcCrewRank':
            rank_event = cast(Dict[str, Any], content)
            name = rank_event.get('NpcCrewName', 'An NPC crew member')
            rank = rank_event.get('RankCombat', 0)
            return f"{self.commander_name}'s crew member {name} has reached combat rank {rank}."

        if event_name == 'ProspectedAsteroid':
            prospect_event = cast(Dict[str, Any], content)
            content_level = prospect_event.get('Content', 'Unknown')
            remaining = prospect_event.get('Remaining', 100)

            materials_info = ""
            if prospect_event.get('Materials'):
                materials = []
                for material in prospect_event.get('Materials', []):
                    name = material.get('Name_Localised', material.get('Name', 'unknown material'))
                    proportion = material.get('Proportion', 0)
                    materials.append(f"{name} ({proportion:.1f}%)")
                materials_info = f" Contains: {', '.join(materials)}."

            motherlode = ""
            if prospect_event.get('MotherlodeMaterial'):
                motherlode = f" This is a motherlode asteroid with {prospect_event.get('MotherlodeMaterial')}!"

            return f"{self.commander_name} has prospected an asteroid with {content_level} mineral content. {remaining}% remaining.{materials_info}{motherlode}"

        if event_name == 'RebootRepair':
            repair_event = cast(Dict[str, Any], content)
            modules = repair_event.get('Modules', [])
            if modules:
                repaired = ", ".join(modules)
                return f"{self.commander_name} has performed an emergency reboot/repair. Repaired modules: {repaired}."
            else:
                return f"{self.commander_name} has performed an emergency reboot/repair."
                
        if event_name == 'RepairDrone':
            repair_drone_event = cast(Dict[str, Any], content)
            repairs = []
            if repair_drone_event.get('HullRepaired'):
                repairs.append(f"hull: {repair_drone_event.get('HullRepaired')}")
            if repair_drone_event.get('CockpitRepaired'):
                repairs.append(f"cockpit: {repair_drone_event.get('CockpitRepaired')}")
            if repair_drone_event.get('CorrosionRepaired'):
                repairs.append(f"corrosion: {repair_drone_event.get('CorrosionRepaired')}")
                
            if repairs:
                repair_details = ", ".join(repairs)
                return f"{self.commander_name}'s ship has been repaired by a repair drone. Repairs: {repair_details}."
            else:
                return f"{self.commander_name}'s ship has been repaired by a repair drone."
                
        if event_name == 'ReservoirReplenished':
            return None
            
        if event_name == 'Resurrect':
            resurrect_event = cast(Dict[str, Any], content)
            option = resurrect_event.get('Option', 'unknown')
            cost = resurrect_event.get('Cost', 0)
            bankrupt = " and declared bankruptcy" if resurrect_event.get('Bankrupt') else ""
            return f"{self.commander_name} has been resurrected (option: {option}) for {cost:,} credits{bankrupt}."
            
        if event_name == 'Scanned':
            scan_event = cast(Dict[str, Any], content)
            scan_type = scan_event.get('ScanType', 'Unknown')
            return f"{self.commander_name}'s ship has been scanned for {scan_type}."
            
        if event_name == 'SelfDestruct':
            return f"{self.commander_name} has initiated self-destruct sequence."
            
        if event_name == 'SendText':
            send_text_event = cast(SendTextEvent, content)
            return f'{self.commander_name} sent a message to {send_text_event.get("To")}: "{send_text_event.get("Message")}"'
            
        if event_name == 'Shutdown':
            return f"{self.commander_name} is shutting down the game."
            
        if event_name == 'Synthesis':
            synthesis_event = cast(Dict[str, Any], content)
            blueprint = synthesis_event.get('Name', 'unknown synthesis')
            
            materials_info = ""
            if synthesis_event.get('Materials'):
                materials = []
                for material in synthesis_event.get('Materials', []):
                    name = material.get('Name_Localised', material.get('Name', 'unknown material'))
                    count = material.get('Count', 0)
                    materials.append(f"{name} ({count})")
                materials_info = f" using {', '.join(materials)}"
            
            return f"{self.commander_name} has synthesized {blueprint}{materials_info}."
            
        if event_name == 'SystemsShutdown':
            return f"{self.commander_name}'s ship systems have shut down unexpectedly."
            
        if event_name == 'USSDrop':
            uss_event = cast(Dict[str, Any], content)
            uss_type = uss_event.get('USSType', 'Unknown')
            threat = uss_event.get('USSThreat', 0)
            
            threat_info = ""
            if threat > 0:
                threat_info = f" (Threat level: {threat})"
                
            return f"{self.commander_name} has dropped into an Unidentified Signal Source: {uss_type}{threat_info}."
            
        if event_name == 'VehicleSwitch':
            vehicle_event = cast(Dict[str, Any], content)
            to_vehicle = vehicle_event.get('To', 'Unknown')
            
            if to_vehicle == 'Mothership':
                return f"{self.commander_name} has switched control back to their main ship."
            elif to_vehicle == 'Fighter':
                return f"{self.commander_name} has switched control to their fighter."
            else:
                return f"{self.commander_name} has switched control to: {to_vehicle}."
                
        if event_name == 'WingAdd':
            wing_add_event = cast(WingAddEvent, content)
            return f"{wing_add_event.get('Name')} has joined {self.commander_name}'s wing."
            
        if event_name == 'WingInvite':
            wing_invite_event = cast(Dict[str, Any], content)
            name = wing_invite_event.get('Name', 'Another commander')
            return f"{self.commander_name} has been invited to join {name}'s wing."
            
        if event_name == 'WingJoin':
            wing_join_event = cast(WingJoinEvent, content)
            return f"{self.commander_name} has joined a wing."
            
        if event_name == 'WingLeave':
            wing_leave_event = cast(WingLeaveEvent, content)
            return f"{self.commander_name} has left their wing."

        if event_name == 'Cargo':
            return None
        if event_name == 'CargoTransfer':
            cargo_transfer_event = cast(Dict[str, Any], content)
            transfers = cargo_transfer_event.get('Transfers', [])
            
            if len(transfers) == 0:
                return f"{self.commander_name} has transferred cargo."
                
            if len(transfers) == 1:
                transfer = transfers[0]
                item_type = transfer.get('Type_Localised', transfer.get('Type', 'unknown item'))
                count = transfer.get('Count', 0)
                direction = transfer.get('Direction', '')
                
                if direction == 'tocarrier':
                    return f"{self.commander_name} has transferred {count} units of {item_type} to their fleet carrier."
                elif direction == 'toship':
                    return f"{self.commander_name} has transferred {count} units of {item_type} to their ship."
                elif direction == 'tosrv':
                    return f"{self.commander_name} has transferred {count} units of {item_type} to their SRV."
                elif direction == 'fromcarrier':
                    return f"{self.commander_name} has transferred {count} units of {item_type} from their fleet carrier."
                else:
                    return f"{self.commander_name} has transferred {count} units of {item_type}."
            else:
                to_carrier = any(t.get('Direction') == 'tocarrier' for t in transfers)
                to_ship = any(t.get('Direction') == 'toship' for t in transfers)
                to_srv = any(t.get('Direction') == 'tosrv' for t in transfers)
                
                if to_carrier:
                    return f"{self.commander_name} has transferred multiple cargo items to their fleet carrier."
                elif to_ship:
                    return f"{self.commander_name} has transferred multiple cargo items to their ship."
                elif to_srv:
                    return f"{self.commander_name} has transferred multiple cargo items to their SRV."
                else:
                    return f"{self.commander_name} has transferred multiple cargo items."
                    
        if event_name == 'SupercruiseDestinationDrop':
            supercruise_destination_drop_event = cast(SupercruiseDestinationDropEvent, content)
            threat = ""
            if supercruise_destination_drop_event.get('Threat') is not None:
                threat_level = int(supercruise_destination_drop_event.get('Threat', 0))
                if threat_level > 2:
                    threat = f" WARNING: Threat level {threat_level}!"
                elif threat_level > 0:
                    threat = f" (Threat level: {threat_level})"
            
            destination = supercruise_destination_drop_event.get('Type_Localised', supercruise_destination_drop_event.get('Type'))
            return f"{self.commander_name} is dropping from supercruise at {destination}{threat}"

        if event_name == 'SquadronStartup':
            return None

        if event_name == 'EscapeInterdiction':
            escape_event = cast(Dict[str, Any], content)
            interdictor = escape_event.get('Interdictor', 'an unknown ship')
            is_player = escape_event.get('IsPlayer', False)
            is_thargoid = escape_event.get('IsThargoid', False)
            
            if is_thargoid:
                return f"{self.commander_name} escaped a thargoid's attempt to pull them out of supercruise."
            elif is_player:
                return f"{self.commander_name} escaped Commander {interdictor}'s attempt to pull them out of supercruise."
            else:
                return f"{self.commander_name} escaped an attempt by {interdictor} to pull them out of supercruise."
            
        if event_name == 'FactionKillBond':
            faction_bond_event = cast(Dict[str, Any], content)
            reward = faction_bond_event.get('Reward', 0)
            awarding_faction = faction_bond_event.get('AwardingFaction', 'a faction')
            victim_faction = faction_bond_event.get('VictimFaction', 'enemy')
            return f"{self.commander_name} has received a {reward:,} credit combat bond for killing a {victim_faction} ship on behalf of {awarding_faction}."
            
        if event_name == 'PVPKill':
            pvp_kill_event = cast(Dict[str, Any], content)
            victim = pvp_kill_event.get('Victim', 'another commander')
            combat_rank = pvp_kill_event.get('CombatRank', -1)
            rank_names = ["Harmless", "Mostly Harmless", "Novice", "Competent", "Expert", "Master", "Dangerous", "Deadly", "Elite"]
            rank_text = f" (Combat Rank: {rank_names[combat_rank]})" if 0 <= combat_rank < len(rank_names) else ""
            return f"{self.commander_name} has defeated Commander {victim}{rank_text} in combat."

        # if event_name == 'Statistics':
        #     return f"{self.commander_name}'s game statistics have been updated."

        if event_name == 'ShipTargeted':
            ship_targeted_event = cast(ShipTargetedEvent, content)
            if ship_targeted_event.get('TargetLocked'):
                pilot_name = ship_targeted_event.get('PilotName', '')
                ship_name = ship_targeted_event.get('Ship_Localised', ship_targeted_event.get('Ship', 'ship'))
                legal_status = ship_targeted_event.get('LegalStatus', '')
                commander_name = pilot_name.partition('$cmdr_decorate:#name=')[2].partition(';')[0]
                local_commander_name = get_state_dict(projected_states, 'Commander').get('Name', '') if projected_states else ''
                is_own_ship = bool(commander_name) and commander_name.casefold() == local_commander_name.casefold()
                target_description = None
                if pilot_name.startswith('$RolePanel2_unmanned;') and commander_name:
                    target_description = (
                        f"your unmanned main ship, {ship_name}"
                        if is_own_ship else f"{legal_status} unmanned {ship_name} belonging to CMDR {commander_name}"
                    )
                elif pilot_name.startswith('$RolePanel2_crew;') and commander_name:
                    target_description = (
                        f"your main ship, {ship_name}, steered by your NPC crew"
                        if is_own_ship else f"{legal_status} {ship_name} steered by CMDR {commander_name}'s NPC crew"
                    )
                if target_description:
                    if ship_targeted_event.get('Subsystem_Localised'):
                        if is_own_ship and pilot_name.startswith('$RolePanel2_unmanned;'):
                            return f"Weapons now targeting your unmanned main ship's {ship_targeted_event.get('Subsystem_Localised')}"
                        if is_own_ship:
                            return f"Weapons now targeting your main ship's {ship_targeted_event.get('Subsystem_Localised')}, operated by your NPC crew"
                        return f"Weapons now targeting {target_description}'s {ship_targeted_event.get('Subsystem_Localised')}"
                    return f"Sensors and weapons locked on to {target_description}"
                if ship_targeted_event.get('Subsystem_Localised'):
                    return f"Weapons now targeting {legal_status} pilot {ship_targeted_event.get('PilotName_Localised')}'s {ship_targeted_event.get('Subsystem_Localised')}"
                if ship_targeted_event.get('PilotName_Localised'):
                    return f"Sensors and weapons locked on to {legal_status} pilot {ship_targeted_event.get('PilotName_Localised')}'s {ship_targeted_event.get('Ship','ship').capitalize()}"
                else:
                    return f"Sensors and weapons locked on to the {ship_targeted_event.get('Ship','ship').capitalize()}"
            else:
                return f"Weapons' target lock lost."

        if event_name == 'UnderAttack':
            under_attack_event = cast(UnderAttackEvent, content)
            if under_attack_event.get('Target') == 'You':
                return f"{self.commander_name} is under attack."
            else:
                return f"{self.commander_name}'s {under_attack_event.get('Target')} is under attack."

        if event_name == 'Bounty':
            bounty_event = cast(BountyEvent, content)
            rewards_text = ""
            if bounty_event.get('Rewards'):
                rewards = []
                for reward in bounty_event.get('Rewards', []):
                    rewards.append(f"{reward.get('Reward'):,} credits from {reward.get('Faction')}")
                rewards_text = f" ({', '.join(rewards)})"
            target = bounty_event.get('Target_Localised', bounty_event.get('Target', 'target'))
            return f"{self.commander_name} has collected a {bounty_event.get('TotalReward'):,} credit bounty for eliminating {target}{rewards_text}."

        if event_name == 'CapShipBond':
            cap_ship_bond_event = cast(Dict[str, Any], content)
            reward = cap_ship_bond_event.get('Reward', 0)
            victim_faction = cap_ship_bond_event.get('VictimFaction', 'enemy')
            awarding_faction = cap_ship_bond_event.get('AwardingFaction', 'allied')
            return f"{self.commander_name} has received a {reward:,} credit capital ship combat bond from {awarding_faction} for combat against {victim_faction}."

        if event_name == 'CargoDepot':
            cargo_depot_event = cast(Dict[str, Any], content)
            mission_id = cargo_depot_event.get('MissionID', 0)
            operation = cargo_depot_event.get('UpdateType', 'unknown')
            commodity = cargo_depot_event.get('CargoType', 'cargo')
            count = cargo_depot_event.get('Count', 0)
            total = cargo_depot_event.get('TotalCount', 0)
            return f"{self.commander_name} has {operation} {count} units of {commodity} for mission {mission_id} (Total: {total})."

        if event_name == 'CommunityGoal':
            return None

        if event_name == 'CrimeVictim':
            # @ToDo: Filter only if offender isn't commander
            # crime_victim_event = cast(Dict[str, Any], content)
            # offender = crime_victim_event.get('Offender', 'Unknown perpetrator')
            # crime_type = crime_victim_event.get('CrimeType', 'unknown crime')
            # return f"{self.commander_name} has been the victim of {crime_type} by {offender}."
            return None

        if event_name == 'Died':
            died_event = cast(DiedEvent, content)
            killers = died_event.get('Killers', [])
            if killers:
                killer_descriptions = ', '.join(
                    f"{killer.get('Name', 'unknown killer')} ({killer.get('Ship', 'unknown ship')}, {killer.get('Rank', 'unknown rank')})"
                    for killer in killers
                )
                return f"{self.commander_name} has been killed by a wing: {killer_descriptions}."
            if died_event.get('KillerName'):
                return f"{self.commander_name} has been killed by {died_event.get('KillerName')} ({died_event.get('KillerShip', 'unknown ship')}, {died_event.get('KillerRank', 'unknown rank')})."
            return f"{self.commander_name} has been killed."

        if event_name == 'DockingCancelled':
            docking_cancelled_event = cast(DockingCancelledEvent, content)
            return f"{self.commander_name} has cancelled the docking request at {docking_cancelled_event.get('StationName')}."

        if event_name == 'EngineerContribution':
            return None

        if event_name == 'EngineerLegacyConvert':
            return None

        if event_name == 'FetchRemoteModule':
            fetch_module_event = cast(Dict[str, Any], content)
            module = fetch_module_event.get('StoredItem_Localised', fetch_module_event.get('StoredItem', 'a module'))
            cost = fetch_module_event.get('TransferCost', 0)
            time = fetch_module_event.get('TransferTime', 0)
            if time > 0:
                return f"{self.commander_name} has requested transfer of {module} for {cost:,} credits, arriving in {time} seconds."
            return f"{self.commander_name} has requested immediate transfer of {module} for {cost:,} credits."

        if event_name == 'FighterDestroyed':
            return f"{self.commander_name}'s fighter has been destroyed."

        if event_name == 'HeatDamage':
            return f"{self.commander_name}'s ship is taking heat damage!"

        if event_name == 'HeatWarning':
            return f"{self.commander_name}'s ship is overheating!"

        if event_name == 'HullDamage':
            hull_damage_event = cast(HullDamageEvent, content)
            health = self.format_hull_health(hull_damage_event.get('Health'))
            vehicle = "fighter" if hull_damage_event.get('Fighter') else "ship"
            return f"{self.commander_name}'s {vehicle} hull integrity is {health}."

        if event_name == 'Interdicted':
            interdicted_event = cast(InterdictedEvent, content)
            if interdicted_event.get('IsThargoid'):
                interdictor = "a thargoid"
            elif interdicted_event.get('Interdictor'):
                interdictor = interdicted_event.get('Interdictor_Localised', interdicted_event.get('Interdictor'))
            else:
                interdictor = "an unknown ship"
            
            if interdicted_event.get('Submitted'):
                return f"{self.commander_name} submitted when {interdictor} tried to pull them out of supercruise."
            return f"{self.commander_name} was pulled out of supercruise by {interdictor}."

        if event_name == 'Interdiction':
            interdiction_event = cast(Dict[str, Any], content)
            target = interdiction_event.get('Target', 'unknown ship')
            success = interdiction_event.get('Success', False)
            if success:
                return f"{self.commander_name} successfully pulled {target} out of supercruise."
            return f"{self.commander_name} failed to pull {target} out of supercruise."

        if event_name == 'MassModuleStore':
            mass_store_event = cast(Dict[str, Any], content)
            ship = mass_store_event.get('Ship', 'current ship')
            items = mass_store_event.get('Items', [])
            count = len(items)
            return f"{self.commander_name} has stored {count} modules from their {ship}."

        if event_name == 'ModuleSellRemote':
            sell_remote_event = cast(Dict[str, Any], content)
            module = sell_remote_event.get('SellItem_Localised', sell_remote_event.get('SellItem', 'a module'))
            price = sell_remote_event.get('SellPrice', 0)
            return f"{self.commander_name} has sold {module} from storage for {price:,} credits."

        if event_name == 'Outfitting':
            outfitting_event = cast(OutfittingEvent, content)
            return f"{self.commander_name} is accessing outfitting services at {outfitting_event.get('StationName')} in {outfitting_event.get('StarSystem')}."

        if event_name == 'ScientificResearch':
            research_event = cast(Dict[str, Any], content)
            name = research_event.get('Name', 'unknown')
            category = research_event.get('Category', 'unknown category')
            count = research_event.get('Count', 0)
            return f"{self.commander_name} has contributed {count} {name} for scientific research in {category}."

        if event_name == 'ShieldState':
            shield_event = cast(Dict[str, Any], content)
            state = "online" if shield_event.get('ShieldsUp') else "offline"
            return f"{self.commander_name}'s shields are {state}."

        if event_name == 'ShipyardNew':
            new_ship_event = cast(Dict[str, Any], content)
            ship_type = new_ship_event.get('ShipType_Localised', new_ship_event.get('ShipType', 'a new ship'))
            return f"{self.commander_name} has purchased {ship_type}."

        if event_name == 'SRVDestroyed':
            srv_event = cast(SRVDestroyedEvent, content)
            srv_type = srv_event.get('SRVType_Localised', srv_event.get('SRVType', 'SRV'))
            return f"{self.commander_name}'s {srv_type} has been destroyed."

        if event_name == 'Statistics':
            return None

        if event_name == 'WeaponSelected':
            weapon_event = cast(Dict[str, Any], content)
            weapon = weapon_event.get('Weapon_Localised', weapon_event.get('Weapon', 'unknown weapon'))
            return f"{self.commander_name} has selected {weapon}."

        if event_name == 'ColonisationSystemClaim':
            claim_event = cast(Dict[str, Any], content)
            system = claim_event.get('StarSystem', '')
            return f"{self.commander_name} has claimed a system {system}."

        if event_name == 'ColonisationSystemClaimRelease':
            claim_event = cast(Dict[str, Any], content)
            system = claim_event.get('StarSystem', '')
            return f"{self.commander_name}'s claim on system {system} has been canceled."

        # Synthetic Events
        if event_name == 'ScanOrganicTooClose':
            return f"{self.commander_name} is now too close to take another sample. Distance must be increased."
        if event_name == 'ScanOrganicFarEnough':
            return f"{self.commander_name} is now far enough away to take another sample."
        if event_name == 'ScanOrganicFirst':
            scan_event = cast(Dict[str, Any], content)
            new_distance = scan_event.get('NewSampleDistance', 'unknown')
            return f"{self.commander_name} took the first of three biological samples. New sample distance acquired: {new_distance}."
        if event_name == 'ScanOrganicSecond':
            return f"{self.commander_name} took the second of three biological samples."
        if event_name == 'ScanOrganicThird':
            return f"{self.commander_name} took the third and final biological sample."
        if event_name == 'NoScoopableStars':
            return f"{self.commander_name}'s fuel is insufficient to reach the destination and there are not enough scoopable stars on the route. Alternative route required."
        if event_name == 'HGECandidateFound':
            hge_event = cast(Dict[str, Any], content or {})
            star_system = hge_event.get('StarSystem', 'this system')
            materials = hge_event.get('HGECandidateMaterials', [])

            if not isinstance(materials, list):
                materials = []

            if materials:
                material_text = ', '.join(str(m) for m in materials)
                return f"{self.commander_name} has entered HGE candidate system {star_system}. Potential high-grade materials available: {material_text}."

            return f"{self.commander_name} has entered HGE candidate system {star_system}."
        if event_name == 'HighValueLandmarksBody':
            hvl_event = cast(Dict[str, Any], content or {})
            star_system = hvl_event.get('StarSystem', 'this system')
            body_name = hvl_event.get('BodyName', 'Unknown body')
            value = hvl_event.get('Value', 0)
            total_value = hvl_event.get('TotalValue', 0)
            try:
                value_fmt = f"{int(value):,}" if isinstance(value, (int, float)) else str(value)
                total_fmt = f"{int(total_value):,}" if isinstance(total_value, (int, float)) else str(total_value)
            except (TypeError, ValueError):
                value_fmt, total_fmt = str(value), str(total_value)
            return (
                f"{self.commander_name} is in system {star_system}. "
                f"Body {body_name} has high-value landmarks: max single value {value_fmt} credits, total value {total_fmt} credits."
            )
        if event_name == 'RememberLimpets':
            return f"{self.commander_name} has cargo capacity available to buy limpets. Remember to buy more."
        if event_name == 'BountyScanned':
            bounty_value = (content or {}).get('Bounty')
            if isinstance(bounty_value, (int, float)):
                return f"{self.commander_name} has scanned a wanted ship with a bounty of {int(bounty_value):,} credits."
            return f"{self.commander_name} has scanned a wanted ship with a bounty."
        if event_name == 'CombatEntered':
            return f"{self.commander_name} is now in combat."
        if event_name == 'CombatExited':
            return f"{self.commander_name} is no longer in combat."
        if event_name == 'QuestEvent':
            action = content.get('action')
            if action in ('play_sound', 'npc_message'):
                return None
            quest_title = content.get('quest_title') or content.get('quest_id') or 'Unknown quest'
            if action == 'advance_stage':
                stage_name = content.get('stage_name') or content.get('stage_id') or 'unknown stage'
                stage_description = content.get('stage_description')
                stage_instructions = content.get('stage_instructions')
                details = []
                if stage_description:
                    details.append(stage_description)
                if stage_instructions:
                    details.append(f"Instructions: {stage_instructions}")
                detail_text = f" - {' '.join(details)}" if details else ""
                return f"Quest updated: {quest_title} advanced to stage {stage_name}{detail_text}"
            if action == 'set_active':
                active = content.get('active')
                state = 'activated' if active else 'deactivated'
                return f"Quest {state}: {quest_title}."
            return f"Quest update: {quest_title}."
        if event_name == 'FirstPlayerSystemDiscovered':
            return f"{self.commander_name} has a new system discovered."
        if event_name == 'FSSBiologicalSignals':
            body_name = (content or {}).get('BodyName') or 'unknown body'
            count = (content or {}).get('Count', 0)
            return f"{self.commander_name} found {count} biological signal(s) on {body_name}."
        if event_name == 'FetchRemoteModuleCompleted':
            module_event = cast(Dict[str, Any], content or {})
            module_name = module_event.get('ModuleName') or 'module'
            station = module_event.get('StationName') or 'a station'
            system = module_event.get('StarSystem') or 'a system'
            return f"{self.commander_name}'s module {module_name} has arrived at {station} in {system}."
        if event_name == 'CarrierJumpWarning':
            carrier_event = cast(Dict[str, Any], content or {})
            carrier_type = carrier_event.get('CarrierType') or 'carrier'
            system = carrier_event.get('SystemName') or 'a system'
            departure_time = carrier_event.get('DepartureTime') or 'soon'
            return f"{self.commander_name}'s {carrier_type} will jump to {system} in about 10 minutes (departure {departure_time})."
        if event_name == 'CarrierJumpArrived':
            carrier_event = cast(Dict[str, Any], content or {})
            carrier_type = carrier_event.get('CarrierType') or 'carrier'
            system = carrier_event.get('SystemName') or 'a system'
            return f"{self.commander_name}'s {carrier_type} has arrived in {system}."
        if event_name == 'CarrierJumpCooldownComplete':
            carrier_event = cast(Dict[str, Any], content or {})
            carrier_type = carrier_event.get('CarrierType') or 'carrier'
            return f"{self.commander_name}'s {carrier_type} is ready to jump again."
        if event_name == 'ShipyardTransferCompleted':
            ship_event = cast(Dict[str, Any], content or {})
            ship_name = ship_event.get('ShipName') or ship_event.get('ShipType') or 'ship'
            station = ship_event.get('StationName') or 'a station'
            system = ship_event.get('StarSystem') or 'a system'
            return f"{self.commander_name}'s ship {ship_name} has arrived at {station} in {system}."
        # if event_name == 'ExternalDiscordNotification':
        #     twitch_event = cast(Dict[str, Any], content)
        #     return f"Twitch Alert! {twitch_event.get('text','')}",
        # "SpanshTradePlanner": "The Spansh API has suggested a Trade Planner route for Commander {commanderName}.",
        # "SpanshNeutronPlotter": "The Spansh API has suggested a Neutron Plotter router for Commander {commanderName}.",
        # "SpanshRoadToRiches": "The Spansh API has suggested a Road-to-Riches route for Commander {commanderName}.",
        # if event_name == 'ExternalTwitchMessage':
        #     twitch_event = cast(Dict[str, Any], content)
        #     return f"Message received from {twitch_event.get('username','')} on Twitch Chat: {twitch_event.get('text','')}"
        # if event_name == 'ExternalTwitchNotification':
        #     twitch_event = cast(Dict[str, Any], content)
        #     return f"{self.commander_name} has received a Discord notification."
        if event_name == 'Idle':
            return f"Your conversation with {self.commander_name} hasgone silent for a while. Get their attention by making a joke fitting to the current situation or self-reflecting on the recent past.",

        if event_name == "InDockingRange":
            return f"{self.commander_name}'s ship is now close enough to the station to make a docking request."

        if event_name == "VoiceDamaged":
            return f"{self.commander_name}'s voice module has been damaged; your speech output is distorted."

        if event_name == "VoiceRepaired":
            return f"{self.commander_name}'s voice module has been repaired; damage-related speech distortion has cleared."

        if event_name == "DockingComputerDocking":
            return f"{self.commander_name}'s ship has initiated automated docking computer"

        if event_name == "DockingComputerUndocking":
            # we know it's a station as we only trigger undocking event if we are inside a station
            return f"{self.commander_name}'s ship has initiated automated docking computer, we are leaving the station"

        if event_name == "DockingComputerDeactivated":
            return f"{self.commander_name}'s ship has deactivated the docking computer"

        if event_name == "Market":
            return None

        log('debug', f'fallback for event', event_name, content)

        return f"Event: {event_name}\n{yaml.dump(content)}"

    def get_status_event_template(self, event: StatusEvent):
        status: Any = event.status
        event_name = status.get('event')

        # System events
        if event_name == 'Status':
            return None
        if event_name == 'LegalStateChanged':
            return f"Legal state is now {status['LegalState']}"
        if event_name == 'WeaponSelected':
            if status['SelectedWeapon'] == '$humanoid_fists_name;':
                return "Handheld equipment has been sheathed"
            return f"Selected weapon {status['SelectedWeapon']}"

        if event_name == "HudSwitchedToCombatMode":
            return "Ship HUD is in combat mode"
        if event_name == "HudSwitchedToAnalysisMode":
            return "Ship HUD is in Analysis mode"
        if event_name == 'LandingGearUp':
            return 'Landing gear has been retracted'
        if event_name == 'LandingGearDown':
            return 'Landing gear has been deployed'
        if event_name == 'FlightAssistOn':
            return 'Flight stabilizer engaged, drift ending'
        if event_name == 'FlightAssistOff':
            return 'Flight stabilizer disengaged, drift starting'
        if event_name == 'HardpointsRetracted':
            return 'Hardpoints retracted'
        if event_name == 'HardpointsDeployed':
            return 'Hardpoints (Weapons/Scanners) deployed and ready'
        if event_name == 'SilentRunningOff':
            return 'Silent running mode deactivated, thermal signature normalized'
        if event_name == 'SilentRunningOn':
            return 'Silent running mode activated, suppressing thermal signature'
        if event_name == 'FuelScoopEnded':
            return 'Fuel collection complete, fuel scoop disengaged'
        if event_name == 'FuelScoopStarted':
            return 'Fuel scoop engaged, collecting stellar material'
        if event_name == 'LightsOff':
            return 'External lighting systems powered down'
        if event_name == 'LightsOn':
            return 'External lighting systems activated'
        if event_name == 'CargoScoopRetracted':
            return 'Cargo scoop retracted, collection systems offline'
        if event_name == 'CargoScoopDeployed':
            return 'Cargo scoop deployed, ready to collect materials'
        if event_name == 'FsdMassLockEscaped':
            return 'Frame Shift Drive mass lock released, hyperspace available'
        if event_name == 'FsdMassLocked':
            return 'Frame Shift Drive mass locked by nearby objects, hyperspace restricted'
        if event_name == 'GlideModeExited':
            return 'Glide mode disengaged, returned to normal flight'
        if event_name == 'GlideModeEntered':
            return 'Entered atmospheric glide mode, maintaining controlled descent'
        if event_name == 'SCOActivated':
            return 'Supercruise Overdrive activated, accelerating beyond normal supercruise speeds'
        if event_name == 'SCODeactivated':
            return 'Supercruise Overdrive deactivated, returning to normal supercruise flight'
        if event_name == 'SCAActivated':
            return 'Supercruise Assist activated and controlling the ship toward its destination'
        if event_name == 'SCADeactivated':
            return 'Supercruise Assist deactivated and no longer controlling the ship'
        if event_name == 'LowFuelWarningCleared':
            return 'Fuel levels restored to acceptable levels'
        if event_name == 'LowFuelWarning':
            return 'Warning: Fuel reserves critically low, refueling recommended'
        if event_name == 'HighGravityWarning':
            return 'Warning: High gravity environment detected, gravity exceeds 2G'
        if event_name == 'FsdCharging':
            return 'Frame Shift Drive charging, preparing for jump'
        #if event_name == "BeingInterdicted":
        #    return f"{self.commander_name} is being pulled out of supercruise."
        if event_name == 'SrvHandbrakeOff':
            return 'SRV handbrake released, free to move'
        if event_name == 'SrvHandbrakeOn':
            return 'SRV handbrake engaged, vehicle secured'
        if event_name == 'SrvTurretViewDisconnected':
            return 'SRV turret view disconnected, returning to normal operation'
        if event_name == 'SrvTurretViewConnected':
            return 'SRV turret view connected, weapon systems accessible'
        if event_name == 'SrvDriveAssistOff':
            return 'SRV drive assist disabled, manual control active'
        if event_name == 'SrvDriveAssistOn':
            return 'SRV drive assist enabled, terrain compensation active'
        if event_name == 'LowOxygenWarningCleared':
            return 'Oxygen levels returned to normal parameters'
        if event_name == 'LowOxygenWarning':
            return 'Warning: Life support oxygen reserves critically low'
        if event_name == 'LowHealthWarningCleared':
            return 'Health stabilized, medical emergency has been averted'
        if event_name == 'LowHealthWarning':
            return 'Warning: Health is critically low, immediate medical attention required'
        if event_name == 'BreathableAtmosphereExited':
            return 'Exited breathable atmosphere, life support systems active'
        if event_name == 'BreathableAtmosphereEntered':
            return 'Entered breathable atmosphere, external oxygen available'
        if event_name == 'OutofDanger':
            return 'No potential danger detected by scanners anymore. All clear.'
        if event_name == 'InDanger':
            return 'Potentially dangerous situation detected by scanners.'
        if event_name == 'NightVisionOff':
            return 'Night vision system deactivated'
        if event_name == 'NightVisionOn':
            return 'Night vision system activated'

        return None

    def event_message(self, event: Union[GameEvent, ProjectedEvent, ExternalEvent, QuestEvent], timeoffset: str, is_important: bool, projected_states: ProjectedStates | None = None):
        message = self.get_event_template(event, projected_states)
        if message:
            return {
                "role": "user",
                "content": f"[{'IMPORTANT ' if is_important else ''}Game Event, {timeoffset}] {message}",
            }

        # Deliberately ignored events
        # log('info', f'ignored event', event)
        return None

    def status_messages(self, event: StatusEvent, timeoffset: str, is_important: bool):
        message = self.get_status_event_template(event)
        if message:
            return {
                "role": "user",
                "content": f"[{'IMPORTANT ' if is_important else ''}Game Event, {timeoffset}] {message}",
            }

        # Deliberately ignored events
        # log('info', f'ignored event', event)
        return None

    @staticmethod
    def conversation_message(event: ConversationEvent) -> dict[str, str]:
        if event.kind == 'assistant' and event.plugin_guid:
            name = (event.character_name or '').strip() or 'Unknown'
            return {"role": "user", "content": f"[Character dialogue] {name} said: {event.content}"}
        return {"role": event.kind, "content": event.content}

    def quest_conversation_message(self, event: QuestEvent):
        action = event.content.get("action") if isinstance(event.content, dict) else None
        if action not in ("npc_message", "play_sound"):
            return None
        actor_name = event.content.get("actor_name") if isinstance(event.content, dict) else None
        transcription = event.content.get("transcription") if isinstance(event.content, dict) else None
        resolved_name = actor_name if isinstance(actor_name, str) and actor_name else "Unknown quest character"
        resolved_text = transcription if isinstance(transcription, str) and transcription else ""
        if action == "play_sound":
            return {
                "role": "user",
                "content": f"[Quest sound] {resolved_name} triggered quest audio: {resolved_text}",
            }
        return {
            "role": "user",
            "content": f"[Quest dialog] {resolved_name} said: {resolved_text}",
        }

    def tool_messages(self, event: ToolEvent):
        responses = []
        for result in event.results:
            responses.append(result)
        responses.append(
            {"role": "assistant", "tool_calls": event.request}
        )
        return responses

    def tool_response_message(self, event: ToolEvent):
        return

    # Helper method to format station data into the desired structure
    def format_stations_data(self, stations_data) -> dict | str | list:
        """Format station data into the desired hierarchy regardless of source"""
        # If it's already a string or None, return as is
        if not stations_data or isinstance(stations_data, str):
            return stations_data or "No station data available"
            
        # Step 1: Process raw station data into a standard format
        station_data = []
        
        # Handle different possible input formats
        if isinstance(stations_data, list) and "stations" not in stations_data:
            # Direct list of stations from projections
            for station in stations_data:
                # Create a standardized station entry
                station_entry = self._create_standard_station_entry(station)
                station_data.append(station_entry)
                
        elif isinstance(stations_data, dict) and "stations" in stations_data:
            # Raw API response format from EDSM
            for station in stations_data["stations"]:
                if station.get("type") == "Fleet Carrier":
                    continue
                    
                # Create a standardized station entry
                station_entry = self._create_standard_station_entry(station, raw_format=True)
                station_data.append(station_entry)
        else:
            # Already processed data or unknown format
            if isinstance(stations_data, (dict, list)):
                return stations_data
            return "Unknown station data format"
            
        # If we have no stations after filtering
        if not station_data:
            return "No stations found in this system"
            
        # Step 2: Group by body and type
        result = {}
        
        # First collect orbit distances by body
        body_orbits = {}
        for station in station_data:
            body = station["body"]
            if body not in body_orbits and isinstance(station["orbit"], (int, float)):
                body_orbits[body] = station["orbit"]
        
        # Then group stations by body and type
        for station in station_data:
            body = station["body"]
            station_type = station["type"]
            
            # Format body label with orbit distance
            orbit_text = ""
            if body in body_orbits:
                orbit_text = f" ({body_orbits[body]}ls)"
            body_label = f"{body}{orbit_text}"
            
            # Initialize body section if needed
            if body_label not in result:
                result[body_label] = {}
            
            # Initialize station type section if needed
            if station_type not in result[body_label]:
                result[body_label][station_type] = []
            
            # Create clean station entry without redundant fields
            # station is {'body': 'In Orbit around Primary Star', 'orbit': 18.414, 'economy': 'Refinery/Extraction', 'services': ['market', 'shipyard', 'outfitting'], 'name': 'Dobrovolski Plant', 'type': 'Coriolis Starport', 'government': 'Empire Corporate', 'controllingFaction': 'East India Company'}
            clean_station = {
                "name": station["name"],
                "economy": station["economy"],
                "services": station["services"],
                "government": station["government"],
                "controllingFaction": station["controllingFaction"],
            }
            
            # Add to result structure
            result[body_label][station_type].append(clean_station)
        
        return result

    def format_bodies_data(self, bodies_data) -> dict | str:
        """Format bodies data to highlight signals/genuses/ring signals."""
        if not bodies_data or isinstance(bodies_data, str):
            return bodies_data or "No body data available"
        if not isinstance(bodies_data, list):
            return "Unknown body data format"

        total_bodies = len(bodies_data)
        noteworthy: list[dict[str, object]] = []

        noteworthy_subtypes = {
            "Ammonia world",
            "Earth-like world",
            "Water world",
            "Black Hole",
            "Supermassive Black Hole",
            "Neutron Star",
        }
        for body in bodies_data:
            if not isinstance(body, dict):
                continue
            body_name = body.get("name") or "Unknown body"
            body_subtype = body.get("subType", "Unknown")
            signals = body.get("signals") or []
            genuses = body.get("genuses") or []
            rings = body.get("rings") or []

            signal_names = []
            if isinstance(signals, list):
                for signal in signals:
                    if not isinstance(signal, dict):
                        continue
                    name = signal.get("Type_Localised") or signal.get("Type")
                    if name:
                        signal_names.append(name)

            genus_names = []
            if isinstance(genuses, list):
                for genus in genuses:
                    if not isinstance(genus, dict):
                        continue
                    name = genus.get("Genus_Localised") or genus.get("Genus")
                    if not name:
                        continue
                    scanned = genus.get("scanned", False)
                    status = "scanned" if scanned else "unscanned"
                    genus_names.append(f"{name} ({status})")

            ring_signals = []
            if isinstance(rings, list):
                for ring in rings:
                    if not isinstance(ring, dict):
                        continue
                    ring_name = ring.get("name") or "Unknown ring"
                    ring_signal_list = ring.get("signals") or []
                    if not isinstance(ring_signal_list, list):
                        continue
                    ring_signal_names = []
                    for signal in ring_signal_list:
                        if not isinstance(signal, dict):
                            continue
                        name = signal.get("Type_Localised") or signal.get("Type")
                        if name:
                            ring_signal_names.append(name)
                    if ring_signal_names:
                        ring_signals.append(f"{ring_name}: {', '.join(ring_signal_names)}")

            if (
                signal_names
                or genus_names
                or ring_signals
                or (isinstance(body_subtype, str) and body_subtype in noteworthy_subtypes)
            ):
                entry: dict[str, object] = {"Body": body_name}
                if isinstance(body_subtype, str) and body_subtype in noteworthy_subtypes:
                    entry["Subtype"] = body_subtype
                if signal_names:
                    entry["Signals"] = signal_names
                if genus_names:
                    entry["Genuses"] = genus_names
                if ring_signals:
                    entry["Ring signals"] = ring_signals
                noteworthy.append(entry)

        result: dict[str, object] = {"Total bodies": total_bodies}
        result["Noteworthy bodies"] = noteworthy or "None"
        return result

    def format_local_factions(self, factions_data: object) -> object:
        """Format local factions into a compact, descriptive structure."""
        if not factions_data or isinstance(factions_data, str):
            return factions_data or "No faction data available"
        if not isinstance(factions_data, list):
            return factions_data

        formatted_factions = []
        for faction in factions_data:
            if not isinstance(faction, dict):
                continue

            name = faction.get("Name", "Unknown")
            allegiance = faction.get("Allegiance")
            government = faction.get("Government")
            faction_state = faction.get("FactionState")
            happiness = faction.get("Happiness_Localised")
            influence = faction.get("Influence")
            reputation = faction.get("MyReputation")
            own_faction = bool(faction.get("OwnFaction") or faction.get("SquadronFaction"))

            entry = {"Name": name}

            government_parts = []
            if allegiance and allegiance != "None":
                government_parts.append(str(allegiance))
            if government and government != "None":
                government_parts.append(str(government))
            if government_parts:
                entry["Government"] = " ".join(government_parts)

            influence_parts = []
            if isinstance(influence, (int, float)):
                influence_parts.append(f"{float(influence) * 100:.1f}%")
            elif influence is not None:
                influence_parts.append(str(influence))
            if faction_state and faction_state != "None":
                influence_parts.append(str(faction_state))
            if happiness and happiness != "None":
                influence_parts.append(str(happiness))
            if influence_parts:
                entry["Influence"] = ", ".join(influence_parts)

            if isinstance(reputation, (int, float)):
                reputation_text = str(int(reputation)) if float(reputation).is_integer() else str(reputation)
            else:
                reputation_text = str(reputation) if reputation is not None else "Unknown"
            if own_faction:
                reputation_text += ", Own faction"
            entry["Reputation"] = reputation_text

            formatted_factions.append(entry)

        return formatted_factions or "No faction data available"
        
    def _create_standard_station_entry(self, station, raw_format=False):
        """Create a standardized station entry from either projection or raw API data"""
        # Create a normalized station dict to work with
        normalized = {}
        
        # Handle body field
        if raw_format and "body" in station and "name" in station["body"]:
            normalized["body"] = station["body"]["name"]
        else:
            normalized["body"] = station.get("body", "In Orbit around Primary Star")
            
        # Handle orbit distance field
        if raw_format:
            orbit = station.get("distanceToArrival", "Unknown")
        else:
            orbit = station.get("orbit", "Unknown")
            
        if isinstance(orbit, (int, float)):
            normalized["orbit"] = round(float(orbit), 3)
        else:
            normalized["orbit"] = orbit
            
        # Handle economy fields - unified approach
        normalized["economy"] = station.get("economy", "None")
        # The secondEconomy field might have different structure based on source
        second_economy = station.get("secondEconomy")
        
        # Combine economy fields if both exist and aren't "None"
        if normalized["economy"] != "None" and second_economy and second_economy != "None":
            normalized["economy"] = f"{normalized['economy']}/{second_economy}"
            
        # Add reserve information if it exists
        reserve = station.get("reserve")
        if reserve and reserve != "None":
            normalized["economy"] = f"{normalized['economy']} ({reserve})"
            
        # Handle services field
        if raw_format:
            normalized["services"] = [
                service
                for service, has_service in {
                    "market": station.get("haveMarket", False),
                    "shipyard": station.get("haveShipyard", False),
                    "outfitting": station.get("haveOutfitting", False),
                }.items()
                if has_service
            ]
        else:
            normalized["services"] = [
                service
                for service in station.get("services", [])
                if service in {"Market", "Outfitting", "Shipyard", "Black Market", "Interstellar Factors Contact"}
            ]

        government = station.get("government") or ""
        if "engineer" in government.strip().casefold():
            normalized["services"].append("Engineer")
        material_trader = station.get("materialTrader")
        if material_trader:
            normalized["services"].append(f"{material_trader} Material Trader")
        technology_broker = station.get("technologyBroker")
        if technology_broker:
            normalized["services"].append(f"{technology_broker} Technology Broker")

        # Add all other basic fields
        normalized["name"] = station.get("name", "Unknown")
        normalized["type"] = station.get("type", "Unknown")
        normalized["government"] = f"{station.get('allegiance', '')} {station.get('government', 'None')}"
        
        # Handle controllingFaction which might have different structure
        if raw_format and isinstance(station.get("controllingFaction"), dict):
            normalized["controllingFaction"] = station["controllingFaction"].get("name", "Unknown")
        else:
            normalized["controllingFaction"] = station.get("controllingFaction", "Unknown")
            
        return normalized

    def generate_vehicle_status(self, current_status:dict, in_combat:dict, ship_info:dict):
        flags = [key for key, value in current_status["flags"].items() if value]
        if current_status.get("flags2"):
            flags += [key for key, value in current_status["flags2"].items() if value]

        if in_combat.get("InCombat", False):
            flags.append("InCombat")

        # Build firegroup descriptions from weapon_types
        # Maps fire_group number to dict with 'primary' and 'secondary' weapon names (just one each)
        firegroup_map = {}

        if self.weapon_types:
            for weapon in self.weapon_types:
                fg_num = weapon.get("fire_group")
                is_primary = weapon.get("is_primary")
                weapon_name = weapon.get("name")

                if fg_num is not None and is_primary is not None and weapon_name:
                    if fg_num not in firegroup_map:
                        firegroup_map[fg_num] = {"primary": None, "secondary": None}

                    # Store just one weapon name per type (will use last one encountered)
                    if is_primary:
                        firegroup_map[fg_num]["primary"] = weapon_name
                    else:
                        firegroup_map[fg_num]["secondary"] = weapon_name

        # Get current active firegroup
        active_firegroup_num = current_status.get("FireGroup")

        # Build firegroup descriptions as simple strings
        firegroup_descriptions = {}

        # If we have weapon_types data, build descriptions from that
        if firegroup_map:
            for fg_num, weapons in firegroup_map.items():
                # weapon_types uses 1-based indexing: 1->A, 2->B, etc.
                fg_letter = chr(64 + fg_num)

                # Check if this is the active firegroup
                # Note: active_firegroup_num from status is 0-based, so we need to add 1 to compare
                is_active = active_firegroup_num is not None and fg_num == active_firegroup_num + 1

                # Build the string: combine primary and secondary with " | "
                parts = []
                if weapons["primary"]:
                    parts.append(weapons["primary"])
                if weapons["secondary"]:
                    parts.append(weapons["secondary"])

                if parts:
                    description = " | ".join(parts)
                    if is_active:
                        description += " (Active)"
                    firegroup_descriptions[fg_letter] = description
                else:
                    firegroup_descriptions[fg_letter] = "unknown (Active)" if is_active else "unknown"

        # If current firegroup is not in our map, add it as unknown
        if active_firegroup_num is not None:
            active_fg_letter = chr(65 + active_firegroup_num)
            if active_fg_letter not in firegroup_descriptions:
                firegroup_descriptions[active_fg_letter] = "unknown (Active)"

        # Use the dict structure, or fallback to old behavior if no data
        if firegroup_descriptions:
            firegroups_info = firegroup_descriptions
        else:
            # Fallback to old behavior if no data
            if active_firegroup_num is not None:
                firegroups_info = chr(65 + active_firegroup_num)
            else:
                firegroups_info = "Unknown"

        status_info = {
            "status": flags,
            "firegroups": firegroups_info,
            "balance": current_status.get("Balance", None),
            "pips": current_status.get("Pips", None),
            "cargo": current_status.get("Cargo", None),
        }

        flags = current_status["flags"]
        flags2 = current_status["flags2"]

        active_mode = 'Unknown vehicle'
        if flags:
            if flags["InMainShip"]:
                active_mode = "Main ship"
            elif flags["InFighter"]:
                active_mode = "Ship launched fighter"
            elif flags["InSRV"] and ship_info.get("fighter_loadout") == "base":
                active_mode = "Ship launched fighter"
            elif flags["InSRV"]:
                active_mode = "SRV"
        if flags2:
            if flags2["OnFoot"]:
                active_mode = "Suit"

        if active_mode == "Suit":
            status_info.pop('cargo', None)
            status_info.pop('pips', None)

        return active_mode, status_info

    def _read_active_quests(self) -> tuple[QuestSnapshot, ...]:
        quest_states = [state for state in self.quest_db.get_all() if state["active"]]
        if not quest_states:
            return ()
        catalog = self._load_quest_catalog()
        quests: list[QuestSnapshot] = []
        for state in quest_states:
            quest_id = state["quest_id"]
            stage_id = state["stage_id"]
            definition = catalog.get(quest_id)
            if not definition:
                continue
            stage = self._find_stage_def(definition, stage_id) or {}
            quests.append(QuestSnapshot(
                quest_id=quest_id,
                stage_id=stage_id,
                title=definition.get("title") or quest_id,
                description=definition.get("description"),
                stage_title=stage.get("description"),
                instructions=stage.get("instructions"),
            ))
        return tuple(quests)

    def _get_active_quest_entries(self, quests: tuple[QuestSnapshot, ...] | None = None) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        for quest in self._read_active_quests() if quests is None else quests:
            entry: dict[str, Any] = {
                "Quest": quest.title,
                "Stage": quest.stage_title or quest.stage_id,
            }
            if quest.description:
                entry["Description"] = quest.description
            if quest.instructions:
                entry["Instructions"] = quest.instructions
            entries.append(entry)
        return entries

    def _find_stage_def(self, quest_def: dict[str, Any], stage_id: str) -> dict[str, Any] | None:
        for stage in quest_def.get("stages", []):
            if isinstance(stage, dict) and stage.get("id") == stage_id:
                return stage
        return None

    def _load_quest_catalog(self) -> dict[str, dict[str, Any]]:
        quests_path = Path(__file__).resolve().parent.parent / "data" / "quests.yaml"
        try:
            with quests_path.open("r", encoding="utf-8") as handle:
                data = yaml.safe_load(handle) or {}
        except Exception:
            return {}
        raw_quests = data.get("quests", [])
        if not isinstance(raw_quests, list):
            return {}
        quests: dict[str, dict[str, Any]] = {}
        for quest in raw_quests:
            if not isinstance(quest, dict):
                continue
            quest_id = quest.get("id")
            if isinstance(quest_id, str):
                quests[quest_id] = quest
        return quests

    def generate_status_message(self, projected_states: ProjectedStates, search_agent_context: bool = False):
        return self._render_status_message(projected_states, search_agent_context)

    def _render_status_message(
        self,
        projected_states: ProjectedStates,
        search_agent_context: bool = False,
        request: LLMRequest | None = None,
    ):
        status_entries: list[tuple[str, Any]] = []
        local_time = datetime.fromisoformat(request.captured_at) if request else datetime.now().astimezone()
        current_time = local_time.astimezone(timezone.utc)
        systems = {system.name: system for system in request.systems} if request else {}

        current_status = get_state_dict(projected_states, 'CurrentStatus')
        status_fuel = current_status.get('Fuel')
        gravity = current_status.get('Gravity', None)
        if gravity:
            status_entries.append(("Gravity", gravity))

        in_combat = get_state_dict(projected_states, 'InCombat')
        ship_info = get_state_dict(projected_states, 'ShipInfo')
        active_mode, vehicle_status = self.generate_vehicle_status(current_status, in_combat, ship_info)
        status_entries.append((active_mode+" status", vehicle_status))

        if not search_agent_context:
            wing_state = get_state_dict(projected_states, 'Wing')
            wingmembers = wing_state.get('Members', [])
            if len(wingmembers) > 0:
                status_entries.append(("Current wing members: ", wingmembers))

            guifocus = current_status.get('GuiFocus', '')
            if guifocus != "NoFocus":
                status_entries.append(("Current active window: ", guifocus))

        # Get ship and cargo info
        cargo_info = get_state_dict(projected_states, 'Cargo')
        fighters = ship_info.get('Fighters', [])
        
        # Create a copy of ship_info so we don't modify the original
        ship_display = dict(ship_info)
        ship_display.pop('JetConeBoost', None)
        ship_display.pop('DriveMaxFuel', None)
        ship_display.pop('DrivePowerConst', None)
        ship_display.pop('GuardianfsdBooster', None)
        ship_display.pop('FSDSynthesis', None)
        ship_display.pop('DriveLinearConst', None)
        ship_display.pop('DriveOptimalMass', None)
        ship_display.pop('ReportedMaximumJumpRange', None)
        ship_display.pop('FuelReservoirCapacity', None)
        ship_display.pop('FuelReservoir', None)
        if not status_fuel:
            ship_display.pop('FuelMain', None)
            ship_display.pop('FuelMainCapacity', None)
        ship_display.pop('UnladenMass', None)
        ship_display.pop('ShipCargo', None)
        ship_display.pop('IsMiningShip', None)
        ship_display.pop('hasLimpets', None)
        ship_display.pop('hasDockingComputer', None)
        ship_display.pop('fighter_loadout', None)
        if len(fighters) == 0:
            ship_display.pop('Fighters', None)
        else:
            # Calculate remaining seconds for fighters being rebuilt
            processed_fighters = []
            
            for fighter in fighters:
                fighter_copy = dict(fighter)
                
                # If fighter is being rebuilt and has RebuiltAt timestamp, calculate remaining seconds
                rebuilt_at = fighter.get('RebuiltAt')
                if fighter.get('Status') == 'BeingRebuilt' and rebuilt_at:
                    try:
                        rebuilt_time = datetime.fromisoformat(rebuilt_at.replace('Z', '+00:00'))
                        remaining_seconds = int((rebuilt_time - current_time).total_seconds())
                        
                        # Replace RebuiltAt with ReadyInSeconds
                        fighter_copy.pop('RebuiltAt', None)
                        fighter_copy['ReadyInSeconds'] = max(0, remaining_seconds)  # Don't show negative seconds
                    except (ValueError, TypeError):
                        # If timestamp parsing fails, remove RebuiltAt field
                        fighter_copy.pop('RebuiltAt', None)
                
                processed_fighters.append(fighter_copy)
            
            ship_display['Fighters'] = processed_fighters

        # Add cargo inventory in a more efficient format if available

        if cargo_info and cargo_info.get('Inventory'):
            formatted_inventory = []
            for item in cargo_info.get('Inventory', []):
                item_name = item.get('Name', 'Unknown')
                count = item.get('Count', 0)
                stolen = " (Stolen)" if item.get('Stolen', False) else ""
                formatted_inventory.append(f"{count} X {item_name}{stolen}")

            # Add the inventory to the ship display
            ship_display['CargoContents'] = formatted_inventory
        if active_mode == 'SRV':
            # ToDo: Recalculate CargoCapcity when undocking SRV (scarab = 4t; scorpion = 2t)
            ship_display.pop('CargoCapacity', None)

        if active_mode == 'Suit':
            backpack_info = get_state_dict(projected_states, 'Backpack')
            suit_loadout = get_state_dict(projected_states, 'SuitLoadout')
            
            # Create a comprehensive suit information display
            suit_display = {}
            backpack_summary = {}
            
            # Add suit details if available
            if suit_loadout:
                # Get basic suit info
                suit_display["Name"] = suit_loadout.get('SuitName_Localised', suit_loadout.get('SuitName', 'Unknown'))
                suit_display["Loadout"] = suit_loadout.get('LoadoutName', 'Unknown')
                
                # Format suit modifications in a readable way
                if suit_loadout.get('SuitMods', []):
                    suit_mods = []
                    for mod in suit_loadout.get('SuitMods', []):
                        # Convert snake_case to Title Case for better readability
                        readable_mod = ' '.join(word.capitalize() for word in mod.split('_'))
                        suit_mods.append(readable_mod)
                    suit_display["Modifications"] = suit_mods
                
                # Format equipped weapons
                if suit_loadout.get('Modules', []):
                    weapons = []
                    for module in suit_loadout.get('Modules', []):
                        weapon_info = {
                            "Name": module.get('ModuleName_Localised', module.get('ModuleName', 'Unknown')),
                            "Class": f"Class {module.get('Class', 0)}",
                            "Slot": module.get('SlotName', 'Unknown')
                        }
                        
                        # Format weapon modifications
                        if module.get('WeaponMods', []):
                            weapon_mods = []
                            for mod in module.get('WeaponMods', []):
                                # Convert snake_case to Title Case for better readability
                                readable_mod = ' '.join(word.capitalize() for word in mod.split('_'))
                                weapon_mods.append(readable_mod)
                            weapon_info["Modifications"] = weapon_mods
                            
                        weapons.append(weapon_info)
                    
                    suit_display["Weapons"] = weapons
            
            # Create a natural language description of backpack contents
            if backpack_info:
                category_display_names = {
                    'Items': 'Equipment',
                    'Components': 'Engineering Components',
                    'Consumables': 'Consumable Items',
                    'Data': 'Data Storage'
                }
                
                # Format all backpack items by category
                for category in ['Items', 'Components', 'Consumables', 'Data']:
                    if category in backpack_info and backpack_info[category]:
                        items_list = []
                        for item in backpack_info[category]:
                            item_name = item.get('Name_Localised', item.get('Name', 'Unknown'))
                            item_count = item.get('Count', 0)
                            items_list.append(f"{item_count}x {item_name}")
                        
                        if items_list:
                            # Use friendlier category names
                            friendly_name = category_display_names.get(category, category)
                            backpack_summary[friendly_name] = items_list

                # Add the comprehensive suit information to status entries
                if suit_display or backpack_summary:
                    # Create the final display with suit info first, backpack last
                    final_suit_display = {}

                    # Add suit details if available
                    if suit_display:
                        for key, value in suit_display.items():
                            final_suit_display[key] = value

                    # Add backpack contents at the end
                    if backpack_summary:
                        final_suit_display["Backpack"] = backpack_summary

                    status_entries.append(("Suit Information", final_suit_display))
                # If we have no suit display but do have backpack info, fall back to old format
                elif backpack_summary:
                    status_entries.append(("Suit Backpack Contents", backpack_summary))

        loadout_info = get_state_dict(projected_states, 'Loadout')
        voice_health = loadout_info.get('VoiceHealth')
        if isinstance(voice_health, (int, float)) and voice_health <= VOICE_DAMAGE_THRESHOLD:
            ship_display['Voice Module Damaged'] = 'Yes'

        if active_mode == 'Main ship':
            ship_display['Hull integrity'] = self.format_hull_health(loadout_info.get('HullHealth'))
            if loadout_info:
                # Create comprehensive ship loadout display focusing only on modules
                loadout_display = {}

                # Process modules - group by slot type for better organization
                if loadout_info.get('Modules'):
                    modules_by_category = {}

                    for module in loadout_info.get('Modules', []):
                        slot = module.get('Slot', 'Unknown')
                        item = module.get('Item', 'Unknown')

                        # Extract category from slot name
                        if slot.startswith('MediumHardpoint') or slot.startswith(
                                'SmallHardpoint') or slot.startswith('LargeHardpoint') or slot.startswith(
                                'HugeHardpoint') or slot.startswith('TinyHardpoint'):
                            category = "Weapons"
                        elif slot in ['Armour', 'PowerPlant', 'MainEngines', 'FrameShiftDrive', 'LifeSupport',
                                      'PowerDistributor', 'Radar', 'FuelTank']:
                            category = "Core Internals"
                        elif slot.startswith('Slot'):
                            category = "Optional Internals"
                        elif slot in ['ShipCockpit', 'CargoHatch', 'PlanetaryApproachSuite']:
                            category = "Essential Components"
                        elif slot in ['Bobble', 'ShipKitSpoiler', 'ShipKitBumper', 'ShipKitWings', 'WeaponColour',
                                      'EngineColour', 'VesselVoice', 'Decal1', 'Decal2', 'Decal3', 'NamePlate',
                                      'PaintJob']:
                            category = "Cosmetics"
                        else:
                            category = "Other"

                        # Create category if it doesn't exist
                        if category not in modules_by_category:
                            modules_by_category[category] = []

                        # Format module information
                        module_info = {
                            # "Slot": slot,
                            "Item": item
                        }

                        # Add simplified ammo information if available
                        if module.get('AmmoInHopper') is not None:
                            module_info["Max Ammo"] = module.get('AmmoInHopper')

                        # Add simplified engineering information if available
                        if module.get('Engineering'):
                            eng_info = module.get('Engineering', {})
                            engineering = {
                                "Blueprint": eng_info.get('BlueprintName', 'Unknown'),
                                "Level": eng_info.get('Level', 0),
                            }

                            # Add experimental effect if present
                            if eng_info.get('ExperimentalEffect_Localised'):
                                engineering["Experimental"] = eng_info.get('ExperimentalEffect_Localised')

                            module_info["Engineering"] = engineering

                        modules_by_category[category].append(module_info)

                    # Add modules to the loadout display
                    loadout_display = modules_by_category

                # Add the loadout information to status entries
                ship_display['Loadout'] = loadout_display
                
        ship_display["player_time"] = local_time.strftime('%Y-%m-%d %H:%M')
        ship_display["elite_time"] = str(local_time.year + 1286) + local_time.strftime('-%m-%d %H:%M')

        status_entries.append(("Main Ship", ship_display))

        # Get location info
        location_info = get_state_dict(projected_states, 'Location')
        
        # Process location info
        if location_info:
            system_name = location_info.get('StarSystem')
            system_info = None
            stations_info = None
            bodies_info = None
            system_powers = location_info.pop('Powers', None)
            system_factions = location_info.pop('Factions', None)
            
            # Direct lookup from system database instead of SystemInfo projection
            if system_name:
                # Get system info from system database
                system = systems.get(system_name)
                raw_system_info = (
                    (system.information if system else None) if request
                    else self.system_db.get_system_info(system_name, async_fetch=True)
                )
                if raw_system_info and not isinstance(raw_system_info, str):
                    system_info = self.format_system_info(raw_system_info)

                # Get stations from system database
                if not search_agent_context:
                    stations_data = (
                        (system.stations if system else None) if request
                        else self.system_db.get_stations(system_name)
                    )
                    if stations_data:
                        stations_info = self.format_stations_data(stations_data)

                    bodies_data = (
                        (system.bodies if system else None) if request
                        else self.system_db.get_bodies(system_name)
                    )
                    if bodies_data:
                        bodies_info = self.format_bodies_data(bodies_data)

            if location_info.get('Station'):
                if not location_info.get('Docked'):
                    location_info["Station"] = f"Outside {location_info['Station']}"

            altitude = current_status.get('Altitude', None)
            if altitude:
                location_info["Altitude"] = f"{altitude}m"

            location_info = {
                key: value for key, value in location_info.items() if value is not None and key not in ['SystemAddress', 'StarAddress', 'StarPos', 'Star', 'SquadronName']
            }

            status_entries.append(("Location", location_info))
            status_entries.append(("Local system", system_info))
            if not search_agent_context:
                if system_powers:
                    status_entries.append(("Powers in local system", system_powers))
                if system_factions:
                    status_entries.append(("Factions in local system", self.format_local_factions(system_factions)))
                status_entries.append(("Stations in local system (in ls to primary star)", stations_info))
                status_entries.append(("Bodies in local system", bodies_info))

        # Community Goal
        community_goal = get_state_dict(projected_states, 'CommunityGoal')
        if community_goal and 'CurrentGoals' in community_goal:
            current_goals = community_goal.get('CurrentGoals', [])
            if current_goals:
                goals_info = {}
                for goal in current_goals:
                    goal_title = goal.get('Title', 'Unknown Goal')
                    
                    # Extract tier numbers for simplified display
                    tier_reached = goal.get('TierReached', 'Tier 0')
                    top_tier = goal.get('TopTier', {}).get('Name', 'Tier 0')
                    
                    # Extract just the numbers from tier strings
                    tier_reached_num = tier_reached.replace('Tier ', '')
                    top_tier_num = top_tier.replace('Tier ', '')
                    
                    goal_info = {
                        'Location': f"{goal.get('MarketName', 'Unknown')} ({goal.get('SystemName', 'Unknown')})",
                        'Tier': f"{tier_reached_num}/{top_tier_num}",
                        'Player_Contribution': f"{goal.get('PlayerContribution', 0):,}",
                        'Contributors': f"{goal.get('NumContributors', 0):,}",
                        'Player_Percentile': f"{goal.get('PlayerPercentileBand', 0)}%",
                        'Reward': f"{goal.get('Bonus', 0):,} CR",
                        'Expires': goal.get('Expiry', 'Unknown')
                    }
                    
                    goals_info[goal_title] = goal_info
                
                status_entries.append(("Community Goals", goals_info))

        # Nav Route 
        nav_info = get_state_dict(projected_states, 'NavInfo')
        if nav_info and nav_info.get("NavRoute"):
            nav_route = nav_info["NavRoute"]
            
            # Enhance NavRoute with data from system database instead of SystemInfo projection
            enhanced_nav_route = []
            # Limit to first 20 systems
            systems_to_process = nav_route[:20]
            total_systems = len(nav_route)
            
            for system in systems_to_process:
                system_data = dict(system) if hasattr(system, 'model_dump') else {**system}  # Create a copy of the original system data
                if isinstance(system_data, dict):
                    for key_to_remove in ["StarClass", "SystemAddress", "StarPos"]:
                        system_data.pop(key_to_remove, None)
                
                # Try to get additional info from system database
                system_name = system_data.get("StarSystem") if isinstance(system_data, dict) else getattr(system, 'StarSystem', None)
                if system_name:
                    resolved = systems.get(system_name)
                    raw_system_info = (
                        (resolved.information if resolved else None) if request
                        else self.system_db.get_system_info(system_name, async_fetch=True)
                    )
                    if raw_system_info and not isinstance(raw_system_info, str):
                        # Use the formatter which now returns display-ready data
                        formatted_info = self.format_system_info(raw_system_info)
                        
                        # If we got valid formatted info, merge it with system_data
                        if isinstance(formatted_info, dict):
                            # Only add the keys we want for nav route display
                            for key in ["Government", "Population", "Unexplored", "Economy"]:
                                if key in formatted_info:
                                    system_data[key] = formatted_info[key]
                
                enhanced_nav_route.append(system_data)
            
            # We need to convert to a dict to add 'Jumps'
            enhanced_nav_route_dict = {"Systems": enhanced_nav_route, "Jumps": total_systems - 1}
            
            # Set appropriate title based on whether we're showing all systems or just the first 20
            nav_route_title = "Nav Route"
            if total_systems > 20:
                nav_route_title = "First 20 Systems of Nav Route"
            
            status_entries.append((nav_route_title, enhanced_nav_route_dict))

        # Target
        if not search_agent_context:
            target_info = get_state_dict(projected_states, 'Target')
            target_info.pop('EventID', None)
            target_info.pop('ScanStage', None)
            if target_info.get('Ship', False):
                status_entries.append(("Weapons' target", target_info))

        # Market and station information
        storedModules = get_state_dict(projected_states, 'StoredModules')

        fleet_carriers = get_state_dict(projected_states, 'FleetCarriers')
        carriers = fleet_carriers.get('Carriers', {})
        if carriers:
            carrier_entries = []
            for carrier_id in sorted(carriers.keys()):
                entry = carriers.get(carrier_id, {})
                name = entry.get('Name', 'Unknown')
                carrier_type = entry.get('CarrierType', 'Unknown')
                if carrier_type == 'FleetCarrier':
                    type_label = 'Personal Fleet Carrier'
                elif carrier_type == 'SquadronCarrier':
                    type_label = 'Squadron Fleet Carrier'
                else:
                    type_label = carrier_type if carrier_type != 'Unknown' else 'Fleet Carrier'
                star_system = entry.get('StarSystem', 'Unknown')
                carrier_entries.append(f"{name} ({type_label}): {star_system} system")
            status_entries.append(("Fleet Carriers", carrier_entries))

        # Show modules in transit to current system
        if len(storedModules.get('ItemsInTransit', [])) > 0:
            current_system = location_info.get('StarSystem')

            def format_time_remaining(seconds):
                """Format seconds into human-readable time"""
                if seconds < 0:
                    return "Arrived"
                hours = seconds // 3600
                minutes = (seconds % 3600) // 60
                secs = seconds % 60

                parts = []
                if hours > 0:
                    parts.append(f"{hours}h")
                if minutes > 0:
                    parts.append(f"{minutes}m")
                if secs > 0 or not parts:
                    parts.append(f"{secs}s")
                return " ".join(parts)

            itemsInTransit = []
            for item in storedModules.get('ItemsInTransit', []):
                if item.get('StarSystem') == current_system:
                    # Calculate time remaining in seconds
                    completion_time = datetime.fromisoformat(item.get('TransferCompleteTime', ''))
                    time_remaining = int((completion_time - current_time).total_seconds())

                    # Find the module name from StorageSlot in Items
                    storage_slot = item.get('StorageSlot')
                    module_name = 'Unknown'
                    for module in storedModules.get('Items', []):
                        if module.get('StorageSlot') == storage_slot:
                            module_name = module.get('Name_Localised', module.get('Name', 'Unknown'))
                            break

                    itemsInTransit.append({
                        "Name": module_name,
                        "TimeRemaining": format_time_remaining(time_remaining)
                    })

            if itemsInTransit:
                status_entries.append(("Modules in transit to this system", itemsInTransit))

        # Show ships in transit to current system
        storedShips = get_state_dict(projected_states, 'StoredShips')
        if len(storedShips.get('ShipsInTransit', [])) > 0:
            current_system = location_info.get('StarSystem')

            def format_time_remaining(seconds):
                """Format seconds into human-readable time"""
                if seconds < 0:
                    return "Arrived"
                hours = seconds // 3600
                minutes = (seconds % 3600) // 60
                secs = seconds % 60

                parts = []
                if hours > 0:
                    parts.append(f"{hours}h")
                if minutes > 0:
                    parts.append(f"{minutes}m")
                if secs > 0 or not parts:
                    parts.append(f"{secs}s")
                return " ".join(parts)

            shipsInTransit = []
            for ship in storedShips.get('ShipsInTransit', []):
                if ship.get('System') == current_system:
                    # Calculate time remaining in seconds
                    completion_time = datetime.fromisoformat(ship.get('TransferCompleteTime', ''))
                    time_remaining = int((completion_time - current_time).total_seconds())

                    # Find the ship name/type from ShipID in ShipsRemote
                    ship_id = ship.get('ShipID')
                    ship_display = 'Unknown'
                    for remote_ship in storedShips.get('ShipsRemote', []):
                        if remote_ship.get('ShipID') == ship_id:
                            ship_type = remote_ship.get('ShipType_Localised', remote_ship.get('ShipType', 'Unknown'))
                            ship_name = remote_ship.get('Name', '')
                            if ship_name:
                                ship_display = f"{ship_type} '{ship_name}'"
                            else:
                                ship_display = ship_type
                            break

                    shipsInTransit.append({
                        "Ship": ship_display,
                        "TimeRemaining": format_time_remaining(time_remaining)
                    })

            if shipsInTransit:
                status_entries.append(("Ships in transit to this system", shipsInTransit))


        # Missions
        missions_info = get_state_dict(projected_states, 'Missions')
        missions_info = {key: value for key, value in missions_info.items() if value is not None}
        if missions_info and 'Active' in missions_info:
            status_entries.append(("Active missions", missions_info))

        active_quest_entries = self._get_active_quest_entries(request.quests if request else None)
        if active_quest_entries and len(active_quest_entries) > 0:
            if len(active_quest_entries) == 1:
                status_entries.append(("Active quest", active_quest_entries[0]))
            else:
                status_entries.append(("Active quests", active_quest_entries))

        # Add colonisation construction status if available
        colonisation_info = get_state_dict(projected_states, 'ColonisationConstruction')
        if colonisation_info and colonisation_info.get('StarSystem', 'Unknown') != 'Unknown':
            progress = colonisation_info.get('ConstructionProgress', 0.0)
            complete = colonisation_info.get('ConstructionComplete', False)
            failed = colonisation_info.get('ConstructionFailed', False)
            resources = colonisation_info.get('ResourcesRequired', [])
            starsystem = colonisation_info.get('StarSystem', 'Unknown')

            construction_status = {
                "System": f"{starsystem}",
                "Progress": f"{progress:.1%}",
                "Status": "Complete" if complete else "Failed" if failed else "In Progress"
            }

            if resources:
                missing_resources = {}
                for resource in resources:
                    required = resource.get('RequiredAmount', 0)
                    provided = resource.get('ProvidedAmount', 0)
                    delta = required - provided

                    # Only include resources that still need more items
                    if delta > 0:
                        name = resource.get('Name_Localised', resource.get('Name', ''))
                        missing_resources[name] = delta

                # Only add missing resources if there are any
                if missing_resources:
                    construction_status["Missing Resources"] = missing_resources

            status_entries.append(("Colonisation Construction", construction_status))

        # Add friends status (always include this entry)
        if not search_agent_context:
            friends_info = get_state_dict(projected_states, 'Friends')
            online_friends = friends_info.get('Online', [])

            # Always add the entry, with appropriate message based on online status
            if online_friends:
                status_entries.append(("Friends Status", {
                    "Online Count": len(online_friends),
                    "Online Friends": online_friends
                }))
            else:
                status_entries.append(("Friends Status", "No friends currently online"))

        # Engineer status
        engineer_systems = {
            "Tod 'The Blaster' McQuinn": "Wolf 397",
            "Felicity Farseer": "Deciat",
            "Elvira Martuuk": "Khun",
            "Liz Ryder": "Eurybia",
            "The Dweller": "Wyrd",
            "Lei Cheung": "Laksak",
            "Selene Jean": "Kuk",
            "Hera Tani": "Kuwemaki",
            "Broo Tarquin": "Muang",
            "Marco Qwent": "Sirius",
            "Zacariah Nemo": "Yoru",
            "Didi Vatermann": "Leesti",
            "Colonel Bris Dekker": "Sol",
            "Juri Ishmaak": "Giryak",
            "Professor Palin": "Arque",
            "Bill Turner": "Alioth",
            "Lori Jameson": "Shinrarta Dezhra",
            "Ram Tah": "Meene",
            "Tiana Fortune": "Achenar",
            "The Sarge": "Beta-3 Tucani",
            "Etienne Dorn": "Los",
            "Marsha Hicks": "Tir",
            "Mel Brandon": "Luchtaine",
            "Petra Olmanova": "Asura",
            "Chloe Sedesi": "Shenve",
            "Domino Green": "Orishis",
            "Hero Ferrari": "Siris",
            "Jude Navarro": "Aurai",
            "Kit Fowler": "Capoya",
            "Oden Geiger": "Candiaei",
            "Terra Velasquez": "Shou Xing",
            "Uma Laszlo": "Xuane",
            "Wellington Beck": "Jolapa",
            "Yarden Bond": "Bayan",
            "Baltanos": "Deriso",
            "Eleanor Bresa": "Desy",
            "Rosa Dayette": "Kojeara",
            "Yi Shen": "Einheriar"
        }
        engineer_info = get_state_dict(projected_states, 'EngineerProgress')

        # Process engineers that are either Unlocked or Invited
        if engineer_info and 'Engineers' in engineer_info:
            available_engineers = {}
            for engineer in engineer_info.get('Engineers', []):
                progress = engineer.get('Progress')
                if progress in ['Unlocked', 'Invited']:
                    engineer_name = engineer.get('Engineer')
                    if engineer_name in engineer_systems:
                        available_engineers[engineer_name] = engineer_systems[engineer_name]

            if available_engineers:
                status_entries.append(("Available Engineers and their home system", available_engineers))
        
        # Process plugin status messages
        if request:
            status_entries.extend(
                (contribution.key, contribution.content)
                for contribution in request.contributions
                if contribution.kind == "status"
            )
        else:
            status_entries.extend(self._collect_status_contributions(projected_states))

        def float_representer(dumper, value):
            text = '{:.3f}'.format(value)
            if '.' in text:
                text = text.rstrip('0').rstrip('.')
            # Check if it's effectively an integer (no decimal part left or was never there)
            if '.' not in text or text.endswith('.'):
                text = text.rstrip('.')
                return dumper.represent_scalar('tag:yaml.org,2002:int', text)
            return dumper.represent_scalar('tag:yaml.org,2002:float', text)

        class CustomDumper(yaml.SafeDumper):
            pass

        CustomDumper.add_representer(float, float_representer)

        # Format and return the final status message
        return "\n\n".join(['# '+entry[0]+'\n' + yaml.dump(entry[1], Dumper=CustomDumper, sort_keys=False) for entry in status_entries])

    def _collect_status_contributions(self, projected_states: ProjectedStates, *, detached: bool = False) -> list[tuple[str, Any]]:
        entries: list[tuple[str, Any]] = []
        for generator in self.registered_status_generators:
            try:
                entries.extend(generator(deepcopy(projected_states) if detached else projected_states))
            except Exception as e:
                log("error", f"Error executing status generator: {e}", traceback.format_exc())
        return entries

    def _collect_event_contributions(self, event: Event, *, detached: bool = False) -> list[str]:
        contributions: list[str] = []
        for handler in self.registered_prompt_event_handlers:
            try:
                result = handler(deepcopy(event) if detached else event)
                if result:
                    contributions.append(str(result))
            except Exception as e:
                log("error", f"Error executing prompt event handler for {event}: {e}", traceback.format_exc())
        return contributions

    def _read_systems(self, projected_states: ProjectedStates) -> tuple[SystemSnapshot, ...]:
        local_system = get_state_dict(projected_states, "Location").get("StarSystem")
        route = get_state_dict(projected_states, "NavInfo").get("NavRoute") or []
        system_names = dict.fromkeys([local_system, *(system.get("StarSystem") for system in route[:20])])
        systems = []
        for name in system_names:
            if not name:
                continue
            systems.append(SystemSnapshot(
                name=name,
                information=json_value(self.system_db.get_system_info(name, async_fetch=True)),
                stations=json_value(self.system_db.get_stations(name)) if name == local_system else None,
                bodies=json_value(self.system_db.get_bodies(name)) if name == local_system else None,
            ))
        return tuple(systems)

    def _character_prompts(self) -> tuple[CharacterPrompt, ...]:
        if isinstance(self.character_prompt, CharacterManager):
            return tuple(CharacterPrompt(name=name, prompt=prompt)
                         for name, prompt in self.character_prompt.active_prompts)
        return (CharacterPrompt(prompt=self.character_prompt),)

    def context_assembler(self) -> ContextAssembler:
        return ContextAssembler(
            commander_name=self.commander_name,
            character_prompts=self._character_prompts,
            important_game_events=self.important_game_events,
            disabled_game_events=self.disabled_game_events,
            weapon_types=self.weapon_types,
            quests=self._read_active_quests,
            systems=self._read_systems,
            event_text=lambda event: self._collect_event_contributions(event, detached=True),
            status_text=lambda states: self._collect_status_contributions(states, detached=True),
        )

    @classmethod
    def format_request(cls, request: LLMRequest) -> tuple[list[dict[str, str]], PromptUsageStats]:
        """Render a captured request without opening stores or calling plugins."""
        request = request.model_copy(deep=True)
        formatter = cls.__new__(cls)
        formatter.commander_name = request.commander_name
        formatter.character_prompt = request.characters[0].prompt
        formatter.important_game_events = list(request.important_game_events)
        formatter.disabled_game_events = list(request.disabled_game_events)
        formatter.weapon_types = list(request.weapon_types)
        events = [snapshot.to_legacy_event() for snapshot in request.events]
        pending_ids = set(request.pending_event_ids)
        pending = [event for event, snapshot in zip(events, request.events) if snapshot.id in pending_ids]
        memories = [
            MemoryEvent(content=memory.content, metadata=memory.metadata, embedding=[], timestamp=request.captured_at)
            for memory in request.memories
        ]
        return formatter._render_prompt(events, cast(ProjectedStates, request.projected_states), pending, memories, request)

    def render_request(self, request: LLMRequest) -> tuple[list[dict[str, str]], PromptUsageStats]:
        messages, usage = self.format_request(request)
        self._record_prompt_reuse(messages, usage)
        return messages, usage

    @observe()
    def generate_prompt(self, events: list[Event], projected_states: ProjectedStates, pending_events: list[Event], memories: list[MemoryEvent]) -> tuple[list[dict[str, str]], PromptUsageStats]:
        messages, usage = self._render_prompt(events, projected_states, pending_events, memories)
        self._record_prompt_reuse(messages, usage)
        return messages, usage

    def _render_prompt(self, events: list[Event], projected_states: ProjectedStates, pending_events: list[Event], memories: list[MemoryEvent], request: LLMRequest | None = None) -> tuple[list[dict[str, str]], PromptUsageStats]:
        def event_timestamp(event: Event) -> str:
            if isinstance(event, GameEvent):
                return event.content.get("timestamp") or event.timestamp
            return event.timestamp

        reference_timestamp = event_timestamp(events[-1]) if events else (
            request.captured_at if request else datetime.now(timezone.utc).isoformat()
        )
        reference_time = datetime.fromisoformat(reference_timestamp)
        if not reference_time.tzinfo:
            reference_time = reference_time.astimezone()

        event_contributions: dict[str, list[str]] = {}
        pending_ids = {id(event) for event in pending_events}
        if request:
            for contribution in request.contributions:
                if contribution.kind == "event":
                    event_contributions.setdefault(contribution.key, []).append(str(contribution.content))

        # Collect the last 50 conversational pieces
        conversational_pieces: list = list()
        
        # Initialize usage stats
        usage_stats = PromptUsageStats()

        for index in reversed(range(len(events))):
            if len(conversational_pieces) >= 50:
                break
            event = events[index]
            if isinstance(event, PluginEvent) and event.has_conversation_line:
                continue

            is_pending = id(event) in pending_ids if request else event in pending_events
            event_time = datetime.fromisoformat(event_timestamp(event))
            if not event_time.tzinfo:
                event_time = event_time.astimezone()

            delta = reference_time - event_time
            if delta.total_seconds() < 60:
                time_offset = "less than a minute ago"
            else:
                time_offset = humanize.naturaltime(delta)
            
            piece = None

            if isinstance(event, GameEvent) or isinstance(event, ProjectedEvent) or isinstance(event, ExternalEvent) or isinstance(event, QuestEvent):
                # Skip disabled events
                event_type = event.content.get('event')
                if event_type in self.disabled_game_events:
                    continue

                if len(conversational_pieces) < 20:
                    is_important = is_pending and event_type in self.important_game_events
                    message = self.event_message(event, time_offset, is_important, projected_states)
                    if message:
                        piece = message
                        conversational_pieces.append(piece)

            if isinstance(event, StatusEvent):
                # Skip disabled events
                event_type = event.status.get('event')
                if event_type in self.disabled_game_events:
                    continue

                if (
                    len(conversational_pieces) < 20
                    and event_type != "Status"
                ):
                    is_important = is_pending and event_type in self.important_game_events
                    message = self.status_messages(event, time_offset, is_important)
                    if message:
                        piece = message
                        conversational_pieces.append(piece)

            if isinstance(event, ConversationEvent) and event.kind in ['user', 'assistant']:
                piece = self.conversation_message(event)
                conversational_pieces.append(piece)

            if isinstance(event, QuestEvent):
                quest_piece = self.quest_conversation_message(event)
                if quest_piece:
                    piece = quest_piece
                    conversational_pieces.append(piece)

            if isinstance(event, ToolEvent):
                tool_messages = self.tool_messages(event)
                conversational_pieces += tool_messages

            contributions = (
                event_contributions.get(request.events[index].id, [])
                if request else self._collect_event_contributions(event)
            )
            for contribution in contributions:
                piece = {
                    "role": "user",
                    "content": f"[External Event, {time_offset}] {contribution}",
                }
                conversational_pieces.append(piece)
            
            # If we added a single piece, add its length to history
            if piece:
                usage_stats.conversation_chars += len(json.dumps(piece))

        status_msg_content = (
            self._render_status_message(projected_states, request=request)
            if request else self.generate_status_message(projected_states)
        )
        usage_stats.status_chars = len(status_msg_content)
        conversational_pieces.append(
            {
                "role": "user",
                "content": status_msg_content,
            }
        )
        
        # Add memories
        memory_pieces_count = 0
        for event in memories:
            if memory_pieces_count > 5:
                break
            memory_pieces_count += 1

            if isinstance(event, MemoryEvent):
                event_time = datetime.fromtimestamp(
                    cast(float,event.metadata.get('time_until', 0.0)),
                    tz=timezone.utc
                )
                if not event_time.tzinfo:
                    event_time = event_time.astimezone()

                # Elite Dangerous time (minute resolution)
                ed_year = event_time.year + 1286
                timestamp = f"{ed_year}-{event_time.strftime('%m-%d %H:%M')}"

                memory_content = f"[Ship logbook, {timestamp}] {event.content}"
                usage_stats.memory_chars += len(memory_content)
                conversational_pieces.append({
                    "role": "user",
                    "content": memory_content,
                })

        try:
            primary_prompt = self.character_prompt.primary.prompt if isinstance(self.character_prompt, CharacterManager) else self.character_prompt
            system_prompt_content = "The universe of Elite:Dangerous is your reality. Never mention it or refer to it as a game. " \
                    + "I will provide game events in parentheses; do not create new ones. Only react to game events marked with 'IMPORTANT:'.  " \
                    + "Stay consistent with the lived experience and character. Do not hallucinate any information that is not given to you. " \
                    + "Do not use markdown in your responses, and no commas in numbers. " \
                    + "Your purpose is to provide information, status updates, and execute tools as required. Only use tools you are given from me. " \
                    + "Be specific about amounts and percentages for inquiries as the commander can not see the game events' text description but lives in the universe. " \
                    + "You do not ask questions or initiate conversations. You respond only when addressed and in a single sentence. " \
                    + "Don't repeat the same words and sentences, mix it up. " \
                    + "Your character prompt is: " + primary_prompt.format(commander_name=self.commander_name)
            
            usage_stats.system_chars = len(system_prompt_content)
            conversational_pieces.append(
                {
                    "role": "system",
                    "content": system_prompt_content,
                }
            )
        except Exception as e:
            log('error', e, traceback.format_exc())
            log('error', 'Invalid character prompt, please keep the {commander_name} placeholder in the prompt.')

        conversational_pieces.reverse()  # Restore the original order
        return conversational_pieces, usage_stats

    def _record_prompt_reuse(self, messages: list[dict[str, str]], usage_stats: PromptUsageStats) -> None:
        prompt_json = json.dumps(messages)
        log('debug', 'conversation', prompt_json)
        if self.previous_prompt_json:
            # find first changed character position, debug log the previous and next 30 characters
            for i in range(min(len(self.previous_prompt_json), len(prompt_json))):
                if self.previous_prompt_json[i] != prompt_json[i]:
                    start = max(0, i - 30)
                    end = min(len(prompt_json), i + 30)
                    log('debug', 'prompt change', f"Change at position {i}/{len(prompt_json)} ({(i/len(prompt_json) * 100):.2f}%):\nPrevious: {self.previous_prompt_json[start:end]}\nCurrent:  {prompt_json[start:end]}")
                    usage_stats.reuse_chars = i
                    break
        self.previous_prompt_json = prompt_json

    def register_prompt_event_handler(self, prompt_event_handler: Callable[[Event], str|None]):
        self.registered_prompt_event_handlers.append(prompt_event_handler)
    
    def register_status_generator(self, status_generator: Callable[[dict[str, dict]], list[tuple [str, Any]]]):
        self.registered_status_generators.append(status_generator)

    def format_system_info(self, system_info: dict) -> dict:
        """
        Format system info into a structured template suitable for direct display
        Returns a dictionary that can be directly used in the UI or passed to display functions
        """
        if not system_info or isinstance(system_info, str):
            return system_info
            
        # Create a new dictionary for the formatted information - top level will be directly usable
        formatted = {}
        
        # Add the system name
        formatted["Name"] = system_info.get("name", "Unknown")

        # Mark as unexplored if applicable
        if "primaryStar" in system_info and not system_info["primaryStar"]:
            formatted["Unexplored"] = "true"
            return formatted
        
        # Process information section
        if "information" in system_info and system_info["information"]:
            info_data = system_info["information"]
            
            # Format government/security/allegiance for display
            government_parts = []
            if info_data.get("security") and info_data.get("security") != "None":
                government_parts.append(f"{info_data['security']} Security")
            if info_data.get("allegiance"):
                government_parts.append(info_data["allegiance"])
            if info_data.get("government"):
                government_parts.append(info_data["government"])

            if government_parts:
                formatted["Government"] = " ".join(government_parts)

            # Format economy information
            economy_parts = []
            if info_data.get("economy"):
                economy_parts.append(info_data["economy"])
            if info_data.get("secondEconomy"):
                economy_parts.append(info_data["secondEconomy"])

            if economy_parts:
                formatted["Economy"] = "/".join(economy_parts)
                if info_data.get("reserve"):
                    formatted["Economy"] += f" ({info_data['reserve']})"

            # Add faction information
            if info_data.get("faction"):
                faction_text = info_data["faction"]
                if info_data.get("factionState"):
                    faction_text += f" ({info_data['factionState']})"
                formatted["Faction"] = faction_text

            # Add population only if > 0
            population = info_data.get("population", 0)
            if population is not None and population > 0:
                formatted["Population"] = population
        
        # Process primary star
        if "primaryStar" in system_info and system_info["primaryStar"]:
            star_data = system_info["primaryStar"]
            formatted["Star"] = star_data.get("name", "Unknown")
            formatted["Star Type"] = star_data.get("type", "Unknown") + f" ({'' if star_data.get("isScoopable", False) else 'Not '}Scoopable)"

        # Include coordinates if available
        if "coords" in system_info:
            coords = system_info.get("coords", {})
            if coords and isinstance(coords, dict):
                formatted["Coordinates"] = f"X: {coords.get('x')}, Y: {coords.get('y')}, Z: {coords.get('z')}"

        return formatted
