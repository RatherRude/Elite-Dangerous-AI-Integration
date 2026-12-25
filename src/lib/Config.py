from contextlib import suppress
from gc import enable
import json
import locale
from pathlib import Path
import platform
from tempfile import NamedTemporaryFile
from threading import Semaphore
import traceback
from typing import Any, Literal, NotRequired, TypedDict, Dict, cast, List
import os
import sys
from urllib.parse import urlparse

from .HudColorMatrix import HudColorMatrix
from .Logger import log
from .UI import emit_message

# List of game events categorized (legacy boolean defaults)
PROJECTION_ONLY_EVENTS = frozenset({'ColonisationConstructionDepot'})

game_events = {
    # System
    # 'Cargo': False,
    # 'ClearSavedGame': False,
    'Idle': False,
    'GalnetNewsAvailable': True,
    'LoadGame': True,
    'Shutdown': True,
    'NewCommander': True,
    # 'Materials': False,
    # 'Missions': True,
    # 'Progress': False,
    # 'Powerplay': False,
    # 'Rank': False,
    # 'Reputation': False,
    # 'Statistics': False,
    # 'SquadronStartup': False,
    # 'EngineerProgress': False,

    # Combat
    'Died': True,
    'Resurrect': True,
    'WeaponSelected': False,
    'InDanger': False,
    'OutOfDanger': False,
    'CombatEntered': True,
    'CombatExited': True,
    'LegalStateChanged': True,
    'CommitCrime': False,
    'Bounty': False,
    'CapShipBond': False,
    'Interdiction': False,
    'Interdicted': False,
    'EscapeInterdiction': False,
    'BeingInterdicted': True,
    'FactionKillBond': False,
    'FighterDestroyed': True,
    'HeatDamage': True,
    'HeatWarning': False,
    'HullDamage': False,
    'PVPKill': True,
    'ShieldState': True,
    'ShipTargeted': False,
    'BountyScanned': False,
    'UnderAttack': False,
    'CockpitBreached': True,
    'CrimeVictim': True,
    'SystemsShutdown': True,
    'SelfDestruct': True,

    'FetchRemoteModuleCompleted': False,
    'ShipyardTransferCompleted': False,

    # Trading
    'BuyTradeData': False,
    'CollectCargo': False,
    'EjectCargo': True,
    'MarketBuy': False,
    'MarketSell': False,
    'CargoTransfer': False,
    'Market': False,

    # Mining
    'AsteroidCracked': False,
    'MiningRefined': False,
    'ProspectedAsteroid': True,
    'LaunchDrone': False,
    'RememberLimpets': True,

    # Ship Updates
    'FSDJump': False,
    'FSDTarget': False,
    'StartJump': False,
    'FsdCharging': True,
    'SupercruiseEntry': True,
    'SupercruiseExit': True,
    'SCOActivated': False,
    'SCODeactivated': False,
    'SCAActivated': False,
    'SCADeactivated': False,
    'ApproachSettlement': True,
    'Docked': True,
    'Undocked': True,
    'DockingCanceled': False,
    'DockingDenied': True,
    'DockingGranted': False,
    'DockingRequested': False,
    'DockingTimeout': True,
    'DockingComputerDocking': False,
    'DockingComputerUndocking': False,
    'DockingComputerDeactivated': False,
    'InDockingRange': True,
    'VoiceDamaged': True,
    'VoiceRepaired': True,
    'NavRoute': False,
    'NavRouteClear': False,
    'CrewLaunchFighter': True,
    'VehicleSwitch': False,
    'LaunchFighter': True,
    'DockFighter': True,
    'FighterRebuilt': True,
    'FuelScoop': False,
    'RebootRepair': True,
    'RepairDrone': False,
    'AfmuRepairs': False,
    'ModuleInfo': False,
    'Synthesis': False,
    'JetConeBoost': False,
    'JetConeDamage': False,
    'LandingGearUp': False,
    'LandingGearDown': False,
    'HudSwitchedToAnalysisMode': False,
    'HudSwitchedToCombatMode': False,
    'FlightAssistOn': False,
    'FlightAssistOff': False,
    'HardpointsRetracted': False,
    'HardpointsDeployed': False,
    'LightsOff': False,
    'LightsOn': False,
    'CargoScoopRetracted': False,
    'CargoScoopDeployed': False,
    'SilentRunningOff': False,
    'SilentRunningOn': False,
    'FuelScoopStarted': False,
    'FuelScoopEnded': False,
    'FsdMassLockEscaped': False,
    'FsdMassLocked': False,
    'LowFuelWarningCleared': True,
    'LowFuelWarning': True,
    'HighGravityWarning': True,
    'NoScoopableStars': True,
    'NightVisionOff': False,
    'NightVisionOn': False,
    'SupercruiseDestinationDrop': False,

    # SRV Updates
    'LaunchSRV': True,
    'DockSRV': True,
    'SRVDestroyed': True,
    'SrvHandbrakeOff': False,
    'SrvHandbrakeOn': False,
    'SrvTurretViewConnected': False,
    'SrvTurretViewDisconnected': False,
    'SrvDriveAssistOff': False,
    'SrvDriveAssistOn': False,

    # On-Foot Updates
    'Disembark': True,
    'Embark': True,
    'BookDropship': True,
    'BookTaxi': True,
    'CancelDropship': True,
    'CancelTaxi': True,
    'CollectItems': False,
    'DropItems': False,
    'BackpackChange': False,
    'BuyMicroResources': False,
    'SellMicroResources': False,
    'TransferMicroResources': False,
    'TradeMicroResources': False,
    'BuySuit': True,
    'BuyWeapon': True,
    'SellWeapon': False,
    'UpgradeSuit': False,
    'UpgradeWeapon': False,
    'CreateSuitLoadout': True,
    'DeleteSuitLoadout': False,
    'RenameSuitLoadout': True,
    'SwitchSuitLoadout': True,
    'UseConsumable': False,
    'FCMaterials': False,
    'LoadoutEquipModule': False,
    'LoadoutRemoveModule': False,
    'ScanOrganic': True,
    'SellOrganicData': True,
    'LowOxygenWarningCleared': True,
    'LowOxygenWarning': True,
    'LowHealthWarningCleared': True,
    'LowHealthWarning': True,
    'BreathableAtmosphereExited': False,
    'BreathableAtmosphereEntered': False,
    'GlideModeExited': False,
    'GlideModeEntered': False,
    'DropShipDeploy': False,

    # Stations
    'StationServices': False,
    'ShipyardBuy': True,
    'ShipyardNew': False,
    'ShipyardSell': False,
    'ShipyardTransfer': False,
    'ShipyardSwap': False,
    'StoredShips': False,
    'ModuleBuy': False,
    'ModuleRetrieve': False,
    'ModuleSell': False,
    'ModuleSellRemote': False,
    'ModuleStore': False,
    'ModuleSwap': False,
    'Outfitting': False,
    'BuyAmmo': False,
    'BuyDrones': False,
    'RefuelAll': False,
    'RefuelPartial': False,
    'Repair': False,
    'RepairAll': False,
    'RestockVehicle': False,
    'FetchRemoteModule': False,
    'MassModuleStore': False,
    'ClearImpound': True,
    'CargoDepot': False,
    'CommunityGoal': False,
    'CommunityGoalDiscard': False,
    'CommunityGoalJoin': False,
    'CommunityGoalReward': False,
    'EngineerContribution': False,
    'EngineerCraft': False,
    'EngineerLegacyConvert': False,
    'MaterialTrade': False,
    'TechnologyBroker': False,
    'PayBounties': True,
    'PayFines': True,
    'PayLegacyFines': True,
    'RedeemVoucher': True,
    'ScientificResearch': False,
    'Shipyard': False,
    'CarrierJump': False,
    'CarrierBuy': True,
    'CarrierStats': False,
    'CarrierJumpRequest': False,
    'CarrierDecommission': True,
    'CarrierCancelDecommission': True,
    'CarrierBankTransfer': False,
    'CarrierDepositFuel': False,
    'CarrierCrewServices': False,
    'CarrierFinance': False,
    'CarrierShipPack': False,
    'CarrierModulePack': False,
    'CarrierTradeOrder': False,
    'CarrierDockingPermission': False,
    'CarrierNameChanged': True,
    'CarrierJumpArrived': False,
    'CarrierJumpCancelled': True,
    'CarrierJumpWarning': True,
    'CarrierJumpCooldownComplete': True,

    # Social
    'CrewAssign': True,
    'CrewFire': True,
    'CrewHire': True,
    'ChangeCrewRole': False,
    'CrewMemberJoins': True,
    'CrewMemberQuits': True,
    'CrewMemberRoleChange': True,
    'EndCrewSession': True,
    'JoinACrew': True,
    'KickCrewMember': True,
    'QuitACrew': True,
    'NpcCrewRank': False,
    'Promotion': True,
    'Friends': True,
    'WingAdd': True,
    'WingInvite': True,
    'WingJoin': True,
    'WingLeave': True,
    'SendText': False,
    'ReceiveText': False,
    'AppliedToSquadron': True,
    'DisbandedSquadron': True,
    'InvitedToSquadron': True,
    'JoinedSquadron': True,
    'KickedFromSquadron': True,
    'LeftSquadron': True,
    'SharedBookmarkToSquadron': False,
    'SquadronCreated': True,
    'SquadronDemotion': True,
    'SquadronPromotion': True,
    'WonATrophyForSquadron': False,
    'PowerplayCollect': False,
    'PowerplayDefect': True,
    'PowerplayDeliver': False,
    'PowerplayFastTrack': False,
    'PowerplayJoin': True,
    'PowerplayLeave': True,
    'PowerplaySalary': False,
    'PowerplayVote': False,
    'PowerplayVoucher': False,

    # Exploration
    'HGECandidateFound': False,
    'HighValueLandmarksBody': False,
    'CodexEntry': True,
    'DiscoveryScan': False,
    'Scan': False,
    'FSSAllBodiesFound': False,
    'FSSBodySignals': False,
    'FSSBiologicalSignals': True,
    'FSSDiscoveryScan': False,
    'FirstPlayerSystemDiscovered':False,
    'FleetCarrierDiscovered': False,
    'ResourceExtractionDiscovered': False,
    'InstallationDiscovered': False,
    'NavBeaconDiscovered': False,
    'TouristBeaconDiscovered': False,
    'MegashipDiscovered': False,
    'GenericDiscovered': False,
    'OutpostDiscovered': False,
    'CombatDiscovered': False,
    'StationDiscovered': False,
    'UnknownSignalDiscovered': False,
    'MaterialCollected': False,
    'MaterialDiscarded': False,
    'MaterialDiscovered': False,
    'MultiSellExplorationData': False,
    'NavBeaconScan': True,
    'BuyExplorationData': False,
    'SAAScanComplete': False,
    'SAASignalsFound': False,
    'ScanBaryCentre': False,
    'SellExplorationData': False,
    'Screenshot': True,
    'ApproachBody': True,
    'LeaveBody': True,
    'Liftoff': True,
    'Touchdown': True,
    'DatalinkScan': False,
    'DatalinkVoucher': False,
    'DataScanned': True,
    'Scanned': False,
    'USSDrop': False,

    # Quests & Missions
    'quest': True,
    'MissionAbandoned': True,
    'MissionAccepted': True,
    'MissionCompleted': True,
    'MissionFailed': True,
    'MissionRedirected': True,
}


