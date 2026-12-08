import json
import platform
import threading
from time import sleep
from typing import Any, Literal, cast, Callable

import openai
from pydantic import BaseModel

from .actions_web import register_web_actions
from .Plotter import Plotter
from .actions_ui import register_ui_actions
from .actions_genui import register_genui_actions

from ..Logger import log, show_chat_message
from ..Screenshot import get_windows_game_window_handle, screenshot_game_window, set_game_window_active
from ..EDKeys import EDKeys
from ..EventManager import EventManager
from ..ActionManager import ActionManager
from ..PromptGenerator import PromptGenerator
from ..Models import LLMModel, EmbeddingModel
from ..Projections import get_state_dict, ProjectedStates
from ..HudColorMatrix import HudColorMatrix

keys: EDKeys = cast(EDKeys, None)
discovery_primary_var: bool = True
discovery_firegroup_var: int = 1
weapon_types: list = []
vision_model: LLMModel | None = None
llm_model: LLMModel = cast(LLMModel, None)
vision_model_name: str | None = None
event_manager: EventManager = cast(EventManager, None)
embedding_model: EmbeddingModel | None = None
screen_reader_hud_color_matrix: HudColorMatrix | None = None
screen_reader_debug_directory: str | None = None
in_system_navigation: bool = False

chat_local_tabbed: bool = False
chat_wing_tabbed: bool = False
chat_system_tabbed: bool = True
chat_squadron_tabbed: bool = False
chat_direct_tabbed: bool = False

# Checking status projection to exit game actions early if not applicable
def checkStatus(projected_states: ProjectedStates, blocked_status_dict: dict[str, bool]):
    current_status = get_state_dict(projected_states, 'CurrentStatus')

    if current_status:
        # Convert BaseModel to dict for flag checking
        status_dict = current_status.model_dump() if hasattr(current_status, 'model_dump') else current_status
        for blocked_status, expected_value in blocked_status_dict.items():
            for flag_group in ['flags', 'flags2']:
                flags = status_dict.get(flag_group, {})
                if flags and blocked_status in flags:
                    if flags[blocked_status] == expected_value:
                        raise Exception(f"Action not possible due to {'not ' if not expected_value else ''}being in a state of {blocked_status}!")


# Define functions for each action
# General Ship Actions
def fire_weapons(args, projected_states):
    checkStatus(projected_states, {'Docked': True, 'Landed': True})
    setGameWindowActive()

    # Parse arguments with defaults
    weapon_type = args.get('weaponType', 'primary').lower()
    action = args.get('action', 'fire').lower()
    duration = args.get('duration', None)  # Duration to hold fire button
    repetitions = args.get('repetitions', 0)  # 0 = one action, 1+ = repeat

    # Check if this is a custom weapon type
    custom_weapon = None
    for weapon in weapon_types:
        weapon_key = weapon.get('name', '').lower().replace(' ', '_')
        if weapon_key == weapon_type:
            custom_weapon = weapon
            break

    # Handle custom weapon types
    if custom_weapon:
        # Use weapon's configured settings
        weapon_name = custom_weapon.get('name', 'custom weapon')
        fire_group = custom_weapon.get('fire_group', 1)
        is_primary = custom_weapon.get('is_primary', True)
        is_combat = custom_weapon.get('is_combat', True)
        target_submodule = custom_weapon.get('target_submodule', '')

        # Target submodule if specified
        if target_submodule != '':
            try:
                target_subsystem({'subsystem': target_submodule}, projected_states)
            except Exception as e:
                log('warn', f'Failed to target submodule {target_submodule}: {str(e)}')

        # Use weapon's default action settings if not overridden in args
        if 'action' not in args:
            action = custom_weapon.get('action', 'fire').lower()
        if duration is None and custom_weapon.get('duration', 0) > 0:
            duration = custom_weapon.get('duration')
        if repetitions == 0 and custom_weapon.get('repetitions', 0) > 0:
            repetitions = custom_weapon.get('repetitions')
        
        # Set HUD mode
        change_hud_mode({'hud mode': 'combat' if is_combat else 'analysis'}, projected_states)
        
        # Set fire group
        try:
            fg_index = max(0, min(7, int(fire_group) - 1))
        except Exception:
            fg_index = 0
        cycle_fire_group({'fire_group': fg_index}, projected_states)

        
        # Determine key
        key_name = 'PrimaryFire' if is_primary else 'SecondaryFire'
        weapon_desc = weapon_name
        
    # Handle discovery scanner
    elif weapon_type == 'discovery_scanner':
        change_hud_mode({'hud mode': 'analysis'}, projected_states)
        # Allow per-call overrides, fallback to configured globals
        fg_value = args.get('discoveryFiregroup', discovery_firegroup_var)
        primary_flag = args.get('discoveryPrimary', discovery_primary_var)
        # Set desired firegroup (1..8 => index 0..7); 0 keeps the current group.
        try:
            fg_value = int(fg_value)
        except Exception:
            fg_value = 1
        if fg_value > 0:
            fg_index = max(0, min(7, fg_value - 1))
            cycle_fire_group({'fire_group': fg_index}, projected_states)
        # Use primary or secondary based on flag
        keys.send('PrimaryFire' if bool(primary_flag) else 'SecondaryFire', hold=6)
        return f"Discovery scan has been performed{' by the ship computer' if 'qol' in args else ''}."
    
    # Handle standard primary/secondary
    else:
        change_hud_mode({'hud mode': 'combat'}, projected_states)
        if weapon_type == 'secondary':
            key_name = 'SecondaryFire'
            weapon_desc = 'secondary weapons'
        else:  # default to primary
            key_name = 'PrimaryFire'
            weapon_desc = 'primary weapons'

    # Handle different actions
    if action == 'fire':
        # Single shot with optional duration and repetitions
        repeat_count = repetitions + 1  # 0 repetitions = 1 shot total

        if duration:
            keys.send(key_name, hold=duration, repeat=repeat_count)
            if repetitions > 0:
                return f"Fired {weapon_desc} {repeat_count} times, {duration}s each."
            else:
                return f"Fired {weapon_desc} for {duration}s."
        else:
            keys.send(key_name, repeat=repeat_count)
            if repetitions > 0:
                return f"Fired {weapon_desc} {repeat_count} times."
            else:
                return f"Fired {weapon_desc}."

    elif action == 'start':
        # Start continuous firing
        keys.send(key_name, state=1)
        return f"Started continuous firing with {weapon_desc}."

    elif action == 'stop':
        # Stop continuous firing
        keys.send(key_name, state=0)
        return f"Stopped firing {weapon_desc}."

    else:
        return f"Invalid action '{action}'. Use: fire, start, or stop."


def set_speed(args, projected_states):
    checkStatus(projected_states, {'Docked': True, 'Landed': True})
    setGameWindowActive()

    if 'speed' in args:
        if args['speed'] in ["Minus100", "Minus75", "Minus50", "Minus25", "Zero", "25", "50", "75", "100"]:
            keys.send(f"SetSpeed{args['speed']}")
        else:
            raise Exception(f"Invalid speed {args['speed']}")

    return f"Speed set to {args['speed']}%{' by the ship computer' if 'qol' in args else ''}."


def deploy_heat_sink(args, projected_states):
    checkStatus(projected_states, {'Docked': True, 'Landed': True})
    setGameWindowActive()
    keys.send('DeployHeatSink')
    return f"Heat sink deployed"


def deploy_hardpoint_toggle(args, projected_states):
    checkStatus(projected_states, {'Docked': True, 'Landed': True})
    setGameWindowActive()
    keys.send('DeployHardpointToggle')
    current_status = get_state_dict(projected_states, 'CurrentStatus')
    return f"Hardpoints {'deployed ' if not current_status.get('flags', {}).get('HardpointsDeployed') else 'retracted'}"


def manage_power_distribution(args, projected_states):
    power_categories = args.get("power_category", [])
    balance_power = args.get("balance_power", False)
    pips = args.get("pips", [])
    message = ""

    if not balance_power and len(power_categories) != len(pips):
        return "ERROR: Number of pips does not match number of power categories."

    setGameWindowActive()

    if balance_power:
        # Balance power across all systems
        if power_categories == [] or len(power_categories) == 3:
            keys.send("ResetPowerDistribution")
            message = "Power balanced."
        else:
            message = f"Balancing power equally across {', '.join(power_categories)}."
            keys.send("ResetPowerDistribution")
            for _ in range(2):
                for pwr_system in power_categories:
                    keys.send(f"Increase{pwr_system.capitalize()}Power")

    else:
        # Apply specific pips per system
        assignments = []
        for pwr_system, pip_count in zip(power_categories, pips):
            assignments.append(f"{pip_count} pips to {pwr_system}")
            for _ in range(pip_count):
                keys.send(f"Increase{pwr_system.capitalize()}Power")

        message = f"Applied: {', '.join(assignments)}."

    return message


def target_ship(args, projected_states):
    """Unified target selection function that handles cycling and highest threat selection."""
    setGameWindowActive()

    # Get the target selection mode - can be 'next', 'previous', or 'highest_threat'
    mode = args.get('mode', 'next').lower()
    wing = get_state_dict(projected_states, 'Wing').get('Members', [])

    if mode == 'highest_threat':
        keys.send('SelectHighestThreat')
        return "Highest threat (if one exists) is now target locked"
    elif mode == 'previous':
        keys.send('CyclePreviousTarget')
        return "Selected previous target"
    elif mode == 'next_hostile':
        keys.send('CycleNextHostileTarget')
        return "Selected next hostile target"
    elif mode == 'previous_hostile':
        keys.send('CyclePreviousHostileTarget')
        return "Selected previous hostile target"
    elif mode == 'wingman_1':
        if len(wing) < 1:
            raise Exception(f'Can\'t select first wingman: Wing has {len(wing)} Members')
        keys.send('TargetWingman0')
        return "Targeting wingman 1"
    elif mode == 'wingman_2':
        if len(wing) < 2:
            raise Exception(f'Can\'t select second wingman: Wing has {len(wing)} Members')
        keys.send('TargetWingman1')
        return "Targeting wingman 2"
    elif mode == 'wingman_3':
        if len(wing) < 3:
            raise Exception(f'Can\'t select third wingman: Wing has {len(wing)} Members')
        keys.send('TargetWingman2')
        return "Targeting wingman 3"
    elif mode == 'wingman_1_target':
        if len(wing) < 1:
            raise Exception(f'Can\'t select first wingman: Wing has {len(wing)} Members')
        keys.send('TargetWingman0')
        keys.send('SelectTargetsTarget')
        return "Targeting wingman 1's target"
    elif mode == 'wingman_2_target':
        if len(wing) < 2:
            raise Exception(f'Can\'t select second wingman: Wing has {len(wing)} Members')
        keys.send('TargetWingman1')
        keys.send('SelectTargetsTarget')
        return "Targeting wingman 2's target"
    elif mode == 'wingman_3_target':
        if len(wing) < 3:
            raise Exception(f'Can\'t select third wingman: Wing has {len(wing)} Members')
        keys.send('TargetWingman2')
        keys.send('SelectTargetsTarget')
        return "Targeting wingman 3's target"
    else:
        # Default to 'next' for any invalid mode
        keys.send('CycleNextTarget')
        return "Selected next target"


def toggle_wing_nav_lock(args, projected_states):
    setGameWindowActive()
    wing = get_state_dict(projected_states, 'Wing').get('Members', [])
    if len(wing) < 1:
        raise Exception(f'Can\'t toggle wing nav lock: Not in a team')
    keys.send('WingNavLock')
    return "Wing nav lock toggled"


def change_hud_mode(args, projected_states):
    mode = args.get('hud mode', 'toggle').lower()
    current_status = get_state_dict(projected_states, 'CurrentStatus')
    if current_status.get('flags', {}).get('HudInAnalysisMode'):
        current_hud_mode = "analysis"
    else:
        current_hud_mode = "combat"

    if mode == "toggle":
        setGameWindowActive()
        keys.send('PlayerHUDModeToggle')
        return "combat mode activated" if current_hud_mode == "analysis" else "analysis mode activated"

    if mode == current_hud_mode:
        return f"hud already in {current_hud_mode}"
    else:
        setGameWindowActive()
        keys.send('PlayerHUDModeToggle')
        return f"{mode} mode activated"