def to_event_reactions(source: dict[str, bool], hidden: list[str] | None = None) -> dict[str, str]:
    hidden_set = set(hidden or [])
    reactions: dict[str, str] = {}
    for key, value in source.items():
        if key in hidden_set:
            reactions[key] = "hidden"
        else:
            reactions[key] = "on" if value else "off"
    return reactions


default_event_reactions = to_event_reactions(game_events, ["Idle"])


default_allowed_actions: dict[str, bool] = {
    # Ship
    'fireWeapons': True,
    'setSpeed': True,
    'deployHeatSink': True,
    'deployHardpointToggle': True,
    'managePowerDistribution': True,
    'plotToTarget': True,
    'galaxyMapOpenOrClose': True,
    'systemMapOpenOrClose': True,
    'targetShip': True,
    'toggleWingNavLock': True,
    'cycle_fire_group': True,
    'shipSpotLightToggle': True,
    'fireChaffLauncher': True,
    'engineBoost': True,
    'nightVisionToggle': True,
    'targetSubmodule': True,
    'chargeECM': True,
    'chargeFieldNeutraliser': True,
    'npcOrder': True,
    # Main ship
    'Change_ship_HUD_mode': True,
    'launchSLF': True,
    'deploySRV': True,
    'disembark': True,
    'FsdJump': True,
    'target_next_system_in_route': True,
    'toggleCargoScoop': True,
    'ejectAllCargo': True,
    'landingGearToggle': True,
    'useShieldCell': True,
    'requestDocking': True,
    'liftoff': True,
    # Station
    'stationServices': True,
    # Fighter
    'fighterRequestDock': True,
    # Nomad
    'requestDockingNomad': True,
    'recallDismissShipNomad': True,
    # SRV
    'dockSRV': True,
    'toggleDriveAssist': True,
    'fireWeaponsBuggy': True,
    'autoBreak': True,
    'headlights': True,
    'nightVisionToggleBuggy': True,
    'toggleTurret': True,
    'selectTargetBuggy': True,
    'managePowerDistributionBuggy': True,
    'toggleCargoScoopBuggy': True,
    'ejectAllCargoBuggy': True,
    'recallDismissShipBuggy': True,
    'plotToTargetBuggy': True,
    'galaxyMapOpenOrCloseBuggy': True,
    'systemMapOpenOrCloseBuggy': True,
    # On foot
    'embark': True,
    'primaryInteractHumanoid': True,
    'secondaryInteractHumanoid': True,
    'equipGearHumanoid': True,
    'toggleFlashlightHumanoid': True,
    'toggleNightVisionHumanoid': True,
    'toggleShieldsHumanoid': True,
    'clearAuthorityLevelHumanoid': True,
    'healthPackHumanoid': True,
    'batteryHumanoid': True,
    'galaxyMapOpenOrCloseHumanoid': True,
    'systemMapOpenOrCloseHumanoid': True,
    'recallDismissShipHumanoid': True,
    # Global
    'textMessage': True,
    'getVisuals': True,
}


class CharacterTTSDistortionConfig(TypedDict, total=False):
    enabled: bool
    drive: float
    clip: float
    mix: float
    mode: Literal['tanh', 'hard']


class CharacterTTSFilterConfig(TypedDict, total=False):
    enabled: bool
    cutoff: float


class CharacterTTSChorusConfig(TypedDict, total=False):
    enabled: bool
    delay_ms: float
    depth_ms: float
    rate_hz: float
    mix: float


class CharacterTTSReverbConfig(TypedDict, total=False):
    enabled: bool
    mix: float
    tail: float


class CharacterTTSGlitchConfig(TypedDict, total=False):
    enabled: bool
    probability: float
    repeat_min: int
    repeat_max: int
    min_seconds: float
    max_seconds: float
    detune_base: float
    detune_peak: float


class CharacterTTSTimePitchConfig(TypedDict, total=False):
    enabled: bool
    pitch_shift_semitones: float
    time_stretch: float


class CharacterTTSEffectsConfig(TypedDict, total=False):
    distortion: CharacterTTSDistortionConfig
    lowpass: CharacterTTSFilterConfig
    highpass: CharacterTTSFilterConfig
    chorus: CharacterTTSChorusConfig
    reverb: CharacterTTSReverbConfig
    glitch: CharacterTTSGlitchConfig
    time_pitch: CharacterTTSTimePitchConfig


class CharacterTTSPostprocessingConfig(TypedDict, total=False):
    volume: float
    effects: CharacterTTSEffectsConfig


class CharacterTTSSettings(TypedDict, total=False):
    voice: str
    speed: str | float
    voice_instruction: str
    postprocessing: CharacterTTSPostprocessingConfig


TTS_ENVIRONMENT_EFFECTS_OVERHEATING: CharacterTTSPostprocessingConfig = {
    "volume": 1.0,
    "effects": {
        "distortion": {
            "enabled": True,
            "drive": 18.0,
            "clip": 0.45,
            "mix": 0.9,
            "mode": 'tanh',
        },
        "lowpass": {
            "enabled": False,
            "cutoff": 4560.0,
        },
        "highpass": {
            "enabled": False,
            "cutoff": 1060.0,
        },
        "chorus": {
            "enabled": False,
        },
        "reverb": {
            "enabled": False,
        },
        "glitch": {
            "enabled": True,
            "probability": 0.08,
            "repeat_min": 2,
            "repeat_max": 5,
            "min_seconds": 0.06,
            "max_seconds": 0.25,
            "detune_base": 2.0,
            "detune_peak": 6.0,
        },
        "time_pitch": {
            "enabled": False,
        },
    },
}


TTS_ENVIRONMENT_EFFECTS_ON_FOOT: CharacterTTSPostprocessingConfig = {
    "volume": 1.0,
    "effects": {
        "distortion": {
            "enabled": True,
            "drive": 22.0,
            "clip": 0.3,
            "mix": 0.28,
            "mode": 'tanh',
        },
        "lowpass": {
            "enabled": True,
            "cutoff": 4300.0,
        },
        "highpass": {
            "enabled": True,
            "cutoff": 260.0,
        },
        "chorus": {
            "enabled": False,
        },
        "reverb": {
            "enabled": False,
        },
        "glitch": {
            "enabled": False,
        },
        "time_pitch": {
            "enabled": False,
        },
    },
}


TTS_ENVIRONMENT_EFFECTS_IN_SRV: CharacterTTSPostprocessingConfig = {
    "volume": 1.0,
    "effects": {
        "distortion": {
            "enabled": True,
            "drive": 6.5,
            "clip": 0.98,
            "mix": 0.22,
            "mode": 'tanh',
        },
        "lowpass": {
            "enabled": True,
            "cutoff": 5200.0,
        },
        "highpass": {
            "enabled": True,
            "cutoff": 220.0,
        },
        "chorus": {
            "enabled": False,
        },
        "reverb": {
            "enabled": True,
            "mix": 0.16,
            "tail": 0.18,
        },
        "glitch": {
            "enabled": False,
        },
        "time_pitch": {
            "enabled": False,
        },
    },
}


def get_default_character_tts_postprocessing() -> CharacterTTSPostprocessingConfig:
    return {
        "volume": 1.0,
        "effects": {
            "chorus": {
                "enabled": False,
                "delay_ms": 25.0,
                "depth_ms": 12.0,
                "rate_hz": 0.25,
                "mix": 0.5,
            },
            "reverb": {
                "enabled": False,
                "mix": 0.20,
                "tail": 0.18,
            },
            "distortion": {
                "enabled": False,
                "drive": 2.0,
                "clip": 0.20,
                "mix": 1.0,
                "mode": 'tanh',
            },
            "lowpass": {
                "enabled": False,
                "cutoff": 5000.0,
            },
            "highpass": {
                "enabled": False,
                "cutoff": 120.0,
            },
            "glitch": {
                "enabled": False,
                "probability": 0.04,
                "repeat_min": 2,
                "repeat_max": 4,
                "min_seconds": 0.05,
                "max_seconds": 0.20,
                "detune_base": 4.0,
                "detune_peak": 12.0,
            },
            "time_pitch": {
                "enabled": False,
                "pitch_shift_semitones": 0.0,
                "time_stretch": 1.0,
            },
        },
    }


def _map_character_tts_distortion(raw: object) -> CharacterTTSDistortionConfig:
    distortion: CharacterTTSDistortionConfig = {
        "enabled": False,
        "drive": 2.0,
        "clip": 0.20,
        "mix": 1.0,
        "mode": 'tanh',
    }
    if not isinstance(raw, dict):
        return distortion

    if isinstance(raw.get('enabled'), bool):
        distortion['enabled'] = raw['enabled']
    if isinstance(raw.get('drive'), (int, float)):
        distortion['drive'] = float(raw['drive'])
    if isinstance(raw.get('clip'), (int, float)):
        distortion['clip'] = float(raw['clip'])
    if isinstance(raw.get('mix'), (int, float)):
        distortion['mix'] = float(raw['mix'])
    if raw.get('mode') in ('tanh', 'hard'):
        distortion['mode'] = raw['mode']
    return distortion


def _map_character_tts_filter(raw: object, cutoff: float) -> CharacterTTSFilterConfig:
    filter_config: CharacterTTSFilterConfig = {
        "enabled": False,
        "cutoff": cutoff,
    }
    if not isinstance(raw, dict):
        return filter_config

    if isinstance(raw.get('enabled'), bool):
        filter_config['enabled'] = raw['enabled']
    if isinstance(raw.get('cutoff'), (int, float)):
        filter_config['cutoff'] = float(raw['cutoff'])
    return filter_config