def cycle_fire_group(args, projected_states):
    setGameWindowActive()
    firegroup_ask = args.get('fire_group', None)

    initial_firegroup = get_state_dict(projected_states, 'CurrentStatus').get('FireGroup')

    if firegroup_ask is None:
        direction = args.get('direction', 'next').lower()

        if direction == 'previous':
            keys.send('CycleFireGroupPrevious')
            return "Previous fire group selected."
        else:
            keys.send('CycleFireGroupNext')
            return "Next fire group selected."


    elif firegroup_ask == initial_firegroup:
        return f"Fire group {chr(65 + firegroup_ask)} was already selected. No changes."
    elif firegroup_ask > 7:  # max allowed is up to H which is 7 starting with A=0
        return f"Cannot switch to Firegroup {firegroup_ask} as it does not exist."
    else:
        for loop in range(abs(firegroup_ask - initial_firegroup)):
            if firegroup_ask > initial_firegroup:
                keys.send("CycleFireGroupNext")
            else:
                keys.send("CycleFireGroupPrevious")

    try:

        status_event = event_manager.wait_for_condition('CurrentStatus',
                                                        lambda s: s.FireGroup == firegroup_ask, 2)
        new_firegroup = status_event.FireGroup if status_event else None
    except TimeoutError:
        # handles case where we cycle back round to zero
        return "Failed to cycle to requested fire group. Please ensure it exists."

    return f"Fire group {chr(65 + new_firegroup) if new_firegroup is not None else '?'} is now selected."


def ship_spot_light_toggle(args, projected_states):
    setGameWindowActive()
    keys.send('ShipSpotLightToggle')
    current_status = get_state_dict(projected_states, 'CurrentStatus')
    return f"Ship spotlight {'activated ' if not current_status.get('flags', {}).get('LightsOn') else 'deactivated'}"


def fire_chaff_launcher(args, projected_states):
    checkStatus(projected_states, {'Docked': True, 'Landed': True, 'Supercruise': True})
    setGameWindowActive()
    keys.send('FireChaffLauncher')
    return f"Chaff launcher fired"


def engine_boost(args, projected_states, qol: bool = False):
    if qol:
        try:
            event_manager.wait_for_condition(
                'CurrentStatus',
                lambda status: not status.flags.Supercruise,
                3,
            )
        except TimeoutError:
            return "Engine boost skipped because supercruise did not end within 3 seconds."

    checkStatus(projected_states, {'Docked': True, 'Landed': True, 'Supercruise': True})
    setGameWindowActive()
    keys.send('UseBoostJuice')
    return "Engine boost activated"


def night_vision_toggle(args, projected_states):
    setGameWindowActive()
    keys.send('NightVisionToggle')
    current_status = get_state_dict(projected_states, 'CurrentStatus')
    return f"Night vision {'activated ' if not current_status.get('flags', {}).get('NightVision') else 'deactivated'}"





def charge_ecm(args, projected_states):
    checkStatus(projected_states, {'Docked': True, 'Landed': True, 'Supercruise': True})
    setGameWindowActive()
    keys.send('ChargeECM')
    return "ECM is attempting to charge"


def charge_field_neutraliser(args, projected_states):
    checkStatus(projected_states, {'Docked': True, 'Landed': True, 'Supercruise': True})
    setGameWindowActive()
    
    # Desired pips: system: 4.0, engine: 2.0, weapons: 0.0
    desired_pips = {'system': 4.0, 'engine': 2.0, 'weapons': 0.0}
    
    # Get current pips from CurrentStatus
    current_status = get_state_dict(projected_states, 'CurrentStatus')
    current_pips = current_status.get('Pips')
    
    # Check if pips need to be adjusted
    pips_need_adjustment = False
    if current_pips:
        if (current_pips.get('system', 0.0) != desired_pips['system'] or
            current_pips.get('engine', 0.0) != desired_pips['engine'] or
            current_pips.get('weapons', 0.0) != desired_pips['weapons']):
            pips_need_adjustment = True
    else:
        # If pips are not available, assume we need to adjust
        pips_need_adjustment = True
    
    if pips_need_adjustment:
        # Balance energy first
        keys.send("ResetPowerDistribution")
        sleep(0.2)
        
        # Increase energy to drive one time
        keys.send("IncreaseEnginesPower")
        sleep(0.2)
        
        # Increase energy to system three times
        for _ in range(3):
            keys.send("IncreaseSystemsPower")
            sleep(0.2)
    
    # Press and hold TriggerFieldNeutraliser for 10 seconds
    keys.send('TriggerFieldNeutraliser', hold=10)
    
    return "Shutdown Field Neutraliser activated for 10 seconds"


def calculate_navigation_distance_and_timing(current_system: str, target_system: str) -> tuple[float, int]:
    return Plotter.calculate_navigation_distance_and_timing(current_system, target_system)


def _plotter() -> Plotter:
    from .actions_web import _spansh_post, prepare_body_request, prepare_station_request, prepare_system_request

    return Plotter(
        keys=keys,
        event_manager=event_manager,
        screen_reader_hud_color_matrix=screen_reader_hud_color_matrix,
        prepare_system_request=prepare_system_request,
        prepare_station_request=prepare_station_request,
        prepare_body_request=prepare_body_request,
        spansh_post=_spansh_post,
        enable_in_system_navigation=in_system_navigation,
        screen_reader_debug_directory=screen_reader_debug_directory,
    )


def plot_to_target(args, projected_states, galaxymap_key="GalaxyMapOpen"):
    return _plotter().plot_to_target(args, projected_states, galaxymap_key)


def galaxy_map_open_or_close(args, projected_states, galaxymap_key="GalaxyMapOpen"):
    setGameWindowActive()
    current_gui = get_state_dict(projected_states, 'CurrentStatus').get('GuiFocus', '')

    if args.get('desired_state') == "close":
        if current_gui == 'GalaxyMap':
            keys.send(galaxymap_key)
            return "Galaxy map has been closed."
        return "Galaxy map is not open, nothing to close."

    if current_gui in ['SAA', 'FSS', 'Codex']:
        raise Exception('Galaxy map can not be opened currently, the active GUI needs to be closed first')

    if current_gui == 'GalaxyMap':
        return "Galaxy map is already open"

    keys.send(galaxymap_key)
    try:
        event_manager.wait_for_condition('CurrentStatus', lambda s: s.GuiFocus == "GalaxyMap", 4)
    except TimeoutError:
        keys.send("UI_Back", repeat=10, repeat_delay=0.05)
        keys.send(galaxymap_key)
        try:
            event_manager.wait_for_condition('CurrentStatus', lambda s: s.GuiFocus == "GalaxyMap", 5)
        except TimeoutError:
            return "Galaxy map can not be opened currently, the current GUI needs to be closed first"

    return "Galaxy map opened"


def plot_to_target_buggy(args, projected_states):
    return plot_to_target(args, projected_states, "GalaxyMapOpen_Buggy")


def galaxy_map_open_or_close_buggy(args, projected_states):
    return galaxy_map_open_or_close(args, projected_states, "GalaxyMapOpen_Buggy")


def system_map_open_or_close(args, projected_states, sys_map_key='SystemMapOpen'):
    # Trigger the GUI open
    setGameWindowActive()

    current_gui = get_state_dict(projected_states, 'CurrentStatus').get('GuiFocus', '')

    if args['desired_state'] == "close":
        if current_gui == "SystemMap":
            keys.send(sys_map_key)
            return "System map has been closed."
        else:
            return "System map is not open, nothing to close."

    if current_gui in ['SAA', 'FSS', 'Codex']:
        raise Exception('System map can not be opened currently, the active GUI needs to be closed first')

    if current_gui == 'SystemMap':
        return "System map is already open"

    keys.send(sys_map_key)

    try:
        event_manager.wait_for_condition('CurrentStatus', lambda s: s.GuiFocus == "SystemMap", 4)
    except TimeoutError:
        keys.send("UI_Back", repeat=10, repeat_delay=0.05)
        keys.send(sys_map_key)
        try:
            event_manager.wait_for_condition('CurrentStatus', lambda s: s.GuiFocus == "SystemMap", 4)
        except TimeoutError:
            return "System map can not be opened currently, the current GUI needs to be closed first"

    return "System map opened"


# Mainship Actions
def launch_slf(args, projected_states):
    checkStatus(projected_states, {'Docked': True, 'Landed': True, 'Supercruise': True})
    ship_info = get_state_dict(projected_states, 'ShipInfo')
    fighters = ship_info.get('Fighters', [])
    vehicle_number = args.get('vehicle_number', 1)

    if vehicle_number not in (1, 2):
        raise Exception('Fighter bay slot must be 1 or 2.')
    if not fighters:
        raise Exception('No fighter bay installed in this ship.')
    if vehicle_number > len(fighters):
        raise Exception('No second fighter bay installed in this ship.')

    setGameWindowActive()
    current_status = get_state_dict(projected_states, 'CurrentStatus')
    if current_status.get('GuiFocus') != 'RolePanel':
        keys.send('UIFocus')
        keys.send('FocusRadarPanel')
    keys.send('CyclePreviousPanel', repeat=3)
    keys.send('CycleNextPanel')
    keys.send('UI_Right')
    keys.send('UI_Up' if vehicle_number == 1 else 'UI_Down')
    keys.send('UI_Select')
    keys.send('UI_Up')
    keys.send('UI_Select')
    keys.send('UIFocus')

    try:
        event_manager.wait_for_condition(
            'ShipInfo',
            lambda s: any(fighter.Status == 'Launched' for fighter in s.Fighters),
            10,
        )
    except TimeoutError:
        return 'Failed to launch SLF.'
    return f'SLF {vehicle_number} launched.'


def deploy_srv(args, projected_states):
    setGameWindowActive()
    current_status = get_state_dict(projected_states, 'CurrentStatus')
    if not current_status.get('flags', {}).get('Landed'):
        return "Impossible because the ship isn't currently landed."
    if current_status.get('GuiFocus') != 'RolePanel':
        keys.send('UIFocus')
        keys.send('FocusRadarPanel')
    keys.send('CycleNextPanel', repeat=3)
    keys.send('CyclePreviousPanel')
    keys.send('UI_Right')

    vehicle_number = args.get('vehicle_number')
    if vehicle_number is not None and vehicle_number > 1:
        keys.send('UI_Down', repeat=vehicle_number - 1)
    keys.send('UI_Select')

    try:
        event_manager.wait_for_condition('CurrentStatus', lambda s: s.flags.InSRV, 20)
    except TimeoutError:
        return 'Failed to deploy SRV.'
    return 'SRV deployed.'


def dock_srv(args, projected_states):
    setGameWindowActive()
    current_status = get_state_dict(projected_states, 'CurrentStatus')
    if current_status.get('GuiFocus') != 'RolePanel':
        keys.send('UIFocus')
        keys.send('FocusRadarPanel')
    keys.send('CyclePreviousPanel', repeat=2)
    keys.send('CycleNextPanel')
    keys.send('UI_Right')
    keys.send('UI_Select')

    try:
        event_manager.wait_for_condition('CurrentStatus', lambda s: s.flags.InMainShip, 20)
    except TimeoutError:
        return 'Failed to dock SRV.'
    return 'SRV docked.'


def disembark(args, projected_states):
    setGameWindowActive()
    current_status = get_state_dict(projected_states, 'CurrentStatus')
    flags = current_status.get('flags', {})
    if not flags.get('Landed') and not flags.get('Docked'):
        return "Impossible because the ship isn't currently landed or docked."
    if current_status.get('GuiFocus') != 'RolePanel':
        keys.send('UIFocus')
        keys.send('FocusRadarPanel')
    keys.send('CyclePreviousPanel', repeat=3)
    keys.send('UI_Right')
    keys.send('UI_Select')
    timeout = flags.get('Docked')
    try:
        event_manager.wait_for_condition('CurrentStatus', lambda s: s.flags2 is not None and s.flags2.OnFoot, )
    except TimeoutError:
        return 'Failed to disembark.'
    return 'Disembarked.'


def embark(args, projected_states):
    setGameWindowActive()
    keys.send('HumanoidPrimaryInteractButton')
    keys.send('UI_Up', repeat=2)
    keys.send('UI_Down')
    keys.send('UI_Select')

    try:
        event_manager.wait_for_condition('CurrentStatus', lambda s: s.flags.InSRV or s.flags.InMainShip, 10)
    except TimeoutError:
        return 'Failed to embark.'
    return 'Embarked.'

def eject_all_cargo(args, projected_states):
    setGameWindowActive()
    keys.send('EjectAllCargo')
    return f"All cargo ejected"