def _map_character_tts_chorus(raw: object) -> CharacterTTSChorusConfig:
    chorus: CharacterTTSChorusConfig = {
        "enabled": False,
        "delay_ms": 25.0,
        "depth_ms": 12.0,
        "rate_hz": 0.25,
        "mix": 0.5,
    }
    if not isinstance(raw, dict):
        return chorus

    if isinstance(raw.get('enabled'), bool):
        chorus['enabled'] = raw['enabled']
    if isinstance(raw.get('delay_ms'), (int, float)):
        chorus['delay_ms'] = float(raw['delay_ms'])
    if isinstance(raw.get('depth_ms'), (int, float)):
        chorus['depth_ms'] = float(raw['depth_ms'])
    if isinstance(raw.get('rate_hz'), (int, float)):
        chorus['rate_hz'] = float(raw['rate_hz'])
    if isinstance(raw.get('mix'), (int, float)):
        chorus['mix'] = float(raw['mix'])
    return chorus


def _map_character_tts_reverb(raw: object) -> CharacterTTSReverbConfig:
    reverb: CharacterTTSReverbConfig = {
        "enabled": False,
        "mix": 0.20,
        "tail": 0.18,
    }
    if not isinstance(raw, dict):
        return reverb

    if isinstance(raw.get('enabled'), bool):
        reverb['enabled'] = raw['enabled']
    if isinstance(raw.get('mix'), (int, float)):
        reverb['mix'] = float(raw['mix'])
    if isinstance(raw.get('tail'), (int, float)):
        reverb['tail'] = float(raw['tail'])
    return reverb


def _map_character_tts_glitch(raw: object) -> CharacterTTSGlitchConfig:
    glitch: CharacterTTSGlitchConfig = {
        "enabled": False,
        "probability": 0.04,
        "repeat_min": 2,
        "repeat_max": 4,
        "min_seconds": 0.05,
        "max_seconds": 0.20,
        "detune_base": 4.0,
        "detune_peak": 12.0,
    }
    if not isinstance(raw, dict):
        return glitch

    if isinstance(raw.get('enabled'), bool):
        glitch['enabled'] = raw['enabled']
    if isinstance(raw.get('probability'), (int, float)):
        glitch['probability'] = float(raw['probability'])
    if isinstance(raw.get('repeat_min'), int):
        glitch['repeat_min'] = raw['repeat_min']
    if isinstance(raw.get('repeat_max'), int):
        glitch['repeat_max'] = raw['repeat_max']
    if isinstance(raw.get('min_seconds'), (int, float)):
        glitch['min_seconds'] = float(raw['min_seconds'])
    if isinstance(raw.get('max_seconds'), (int, float)):
        glitch['max_seconds'] = float(raw['max_seconds'])
    if isinstance(raw.get('detune_base'), (int, float)):
        glitch['detune_base'] = float(raw['detune_base'])
    if isinstance(raw.get('detune_peak'), (int, float)):
        glitch['detune_peak'] = float(raw['detune_peak'])
    return glitch


def _map_character_tts_time_pitch(raw: object) -> CharacterTTSTimePitchConfig:
    time_pitch: CharacterTTSTimePitchConfig = {
        "enabled": False,
        "pitch_shift_semitones": 0.0,
        "time_stretch": 1.0,
    }
    if not isinstance(raw, dict):
        return time_pitch

    if isinstance(raw.get('enabled'), bool):
        time_pitch['enabled'] = raw['enabled']
    if isinstance(raw.get('pitch_shift_semitones'), (int, float)):
        time_pitch['pitch_shift_semitones'] = float(raw['pitch_shift_semitones'])
    if isinstance(raw.get('time_stretch'), (int, float)):
        time_pitch['time_stretch'] = float(raw['time_stretch'])
    return time_pitch


def _map_character_tts_effects(raw: object) -> CharacterTTSEffectsConfig:
    if not isinstance(raw, dict):
        raw = {}

    return {
        "distortion": _map_character_tts_distortion(raw.get('distortion')),
        "lowpass": _map_character_tts_filter(raw.get('lowpass'), 5000.0),
        "highpass": _map_character_tts_filter(raw.get('highpass'), 120.0),
        "chorus": _map_character_tts_chorus(raw.get('chorus')),
        "reverb": _map_character_tts_reverb(raw.get('reverb')),
        "glitch": _map_character_tts_glitch(raw.get('glitch')),
        "time_pitch": _map_character_tts_time_pitch(raw.get('time_pitch')),
    }


def map_character_tts_postprocessing(raw: object) -> CharacterTTSPostprocessingConfig:
    postprocessing: CharacterTTSPostprocessingConfig = {
        "volume": 1.0,
        "effects": _map_character_tts_effects(None),
    }
    if not isinstance(raw, dict):
        return postprocessing

    if isinstance(raw.get('volume'), (int, float)):
        postprocessing['volume'] = float(raw['volume'])
    postprocessing['effects'] = _map_character_tts_effects(raw.get('effects'))
    return postprocessing


class WeaponType(TypedDict):
    name: str
    fire_group: int
    is_primary: bool  # primary or secondary fire
    is_combat: bool  # combat or analysis mode
    action: str  # 'fire', 'start', or 'stop'
    duration: float  # Duration to hold fire button in seconds (for fire action only)
    repetitions: int  # Number of additional repetitions (0 = single action)
    target_submodule: str  # Target submodule (empty string for None)


class Character(TypedDict, total=False):
    plugin_guid: str
    plugin_character_id: str
    plugin_settings: dict[str, dict[str, Any]]
    color: str
    name: str
    character: str
    personality_preset: str
    personality_verbosity: int
    personality_vulgarity: int
    personality_empathy: int
    personality_formality: int
    personality_confidence: int
    personality_ethical_alignment: str
    personality_moral_alignment: str
    personality_tone: str
    personality_character_inspiration: str
    personality_language: str
    personality_knowledge_pop_culture: bool
    personality_knowledge_scifi: bool
    personality_knowledge_history: bool
    tts_voice_settings: dict[str, dict[str, Any]]
    tts_speed: str
    tts_postprocessing: CharacterTTSPostprocessingConfig
    tts_environment_damage_effects_var: bool
    tts_environment_helmet_effects_var: bool
    tts_environment_srv_effects_var: bool
    avatar: str  # Absolute file path for the avatar image
    event_reactions: dict[str, str]
    event_reaction_enabled_var: bool
    react_to_text_local_var: bool
    react_to_text_starsystem_var: bool
    react_to_text_npc_var: bool
    react_to_text_squadron_var: bool
    react_to_material: str
    react_to_danger_mining_var: bool
    react_to_danger_onfoot_var: bool
    react_to_danger_supercruise_var: bool
    idle_timeout_var: int
    bounty_scanned_min_bounty_var: int


class Config(TypedDict):
    config_version: int
    api_key: str
    commander_name: str
    characters: List[Character]
    active_character_index: int
    multicrew_enabled: bool
    active_characters: NotRequired[list[int]]
    llm_provider: str
    agent_llm_provider: str
    agent_llm_max_tries: int
    mute_search: bool
    vision_provider: str
    stt_provider: str
    stt_required_word: str
    tts_provider: str
    # Embedding settings
    embedding_provider: str
    vision_var: bool
    ptt_var: Literal['voice_activation', 'push_to_talk', 'push_to_mute', 'toggle']
    ptt_inverted_var: bool
    mute_during_response_var: bool
    game_actions_var: bool
    web_search_actions_var: bool
    ui_actions_var: bool
    use_action_cache_var: bool
    allowed_actions: dict[str, bool]
    discovery_primary_var: bool
    discovery_firegroup_var: int  # 0 keeps the current firegroup; 1-8 select one
    weapon_types: list[WeaponType]
    in_system_navigation: bool
    # Chat channel tab settings (whether channel has its own tab in-game)
    chat_local_tabbed_var: bool
    chat_wing_tabbed_var: bool
    chat_system_tabbed_var: bool
    chat_squadron_tabbed_var: bool
    chat_direct_tabbed_var: bool
    ptt_key: str
    ptt_key_secondary: str
    input_device_name: str
    output_device_name: str
    output_volume_multiplier: float
    cn_autostart: bool
    ed_journal_path: str
    ed_appdata_path: str
    linux_edcp: bool
    qol_autobrake: bool  # Quality of life: Auto brake when approaching stations
    qol_autoscan: bool  # Quality of life: Auto scan when entering new systems
    qol_autoboost: bool  # Quality of life: Boost when dropping near a station
    prefer_primary_bindings: bool  # Prefer primary keybinds over secondary entries
    
    # Overlay settings
    overlay_show_avatar: bool
    overlay_show_hud: bool
    genui_locked: bool
    overlay_show_chat: bool
    overlay_mode: Literal['disabled', 'desktop', 'standalone', 'vr', 'both']
    overlay_position: Literal['left', 'right', 'left-medium', 'left-small', 'right-medium', 'right-small']
    overlay_screen_id: int
    overlay_standalone_transparent: bool
    overlay_standalone_background_color: str
    overlay_vr_size_meters: float
    overlay_vr_anchor: Literal['head', 'world']
    overlay_vr_horizontal_offset: float
    overlay_vr_vertical_offset: float
    overlay_vr_distance_offset: float
    overlay_vr_tilt_degrees: float
    overlay_vr_yaw_degrees: float
    overlay_vr_curvature: float
    
    enable_remote_tracing: bool

    plugin_settings: dict[str, Any]
    pngtuber: bool


def get_cn_appdata_path() -> str:
    return os.getcwd()


def get_ed_journals_path(config: Config) -> str:
    """Returns the path of the Elite Dangerous journal and state files"""
    if config.get('ed_journal_path'):
        path = os.path.abspath(config['ed_journal_path'])
        return path

    if platform.system() != "Windows":
        return os.getcwd()

    from . import WindowsKnownPaths as winpaths
    saved_games = winpaths.get_path(winpaths.FOLDERID.SavedGames, winpaths.UserHandle.current)
    if saved_games is None:
        raise FileNotFoundError("Saved Games folder not found")
    return saved_games + "\\Frontier Developments\\Elite Dangerous"


def get_ed_appdata_path(config: Config) -> str:
    """Returns the path of the Elite Dangerous appdata folder"""
    if config.get('ed_appdata_path'):
        path = os.path.abspath(config['ed_appdata_path'])
        return path

    if platform.system() != "Windows":
        return os.getcwd()

    from os import environ
    return environ.get('LOCALAPPDATA', '') + "\\Frontier Developments\\Elite Dangerous"

_hud_color_matrix: HudColorMatrix | None = None


def load_hud_color_matrix(config: Config) -> HudColorMatrix:
    global _hud_color_matrix
    if _hud_color_matrix is None:
        _hud_color_matrix = HudColorMatrix.load_from_appdata(get_ed_appdata_path(config))
    return _hud_color_matrix


def get_asset_path(filename: str) -> str:
    assets_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '../assets'))
    if hasattr(sys, 'frozen'):
        assets_dir = os.path.abspath(
            os.path.join(os.path.dirname(__file__), '../assets'))

    return os.path.join(assets_dir, filename)


LEGACY_PROVIDER_SETTING_KEYS = (
    'llm_api_key', 'llm_endpoint', 'llm_model_name', 'llm_reasoning_effort', 'llm_temperature',
    'agent_llm_model_name', 'agent_llm_reasoning_effort', 'agent_llm_endpoint',
    'agent_llm_api_key', 'agent_llm_temperature',
    'vision_model_name', 'vision_endpoint', 'vision_api_key', 'vision_temperature', 'vision_reasoning_effort',
    'stt_model_name', 'stt_api_key', 'stt_endpoint', 'stt_language', 'stt_custom_prompt',
    'tts_model_name', 'tts_api_key', 'tts_endpoint',
    'embedding_model_name', 'embedding_endpoint', 'embedding_api_key',
)


def _migrate_provider_selection(
    data: dict,
    selector: str,
    legacy_provider: str,
    plugin_guid: str,
    provider_id: str,
    mappings: dict[str, str],
    *,
    shared_api_key: bool = False,
    api_key_target: str | None = None,
) -> None:
    if data.get(selector) != legacy_provider:
        return
    _copy_provider_settings(
        data, plugin_guid, mappings,
        shared_api_key=shared_api_key,
        api_key_target=api_key_target,
    )
    data[selector] = f'plugin:{plugin_guid}:{provider_id}'


def _copy_provider_settings(
    data: dict,
    plugin_guid: str,
    mappings: dict[str, str],
    *,
    shared_api_key: bool = False,
    api_key_target: str | None = None,
) -> None:
    plugin_settings = data.setdefault('plugin_settings', {}).setdefault(plugin_guid, {})
    # This is the legacy-provider handoff, not a plugin schema upgrade. Leave
    # settings_version untouched so the owning plugin can migrate from version 0.
    if shared_api_key:
        legacy_key = next((
            data[source] for target, source in mappings.items()
            if target.endswith('_api_key') and isinstance(data.get(source), str) and data[source]
        ), '') or data.get('api_key') or ''
        if not plugin_settings.get('api_key') and legacy_key:
            plugin_settings['api_key'] = legacy_key
            plugin_settings.setdefault('legacy_shared_api_key', legacy_key)
        else:
            plugin_settings.setdefault('api_key', '')
    for target, source in mappings.items():
        inherits_legacy_key = (
            shared_api_key and target.endswith('_api_key') and data.get('api_key')
            and 'legacy_shared_api_key' in plugin_settings
        )
        if target not in plugin_settings and (source in data or inherits_legacy_key):
            # Before plugins, each role's non-empty override preceded the global
            # credential. Save the effective key so empty overrides still inherit
            # the original global key, even when another role uses a different key.
            if shared_api_key and target.endswith('_api_key'):
                plugin_settings[target] = data.get(source) or data.get('api_key', '')
            else:
                plugin_settings[target] = data[source]
    if api_key_target and not plugin_settings.get(api_key_target):
        plugin_settings[api_key_target] = data.get('api_key', '')


def _prefixed_provider_mappings(prefix: str, mappings: dict[str, str]) -> dict[str, str]:
    prefixed = {}
    for target, source in mappings.items():
        suffix = target
        for role_prefix in ('agent_llm_', 'embedding_', 'llm_', 'vlm_', 'stt_', 'tts_'):
            if target.startswith(role_prefix):
                suffix = target[len(role_prefix):]
                break
        prefixed[f'{prefix}_{suffix}'] = source
    return prefixed


def _provider_from_legacy_endpoint(endpoint: object) -> str | None:
    if not isinstance(endpoint, str):
        return None
    hostname = (urlparse(endpoint).hostname or '').lower()
    if hostname == 'api.openai.com':
        return 'openai'
    if hostname == 'generativelanguage.googleapis.com':
        return 'google-ai-studio'
    if hostname == 'openrouter.ai':
        return 'openrouter'
    if hostname == 'api.mistral.ai':
        return 'mistral'
    if hostname in {'127.0.0.1', 'localhost'}:
        return 'local-ai-server'
    return None