def landing_gear_toggle(args, projected_states):
    action = args.get('action', 'toggle')
    if action not in ('deploy', 'retract', 'toggle'):
        raise ValueError("Landing gear action must be deploy, retract, or toggle.")

    current_status = get_state_dict(projected_states, 'CurrentStatus')
    gear_down = current_status.get('flags', {}).get('LandingGearDown')
    if not isinstance(gear_down, bool):
        raise RuntimeError("Landing gear status is unavailable. Cannot safely change landing gear.")

    target_down = not gear_down if action == 'toggle' else action == 'deploy'
    target_state = 'deployed' if target_down else 'retracted'
    if gear_down == target_down:
        return f"Landing gear already {target_state}. No changes."

    checkStatus(projected_states, {'Docked': True, 'Landed': True, 'Supercruise': True})
    setGameWindowActive()
    keys.send('LandingGearToggle')

    try:
        event_manager.wait_for_condition(
            'CurrentStatus', lambda s: s.flags.LandingGearDown == target_down, 5
        )
    except TimeoutError as exc:
        raise TimeoutError(
            f"Landing gear {target_state} was not confirmed by the game within 5 seconds."
        ) from exc

    return f"Landing gear {target_state}."


def use_shield_cell(args, projected_states):
    setGameWindowActive()
    keys.send('UseShieldCell')
    return f"Shield cell used"


def toggle_cargo_scoop(args, projected_states):
    checkStatus(projected_states, {'Docked': True, 'Landed': True, 'Supercruise': True})
    setGameWindowActive()
    keys.send('ToggleCargoScoop')
    current_status = get_state_dict(projected_states, 'CurrentStatus')
    return f"Cargo scoop {'deployed ' if not current_status.get('flags', {}).get('CargoScoopDeployed') else 'retracted'}"


def fsd_jump(args, projected_states):
    checkStatus(projected_states, {'Docked': True, 'Landed': True, 'FsdMassLocked': True, 'FsdCooldown': True, 'FsdCharging': True})
    setGameWindowActive()

    return_message = ""
    current_status = get_state_dict(projected_states, 'CurrentStatus')
    flags = current_status.get('flags', {})

    if flags.get('LandingGearDown'):
        keys.send('LandingGearToggle')
        return_message += "Landing Gear Retracted. "
    if flags.get('CargoScoopDeployed'):
        keys.send('ToggleCargoScoop')
        return_message += "Cargo Scoop Retracted. "
    if flags.get('HardpointsDeployed'):
        keys.send('DeployHardpointToggle')
        return_message += "Hardpoints Retracted. "

    jump_type = args.get('jump_type', 'auto')
    nav_info = get_state_dict(projected_states, 'NavInfo')

    if jump_type == 'next_system':
        if nav_info.get('NextJumpTarget'):
            keys.send('Hyperspace')
        else:
            return "No system targeted for hyperjump"
    elif jump_type == 'supercruise':
        keys.send('Supercruise')
    else:
        keys.send('HyperSuperCombination')

    keys.send('SetSpeed100')

    return return_message + "Frame Shift Drive is now charging for a jump"


def next_system_in_route(args, projected_states):
    nav_info = get_state_dict(projected_states, 'NavInfo')
    if not nav_info.get('NextJumpTarget'):
        return "cannot target next system in route as no navigation route is currently set"

    setGameWindowActive()
    keys.send('TargetNextRouteSystem')
    return "Targeting next system in route"


def liftoff(args, projected_states):
    setGameWindowActive()
    current_status = get_state_dict(projected_states, 'CurrentStatus')
    flags = current_status.get('flags', {})

    if flags.get('Docked'):
        gui_focus = current_status.get('GuiFocus')
        if gui_focus in ['InternalPanel', 'CommsPanel', 'RolePanel', 'ExternalPanel']:
            keys.send('UIFocus')
            sleep(0.2)
        elif gui_focus != 'NoFocus':
            raise Exception("The currently focused UI needs to be closed first")

        keys.send('UI_Down', repeat=3)
        keys.send('UI_Up')
        keys.send('UI_Select')
        return 'The ship is now undocking.'

    if flags.get('Landed'):
        keys.send('UpThrustButton', hold=3)
        keys.send('LandingGearToggle')
        return 'Liftoff initiated and landing gear retracted.'

    raise Exception('The ship must be docked or landed to initiate liftoff.')


def station_services(args, projected_states):
    current_status = get_state_dict(projected_states, 'CurrentStatus')
    if not current_status.get('flags', {}).get('Docked'):
        raise Exception('The ship must be docked to access station services.')

    setGameWindowActive()
    gui_focus = current_status.get('GuiFocus')
    if gui_focus in ['InternalPanel', 'CommsPanel', 'RolePanel', 'ExternalPanel']:
        keys.send('UIFocus')
        sleep(0.2)
    elif gui_focus != 'NoFocus':
        raise Exception("The currently focused UI needs to be closed first")

    services = args.get('service', [])
    keys.send('UI_Up', repeat=3)
    if 'refuel' in services:
        keys.send('UI_Select')
        if 'repair' not in services and 'rearm' not in services:
            return f"Station services requested: {', '.join(services)}."
    keys.send('UI_Right')
    if 'repair' in services:
        keys.send('UI_Select')
        if 'rearm' not in services:
            keys.send('UI_Left')
            return f"Station services requested: {', '.join(services)}."
    keys.send('UI_Right')
    if 'rearm' in services:
        keys.send('UI_Select')
    keys.send('UI_Left', repeat=2)

    return f"Station services requested: {', '.join(services)}."


def docking_key_press_sequence(stop_event):
    keys.send('UI_Left')
    keys.send('UI_Right')
    keys.send("UI_Select", hold=0.2)
    for _ in range(6):
        if stop_event.is_set():
            break
        keys.send("CyclePreviousPanel")
        keys.send('UI_Left')
        keys.send('UI_Right')
        keys.send("UI_Select", hold=0.2)


def request_docking(args, projected_states):
    checkStatus(projected_states, {'Supercruise': True})
    setGameWindowActive()
    gui_focus = get_state_dict(projected_states, 'CurrentStatus').get('GuiFocus')
    if gui_focus in ['NoFocus', 'InternalPanel', 'CommsPanel', 'RolePanel']:
        keys.send('FocusLeftPanel')
        sleep(1)
    elif gui_focus == 'ExternalPanel':
        pass
    else:
        raise Exception('Docking menu not available in current UI Mode.')

    # Start the key press sequence
    stop_event = threading.Event()
    t = threading.Thread(target=docking_key_press_sequence, args=(stop_event,))
    t.start()

    try:
        old_timestamp = get_state_dict(projected_states, 'DockingEvents').get('Timestamp', "1970-01-01T00:00:01Z")
        # Wait for a docking event with a timestamp newer than when we started
        docking_events = event_manager.wait_for_condition('DockingEvents',
                                         lambda s: ((s.LastEventType in ['DockingGranted', 'DockingCanceled', 'DockingDenied', 'DockingTimeout'])
                                                    and (s.Timestamp != old_timestamp)), 10)
        ship_info = get_state_dict(projected_states, 'ShipInfo')
        if docking_events.LastEventType == 'DockingGranted' and ship_info.get('hasDockingComputer', False):
            keys.send('SetSpeedZero')
            sleep(0.2)
        msg = ""
        if docking_events.LastEventType == 'DockingGranted':
            msg = "Docking request was sent and granted"
        if docking_events.LastEventType in ['DockingCanceled', 'DockingDenied', 'DockingTimeout']:
            msg = "Docking request was sent but previous station communication indicates that it has failed"

    except:
        msg = "Failed to request docking via menu"

    stop_event.set()  # stop the keypress thread
    t.join(1)

    keys.send('UIFocus')
    return msg


# Ship Launched Fighter Actions
def fighter_request_dock(args, projected_states):
    setGameWindowActive()
    keys.send('OrderRequestDock')
    return f"A request for docking has been sent"


# Nomad Actions
def request_docking_nomad(args, projected_states):
    setGameWindowActive()
    current_status = get_state_dict(projected_states, 'CurrentStatus')
    if current_status.get('GuiFocus') != 'RolePanel':
        keys.send('UIFocus')
        keys.send('FocusRadarPanel')
    keys.send('CyclePreviousPanel', repeat=2)
    keys.send('CycleNextPanel')
    keys.send('UI_Right')
    keys.send('UI_Select')
    keys.send('UIFocus')
    return 'Docking with the main ship requested.'


def recall_dismiss_ship_nomad(args, projected_states):
    setGameWindowActive()
    current_status = get_state_dict(projected_states, 'CurrentStatus')
    if current_status.get('GuiFocus') != 'RolePanel':
        keys.send('UIFocus')
        keys.send('FocusRadarPanel')
    keys.send('CyclePreviousPanel', repeat=2)
    keys.send('CycleNextPanel')
    keys.send('UI_Right', repeat=2)
    keys.send('UI_Select')
    keys.send('UIFocus')
    return 'Remote ship recall or dismiss requested.'


# NPC Crew Order Actions
def npc_order(args, projected_states):
    checkStatus(projected_states, {'Docked': True, 'Landed': True, 'Supercruise': True})
    current_status = get_state_dict(projected_states, 'CurrentStatus')
    ship_info = get_state_dict(projected_states, 'ShipInfo')
    fighters = ship_info.get('Fighters', [])
    if len(fighters) == 0:
        raise Exception("No figher bay installed in this ship.")

    setGameWindowActive()
    if 'orders' in args:
        for order in args['orders']:
            if order in ['LaunchFighter1', 'LaunchFighter2']:
                if len(fighters) == 1 and order == 'LaunchFighter2':
                    raise Exception("No second figher bay installed in this ship.")
                if current_status.get('GuiFocus') != 'RolePanel':
                    keys.send('UIFocus')
                    keys.send('FocusRadarPanel')
                keys.send('CyclePreviousPanel', repeat=3)
                keys.send('CycleNextPanel')
                keys.send('UI_Right')
                if order == 'LaunchFighter1':
                    keys.send('UI_Up')
                else:
                    keys.send('UI_Down')
                keys.send('UI_Select')
                keys.send('UI_Up')
                keys.send('UI_Down')
                keys.send('UI_Select')
                keys.send('UIFocus')
                event_manager.wait_for_condition('ShipInfo',
                                                 lambda s: any(fighter.Status == 'Launched' and fighter.Pilot == 'NPC Crew' for fighter in s.Fighters), 1)
            else:
                if order == 'ReturnToShip':
                    order = 'RequestDock'
                keys.send(f"Order{order}")
    return f"Orders {', '.join(str(x) for x in args['orders'])} have been transmitted."


# SRV Actions (Horizons)
def toggle_drive_assist(args, projected_states):
    setGameWindowActive()
    keys.send('ToggleDriveAssist')
    current_status = get_state_dict(projected_states, 'CurrentStatus')
    # return f"Landing gear {'deployed ' if not current_status.get('flags', {}).get('HardpointsDeployed') else 'retracted'}"
    return f"Drive assist has been {'activated ' if not current_status.get('flags', {}).get('SrvDriveAssist') else 'deactivated'}."


def fire_weapons_buggy(args, projected_states):
    """
    Simple buggy weapon firing action with three clear controls.
    Actions:
    - fire: Single shot (with optional duration and repetitions)
    - start: Begin continuous firing
    - stop: Stop continuous firing
    """
    checkStatus(projected_states, {'SrvTurretRetracted': True})
    setGameWindowActive()

    # Parse arguments with defaults
    weapon_type = args.get('weaponType', 'primary').lower()
    action = args.get('action', 'fire').lower()
    duration = args.get('duration', None)  # Duration to hold fire button
    repetitions = args.get('repetitions', 0)  # 0 = one action, 1+ = repeat

    # Determine key mapping
    if weapon_type == 'secondary':
        key_name = 'BuggySecondaryFireButton'
        weapon_desc = 'buggy secondary weapons'
    else:  # default to primary
        key_name = 'BuggyPrimaryFireButton'
        weapon_desc = 'buggy primary weapons'

    # Handle different actions
    if action == 'fire':
        # Single shot with optional duration and repetitions
        repeat_count = repetitions + 1  # 0 repetitions = 1 shot total

        if duration:
            keys.send(key_name, hold=duration, repeat=repeat_count)
            if repetitions > 0:
                return f"Fired {weapon_desc} {repeat_count} times, {duration}s each."
            else:
                return f"Fired {weapon_desc} for {duration}s."
        else:
            keys.send(key_name, repeat=repeat_count)
            if repetitions > 0:
                return f"Fired {weapon_desc} {repeat_count} times."
            else:
                return f"Fired {weapon_desc}."

    elif action == 'start':
        # Start continuous firing
        keys.send(key_name, state=1)
        return f"Started continuous firing with {weapon_desc}."

    elif action == 'stop':
        # Stop continuous firing
        keys.send(key_name, state=0)
        return f"Stopped firing {weapon_desc}."

    else:
        return f"Invalid action '{action}'. Use: fire, start, or stop."