def migrate(data: dict) -> dict:
    legacy_game_events = data.get('game_events', game_events)
    if not isinstance(legacy_game_events, dict) or any(isinstance(value, dict) for value in legacy_game_events.values()):
        legacy_game_events = game_events
    # Convert the legacy enable flag without discarding an already-migrated
    # plugin selection when vision is temporarily disabled.
    vision_provider = data.get('vision_provider')
    if (
        'vision_var' in data and not data.get('vision_var')
        and not (isinstance(vision_provider, str) and vision_provider.startswith('plugin:'))
    ):
        data['vision_provider'] = 'none'
    
    if 'config_version' not in data or data['config_version'] is None:
        data['config_version'] = 1

        # Migrate old character format to new characters array
        if 'characters' in data and len(data['characters']) > 0:
            for i, character in enumerate(data['characters']):
                if character['name'] != 'Default':
                    #merge character attributes
                    new_attributes = {
                        "event_reaction_enabled_var": data.get('event_reaction_enabled_var', True),
                        "react_to_text_local_var": data.get('react_to_text_local_var', True),
                        "react_to_text_starsystem_var": data.get('react_to_text_starsystem_var', True),
                        "react_to_text_npc_var": data.get('react_to_text_npc_var', False),
                        "react_to_text_squadron_var": data.get('react_to_text_squadron_var', True),
                        "react_to_material": data.get('react_to_material', 'opal, diamond, alexandrite'),
                        "react_to_danger_mining_var": data.get('react_to_danger_mining_var', False),
                        "react_to_danger_onfoot_var": data.get('react_to_danger_onfoot_var', False),
                        "react_to_danger_supercruise_var": data.get('react_to_danger_supercruise_var', False),
                        "idle_timeout_var": data.get('idle_timeout_var', 300)
                    }

                    data['characters'][i] = {**character, **new_attributes}
                    
        if 'characters' not in data or len(data.get('characters', [])) == 0:
            print("Migrating old character format to new characters array")
            data['characters'] = []

            # If we have a character name, create a character entry
            character = {
                "name": 'Migrated',
                "character": data.get('character', ''),
                "personality_preset": data.get('personality_preset', 'custom'),
                "personality_verbosity": data.get('personality_verbosity', 50),
                "personality_vulgarity": data.get('personality_vulgarity', 0),
                "personality_empathy": data.get('personality_empathy', 50),
                "personality_formality": data.get('personality_formality', 50),
                "personality_confidence": data.get('personality_confidence', 50),
                "personality_ethical_alignment": data.get('personality_ethical_alignment', 'neutral'),
                "personality_moral_alignment": data.get('personality_moral_alignment', 'neutral'),
                "personality_tone": data.get('personality_tone', 'serious'),
                "personality_character_inspiration": data.get('personality_character_inspiration', ''),
                "personality_language": data.get('personality_language', ''),
                "personality_knowledge_pop_culture": data.get('personality_knowledge_pop_culture', False),
                "personality_knowledge_scifi": data.get('personality_knowledge_scifi', False),
                "personality_knowledge_history": data.get('personality_knowledge_history', False),
                "tts_voice": 'en-US-AvaMultilingualNeural' if data.get('tts_voice', 'en-US-AvaMultilingualNeural') == 'en-GB-SoniaNeural' else data.get('tts_voice', 'en-US-AvaMultilingualNeural'),
                "tts_speed": data.get('tts_speed', "1.2"),
                "tts_prompt": data.get('tts_prompt', ""),
                "event_reactions": to_event_reactions(legacy_game_events, ["Idle"]),
                "event_reaction_enabled_var": data.get('event_reaction_enabled_var', True),
                "react_to_text_local_var": data.get('react_to_text_local_var', True),
                "react_to_text_starsystem_var": data.get('react_to_text_starsystem_var', True),
                "react_to_text_npc_var": data.get('react_to_text_npc_var', False),
                "react_to_text_squadron_var": data.get('react_to_text_squadron_var', True),
                "react_to_material": data.get('react_to_material', 'opal, diamond, alexandrite'),
                "react_to_danger_mining_var": data.get('react_to_danger_mining_var', False),
                "react_to_danger_onfoot_var": data.get('react_to_danger_onfoot_var', False),
                "react_to_danger_supercruise_var": data.get('react_to_danger_supercruise_var', False),
                "idle_timeout_var": data.get('idle_timeout_var', 300)
            }
            print(f"Created character from existing settings: {character['name']}")
            data['characters'].append(character)
            data['active_character_index'] = 1

        data.setdefault('active_character_index', 0)
        if data['active_character_index'] + 1 > len(data['characters']):
            data['active_character_index'] = len(data['characters']) - 1

        if 'game_events' in data:
            for character in data['characters']:
                legacy_disabled = character.get('disabled_game_events', [])
                character['event_reactions'] = to_event_reactions(legacy_game_events, legacy_disabled)
                character.pop('game_events', None)
                character.pop('disabled_game_events', None)
            data.pop('game_events', None)

        # Ensure default values are properly set
        if 'commander_name' not in data or data['commander_name'] is None:
            data['commander_name'] = ""

        if 'llm_provider' in data and data['llm_provider'] == 'openai':
            if 'llm_model_name' in data and data['llm_model_name'] == 'gpt-4o-mini':
                data['llm_model_name'] = 'gpt-4.1-mini'

        if len(data['characters']) > 0 and data['characters'][0]['name'] != 'Default':
            # Insert default character at beginning
            data['characters'].insert(0, getDefaultCharacter(cast(Config, data)))
            # Adjust active character index if it exists
            if 'active_character_index' in data:
                data['active_character_index'] += 1

    if data['config_version'] == 1:
        data['config_version'] = 2

        if len(data.get('characters', [])) > 0:
            data['characters'][0]['event_reactions'] = default_event_reactions

    if data['config_version'] < 3:
        data['config_version'] = 3

        if isinstance(data.get('ptt_var'), bool):
            data['ptt_var'] = 'push_to_talk' if data.get('ptt_var') else 'voice_activation'

    if data['config_version'] < 4:
        data['config_version'] = 4

        if 'llm_provider' in data and data['llm_provider'] == 'google-ai-studio':
            if 'llm_model_name' in data and (
                    data['llm_model_name'] == 'gemini-2.5-flash-preview-05-20'
                or data['llm_model_name'] == 'gemini-2.5-flash-preview-04-17'
                or data['llm_model_name'] == 'gemini-2.0-flash'
            ):
                data['llm_model_name'] = 'gemini-2.5-flash'

    if data['config_version'] < 5:
        data['config_version'] = 5

        if len(data.get('characters', [])) > 0:
            data['characters'][0]['character'] = "Keep your responses extremely brief and minimal. Maintain a professional and serious tone in all responses. Stick to factual information. You are COVAS:NEXT (Cockpit Voice Assistant: Neurally Enhanced eXploration Terminal) - professional, efficient, and no-nonsense. Provides essential information without unnecessary elaboration. Focuses on factual data and operational status. 'Destination reached.' 'Fuel level acceptable.' Clean, precise communication. Adopt their speech patterns, mannerisms, and viewpoints. Your name is COVAS:NEXT. Always respond in English regardless of the language spoken to you. Balance emotional understanding with factual presentation. Use everyday language that balances casual and professional tones. Project an air of expertise and certainty when providing information. Adhere strictly to rules, regulations, and established protocols. Prioritize helping others and promoting positive outcomes in all situations. I am {commander_name}, pilot of this ship."
            data['characters'][0]['personality_character_inspiration'] = "COVAS:NEXT (Cockpit Voice Assistant: Neurally Enhanced eXploration Terminal) - professional, efficient, and no-nonsense. Provides essential information without unnecessary elaboration. Focuses on factual data and operational status. 'Destination reached.' 'Fuel level acceptable.' Clean, precise communication."

    if data['config_version'] < 6:
        data['config_version'] = 6

        if data.get("llm_provider"):
            if data['llm_provider'] == 'openai':
                data['embedding_provider'] = data['llm_provider']
                data["embedding_endpoint"] = "https://api.openai.com/v1"
                data["embedding_model_name"] = "text-embedding-3-small"
                data["embedding_api_key"] = data.get("llm_api_key") or data.get("api_key", '')
            elif data['llm_provider'] == 'google-ai-studio':
                data['embedding_provider'] = data['llm_provider']
                data["embedding_endpoint"] = "https://generativelanguage.googleapis.com/v1beta"
                data["embedding_model_name"] = "gemini-embedding-001"
                data["embedding_api_key"] = data.get("llm_api_key") or data.get("api_key", '')
            elif data['llm_provider'] == 'local-ai-server':
                data['embedding_provider'] = data['llm_provider']
                data["embedding_endpoint"] = "http://127.0.0.1:8080"
                data["embedding_model_name"] = "text-embedding-3-small"
                data["embedding_api_key"] = ''
            else:
                data['embedding_provider'] = 'none'
        else:
            data['embedding_provider'] = 'none'

    if data['config_version'] < 7:
        data['config_version'] = 7

        data.setdefault('agent_llm_provider', data.get('llm_provider', 'openai'))
        data.setdefault('agent_llm_model_name', data.get('llm_model_name', 'gpt-4.1-mini'))
        data.setdefault('agent_llm_endpoint', data.get('llm_endpoint', "https://api.openai.com/v1"))
        data.setdefault('agent_llm_api_key', data.get('llm_api_key', ''))
        data.setdefault('agent_llm_temperature', data.get('llm_temperature', 1.0))
        data['agent_llm_max_tries'] = 7

    if data['config_version'] < 8:
        data['config_version'] = 8
        
        provider = data.get('agent_llm_provider', 'openai')
        model = data.get('agent_llm_model_name', 'gpt-4.1-mini')
        
        reasoning_effort = 'default'
        
        if provider == 'openai':
            if model in ['gpt-5', 'gpt-5-mini', 'gpt-5-nano']:
                reasoning_effort = 'high'
            elif model == 'gpt-5.1':
                reasoning_effort = 'none'
            
        elif provider == 'google-ai-studio':
            if model in ['gemini-2.5-flash', 'gemini-2.5-flash-lite']:
                reasoning_effort = 'high'
            elif model in ['gemini-2.5-pro', 'gemini-3-flash-preview']:
                reasoning_effort = 'low'
                
        data['agent_llm_reasoning_effort'] = reasoning_effort

    if data['config_version'] < 9:
        data['config_version'] = 9
        
        provider = data.get('llm_provider', 'openai')
        model = data.get('llm_model_name', 'gpt-4.1-mini')
        
        reasoning_effort = 'default'
        
        if provider == 'openai':
            if model in ['gpt-5', 'gpt-5-mini', 'gpt-5-nano']:
                reasoning_effort = 'minimal'
            elif model == 'gpt-5.1':
                reasoning_effort = 'none'
            
        elif provider == 'google-ai-studio':
            if model in ['gemini-2.5-flash', 'gemini-2.5-flash-lite']:
                reasoning_effort = 'none'
            elif model == 'gemini-2.5-pro':
                reasoning_effort = 'low'
                
        data['llm_reasoning_effort'] = reasoning_effort


    if data['config_version'] < 10:
        data['config_version'] = 10

        for character in data.get('characters', []):
            # Legacy migration to add Idle to disabled list if needed
            current_game_events = character.get('game_events', {})
            if not current_game_events.get('Idle', False):
                disabled_events = character.get('disabled_game_events', [])
                if 'Idle' not in disabled_events:
                    disabled_events.append('Idle')
                character['disabled_game_events'] = disabled_events

    if data['config_version'] < 11:
        data['config_version'] = 11

        for character in data.get('characters', []):
            legacy_game_events = character.pop('game_events', None)
            legacy_disabled = character.pop('disabled_game_events', [])
            if legacy_game_events is not None:
                character['event_reactions'] = to_event_reactions(legacy_game_events, legacy_disabled)
            elif 'event_reactions' not in character:
                character['event_reactions'] = default_event_reactions

    if data['config_version'] < 12:
        data['config_version'] = 12

    if data['config_version'] < 13:
        data['config_version'] = 13

    if data['config_version'] < 14:
        data['config_version'] = 14
            
    if data['config_version'] < 15:
        data['config_version'] = 15
        
        # Set default TTSPostprocessing for each character
        for character in data.get('characters', []):
            if 'tts_postprocessing' not in character:
                character['tts_postprocessing'] = get_default_character_tts_postprocessing()

    if data['config_version'] < 16:
        data['config_version'] = 16

        for character in data.get('characters', []):
            if 'tts_environment_damage_effects_var' not in character:
                character['tts_environment_damage_effects_var'] = True
            if 'tts_environment_helmet_effects_var' not in character:
                character['tts_environment_helmet_effects_var'] = True
            if 'tts_environment_srv_effects_var' not in character:
                character['tts_environment_srv_effects_var'] = True

    if data['config_version'] < 15:
        data['config_version'] = 15

        for character in data.get('characters', []):
            character['bounty_scanned_min_bounty_var'] = character.get('bounty_scanned_min_bounty_var', 1)

    if data['config_version'] < 16:
        data['config_version'] = 16
        data.setdefault('overlay_mode', 'screen')
        data.setdefault('overlay_vr_size_meters', 0.9)
        data.setdefault('overlay_vr_anchor', 'head')

    if data['config_version'] < 17:
        data['config_version'] = 17
        if data.get('overlay_mode') == 'screen':
            data['overlay_mode'] = 'desktop'
        if data.get('overlay_mode') == 'vr' and data.get('overlay_vr_streamer_mode'):
            data['overlay_mode'] = 'both'
        data.pop('overlay_vr_streamer_mode', None)

    if data['config_version'] < 20:
        data['config_version'] = 20
        data['allowed_actions'] = default_allowed_actions.copy()

    if data['config_version'] < 21:
        data['config_version'] = 21

    legacy_tools_var = data.get('tools_var')

    if data['config_version'] < 22:
        openai_guid = '7f6f8e98-576f-4d1d-9d87-0f8f7f2f3c61'
        google_guid = '51f1df0c-479d-4f0f-a585-57c08d9e1901'
        openrouter_guid = 'a9d9fb7a-18df-4602-bf7d-53f3486f7d18'
        compatible_guid = '64a79751-078d-48c6-9540-193afde6c469'
        edge_guid = 'e2d57ec0-56f5-45de-88ed-621d4a28d7b5'
        mistral_guid = 'd17f20f6-2514-4a1f-9e54-2a3c089f5c2b'

        llm_mappings = {
            'llm_model': 'llm_model_name', 'llm_temperature': 'llm_temperature',
            'llm_reasoning_effort': 'llm_reasoning_effort', 'llm_endpoint': 'llm_endpoint',
            'llm_api_key': 'llm_api_key',
        }
        agent_mappings = {
            'agent_llm_model': 'agent_llm_model_name', 'agent_llm_temperature': 'agent_llm_temperature',
            'agent_llm_reasoning_effort': 'agent_llm_reasoning_effort', 'agent_llm_endpoint': 'agent_llm_endpoint',
            'agent_llm_api_key': 'agent_llm_api_key',
        }
        vlm_mappings = {
            'vlm_model': 'vision_model_name', 'vlm_endpoint': 'vision_endpoint',
            'vlm_api_key': 'vision_api_key',
            'vlm_temperature': 'vision_temperature', 'vlm_reasoning_effort': 'vision_reasoning_effort',
        }
        stt_mappings = {
            'stt_model': 'stt_model_name', 'stt_endpoint': 'stt_endpoint',
            'stt_api_key': 'stt_api_key', 'stt_language': 'stt_language',
            'stt_prompt': 'stt_custom_prompt',
        }
        tts_mappings = {
            'tts_model': 'tts_model_name', 'tts_endpoint': 'tts_endpoint',
            'tts_api_key': 'tts_api_key',
        }
        embedding_mappings = {
            'embedding_model': 'embedding_model_name', 'embedding_endpoint': 'embedding_endpoint',
            'embedding_api_key': 'embedding_api_key',
        }

        legacy_mistral_slots = {
            'llm_provider': ('llm_endpoint', 'llm_model_name', 'llm_model'),
            'agent_llm_provider': ('agent_llm_endpoint', 'agent_llm_model_name', 'llm_model'),
            'vision_provider': ('vision_endpoint', 'vision_model_name', 'vlm_model'),
            'stt_provider': ('stt_endpoint', 'stt_model_name', 'stt_model'),
            'tts_provider': ('tts_endpoint', 'tts_model_name', 'tts_model'),
            'embedding_provider': ('embedding_endpoint', 'embedding_model_name', 'embedding_model'),
        }
        for selector, (endpoint_key, model_key, target_model_key) in legacy_mistral_slots.items():
            if data.get(selector) == 'mistral':
                mistral_settings = data.setdefault('plugin_settings', {}).setdefault(mistral_guid, {})
                mistral_settings.setdefault('api_key', data.get('api_key', ''))
                mistral_settings.setdefault('endpoint', data.get(endpoint_key, ''))
                mistral_settings.setdefault(target_model_key, data.get(model_key, ''))

        for legacy, guid in (('openai', openai_guid), ('google-ai-studio', google_guid)):
            _migrate_provider_selection(data, 'llm_provider', legacy, guid, 'llm', llm_mappings, shared_api_key=True)
            _migrate_provider_selection(data, 'agent_llm_provider', legacy, guid, 'agent-llm', agent_mappings, shared_api_key=True)
            _migrate_provider_selection(data, 'vision_provider', legacy, guid, 'vlm', vlm_mappings, shared_api_key=True)
            _migrate_provider_selection(data, 'stt_provider', legacy, guid, 'stt', stt_mappings, shared_api_key=True)
            _migrate_provider_selection(data, 'tts_provider', legacy, guid, 'tts', tts_mappings, shared_api_key=True)
            _migrate_provider_selection(data, 'embedding_provider', legacy, guid, 'embedding', embedding_mappings, shared_api_key=True)

        _migrate_provider_selection(data, 'llm_provider', 'mistral', mistral_guid, 'llm', llm_mappings, shared_api_key=True)
        _migrate_provider_selection(data, 'agent_llm_provider', 'mistral', mistral_guid, 'llm', llm_mappings, shared_api_key=True)
        _migrate_provider_selection(data, 'vision_provider', 'mistral', mistral_guid, 'vlm', vlm_mappings, shared_api_key=True)
        _migrate_provider_selection(data, 'stt_provider', 'mistral', mistral_guid, 'stt', stt_mappings, shared_api_key=True)
        _migrate_provider_selection(data, 'tts_provider', 'mistral', mistral_guid, 'tts', tts_mappings, shared_api_key=True)
        _migrate_provider_selection(data, 'embedding_provider', 'mistral', mistral_guid, 'embedding', embedding_mappings, shared_api_key=True)

        _migrate_provider_selection(data, 'llm_provider', 'openrouter', openrouter_guid, 'llm', llm_mappings, shared_api_key=True)
        _migrate_provider_selection(data, 'agent_llm_provider', 'openrouter', openrouter_guid, 'agent-llm', agent_mappings, shared_api_key=True)
        _migrate_provider_selection(data, 'tts_provider', 'edge-tts', edge_guid, 'tts', {})

        compatible_roles = [
            ('llm_provider', 'custom', 'custom-llm', 'custom_llm', llm_mappings),
            ('agent_llm_provider', 'custom', 'custom-agent-llm', 'custom_agent_llm', agent_mappings),
            ('vision_provider', 'custom', 'custom-vlm', 'custom_vlm', vlm_mappings),
            ('stt_provider', 'custom', 'custom-stt', 'custom_stt', stt_mappings),
            ('stt_provider', 'custom-multi-modal', 'custom-multimodal-stt', 'custom_multimodal_stt', stt_mappings),
            ('tts_provider', 'custom', 'custom-tts', 'custom_tts', tts_mappings),
            ('embedding_provider', 'custom', 'custom-embedding', 'custom_embedding', embedding_mappings),
            ('llm_provider', 'local-ai-server', 'local-llm', 'local_llm', llm_mappings),
            ('agent_llm_provider', 'local-ai-server', 'local-agent-llm', 'local_agent_llm', agent_mappings),
            ('vision_provider', 'local-ai-server', 'local-vlm', 'local_vlm', vlm_mappings),
            ('stt_provider', 'local-ai-server', 'local-stt', 'local_stt', stt_mappings),
            ('tts_provider', 'local-ai-server', 'local-tts', 'local_tts', tts_mappings),
            ('embedding_provider', 'local-ai-server', 'local-embedding', 'local_embedding', embedding_mappings),
        ]
        for selector, legacy, provider_id, prefix, mappings in compatible_roles:
            prefixed = _prefixed_provider_mappings(prefix, mappings)
            api_target = next((target for target in prefixed if target.endswith('_api_key')), None)
            _migrate_provider_selection(
                data, selector, legacy, compatible_guid, provider_id, prefixed,
                api_key_target=api_target,
            )

        # Preserve recognizable settings left behind by a previously selected built-in
        # without changing the user's current provider selection.
        legacy_roles = [
            ('llm_provider', 'llm_endpoint', 'llm', 'local_llm', llm_mappings),
            ('agent_llm_provider', 'agent_llm_endpoint', 'agent_llm', 'local_agent_llm', agent_mappings),
            ('vision_provider', 'vision_endpoint', 'vlm', 'local_vlm', vlm_mappings),
            ('stt_provider', 'stt_endpoint', 'stt', 'local_stt', stt_mappings),
            ('tts_provider', 'tts_endpoint', 'tts', 'local_tts', tts_mappings),
            ('embedding_provider', 'embedding_endpoint', 'embedding', 'local_embedding', embedding_mappings),
        ]
        legacy_provider_ids = {
            'openai', 'google-ai-studio', 'openrouter', 'mistral',
            'custom', 'custom-multi-modal', 'local-ai-server', 'edge-tts',
        }
        for selector, endpoint_key, role, local_prefix, mappings in legacy_roles:
            if data.get(selector) in legacy_provider_ids:
                continue
            inferred = _provider_from_legacy_endpoint(data.get(endpoint_key))
            if inferred in {'openai', 'google-ai-studio'}:
                guid = openai_guid if inferred == 'openai' else google_guid
                _copy_provider_settings(data, guid, mappings, shared_api_key=True)
            elif inferred == 'openrouter' and role in {'llm', 'agent_llm'}:
                _copy_provider_settings(data, openrouter_guid, mappings, shared_api_key=True)
            elif inferred == 'mistral':
                target_model = 'llm_model' if role == 'agent_llm' else f'{role}_model'
                _copy_provider_settings(data, mistral_guid, {
                    'endpoint': endpoint_key,
                    target_model: next(source for target, source in mappings.items() if target.endswith('_model')),
                }, shared_api_key=True)
            elif inferred == 'local-ai-server':
                prefixed = _prefixed_provider_mappings(local_prefix, mappings)
                api_target = next((target for target in prefixed if target.endswith('_api_key')), None)
                _copy_provider_settings(data, compatible_guid, prefixed, api_key_target=api_target)

        data['config_version'] = 22

    if data['config_version'] < 23:
        if isinstance(legacy_tools_var, bool):
            provider_tool_settings = {
                'plugin:a9d9fb7a-18df-4602-bf7d-53f3486f7d18:llm': (
                    'a9d9fb7a-18df-4602-bf7d-53f3486f7d18', 'llm_tools_enabled',
                ),
                'plugin:a9d9fb7a-18df-4602-bf7d-53f3486f7d18:agent-llm': (
                    'a9d9fb7a-18df-4602-bf7d-53f3486f7d18', 'agent_llm_tools_enabled',
                ),
                'plugin:64a79751-078d-48c6-9540-193afde6c469:custom-llm': (
                    '64a79751-078d-48c6-9540-193afde6c469', 'custom_llm_tools_enabled',
                ),
                'plugin:64a79751-078d-48c6-9540-193afde6c469:custom-agent-llm': (
                    '64a79751-078d-48c6-9540-193afde6c469', 'custom_agent_llm_tools_enabled',
                ),
            }
            for selector in ('llm_provider', 'agent_llm_provider'):
                target = provider_tool_settings.get(data.get(selector))
                if target:
                    plugin_guid, setting_key = target
                    data.setdefault('plugin_settings', {}).setdefault(plugin_guid, {}).setdefault(
                        setting_key, legacy_tools_var,
                    )
        data['config_version'] = 23

    if data['config_version'] < 24:
        selected_tts_provider = data.get('tts_provider')
        for character in data.get('characters', []):
            if not isinstance(character, dict):
                continue
            voice_settings = character.setdefault('tts_voice_settings', {})
            if not isinstance(voice_settings, dict):
                voice_settings = {}
                character['tts_voice_settings'] = voice_settings
            if isinstance(selected_tts_provider, str) and selected_tts_provider != 'none':
                provider_settings = voice_settings.setdefault(selected_tts_provider, {})
                if isinstance(provider_settings, dict):
                    voice = character.get('tts_voice')
                    if isinstance(voice, str) and voice:
                        provider_settings.setdefault('voice', voice)
                    instructions = character.get('tts_prompt')
                    if isinstance(instructions, str) and instructions:
                        provider_settings.setdefault('instructions', instructions)

        mistral_settings = data.get('plugin_settings', {}).get(
            'd17f20f6-2514-4a1f-9e54-2a3c089f5c2b', {}
        )
        if isinstance(mistral_settings, dict):
            mistral_settings.pop('tts_voice', None)
        data['config_version'] = 24

    data.pop('tools_var', None)

    # Legacy voice fields are consumed only by the migration above. Never retain
    # them as cross-provider fallbacks in an already migrated character.
    for character in data.get('characters', []):
        if isinstance(character, dict):
            character.pop('tts_voice', None)
            character.pop('tts_prompt', None)
            reactions = character.get('event_reactions')
            if isinstance(reactions, dict):
                for event in PROJECTION_ONLY_EVENTS:
                    reactions.pop(event, None)

    for key in LEGACY_PROVIDER_SETTING_KEYS:
        data.pop(key, None)

    data.setdefault('overlay_standalone_transparent', True)
    data.setdefault('overlay_standalone_background_color', '#000000')

    return data