def buggy_primary_fire(args, projected_states):
    checkStatus(projected_states, {'SrvTurretRetracted': True})
    setGameWindowActive()
    keys.send('BuggyPrimaryFireButton')
    return "Buggy primary fire triggered."


def buggy_secondary_fire(args, projected_states):
    checkStatus(projected_states, {'SrvTurretRetracted': True})
    setGameWindowActive()
    keys.send('BuggySecondaryFireButton')
    return "Buggy secondary fire triggered."


def auto_break_buggy(args, projected_states):
    setGameWindowActive()
    keys.send('AutoBreakBuggyButton')
    current_status = get_state_dict(projected_states, 'CurrentStatus')
    return f"Auto-brake for buggy  {'activated ' if not current_status.get('flags', {}).get('SrvHandbrake') else 'deactivated'}."


def headlights_buggy(args, projected_states):
    setGameWindowActive()

    # Get current state
    current_flags = get_state_dict(projected_states, 'CurrentStatus').get('flags', {})
    lights_on = current_flags.get('LightsOn', False)
    high_beam = current_flags.get('SrvHighBeam', False)

    # Determine current mode: 0=off, 1=low, 2=high
    if not lights_on:
        current_mode = 0  # off
    elif lights_on and not high_beam:
        current_mode = 1  # low
    else:  # lights_on and high_beam
        current_mode = 2  # high

    # If no desired state specified, just toggle once
    desired_state = args.get('desired_state', 'toggle')

    if desired_state == 'toggle':
        keys.send('HeadlightsBuggyButton')
        key_presses = 1
    else:
        # Map desired state to mode number
        state_to_mode = {'off': 0, 'low': 1, 'high': 2}
        desired_mode = state_to_mode.get(desired_state.lower())

        if desired_mode is None:
            return f"Invalid desired state '{desired_state}'. Valid options: off, low, high, toggle"

        # Calculate number of key presses needed (cycling: off->low->high->off...)
        key_presses = (desired_mode - current_mode) % 3

        # Send the appropriate number of key presses
        for _ in range(key_presses):
            keys.send('HeadlightsBuggyButton')

    # Generate response message based on final state
    mode_names = ['off', 'low beam', 'high beam']
    final_mode = (current_mode + key_presses) % 3

    if desired_state == 'toggle':
        return f"Buggy headlights toggled to {mode_names[final_mode]} mode."
    else:
        return f"Buggy headlights set to {mode_names[final_mode]} mode."


def toggle_buggy_turret(args, projected_states):
    checkStatus(projected_states, {'SrvTurretRetracted': True})
    setGameWindowActive()
    keys.send('ToggleBuggyTurretButton')
    current_status = get_state_dict(projected_states, 'CurrentStatus')
    return f"Buggy turret mode  {'activated ' if not current_status.get('flags', {}).get('SrvUsingTurretView') else 'deactivated'}."


def select_target_buggy(args, projected_states):
    setGameWindowActive()
    keys.send('SelectTarget_Buggy')
    return "Buggy target selection activated."


def manage_power_distribution_buggy(args, projected_states):
    """
    Handle power distribution between buggy systems.

    Args:
        args (dict): {
            "power_category": ["engines", "weapons"],
            "balance_power": True/False,
            "pips": [3, 2]  # only if balance_power is False
        }
        projected_states (dict): (optional, can be used for context)

    Returns:
        str: A summary message for the tool response.
    """
    power_categories = args.get("power_category", [])
    balance_power = args.get("balance_power", False)
    pips = args.get("pips", [])
    message = ""

    if not balance_power and len(power_categories) != len(pips):
        return "ERROR: Number of pips does not match number of power categories."

    setGameWindowActive()

    if balance_power:
        # Balance power across all systems
        if power_categories == [] or len(power_categories) == 3:
            keys.send("ResetPowerDistribution_Buggy")
            message = "Power balanced."
        else:
            message = f"Balancing power equally across {', '.join(power_categories)}."
            keys.send("ResetPowerDistribution_Buggy")
            for _ in range(2):
                for pwr_system in power_categories:
                    keys.send(f"Increase{pwr_system.capitalize()}Power_Buggy")

    else:
        # Apply specific pips per system
        assignments = []
        for pwr_system, pip_count in zip(power_categories, pips):
            assignments.append(f"{pip_count} pips to {pwr_system}")
            for _ in range(pip_count):
                keys.send(f"Increase{pwr_system.capitalize()}Power_Buggy")

        message = f"Applied: {', '.join(assignments)}."

    return message


def toggle_cargo_scoop_buggy(args, projected_states):
    setGameWindowActive()
    keys.send('ToggleCargoScoop_Buggy')
    current_status = get_state_dict(projected_states, 'CurrentStatus')
    return f"Buggy cargo scoop {'deployed ' if not current_status.get('flags', {}).get('CargoScoopDeployed') else 'retracted'}"


def eject_all_cargo_buggy(args, projected_states):
    setGameWindowActive()
    keys.send('EjectAllCargo_Buggy')
    return "All cargo ejected from buggy."


def recall_dismiss_ship_buggy(args, projected_states):
    setGameWindowActive()
    keys.send('RecallDismissShip')
    return "Remote ship has been recalled or dismissed."


def system_map_open_buggy(args, projected_states):
    setGameWindowActive()
    current_gui = get_state_dict(projected_states, 'CurrentStatus').get('GuiFocus', '')

    msg = ""

    if args['desired_state'] == "close":
        if current_gui == "SystemMap":
            keys.send("SystemMapOpen_Buggy")
            msg = "System map has been closed."
        else:
            return "System map is not open, nothing to close."
    else:
        if current_gui == "SystemMap":
            msg = "System map is already open"

        else:
            keys.send("SystemMapOpen_Buggy")
            msg = "System map opened."

    return msg


# On-Foot Actions (Odyssey)
def primary_interact_humanoid(args, projected_states):
    setGameWindowActive()
    keys.send('HumanoidPrimaryInteractButton')
    return "Primary interaction initiated."


def secondary_interact_humanoid(args, projected_states):
    setGameWindowActive()
    keys.send('HumanoidSecondaryInteractButton')
    return "Secondary interaction initiated."


def equip_humanoid(args, projected_states):
    checkStatus(projected_states, {'OnFootInStation': True, 'OnFootInHangar': True, 'OnFootSocialSpace': True})
    if 'equipment' in args:
        setGameWindowActive()
        keys.send(args['equipment'])
    return f"{args['equipment']} has been triggered."


def toggle_flashlight_humanoid(args, projected_states):
    setGameWindowActive()
    keys.send('HumanoidToggleFlashlightButton')
    return "Flashlight toggled."


def toggle_night_vision_humanoid(args, projected_states):
    setGameWindowActive()
    keys.send('HumanoidToggleNightVisionButton')
    current_status = get_state_dict(projected_states, 'CurrentStatus')
    return f"Night vision {'activated ' if not current_status.get('flags', {}).get('NightVision') else 'deactivated'}"


def toggle_shields_humanoid(args, projected_states):
    checkStatus(projected_states, {'OnFootInStation': True, 'OnFootInHangar': True, 'OnFootSocialSpace': True})
    setGameWindowActive()
    keys.send('HumanoidToggleShieldsButton')
    current_status = get_state_dict(projected_states, 'CurrentStatus')
    return f"Shields {'activated ' if not current_status.get('flags', {}).get('ShieldsUp') else 'deactivated'}."


def clear_authority_level_humanoid(args, projected_states):
    checkStatus(projected_states, {'OnFootInStation': True, 'OnFootInHangar': True, 'OnFootSocialSpace': True})
    setGameWindowActive()
    keys.send('HumanoidClearAuthorityLevel')
    return "Authority level cleared."


def health_pack_humanoid(args, projected_states):
    checkStatus(projected_states, {'OnFootInStation': True, 'OnFootInHangar': True, 'OnFootSocialSpace': True})
    setGameWindowActive()
    keys.send('HumanoidHealthPack')
    return "Health pack used."


def battery_humanoid(args, projected_states):
    checkStatus(projected_states, {'OnFootInStation': True, 'OnFootInHangar': True, 'OnFootSocialSpace': True})
    setGameWindowActive()
    keys.send('HumanoidBattery')
    return "Battery used."


def galaxy_map_open_or_close_humanoid(args, projected_states):
    setGameWindowActive()
    keys.send('GalaxyMapOpen_Humanoid')
    return "Galaxy map opened or closed."


def system_map_open_humanoid(args, projected_states):
    setGameWindowActive()
    keys.send('SystemMapOpen_Humanoid')
    return "System map opened or closed."


def recall_dismiss_ship_humanoid(args, projected_states):
    checkStatus(projected_states, {'OnFootInStation': True, 'OnFootInHangar': True, 'OnFootSocialSpace': True})
    setGameWindowActive()
    keys.send('HumanoidOpenAccessPanelButton', state=1)
    sleep(.3)
    keys.send('HumanoidOpenAccessPanelButton', state=0)
    sleep(.05)
    keys.send('UI_Left')
    keys.send('UI_Up')
    sleep(.15)
    keys.send('UI_Select')
    keys.send('HumanoidOpenAccessPanelButton', state=1)
    sleep(.2)
    keys.send('HumanoidOpenAccessPanelButton', state=0)
    return "Remote ship has been recalled or dismissed."


handle = None


def get_game_window_handle():
    global handle
    if platform.system() != 'Windows':
        return None

    if not handle:
        handle = get_windows_game_window_handle()
    return handle


def setGameWindowActive():
    set_game_window_active()


def screenshot(new_height: int = 720):
    return screenshot_game_window(new_height)


def format_image(image, query=""):
    from io import BytesIO
    import base64

    buffered = BytesIO()
    image.save(buffered, format="JPEG")
    image_data = buffered.getvalue()
    base64_image = base64.b64encode(image_data).decode('utf-8')
    if not query:
        query = "Describe the image"

    return [
        {
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": "This is a screenshot of the game Elite:Dangerous Odyssey. " +
                            "Briefly describe everything visible(e.g. celestial bodies, ships, humans and other surroundings). " +
                            "Try to summarize all visible text while only keeping the relevant details. Do not describe any other game HUD or the ship cockpit." +
                            "Try to answer the following query: " + query
                },
                {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:image/jpeg;base64,{base64_image}"
                    }
                }
            ]
        }
    ]


def send_message(obj, projected_states):
    setGameWindowActive()

    return_message = "No message sent"

    if obj:
        chunk_size = 100
        start = 0
        current_status = get_state_dict(projected_states, 'CurrentStatus')
        flags = current_status.get('flags', {})
        flags2 = current_status.get('flags2', {})

        in_ship = flags.get('InMainShip') or flags.get('InFighter')
        in_buggy = flags.get('InSRV')
        on_foot = flags2.get('OnFoot')

        while start < len(obj.get("message", "")):
            return_message = "Message sent"
            if start != 0:
                sleep(0.25)
            chunk = obj.get("message", "")[start:start + chunk_size]
            start += chunk_size

            if in_ship:
                keys.send("QuickCommsPanel")
            elif in_buggy:
                keys.send("QuickCommsPanel_Buggy")
            elif on_foot:
                keys.send("QuickCommsPanel_Humanoid")
            else:
                raise Exception("Can not send message.")

            if not obj.get("channel") or obj.get("channel").lower() == "local":
                keys.send_text("/l ")
                if chat_local_tabbed:
                    sleep(0.25)
                    keys.send('UI_Select')
                return_message += " to local chat"
            elif obj.get("channel").lower() == "wing":
                keys.send_text("/w ")
                if chat_wing_tabbed:
                    sleep(0.25)
                    keys.send('UI_Select')
                return_message += " to wing chat"
            elif obj.get("channel").lower() == "system":
                keys.send_text("/sy ")
                if chat_system_tabbed:
                    sleep(0.25)
                    keys.send('UI_Select')
                return_message += " to system chat"
            elif obj.get("channel").lower() == "squadron":
                keys.send_text("/s ")
                if chat_squadron_tabbed:
                    sleep(0.25)
                    keys.send('UI_Select')
                return_message += " to squadron chat"
            elif obj.get("channel").lower() == "commander":
                keys.send_text(f"/d {obj.get('recipient')} ")
                if chat_direct_tabbed:
                    sleep(0.25)
                    keys.send('UI_Select')
                return_message += f" to {obj.get('recipient')}"
            else:
                log('debug', f'invalid channel {obj.get("channel")}')

            sleep(0.05)
            keys.send_text(chunk)

            sleep(0.05)
            # send enter key
            keys.send_key('Down', 'Key_Enter')
            sleep(0.05)
            keys.send_key('Up', 'Key_Enter')

    return return_message + '.'