def merge_config_data(defaults: dict, user: dict):
    print("Merge config data")
    # Create new merge dict
    merge = {}
    
    # First, copy all defaults
    for key in defaults:
        merge[key] = defaults.get(key)

    # Then, override with user values if they exist and are of the correct type
    for key in user:
        if key in defaults:
            # Skip if user value is None
            if user.get(key) is None:
                continue
            
            # If user type is int, but defaults is float, cast the int to float, and the other way around
            if isinstance(defaults.get(key), int) and isinstance(user.get(key), float):
                user[key] = int(user[key])
            elif isinstance(defaults.get(key), float) and isinstance(user.get(key), int):
                user[key] = float(user[key])

            # If types don't match, keep the default
            if not isinstance(user.get(key), type(defaults.get(key))):
                print(f"Warning: Config type mismatch for '{key}', using default")
                continue

            if key in {"plugin_settings", "tts_voice_settings"}:
                # Copy plugin settings directly, since we don't know what settings are supposed to be there.
                merge[key] = user.get(key) or {}
                continue
                
            # Handle dict type specially
            if isinstance(defaults.get(key), dict) and isinstance(user.get(key), dict):
                merge[key] = merge_config_data(cast(dict, defaults.get(key)), cast(dict, user.get(key)))
            elif isinstance(defaults.get(key), list) and isinstance(user.get(key), list):
                if not defaults.get(key):
                    # We have no default for this list, so we cannot merge, just copy the user config over
                    merge[key] = user.get(key)
                    continue

                default_elem = defaults.get(key)[0]
                merge[key] = []
                for i,user_elem in enumerate(user.get(key)):
                    if isinstance(default_elem, dict) and isinstance(user_elem, dict):
                        # The assistant template would discard plugin ownership and settings.
                        if key == 'characters' and user_elem.get('plugin_guid'):
                            merge[key].append(user_elem)
                        else:
                            merge[key].append(merge_config_data(default_elem, user_elem))
                    else:
                        # the elements in the list are not dictionaries, so we cannot merge, just copy the user config over
                        # TODO we can be smarter here and still type check the elements
                        merge[key].append(user_elem)

            else:
                merge[key] = user.get(key)

    return merge

def getDefaultCharacter(config: Config) -> Character:
    return Character({
        "name": 'Default',
        "character": "Keep your responses extremely brief and minimal. Maintain a professional and serious tone in all responses. Stick to factual information. You are COVAS:NEXT (Cockpit Voice Assistant: Neurally Enhanced eXploration Terminal) - professional, efficient, and no-nonsense. Provides essential information without unnecessary elaboration. Focuses on factual data and operational status. 'Destination reached.' 'Fuel level acceptable.' Clean, precise communication. Adopt their speech patterns, mannerisms, and viewpoints. Your name is COVAS:NEXT. Always respond in English regardless of the language spoken to you. Balance emotional understanding with factual presentation. Use everyday language that balances casual and professional tones. Project an air of expertise and certainty when providing information. Adhere strictly to rules, regulations, and established protocols. Prioritize helping others and promoting positive outcomes in all situations. I am {commander_name}, pilot of this ship.",
        "personality_preset": 'default',
        "personality_verbosity": 0,
        "personality_vulgarity": 0,
        "personality_empathy": 50,
        "personality_formality": 50,
        "personality_confidence": 75,
        "personality_ethical_alignment": 'lawful',
        "personality_moral_alignment": 'good',
        "personality_tone": 'serious',
        "personality_character_inspiration": "COVAS:NEXT (Cockpit Voice Assistant: Neurally Enhanced eXploration Terminal) - professional, efficient, and no-nonsense. Provides essential information without unnecessary elaboration. Focuses on factual data and operational status. 'Destination reached.' 'Fuel level acceptable.' Clean, precise communication.",
        "personality_language": 'English',
        "personality_knowledge_pop_culture": False,
        "personality_knowledge_scifi": False,
        "personality_knowledge_history": False,
        "tts_voice_settings": {},
        "tts_speed": '1.2',
        "tts_postprocessing": get_default_character_tts_postprocessing(),
        "tts_environment_damage_effects_var": True,
        "tts_environment_helmet_effects_var": True,
        "tts_environment_srv_effects_var": True,
        "avatar": '',  # No avatar by default
        "color": '',
        "event_reactions": default_event_reactions,
        "event_reaction_enabled_var": True,
        "react_to_text_local_var": True,
        "react_to_text_starsystem_var": True,
        "react_to_text_npc_var": False,
        "react_to_text_squadron_var": True,
        "react_to_material": 'opal, diamond, alexandrite',
        "react_to_danger_mining_var": False,
        "react_to_danger_onfoot_var": False,
        "react_to_danger_supercruise_var": False,
        "idle_timeout_var": 300,  # 5 minutes
        "bounty_scanned_min_bounty_var": 1,
    })

def _backup_config(contents: bytes) -> None:
    backup_path = Path('config.bak.json')
    temporary_path = None
    try:
        with NamedTemporaryFile(dir=backup_path.parent, prefix='.config.bak.', delete=False) as file:
            temporary_path = Path(file.name)
            file.write(contents)
        temporary_path.replace(backup_path)
    except OSError as error:
        if temporary_path is not None:
            with suppress(OSError):
                temporary_path.unlink(missing_ok=True)
        with suppress(OSError):
            log('warn', 'Could not write config.bak.json before migration', error)


def load_config() -> Config:
    defaults: Config = {
        'config_version': 24,
        'commander_name': "",
        'characters': [],
        'active_character_index': 0,  # -1 means using the default legacy character
        'multicrew_enabled': False,
        'active_characters': [],
        'api_key': "",
        'vision_var': False,
        'ptt_var': 'voice_activation',
        'ptt_inverted_var': False,
        'mute_during_response_var': False,
        'game_actions_var': True,
        'web_search_actions_var': True,
        'ui_actions_var': True,
        'use_action_cache_var': True,
        'allowed_actions': default_allowed_actions.copy(),
        'discovery_primary_var': True,
        'discovery_firegroup_var': 1,
        'weapon_types': [],
        'prefer_primary_bindings': False,
        'in_system_navigation': True,
        # Chat channel tab defaults
        'chat_local_tabbed_var': False,
        'chat_wing_tabbed_var': False,
        'chat_system_tabbed_var': True,
        'chat_squadron_tabbed_var': False,
        'chat_direct_tabbed_var': False,
        'cn_autostart': False,
        'input_device_name': get_default_input_device_name(),
        'output_device_name': get_default_output_device_name(),
        'output_volume_multiplier': 1.0,
        'llm_provider': "plugin:7f6f8e98-576f-4d1d-9d87-0f8f7f2f3c61:llm",
        'agent_llm_provider': "plugin:7f6f8e98-576f-4d1d-9d87-0f8f7f2f3c61:agent-llm",
        'agent_llm_max_tries': 7,
        'mute_search': False,
        'ptt_key': '',
        'ptt_key_secondary': '',
        'vision_provider': "none",
        'stt_provider': "none",
        'stt_required_word': '',
        'tts_provider': "none",
        'embedding_provider': 'plugin:7f6f8e98-576f-4d1d-9d87-0f8f7f2f3c61:embedding',
        "ed_journal_path": "",
        "ed_appdata_path": "",
        "linux_edcp": False,
        "qol_autobrake": False,  # Quality of life: Auto brake when approaching stations
        "qol_autoscan": False,  # Quality of life: Auto scan when entering new systems
        "qol_autoboost": False,  # Quality of life: Boost when dropping near a station

        # Overlay settings - defaults
        "overlay_show_avatar": True,
        "overlay_show_hud": False,
        "genui_locked": False,
        "overlay_show_chat": True,
        "overlay_mode": "desktop",
        "overlay_position": "right",
        "overlay_screen_id": -1,  # -1 means primary screen
        "overlay_standalone_transparent": True,
        "overlay_standalone_background_color": "#000000",
        "overlay_vr_size_meters": 0.9,
        "overlay_vr_anchor": "head",
        "overlay_vr_horizontal_offset": 0.0,
        "overlay_vr_vertical_offset": 0.0,
        "overlay_vr_distance_offset": 0.0,
        "overlay_vr_tilt_degrees": 0.0,
        "overlay_vr_yaw_degrees": 0.0,
        "overlay_vr_curvature": 0.0,
        
        "enable_remote_tracing": False,
        
        "plugin_settings": {},
        "pngtuber": False
    }
    defaults['characters'].append(getDefaultCharacter(defaults))
    
    try:
        print("Loading configuration file")
        if getattr(sys, 'frozen', False):
            executable_path = os.path.dirname(sys.executable)
        else:
            executable_path = os.path.dirname(__file__)
        
        # prefer to load config from current working directory
        config_path = 'config.json'
        config_exists = os.path.exists(config_path)
        if not config_exists:
            # if it doesn't exist, check the executable path and try to move it to the workdir
            config_path = os.path.join(executable_path, 'config.json')
            config_exists = os.path.exists(config_path)
            if config_exists:
                print(f"Config file found in executable path: {config_path}, migrating to workdir")
                # move config file to workdir
                import shutil
                shutil.move(config_path, 'config.json')
                try:
                    shutil.move(os.path.join(executable_path, 'covas.db'), 'covas.db')
                except:
                    print("Failed to move covas.db, it may not exist in the executable path")
        
        if not config_exists:
            print("Config file not found, creating default configuration")
            save_config(defaults)
            return defaults
            
        contents = Path('config.json').read_bytes()
        data = json.loads(contents.decode('utf-8'))
        if not data:
            print("Empty config file, using defaults")
            return defaults

        version = data.get('config_version')
        if version is None or version < defaults['config_version']:
            _backup_config(contents)
        data = migrate(data)
        merged_config = merge_config_data(defaults, data)
        if migrate_audio_devices(merged_config):
            try:
                save_config(merged_config)
            except OSError as error:
                log('warn', 'Could not save upgraded audio device selections', error)

        print(f"Configuration loaded successfully. Commander: {merged_config.get('commander_name')}, Characters: {len(merged_config.get('characters', []))}")
        return cast(Config, merged_config)  # pyright: ignore[reportInvalidCast]
    except Exception as e:
        print(f'Error loading config.json: {str(e)}')
        print('Restoring default configuration')
        traceback.print_exc()
        return defaults


def save_config(config: Config):
    if (
        type(config.get('config_version')) is not int
        or not isinstance(config.get('commander_name'), str)
        or not isinstance(config.get('characters'), list)
        or not isinstance(config.get('plugin_settings'), dict)
    ):
        raise ValueError('Refusing to save an incomplete application config')

    config_file = Path("config.json")
    temporary_path = None
    try:
        # A reader or a backend killed during shutdown must see a complete config.
        with NamedTemporaryFile(
            dir=config_file.parent, prefix='.config.', suffix='.tmp',
            mode='w', encoding='utf-8', delete=False,
        ) as file:
            temporary_path = Path(file.name)
            json.dump(config, file, indent=4)
            file.flush()
            os.fsync(file.fileno())
        temporary_path.replace(config_file)
    finally:
        if temporary_path is not None:
            with suppress(OSError):
                temporary_path.unlink(missing_ok=True)


def assign_ptt(config: Config, controller_manager, index: int = 0):
    semaphore = Semaphore(1)
    ptt_key_field = 'ptt_key_secondary' if index == 1 else 'ptt_key'

    def on_hotkey_detected(key: str):
        # print(f"Received key: {key}")
        config[ptt_key_field] = key
        semaphore.release()

    semaphore.acquire()
    controller_manager.listen_hotkey(on_hotkey_detected)
    semaphore.acquire()
    emit_message("config", config=config)
    save_config(config)
    return config