def get_visuals(obj, projected_states):
    image = screenshot()
    if not image: return "Unable to take screenshot."
    if not vision_model: return "Vision not enabled."

    response_text, _, _ = vision_model.generate(
        messages=format_image(image, obj.get("query")),
    )

    return response_text or ""


def target_subsystem_thread(current_subsystem: str, current_event_id: str, desired_subsystem: str):
    if not current_subsystem:
        keys.send('CyclePreviousSubsystem')
        log('debug', 'CyclePreviousSubsystem key sent first time')
        new_state = event_manager.wait_for_condition('Target', lambda s: s.Subsystem)
        if not new_state:
            show_chat_message('info', 'No subsystems found on target')
            return
        current_subsystem = new_state.Subsystem
        current_event_id = new_state.EventID
    subsystem_loop = False
    while current_subsystem != desired_subsystem:
        keys.send('CyclePreviousSubsystem')
        log('debug', 'CyclePreviousSubsystem key sent')
        new_state = event_manager.wait_for_condition('Target', lambda s: s.EventID != current_event_id)
        if not new_state.Subsystem:
            show_chat_message('info', 'Target lost, abort cycle')
            return
        if new_state.Subsystem == 'Power Plant':
            if subsystem_loop:
                break
            subsystem_loop = True

        log('debug', 'new subsystem targeted', new_state.Subsystem)
        current_subsystem = new_state.Subsystem
        current_event_id = new_state.EventID
    log('debug', 'desired subsystem targeted', current_subsystem)


def target_subsystem(args, projected_states):
    current_target = get_state_dict(projected_states, 'Target')

    if not current_target.get('Ship', False):
        raise Exception('No ship is currently targeted')
    if current_target.get('ScanStage', 0) < 3:
        raise Exception('Targeted ship isn\'t scanned yet')

    if 'subsystem' not in args:
        raise Exception('Something went wrong!')

    setGameWindowActive()
    threading.Thread(target=target_subsystem_thread, args=(current_target.get('Subsystem'), current_target.get('EventID'), args['subsystem'],), daemon=True).start()

    return f"The submodule {args['subsystem']} is being targeted."