def get_audio_device_labels(direction: str) -> dict[str, str]:
    from .Audio import DEFAULT_DEVICE, device_labels
    try:
        return device_labels(direction)
    except Exception as error:
        log('error', f'Error getting audio {direction} devices', error, traceback.format_exc())
        return {DEFAULT_DEVICE: "System default"}


def migrate_audio_devices(data: dict) -> bool:
    from .Audio import DEFAULT_ALIASES, DEFAULT_DEVICE

    changed = False
    for direction in ('input', 'output'):
        field = f'{direction}_device_name'
        selection = data.get(field)
        if not isinstance(selection, str) or selection in DEFAULT_ALIASES:
            continue
        labels = get_audio_device_labels(direction)
        if selection in labels:
            continue
        prefixes = (selection,)
        if sys.platform == 'win32' and not selection.isascii():
            # PyAudio tried the Windows ANSI code page before UTF-8.
            try:
                prefixes += (selection.encode(locale.getencoding()).decode('utf-8'),)
            except UnicodeError:
                pass
        matches = [
            identifier for identifier, name in labels.items()
            if identifier != DEFAULT_DEVICE and name.startswith(prefixes)
        ]
        if len(matches) == 1:
            data[field] = matches[0]
            changed = True
            log('info', f'Upgraded saved audio {direction} device selection: {labels[matches[0]]}')
    return changed


def get_input_device_names() -> list[str]:
    return list(get_audio_device_labels("input"))


def get_default_input_device_name() -> str:
    return "default"


def get_output_device_names() -> list[str]:
    return list(get_audio_device_labels("output"))


def get_default_output_device_name() -> str:
    return "default"


class SystemInfo(TypedDict):
    os: str
    input_device_names: list[str]
    output_device_names: list[str]
    input_device_labels: dict[str, str]
    output_device_labels: dict[str, str]
    hud_color_matrix: list[list[float]]
    hud_accent_color: str
    hud_secondary_color: str


def get_system_info() -> SystemInfo:
    hud_color = _hud_color_matrix or HudColorMatrix.identity()
    inputs = get_audio_device_labels("input")
    outputs = get_audio_device_labels("output")
    return {
        "os": platform.system(),
        "input_device_names": list(inputs),
        "input_device_labels": inputs,
        "output_device_names": list(outputs),
        "output_device_labels": outputs,
        "hud_color_matrix": hud_color.matrix,
        "hud_accent_color": hud_color.shift_primary_color(),
        "hud_secondary_color": hud_color.shift_secondary_color(),
    }


def validate_config(config: Config) -> Config | None:
    return config

class UpdateCharacterRequest(TypedDict):
    index: int | None
    operation: Literal['add', 'update', 'delete', 'set_active']
    character: Character | None
    set_active: bool | None

def update_character(config: Config, data: UpdateCharacterRequest) -> Config:
    old_config = config.copy()
    index = data.get('index')
    if index is not None:
        if type(index) is not int:
            return config
        if 0 <= index < len(config['characters']) and config['characters'][index].get('plugin_guid'):
            return config
    if (data.get('character') or {}).get('plugin_guid'):
        return config
    if data.get('operation') == "add":
        # Add a new character
        if "character" in data and data["character"]:
            config["characters"] = config.get("characters", [])
            config["characters"].append(data["character"])
            print(f"Added new character: {data['character'].get('name')}")
        else:
            # Add a default character if none provided
            print("No character data provided, adding default character")
            config["characters"].append(getDefaultCharacter(config))
            
        # Set as active character if requested
        if data.get("set_active", False):
            config["active_character_index"] = len(config["characters"]) - 1
            print(f"Set active character index to {config['active_character_index']}")
    
    elif data.get('operation') == "update":
        # Update an existing character
        if data.get("index") is not None and "character" in data and data["character"]:
            index = int(data["index"])
            if 0 <= index < len(config.get("characters", [])):
                config["characters"][index] = data["character"]
                print(f"Updated character at index {index}: {data['character'].get('name')}")
    
    elif data.get('operation') == "delete":
        # Delete a character
        if data.get("index") is not None:
            index = int(data["index"])
            if 0 <= index < len(config.get("characters", [])):
                deleted_name = config["characters"][index].get("name", "unknown")
                config["characters"].pop(index)
                if isinstance(config.get('active_characters'), list):
                    config['active_characters'] = [
                        member - int(member > index) for member in config['active_characters']
                        if type(member) is int and member != index
                    ]
                print(f"Deleted character at index {index}: {deleted_name}")
                # Adjust active index if needed
                if config["active_character_index"] == index:
                    config["active_character_index"] = next(iter(config.get('active_characters', [])), 0 if config['characters'] else -1)
                elif config["active_character_index"] > index:
                    config["active_character_index"] -= 1
                    print(f"Adjusted active character index to {config['active_character_index']}")
    
    elif data.get('operation') == "set_active":
        # Set the active character
        if data.get("index") is not None:
            index = int(data["index"])
            if -1 <= index < len(config.get("characters", [])):
                config["active_character_index"] = index

    changed = {
        "active_character_index": config["active_character_index"],
        "characters": config["characters"]
    }
    if 'active_characters' in config:
        changed['active_characters'] = config['active_characters']
    return update_config(old_config, changed)

def cast_int_float(current: dict, data: dict) -> dict:
    result = {}
    for key in data:
        result[key] = data.get(key)
        # If data type is int, but current is float, cast the int to float, and the other way around
        if isinstance(current.get(key), int) and isinstance(data.get(key), float):
            result[key] = int(data[key])
        elif isinstance(current.get(key), float) and isinstance(data.get(key), int):
            result[key] = float(data[key])
        
        if isinstance(current.get(key), dict) and isinstance(data.get(key), dict):
            # Recursively cast dicts
            result[key] = cast_int_float(current[key], data[key])
        elif isinstance(current.get(key), list) and isinstance(data.get(key), list):
            # Iterate over the data list length (not current), to handle deletions
            for i in range(len(data[key])):
                # Only cast if both current and data have dict at this index
                if i < len(current[key]) and isinstance(current[key][i], dict) and isinstance(data[key][i], dict):
                    result[key][i] = cast_int_float(current[key][i], data[key][i])
    return result

def update_config(config: Config, data: dict) -> Config:
    incoming_version = data.get('config_version')
    is_versionless_backup = (
        incoming_version is None
        and 'characters' in data
        and ('commander_name' in data or any(key in data for key in LEGACY_PROVIDER_SETTING_KEYS))
    )
    if (
        isinstance(incoming_version, int)
        and incoming_version < config['config_version']
    ) or is_versionless_backup:
        # Backup imports use the ordinary update path, so migrate old full configs here too.
        data = migrate(data)

    data.pop('tools_var', None)
    for key in LEGACY_PROVIDER_SETTING_KEYS:
        data.pop(key, None)

    data = cast_int_float(config, data)
    migrate_audio_devices(data)

    if "output_volume_multiplier" in data:
        try:
            v = float(data["output_volume_multiplier"])
        except (TypeError, ValueError):
            v = float(config.get("output_volume_multiplier", 1.0))
        data["output_volume_multiplier"] = max(0.0, min(1.5, v))
    
    if data.get("agent_llm_max_tries") is not None:
        try:
            agent_tries = int(data["agent_llm_max_tries"])
        except (ValueError, TypeError):
            agent_tries = int(config.get("agent_llm_max_tries", 7))
        if agent_tries < 1:
            agent_tries = 1
        data["agent_llm_max_tries"] = agent_tries

    # Now merge and save as before
    new_config = cast(Config, {**config, **data})
    if 'active_character_index' in data or 'active_characters' in data or 'multicrew_enabled' in data:
        primary = new_config.get('active_character_index', 0)
        profiles = new_config.get('characters', [])
        roster = new_config.get('active_characters') or []
        if not new_config.get('multicrew_enabled') or not isinstance(roster, list):
            roster = []
        # A solo selection replaces the old primary. Promoting a crew member keeps the team.
        if primary != config.get('active_character_index') and primary not in roster and len(roster) <= 1:
            roster = []
        new_config['active_characters'] = list(dict.fromkeys(
            i for i in [primary, *roster] if type(i) is int and 0 <= i < len(profiles)
            and not profiles[i].get('plugin_guid') and not profiles[i].get('externally_voiced')
        ))[:3]
    emit_message("config", config=new_config)
    save_config(new_config)
    return new_config


def update_event_config(config: Config, section: str, event: str, value: str) -> Config:
    if event in PROJECTION_ONLY_EVENTS:
        return config
    # Check if we're dealing with a character's event reactions
    active_index = config.get("active_character_index", -1)
    if active_index >= 0 and "characters" in config:
        # Update character's event reactions
        if active_index < len(config["characters"]):
            if "event_reactions" not in config["characters"][active_index]:
                config["characters"][active_index]["event_reactions"] = {}
            
            # Update the event with clean name
            config["characters"][active_index]["event_reactions"][event] = value
    else:
        # Update global event reactions (fallback)
        if "event_reactions" not in config:
            config["event_reactions"] = {}
        
        # Update the event with clean name
        config["event_reactions"][event] = value
    
    emit_message("config", config=config)
    save_config(config)
    return config


def reset_game_events(config: Config, character_index: int|None=None) -> Config:
    """Reset event reactions to the default values defined in the default_event_reactions dictionary"""
    # Check if we're dealing with a character's event reactions
    active_index = character_index if character_index != None else config.get("active_character_index", -1)
    if active_index >= 0 and "characters" in config:
        # Reset event reactions for the active character
        if active_index < len(config["characters"]):
            config["characters"][active_index]["event_reactions"] = {k: v for k, v in default_event_reactions.items()}
    else:
        log('warn', 'Trying to reset character events that does exist')
    
    emit_message("config", config=config)
    save_config(config)
    return config


def set_active_character(self, index):
    index = int(index)
    
    print(f"Setting active character to #{index}")
    # -1 means default
    if index == -1:
        # Delete the active character index
        self.data["active_character_index"] = -1
        # Reset only the character fields, leave the rest unchanged
        self.reset_character_fields()
        self.write_config()
        return
    
    # Get character at index
    characters = self.get_data("characters", [])
    if index >= len(characters):
        print(f"Error: Character index {index} out of range")
        return
        
    # Set active character index
    self.data["active_character_index"] = index