def register_actions(actionManager: ActionManager, eventManager: EventManager, promptGenerator: PromptGenerator ,llmModel: LLMModel,
                     visionModel: LLMModel | None, visionModelName: str | None,
                     embeddingModel: EmbeddingModel | None,
                     edKeys: EDKeys, discovery_primary_var_flag: bool = True, discovery_firegroup_var_flag: int = 1,
                     chat_local_tabbed_flag: bool = False,
                     chat_wing_tabbed_flag: bool = False,
                     chat_system_tabbed_flag: bool = True,
                     chat_squadron_tabbed_flag: bool = False,
                     chat_direct_tabbed_flag: bool = False,
                     overlay_show_hud: bool = False,
                      weapon_types_list: list | None = None,
                      agent_llm_model: LLMModel | None = None,
                      agent_llm_max_tries: int = 7,
                      hud_color_matrix: HudColorMatrix | None = None,
                      in_system_navigation_flag: bool = False,
                      genui_is_enabled: Callable[[], bool] | None = None):
    global event_manager, vision_model, llm_model, vision_model_name, keys, weapon_types, embedding_model, screen_reader_hud_color_matrix, in_system_navigation
    keys = edKeys
    event_manager = eventManager
    llm_model = llmModel
    vision_model = visionModel
    vision_model_name = visionModelName
    embedding_model = embeddingModel
    weapon_types = weapon_types_list or []
    screen_reader_hud_color_matrix = hud_color_matrix
    in_system_navigation = in_system_navigation_flag
    global discovery_primary_var, discovery_firegroup_var
    discovery_primary_var = discovery_primary_var_flag
    discovery_firegroup_var = discovery_firegroup_var_flag
    # Chat channel tab settings
    global chat_local_tabbed, chat_wing_tabbed, chat_system_tabbed, chat_squadron_tabbed, chat_direct_tabbed
    chat_local_tabbed = chat_local_tabbed_flag
    chat_wing_tabbed = chat_wing_tabbed_flag
    chat_system_tabbed = chat_system_tabbed_flag
    chat_squadron_tabbed = chat_squadron_tabbed_flag
    chat_direct_tabbed = chat_direct_tabbed_flag

    setGameWindowActive()

    # Build weapon type enum from custom weapons plus defaults
    weapon_type_enum = ["primary", "secondary", "discovery_scanner"]
    for weapon in weapon_types:
        if weapon.get('name'):
            # Convert name to lowercase and replace spaces with underscores for enum
            weapon_key = weapon['name'].lower().replace(' ', '_')
            if weapon_key and weapon_key not in weapon_type_enum:
                weapon_type_enum.append(weapon_key)

    # Register actions - General Ship Actions
    actionManager.registerAction('fireWeapons', "Fire primary or secondary ship weapons: fire once, hold fire for a duration, start continuous fire, or stop firing.", {
        "type": "object",
        "properties": {
            "weaponType": {
                "type": "string",
                "description": "Type of weapons to fire",
                "enum": weapon_type_enum,
                "default": "primary"
            },
            "action": {
                "type": "string",
                "description": "Action to perform with weapons",
                "enum": [
                    "fire",
                    "start",
                    "stop"
                ],
                "default": "fire"
            },
            "duration": {
                "type": "number",
                "description": "Duration to hold fire button in seconds (for fire action only)",
                "minimum": 0,
                "maximum": 30
            },
            "repetitions": {
                "type": "integer",
                "description": "Number of additional repetitions (0 = single action, 1+ = repeat that many extra times)",
                "minimum": 0,
                "maximum": 10,
                "default": 0
            }
        },
        "required": ["weaponType", "action"]
    }, fire_weapons, 'ship', permission='fireWeapons', cache_prefill={
        "fire primary weapon": {"weaponType": "primary", "action":"fire"},
        "fire": {"weaponType": "primary", "action":"fire"},
        "fire secondary": {"weaponType": "secondary", "action":"fire"},
        "fire missiles": {"weaponType": "secondary", "action":"fire"},
        "start firing": {"weaponType": "primary", "action":"start"},
        "open fire": {"weaponType": "primary", "action":"start"},
        "stop firing": {"weaponType": "primary", "action":"stop"},
        "cease fire": {"weaponType": "primary", "action":"stop"},
        "weapons fire": {"weaponType": "primary", "action":"fire"},
        "engage weapons": {"weaponType": "primary", "action":"fire"},
        "discovery scanner": {"weaponType": "discovery_scanner", "action":"fire"},
        "honk": {"weaponType": "discovery_scanner", "action":"fire"},
    })

    actionManager.registerAction('setSpeed', "Set ship throttle or flight speed: full speed, half speed, percentages, reverse thrust, or a full stop.", {
        "type": "object",
        "properties": {
            "speed": {
                "type": "string",
                "description": "New speed value",
                "enum": [
                    "Minus100",
                    "Minus75",
                    "Minus50",
                    "Minus25",
                    "Zero",
                    "25",
                    "50",
                    "75",
                    "100"
                ]
            }
        },
        "required": ["speed"]
    }, set_speed, 'ship', permission='setSpeed', cache_prefill={
        "full stop": {"speed": "Zero"},
        "half speed": {"speed": "50"},
        "full speed": {"speed": "100"},
        "reverse": {"speed": "Minus100"},
    })

    actionManager.registerAction('deployHeatSink', "Deploy a heat sink to reduce ship heat.", {
        "type": "object",
        "properties": {}
    }, deploy_heat_sink, 'ship', permission='deployHeatSink', cache_prefill={
        "heat sink": {},
        "deploy heat sink": {},
        "use heat sink": {},
        "activate heat sink": {},
        "heatsink": {},
        "deploy heatsink": {},
        "cooling": {},
    })

    actionManager.registerAction('deployHardpointToggle', "Deploy or retract weapon hardpoints. HUD combat and analysis modes are controlled separately by Change_ship_HUD_mode.", {
        "type": "object",
        "properties": {}
    }, deploy_hardpoint_toggle, 'ship', permission='deployHardpointToggle', cache_prefill={
        "hardpoints": {},
        "deploy hardpoints": {},
        "retract hardpoints": {},
        "toggle hardpoints": {},
        "hardpoints up": {},
        "hardpoints down": {},
        "weapons out": {},
        "weapons away": {},
    })

    actionManager.registerAction('managePowerDistribution',
                                 "Allocate ship power pips to engines, weapons, or systems; maximize a category, balance power, or reset pips evenly.",
                                 {
                                     "type": "object",
                                     "properties": {
                                         "power_category": {
                                             "type": "array",
                                             "description": "Array of the system(s) being asked to change. if not specified return default",
                                             "items": {
                                                 "type": "string",
                                                 "enum": ["Engines", "Weapons", "Systems"],
                                                 "default": ["Engines", "Weapons", "Systems"]
                                             }
                                         },
                                         "balance_power": {
                                             "type": "boolean",
                                             "description": "Whether the user asks to balance power"
                                         },
                                         "pips": {
                                             "type": "array",
                                             "description": "Number of pips to allocate (ignored for balance), one per power_category",
                                             "items": {
                                                 "type": "integer",
                                                 "minimum": 1,
                                                 "maximum": 4,
                                                 "default": 1
                                             }
                                         }
                                     },
                                     "required": ["power_category"]
                                 }, manage_power_distribution, 'ship', permission='managePowerDistribution', cache_prefill={
        "balance power": {"power_category": ["Engines", "Weapons", "Systems"], "balance_power": True},
        "reset power": {"power_category": ["Engines", "Weapons", "Systems"], "balance_power": True},
        "four pips to engines": {"power_category": ["Engines"], "pips": [4]},
        "four pips to weapons": {"power_category": ["Weapons"], "pips": [4]},
        "four pips to systems": {"power_category": ["Systems"], "pips": [4]},
        "max engines": {"power_category": ["Engines"], "pips": [4]},
        "max weapons": {"power_category": ["Weapons"], "pips": [4]},
        "max systems": {"power_category": ["Systems"], "pips": [4]},
        "pips to engines": {"power_category": ["Engines"], "pips": [2]},
        "pips to weapons": {"power_category": ["Weapons"], "pips": [2]},
        "pips to systems": {"power_category": ["Systems"], "pips": [2]},
    })

    actionManager.registerAction('plotToTarget', "Plot a navigation route to a named star system, station, or celestial body, or clear the current navigation route.", {
        "type": "object",
        "properties": {
            "system": {
                "type": "string",
                "description": "Target system name",
            },
            "station": {
                "type": "string",
                "description": "Target station name",
            },
            "body": {
                "type": "string",
                "description": "Target body name",
            },
            "clear_nav_route": {
                "type": "boolean",
                "description": "Clear the current navigation route. If a route exists, this plots to the final stop in that route to clear it. If no route exists, this succeeds only when no system, station, or body target was provided.",
            },
        },
    }, plot_to_target, 'ship', permission='plotToTarget', cache_prefill={
        "clear nav route": {"clear_nav_route": True},
        "clear navigation route": {"clear_nav_route": True},
    })

    actionManager.registerAction('galaxyMapOpenOrClose', "Open or close the galaxy map or star map.", {
        "type": "object",
        "properties": {
            "desired_state": {
                "type": "string",
                "enum": ["open", "close"],
                "description": "Desired state for the galaxy map: open or close.",
            },
        },
    }, galaxy_map_open_or_close, 'ship', permission='galaxyMapOpenOrClose', cache_prefill={
        "galaxy map": {"desired_state": "open"},
        "open galaxy map": {"desired_state": "open"},
        "close galaxy map": {"desired_state": "close"},
        "galmap": {"desired_state": "open"},
        "star map": {"desired_state": "open"},
        "show galaxy map": {"desired_state": "open"},
        "nav map": {"desired_state": "open"},
    })

    actionManager.registerAction('systemMapOpenOrClose', "Open or close the local system map showing planets, moons, stations, and bodies within the current star system.", {
        "type": "object",
        "properties": {
            "desired_state": {
                "type": "string",
                "enum": ["open", "close"],
                "description": "Desired state for the system map: open or close.",
            },
        },
    }, system_map_open_or_close, 'ship', permission='systemMapOpenOrClose', cache_prefill={
        "system map": {"desired_state": "open"},
        "open system map": {"desired_state": "open"},
        "close system map": {"desired_state": "close"},
        "orrery": {"desired_state": "open"},
        "local map": {"desired_state": "open"},
        "sysmap": {"desired_state": "open"},
        "show system map": {"desired_state": "open"},
    })

    actionManager.registerAction('targetShip', "Select the next or previous ship or hostile target, target the highest threat, or select a wingmate or their target.", {
        "type": "object",
        "properties": {
            "mode": {
                "type": "string",
                "description": "Target selection mode",
                "enum": ["next", "previous", "highest_threat", "next_hostile", "previous_hostile", "wingman_1", "wingman_2", "wingman_3", "wingman_1_target", "wingman_2_target", "wingman_3_target"],
                "default": "next"
            }
        }
    }, target_ship, 'ship', permission='targetShip', cache_prefill={
        "next target": {"mode": "next"},
        "previous target": {"mode": "previous"},
        "highest threat": {"mode": "highest_threat"},
        "target highest threat": {"mode": "highest_threat"},
        "target biggest threat": {"mode": "highest_threat"},
        "target enemy": {"mode": "next_hostile"},
        "cycle target": {"mode": "next"},
        "select target": {"mode": "next"},
        "next hostile": {"mode": "next_hostile"},
        "next enemy": {"mode": "next_hostile"},
        "cycle hostile": {"mode": "next_hostile"},
        "hostile target": {"mode": "next_hostile"},
        "previous hostile": {"mode": "previous_hostile"},
        "previous enemy": {"mode": "previous_hostile"},
        "first wingman": {"mode": "wingman_1"},
        "target first wingman": {"mode": "wingman_1"},
        "first wingmate": {"mode": "wingman_1"},
        "target first wingmate": {"mode": "wingman_1"},
        "first teammate": {"mode": "wingman_1"},
        "target first teammate": {"mode": "wingman_1"},
        "second wingman": {"mode": "wingman_2"},
        "target second wingman": {"mode": "wingman_2"},
        "second wingmate": {"mode": "wingman_2"},
        "target second wingmate": {"mode": "wingman_2"},
        "second teammate": {"mode": "wingman_2"},
        "target second teammate": {"mode": "wingman_2"},
        "third wingman": {"mode": "wingman_3"},
        "target third wingman": {"mode": "wingman_3"},
        "third wingmate": {"mode": "wingman_3"},
        "target third wingmate": {"mode": "wingman_3"},
        "third teammate": {"mode": "wingman_3"},
        "target third teammate": {"mode": "wingman_3"},
        "first wingman target": {"mode": "wingman_1_target"},
        "target first wingman's target": {"mode": "wingman_1_target"},
        "first wingmate target": {"mode": "wingman_1_target"},
        "target first wingmate's target": {"mode": "wingman_1_target"},
        "first teammate target": {"mode": "wingman_1_target"},
        "target first teammate's target": {"mode": "wingman_1_target"},
        "second wingman target": {"mode": "wingman_2_target"},
        "target second wingman's target": {"mode": "wingman_2_target"},
        "second wingmate target": {"mode": "wingman_2_target"},
        "target second wingmate's target": {"mode": "wingman_2_target"},
        "second teammate target": {"mode": "wingman_2_target"},
        "target second teammate's target": {"mode": "wingman_2_target"},
        "third wingman target": {"mode": "wingman_3_target"},
        "target third wingman's target": {"mode": "wingman_3_target"},
        "third wingmate target": {"mode": "wingman_3_target"},
        "target third wingmate's target": {"mode": "wingman_3_target"},
        "third teammate target": {"mode": "wingman_3_target"},
        "target third teammate's target": {"mode": "wingman_3_target"},
    })

    actionManager.registerAction('toggleWingNavLock', "Toggle wing navigation lock to follow a wingmate's jumps and supercruise transitions.", {
        "type": "object",
        "properties": {}
    }, toggle_wing_nav_lock, 'ship', permission='toggleWingNavLock', cache_prefill={
        "wing nav lock": {},
        "disable wing nav lock": {},
        "disengage wing nav lock": {},
        "enable wing nav lock": {},
        "engage wing nav lock": {},
        "toggle wing nav lock": {},
        "wing navigation lock": {},
        "wing nav": {},
        "nav lock": {},
        "navigation lock": {},
        "wing follow": {},
        "follow wing": {},
    })

    actionManager.registerAction(
        'cycle_fire_group',
        "Switch to the next or previous fire group, or select a specific fire group by letter or index.",
        {
            "type": "object",
            "properties": {
                "direction": {
                    "type": "string",
                    "description": "If next or previous is give: Cycle direction: 'next' or 'previous'.",
                    "enum": ["next", "previous"],
                    "default": "next"
                },
                "fire_group": {
                    "type": "integer",
                    "description": "Specific firegroup index to select. Letters A=0, B=1, C=2, etc."
                }
            },
        },
        cycle_fire_group,
        'ship',
        permission='cycle_fire_group',
        cache_prefill={
            "next fire group": {"direction":"next"},
            "previous fire group": {"direction":"previous"},
            "select next fire group": {"direction":"next"},
            "select previous fire group": {"direction":"previous"},
        }
    )

    actionManager.registerAction('Change_ship_HUD_mode', "Switch the ship's HUD to combat or analysis mode, or toggle between the two.", {
        "type": "object",
        "properties": {
            "hud mode": {
                "type": "string",
                "description": "mode to switch to",
                "enum": ["combat", "analysis", "toggle"],
            }
        },
        "required": ["hud mode"],
    }, change_hud_mode, 'mainship', permission='Change_ship_HUD_mode', cache_prefill={
        "combat mode": {"hud mode": "combat"},
        "analysis mode": {"hud mode": "analysis"},
        "switch to combat": {"hud mode": "combat"},
        "switch to analysis": {"hud mode": "analysis"},
        "toggle hud mode": {"hud mode": "toggle"},
        "hud mode": {"hud mode": "toggle"},
        "change hud": {"hud mode": "toggle"},
    })

    actionManager.registerAction('shipSpotLightToggle', "Turn the ship's external lights, headlights, or spotlight on or off.", {
        "type": "object",
        "properties": {}
    }, ship_spot_light_toggle, 'ship', permission='shipSpotLightToggle', cache_prefill={
        "ship light": {},
        "lights": {},
        "lights on": {},
        "turn on lights": {},
        "lights off": {},
        "toggle lights": {},
        "toggle the lights": {}
    })

    actionManager.registerAction('fireChaffLauncher', "Deploy chaff to disrupt enemy gimballed and turreted weapon tracking.", {
        "type": "object",
        "properties": {}
    }, fire_chaff_launcher, 'ship', permission='fireChaffLauncher', cache_prefill={
        "chaff": {},
        "fire chaff": {},
        "launch chaff": {},
        "deploy chaff": {},
        "countermeasures": {},
        "evade": {},
    })

    actionManager.registerAction('engineBoost', "Boost the engines for a short burst of speed.", {
        "type": "object",
        "properties": {}
    }, engine_boost, ['mainship', 'fighter', 'nomad'], permission='engineBoost', cache_prefill={
        "engine boost": {},
        "boost": {},
        "boost engines": {},
        "use boost": {},
    })

    actionManager.registerAction('nightVisionToggle', "Toggle the ship's night vision to highlight terrain and objects in darkness.", {
        "type": "object",
        "properties": {}
    }, night_vision_toggle, 'ship', permission='nightVisionToggle', cache_prefill={
        "nightvision": {},
        "night vision": {},
        "toggle nightvision": {},
        "thermal vision": {},
        "enhanced vision": {},
        "infrared": {},
    })



    actionManager.registerAction('targetSubmodule', "Target a specific module on the currently selected ship, such as its drives, power plant, shield generator, or frame shift drive.", {
        "type": "object",
        "properties": {
            "subsystem": {
                "type": "string",
                "description": "subsystem/module to target",
                "enum": [
                    "Drive",
                    "Shield Generator",
                    "Power Distributor",
                    "Life Support",
                    "FSD",
                    "Point Defence Turret",
                    "Power Plant"
                ],
            },
        },
        "required": ["subsystem"],
    }, target_subsystem, 'ship', permission='targetSubmodule', cache_prefill={
        "target drive": {"subsystem":"Drive"},
        "target drives": {"subsystem":"Drive"},
        "target power distributor": {"subsystem":"Power Distributor"},
        "target distributor": {"subsystem":"Power Distributor"},
        "target shields": {"subsystem":"Shield Generator"},
        "target shield generator": {"subsystem":"Shield Generator"},
        "target life support": {"subsystem":"Life Support"},
        "target frame shift drive": {"subsystem":"FSD"},
        "target fsd": {"subsystem":"FSD"},
        "target power": {"subsystem":"Power Plant"},
        "target power plant": {"subsystem":"Power Plant"},
        "target the drive": {"subsystem":"Drive"},
        "target the drives": {"subsystem":"Drive"},
        "target the power distributor": {"subsystem":"Power Distributor"},
        "target the distributor": {"subsystem":"Power Distributor"},
        "target the shields": {"subsystem":"Shield Generator"},
        "target the shield generator": {"subsystem":"Shield Generator"},
        "target the life support": {"subsystem":"Life Support"},
        "target the frame shift drive": {"subsystem":"FSD"},
        "target the fsd": {"subsystem":"FSD"},
        "target the power": {"subsystem":"Power Plant"},
        "target the power plant": {"subsystem":"Power Plant"},
    })

    actionManager.registerAction('chargeECM', "Charge and activate electronic countermeasures (ECM) to disrupt incoming guided missiles and torpedoes.", {
        "type": "object",
        "properties": {}
    }, charge_ecm, 'ship', permission='chargeECM', cache_prefill={
        "ecm": {},
        "charge ecm": {},
        "electronic countermeasures": {},
        "activate ecm": {},
        "ecm blast": {},
        "disrupt": {},
    })

    actionManager.registerAction('chargeFieldNeutraliser', "Charge the Shutdown Field Neutraliser to counter a Thargoid shutdown pulse.", {
        "type": "object",
        "properties": {}
    }, charge_field_neutraliser, 'ship', permission='chargeFieldNeutraliser', cache_prefill={
        "field neutraliser": {},
        "charge field neutraliser": {},
        "shutdown field neutraliser": {},
        "activate field neutraliser": {},
        "neutralise shutdown field": {},
        "neutraliser": {},
    })

    # Register actions - NPC Crew Order Actions
    actionManager.registerAction('npcOrder', "Give NPC crew orders: attack your target, defend, act aggressively, hold fire or position, follow, return to the ship, or launch a fighter.", {
        "type": "object",
        "properties": {
            "orders": {
                "type": "array",
                "description": "Orders to give to the NPC pilot",
                "items": {
                    "type": "string",
                    "enum": [
                        "DefensiveBehaviour",
                        "AggressiveBehaviour",
                        "FocusTarget",
                        "HoldFire",
                        "HoldPosition",
                        "Follow",
                        "ReturnToShip",
                        "LaunchFighter1",
                        "LaunchFighter2",
                    ]
                }
            }
    }
    }, npc_order, 'ship', permission='npcOrder', cache_prefill={
        "launch npc fighter": {"orders": ["LaunchFighter1"]},
        "deploy npc fighter": {"orders": ["LaunchFighter1"]},
    })

    # Register actions - Mainship Actions
    actionManager.registerAction('launchSLF', "Launch a ship-launched fighter from fighter bay slot 1 or 2.", {
        "type": "object",
        "properties": {
            "vehicle_number": {
                "type": "integer",
                "description": "Fighter bay slot to launch; defaults to 1",
                "enum": [1, 2],
                "default": 1,
            },
        },
    }, launch_slf, 'mainship', permission='launchSLF', cache_prefill={})

    actionManager.registerAction('deploySRV', "Deploy a Surface Recon Vehicle (SRV) from the ship's vehicle bay.", {
        "type": "object",
        "properties": {
            "vehicle_number": {
                "type": "integer",
                "description": "SRV bay slot to deploy",
                "minimum": 1,
            },
        },
    }, deploy_srv, 'mainship', permission='deploySRV', cache_prefill={
        "deploy srv": {},
        "launch srv": {},
    })

    actionManager.registerAction('disembark', "Exit the current ship or vehicle and continue on foot.", {
        "type": "object",
        "properties": {},
    }, disembark, ['mainship', 'buggy', 'nomad'], permission='disembark', cache_prefill={
        "disembark": {},
        "exit vehicle": {},
        "leave vehicle": {},
    })

    actionManager.registerAction('FsdJump',
                                 "Activate the frame shift drive: jump to the next star system, enter supercruise, or punch it.", {
                                     "type": "object",
                                     "properties": {
                                         "jump_type": {
                                             "type": "string",
                                             "description": "Jump to next system, enter supercruise or auto if unspecified",
                                             "enum": ["next_system", "supercruise", "auto"]
                                         }
                                     }
                                 }, fsd_jump, 'mainship', permission='FsdJump', cache_prefill={
        "jump": {"jump_type": "auto"},
        "engage fsd": {"jump_type": "auto"},
        "frame shift drive": {"jump_type": "auto"},
        "jump to next system": {"jump_type": "next_system"},
        "hyperspace jump": {"jump_type": "next_system"},
        "supercruise": {"jump_type": "supercruise"},
        "enter supercruise": {"jump_type": "supercruise"},
        "punch it": {"jump_type": "auto"},
        "let's go": {"jump_type": "auto"},
    })

    actionManager.registerAction('target_next_system_in_route',
                                 "Select or target the next star system or waypoint on the plotted navigation route.",
                                 {
                                     "type": "object",
                                     "properties": {}
                                 }, next_system_in_route, 'mainship', permission='target_next_system_in_route', cache_prefill={
        "next system": {},
        "target next system": {},
        "next destination": {},
        "next waypoint": {},
        "continue route": {},
        "next in route": {},
    })

    actionManager.registerAction('toggleCargoScoop', "Deploy or retract the ship's cargo scoop for collecting floating cargo and materials.", {
        "type": "object",
        "properties": {}
    }, toggle_cargo_scoop, 'mainship', permission='toggleCargoScoop', cache_prefill={
        "cargo scoop": {},
        "scoop": {},
        "deploy scoop": {},
        "retract scoop": {},
        "toggle scoop": {},
        "open cargo scoop": {},
        "close cargo scoop": {},
    })

    actionManager.registerAction('ejectAllCargo', "Jettison all cargo from the ship's cargo hold.", {
        "type": "object",
        "properties": {}
    }, eject_all_cargo, 'mainship', permission='ejectAllCargo', cache_prefill={
        "eject cargo": {},
        "dump cargo": {},
        "jettison cargo": {},
        "drop cargo": {},
        "emergency cargo drop": {},
        "purge cargo": {},
    })

    actionManager.registerAction('landingGearToggle', "Deploy, retract, or toggle the landing gear.", {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "description": "Requested landing gear operation",
                "enum": ["deploy", "retract", "toggle"],
                "default": "toggle"
            }
        }
    }, landing_gear_toggle, ['mainship','nomad'], permission='landingGearToggle', cache_prefill={
        "landing gear": {},
        "gear": {},
        "deploy gear": {"action": "deploy"},
        "retract gear": {"action": "retract"},
        "landing gear up": {"action": "retract"},
        "landing gear down": {"action": "deploy"},
        "gear up": {"action": "retract"},
        "gear down": {"action": "deploy"},
    })

    actionManager.registerAction('useShieldCell', "Activate a shield cell bank (SCB) to replenish the ship's active shields.", {
        "type": "object",
        "properties": {}
    }, use_shield_cell, 'mainship', permission='useShieldCell', cache_prefill={
        "shield cell": {},
        "use shield cell": {},
        "scb": {},
        "activate scb": {},
        "shield boost": {},
        "repair shields": {},
        "restore shields": {},
    })

    actionManager.registerAction('requestDocking', "Request permission to dock at the targeted station or docking facility.", {
        "type": "object",
        "properties": {}
    }, request_docking, 'mainship', permission='requestDocking', cache_prefill={
        "request docking": {},
        "dock": {},
        "docking request": {},
        "permission to dock": {},
        "requesting docking": {},
        "docking permission": {},
    })

    actionManager.registerAction('liftoff', "Launch from a station landing pad or lift off from a planetary surface.", {
        "type": "object",
        "properties": {}
    }, liftoff, ['mainship', 'nomad'], permission='liftoff', cache_prefill={
        "undock": {},
        "launch": {},
        "depart": {},
        "leave station": {},
        "takeoff": {},
        "disengage": {},
        "liftoff": {},
    })

    actionManager.registerAction('stationServices', "Refuel, repair, or rearm the ship while docked; request one or more services.", {
        "type": "object",
        "properties": {
            "service": {
                "type": "array",
                "description": "Station services to access",
                "items": {
                    "type": "string",
                    "enum": ["refuel", "repair", "rearm"],
                },
                "uniqueItems": True,
            },
        },
        "required": ["service"],
    }, station_services, 'in_station', permission='stationServices', cache_prefill={
        "rearm": {"service": ["rearm"]},
        "refuel": {"service": ["refuel"]},
        "repair": {"service": ["repair"]},
    })

    # Register actions - Ship Launched Fighter Actions
    actionManager.registerAction('fighterRequestDock', "Request permission to dock the ship-launched fighter with its mothership.", {
        "type": "object",
        "properties": {}
    }, fighter_request_dock, 'fighter', permission='fighterRequestDock', cache_prefill={
        "request docking": {},
        "dock": {},
        "docking request": {},
        "permission to dock": {},
        "requesting docking": {},
        "docking permission": {},
    })

    # Register actions - Nomad Actions
    actionManager.registerAction('requestDockingNomad', "Request permission to dock the Nomad with its mothership.", {
        "type": "object",
        "properties": {},
    }, request_docking_nomad, 'nomad', permission='requestDockingNomad', cache_prefill={
        "request docking": {},
        "dock with ship": {},
        "return to ship": {},
    })

    actionManager.registerAction('recallDismissShipNomad', "Recall the mothership to your location or dismiss it while piloting the Nomad.", {
        "type": "object",
        "properties": {},
    }, recall_dismiss_ship_nomad, 'nomad', permission='recallDismissShipNomad', cache_prefill={
        "recall ship": {},
        "dismiss ship": {},
    })

    # Register actions - SRV Actions (Horizons)
    actionManager.registerAction('dockSRV', "Board the ship with the SRV and return it to the vehicle bay.", {
        "type": "object",
        "properties": {},
    }, dock_srv, 'buggy', permission='dockSRV', cache_prefill={
        "dock srv": {},
        "return to ship": {},
    })

    actionManager.registerAction('toggleDriveAssist', "Toggle SRV drive assist on or off.", {
        "type": "object",
        "properties": {}
    }, toggle_drive_assist, 'buggy', permission='toggleDriveAssist', cache_prefill={
        "drive assist": {},
        "toggle drive assist": {},
        "assistance": {},
        "auto drive": {},
        "driving assistance": {},
        "stability": {},
    })

    actionManager.registerAction('fireWeaponsBuggy', "Fire primary or secondary SRV weapons: fire once, hold fire for a duration, start continuous fire, or stop firing.", {
        "type": "object",
        "properties": {
            "weaponType": {
                "type": "string",
                "description": "Type of weapons to fire",
                "enum": [
                    "primary",
                    "secondary"
                ],
                "default": "primary"
            },
            "action": {
                "type": "string",
                "description": "Action to perform with weapons",
                "enum": [
                    "fire",
                    "start",
                    "stop"
                ],
                "default": "fire"
            },
            "duration": {
                "type": "number",
                "description": "Duration to hold fire button in seconds (for fire action only)",
                "minimum": 0,
                "maximum": 30
            },
            "repetitions": {
                "type": "integer",
                "description": "Number of additional repetitions (0 = single action, 1+ = repeat that many extra times)",
                "minimum": 0,
                "maximum": 10,
                "default": 0
            }
        },
        "required": [
            "weaponType",
            "action"
        ]
    }, fire_weapons_buggy, 'buggy', permission='fireWeaponsBuggy', cache_prefill={
        "fire srv weapons": {"weaponType": "primary", "action": "fire"},
        "shoot": {"weaponType": "primary", "action": "fire"},
        "fire plasma": {"weaponType": "primary", "action": "fire"},
        "fire missiles": {"weaponType": "secondary", "action": "fire"},
        "srv weapons": {"weaponType": "primary", "action": "fire"},
        "engage weapons": {"weaponType": "primary", "action": "fire"},
    })

    actionManager.registerAction('autoBreak', "Toggle the SRV's automatic brake.", {
        "type": "object",
        "properties": {}
    }, auto_break_buggy, 'buggy', permission='autoBreak', cache_prefill={
        "auto brake": {},
        "toggle brake": {},
        "automatic braking": {},
        "brake assist": {},
        "handbrake": {},
        "parking brake": {},
    })

    actionManager.registerAction('headlights', "Set the SRV headlights to off, low beam, or high beam, or cycle to the next lighting mode.", {
        "type": "object",
        "properties": {
            "desired_state": {
                "type": "string",
                "enum": ["off", "low", "high", "toggle"],
                "description": "Desired headlight mode. 'toggle' cycles to next mode, or specify exact mode (off/low/high)",
                "default": "toggle"
            }
        }
    }, headlights_buggy, 'buggy', permission='headlights', cache_prefill={
        "lights": {"desired_state": "toggle"},
        "headlights": {"desired_state": "toggle"},
        "toggle lights": {"desired_state": "toggle"},
        "lights on": {"desired_state": "high"},
        "lights off": {"desired_state": "off"},
        "bright lights": {"desired_state": "high"},
        "dim lights": {"desired_state": "low"},
        "full beam": {"desired_state": "high"},
    })

    actionManager.registerAction('nightVisionToggleBuggy', "Toggle SRV night vision to highlight terrain and objects in darkness.", {
        "type": "object",
        "properties": {}
    }, night_vision_toggle, 'buggy', permission='nightVisionToggleBuggy', cache_prefill={
        "nightvision": {},
        "night vision": {},
        "toggle nightvision": {},
        "thermal vision": {},
        "enhanced vision": {},
        "infrared": {},
    })

    actionManager.registerAction('toggleTurret', "Switch between SRV driving view and turret control mode.", {
        "type": "object",
        "properties": {}
    }, toggle_buggy_turret, 'buggy', permission='toggleTurret', cache_prefill={
        "turret": {},
        "toggle turret": {},
        "turret mode": {},
        "gun turret": {},
        "deploy turret": {},
        "retract turret": {},
    })

    actionManager.registerAction('selectTargetBuggy', "Select the object under the SRV's targeting reticle.", {
        "type": "object",
        "properties": {}
    }, select_target_buggy, 'buggy', permission='selectTargetBuggy', cache_prefill={
        "target": {},
        "select target": {},
        "lock target": {},
        "acquire target": {},
        "scan": {},
        "focus": {},
    })

    actionManager.registerAction('managePowerDistributionBuggy',
                                 "Allocate SRV power pips to engines, weapons, or systems; maximize a category, balance power, or reset pips evenly.",
                                 {
                                     "type": "object",
                                     "properties": {
                                         "power_category": {
                                             "type": "array",
                                             "description": "Array of the system(s) being asked to change. if not specified return default",
                                             "items": {
                                                 "type": "string",
                                                 "enum": ["Engines", "Weapons", "Systems"],
                                                 "default": ["Engines", "Weapons", "Systems"]
                                             }
                                         },
                                         "balance_power": {
                                             "type": "boolean",
                                             "description": "Whether the user asks to balance power"
                                         },
                                         "pips": {
                                             "type": "array",
                                             "description": "Number of pips to allocate (ignored for balance), one per power_category",
                                             "items": {
                                                 "type": "integer",
                                                 "minimum": 1,
                                                 "maximum": 4,
                                                 "default": 1
                                             }
                                         }
                                     },
                                     "required": ["power_category"]
                                 }, manage_power_distribution_buggy, 'buggy', permission='managePowerDistributionBuggy', cache_prefill={
        "balance power": {"power_category": ["Engines", "Weapons", "Systems"], "balance_power": True},
        "reset power": {"power_category": ["Engines", "Weapons", "Systems"], "balance_power": True},
        "four pips to engines": {"power_category": ["Engines"], "pips": [4]},
        "four pips to weapons": {"power_category": ["Weapons"], "pips": [4]},
        "four pips to systems": {"power_category": ["Systems"], "pips": [4]},
        "max engines": {"power_category": ["Engines"], "pips": [4]},
        "max weapons": {"power_category": ["Weapons"], "pips": [4]},
        "max systems": {"power_category": ["Systems"], "pips": [4]},
        "pips to engines": {"power_category": ["Engines"], "pips": [2]},
        "pips to weapons": {"power_category": ["Weapons"], "pips": [2]},
        "pips to systems": {"power_category": ["Systems"], "pips": [2]},
    })

    actionManager.registerAction('toggleCargoScoopBuggy', "Deploy or retract the SRV's cargo scoop for collecting cargo and materials.", {
        "type": "object",
        "properties": {}
    }, toggle_cargo_scoop_buggy, 'buggy', permission='toggleCargoScoopBuggy', cache_prefill={
        "cargo scoop": {},
        "scoop": {},
        "deploy scoop": {},
        "retract scoop": {},
        "toggle scoop": {},
        "collect materials": {},
    })

    actionManager.registerAction('ejectAllCargoBuggy', "Jettison all cargo from the SRV's cargo hold.", {
        "type": "object",
        "properties": {}
    }, eject_all_cargo_buggy, 'buggy', permission='ejectAllCargoBuggy', cache_prefill={
        "eject cargo": {},
        "dump cargo": {},
        "jettison cargo": {},
        "drop cargo": {},
        "purge cargo": {},
        "drop materials": {},
    })

    actionManager.registerAction('recallDismissShipBuggy', "Recall your ship for pickup or dismiss it while driving the SRV.", {
        "type": "object",
        "properties": {}
    }, recall_dismiss_ship_buggy, 'buggy', permission='recallDismissShipBuggy', cache_prefill={
        "recall ship": {},
        "dismiss ship": {},
        "call ship": {},
        "send ship away": {},
        "summon ship": {},
        "ship pickup": {},
    })

    actionManager.registerAction('plotToTargetBuggy', "Plot a navigation route to a named star system, station, or celestial body from the SRV, or clear the current navigation route.", {
        "type": "object",
        "properties": {
            "system": {
                "type": "string",
                "description": "Target system name",
            },
            "station": {
                "type": "string",
                "description": "Target station name",
            },
            "body": {
                "type": "string",
                "description": "Target body name",
            },
            "clear_nav_route": {
                "type": "boolean",
                "description": "Clear the current navigation route. If a route exists, this plots to the final stop in that route to clear it. If no route exists, this succeeds only when no system, station, or body target was provided.",
            },
        },
    }, plot_to_target_buggy, 'buggy', permission='plotToTargetBuggy', cache_prefill={
        "clear nav route": {"clear_nav_route": True},
        "clear navigation route": {"clear_nav_route": True},
    })

    actionManager.registerAction('galaxyMapOpenOrCloseBuggy', "Open or close the galaxy map or star map while driving the SRV.", {
        "type": "object",
        "properties": {
            "desired_state": {
                "type": "string",
                "enum": ["open", "close"],
                "description": "Open or close galaxy map",
            },
        },
    }, galaxy_map_open_or_close_buggy, 'buggy', permission='galaxyMapOpenOrCloseBuggy', cache_prefill={
        "galaxy map": {"desired_state": "open"},
        "open galaxy map": {"desired_state": "open"},
        "close galaxy map": {"desired_state": "close"},
        "galmap": {"desired_state": "open"},
        "star map": {"desired_state": "open"},
        "nav map": {"desired_state": "open"},
    })

    actionManager.registerAction('systemMapOpenOrCloseBuggy', "Open or close the local system map showing planets, moons, stations, and other bodies while driving the SRV.", {
        "type": "object",
        "properties": {
            "desired_state": {
                "type": "string",
                "enum": ["open", "close"],
                "description": "Desired state for the system map: open or close.",
            },
        },
    }, system_map_open_buggy, 'buggy', permission='systemMapOpenOrCloseBuggy', cache_prefill={
        "system map": {"desired_state": "open"},
        "open system map": {"desired_state": "open"},
        "close system map": {"desired_state": "close"},
        "orrery": {"desired_state": "open"},
        "local map": {"desired_state": "open"},
        "sysmap": {"desired_state": "open"},
        "show system map": {"desired_state": "open"},
    })

    # Register actions - On-Foot Actions
    actionManager.registerAction('embark', "Board a nearby ship or vehicle from on foot.", {
        "type": "object",
        "properties": {},
    }, embark, 'humanoid', permission='embark', cache_prefill={
        "embark": {},
        "enter vehicle": {},
    })

    actionManager.registerAction('primaryInteractHumanoid', "Perform the primary interaction with the object or interface you are looking at while on foot.", {
        "type": "object",
        "properties": {}
    }, primary_interact_humanoid, 'humanoid', permission='primaryInteractHumanoid', cache_prefill={
        "interact": {},
        "primary interact": {},
        "use": {},
        "activate": {},
        "press": {},
        "engage": {},
    })

    actionManager.registerAction('secondaryInteractHumanoid', "Perform the secondary or alternate interaction with the object or interface you are looking at while on foot.", {
        "type": "object",
        "properties": {}
    }, secondary_interact_humanoid, 'humanoid', permission='secondaryInteractHumanoid', cache_prefill={
        "secondary interact": {},
        "alternate use": {},
        "secondary action": {},
        "hold interact": {},
        "long press": {},
        "alternative": {},
    })

    actionManager.registerAction('equipGearHumanoid', "Equip an on-foot weapon, tool, or grenade, or holster the currently held weapon.", {
        "type": "object",
        "properties": {
            "equipment": {
                "type": "string",
                "description": "Gear to equip",
                "enum": [
                    "HumanoidSelectPrimaryWeaponButton",
                    "HumanoidSelectSecondaryWeaponButton",
                    "HumanoidSelectUtilityWeaponButton",
                    "HumanoidSwitchToRechargeTool",
                    "HumanoidSwitchToCompAnalyser",
                    "HumanoidSwitchToSuitTool",
                    "HumanoidHideWeaponButton",
                    "HumanoidSelectFragGrenade",
                    "HumanoidSelectEMPGrenade",
                    "HumanoidSelectShieldGrenade"
                ]
            }
        },
        "required": ["equipment"]
    }, equip_humanoid, 'humanoid', permission='equipGearHumanoid', cache_prefill={
        "primary weapon": {"equipment": "HumanoidSelectPrimaryWeaponButton"},
        "secondary weapon": {"equipment": "HumanoidSelectSecondaryWeaponButton"},
        "utility weapon": {"equipment": "HumanoidSelectUtilityWeaponButton"},
        "recharge tool": {"equipment": "HumanoidSwitchToRechargeTool"},
        "comp analyser": {"equipment": "HumanoidSwitchToCompAnalyser"},
        "composition scanner": {"equipment": "HumanoidSwitchToCompAnalyser"},
        "suit tool": {"equipment": "HumanoidSwitchToSuitTool"},
        "hide weapon": {"equipment": "HumanoidHideWeaponButton"},
        "holster": {"equipment": "HumanoidHideWeaponButton"},
        "frag grenade": {"equipment": "HumanoidSelectFragGrenade"},
        "emp grenade": {"equipment": "HumanoidSelectEMPGrenade"},
        "shield grenade": {"equipment": "HumanoidSelectShieldGrenade"},
        "scanner": {"equipment": "HumanoidSwitchToCompAnalyser"},
        "energylink": {"equipment": "HumanoidSwitchToRechargeTool"},
        "profile analyser": {"equipment": "HumanoidSwitchToSuitTool"},
    })

    actionManager.registerAction('toggleFlashlightHumanoid', "Toggle the suit's flashlight or torch while on foot.", {
        "type": "object",
        "properties": {}
    }, toggle_flashlight_humanoid, 'humanoid', permission='toggleFlashlightHumanoid', cache_prefill={
        "flashlight": {},
        "torch": {},
        "lights": {},
        "toggle lights": {},
        "illumination": {},
        "helmet light": {},
    })

    actionManager.registerAction('toggleNightVisionHumanoid', "Toggle suit night vision to improve visibility in darkness while on foot.", {
        "type": "object",
        "properties": {}
    }, toggle_night_vision_humanoid, 'humanoid', permission='toggleNightVisionHumanoid', cache_prefill={
        "nightvision": {},
        "night vision": {},
        "toggle nightvision": {},
        "thermal vision": {},
        "enhanced vision": {},
        "infrared": {},
    })

    actionManager.registerAction('toggleShieldsHumanoid', "Toggle the suit's personal shields on or off.", {
        "type": "object",
        "properties": {}
    }, toggle_shields_humanoid, 'humanoid', permission='toggleShieldsHumanoid', cache_prefill={
        "suit shields": {},
        "personal shields": {},
        "toggle shields": {},
        "energy shield": {},
        "shield generator": {},
        "protective field": {},
    })

    actionManager.registerAction('clearAuthorityLevelHumanoid', "Clear the security access level held by the suit, including cloned authorization.", {
        "type": "object",
        "properties": {}
    }, clear_authority_level_humanoid, 'humanoid', permission='clearAuthorityLevelHumanoid', cache_prefill={
        "clear authority": {},
        "reset authority": {},
        "authority reset": {},
        "clear security access": {},
        "clear cloned authorization": {},
    })

    actionManager.registerAction('healthPackHumanoid', "Use a health pack or medkit to restore health while on foot.", {
        "type": "object",
        "properties": {}
    }, health_pack_humanoid, 'humanoid', permission='healthPackHumanoid', cache_prefill={
        "health pack": {},
        "medkit": {},
        "heal": {},
        "use medkit": {},
        "medical": {},
        "first aid": {},
    })

    actionManager.registerAction('batteryHumanoid', "Use an energy cell or battery to replenish suit power.", {
        "type": "object",
        "properties": {}
    }, battery_humanoid, 'humanoid', permission='batteryHumanoid', cache_prefill={
        "battery": {},
        "energy cell": {},
        "recharge": {},
        "power up": {},
        "restore power": {},
        "charge suit": {},
    })

    actionManager.registerAction('galaxyMapOpenOrCloseHumanoid', "Open or close the galaxy map or star map while on foot.", {
        "type": "object",
        "properties": {}
    }, galaxy_map_open_or_close_humanoid, 'humanoid', permission='galaxyMapOpenOrCloseHumanoid', cache_prefill={
        "galaxy map": {},
        "open galaxy map": {},
        "galmap": {},
        "navigation": {},
        "star map": {},
        "nav map": {},
        "show galaxy map": {},
    })

    actionManager.registerAction('systemMapOpenOrCloseHumanoid', "Open or close the local system map showing planets, moons, stations, and other bodies while on foot.", {
        "type": "object",
        "properties": {}
    }, system_map_open_humanoid, 'humanoid', permission='systemMapOpenOrCloseHumanoid', cache_prefill={
        "system map": {},
        "open system map": {},
        "close system map": {},
        "orrery": {},
        "local map": {},
        "sysmap": {},
        "show system map": {},
    })

    actionManager.registerAction('recallDismissShipHumanoid', "Recall your ship for pickup or dismiss it while on foot.", {
        "type": "object",
        "properties": {}
    }, recall_dismiss_ship_humanoid, 'humanoid', permission='recallDismissShipHumanoid', cache_prefill={
        "recall ship": {},
        "dismiss ship": {},
        "call ship": {},
        "send ship away": {},
        "summon ship": {},
        "ship pickup": {},
    })

    actionManager.registerAction('textMessage', "Send an in-game text chat message to local, system, wing, or squadron chat, or privately to a named Commander.", {
        "type": "object",
        "properties": {
            "message": {
                "type": "string",
                "description": "Message to send"
            },
            "channel": {
                "type": "string",
                "description": "Channel to send the message on.",
                "example": "commander",
                "enum": ['local', 'system', 'wing', 'squadron', 'commander']
            },
            "recipient": {
                "type": "string",
                "description": "Commander name to send message to. Only used if channel is commander.",
                "example": "RatherRude.TTV",
            },
        },
        "required": ["message", "channel"]
    }, send_message, 'global', permission='textMessage')

    register_web_actions(
        actionManager, eventManager,
        promptGenerator, agent_llm_model,
        embedding_model,
        agent_llm_max_tries
    )

    register_ui_actions(
        actionManager, eventManager
    )

    # Register once; live availability hides and blocks the tool when disabled or
    # locked, while keeping the saved layout available for display and transfer.
    register_genui_actions(
        actionManager, eventManager,
        promptGenerator, agent_llm_model,
        agent_llm_max_tries,
        is_enabled=genui_is_enabled or (lambda: overlay_show_hud),
    )

    if vision_model:
        actionManager.registerAction('getVisuals', "Inspect the Commander's current game view and answer a question about visible objects, text, or surroundings.", {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Describe what you are curious about in the description. Example: 'Count the number of pirates'"
                }
            },
            "required": ["query"]
        }, get_visuals, 'global', permission='getVisuals')
