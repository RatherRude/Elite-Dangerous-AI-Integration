from copy import deepcopy
from dataclasses import dataclass
from math import isfinite
from typing import Any, TYPE_CHECKING, cast

from .Config import (
    Character, CharacterTTSPostprocessingConfig, Config, getDefaultCharacter,
    map_character_tts_postprocessing, TTS_ENVIRONMENT_EFFECTS_IN_SRV,
    TTS_ENVIRONMENT_EFFECTS_ON_FOOT, TTS_ENVIRONMENT_EFFECTS_OVERHEATING,
)
from .PluginSettingDefinitions import hydrate_file_settings, resolve_voice_settings
from .Event import Event, GameEvent, ProjectedEvent, QuestEvent, StatusEvent
from .projections.loadout import VOICE_DAMAGE_THRESHOLD
from .Projections import get_state_dict, ProjectedStates

if TYPE_CHECKING:
    from .projections.quests import Quests
    from .PluginBase import PluginBase
    from .PluginManager import PluginManager


@dataclass(frozen=True)
class ResolvedCharacter:
    name: str | None
    profile: dict[str, Any]
    plugin_guid: str | None = None
    plugin_character_id: str | None = None

    @property
    def prompt(self) -> str:
        return self.profile.get('character') or ''

    @property
    def reactions(self) -> dict[str, str]:
        return self.profile.get('event_reactions', {}) if self.profile.get('event_reaction_enabled_var', True) else {}

    def reacts_to(self, event: Event, states: ProjectedStates) -> bool:
        if isinstance(event, QuestEvent):
            return (
                event.content.get('action') not in (
                    'set_actor_conversation', 'start_call', 'pause_call', 'resume_call', 'hang_up_call',
                )
                and self.reactions.get('quest') == 'on'
            )
        if not isinstance(event, (GameEvent, StatusEvent, ProjectedEvent)):
            return False
        data = event.status if isinstance(event, StatusEvent) else event.content
        key = data.get('event', '')
        if isinstance(event, ProjectedEvent) and key.startswith('ScanOrganic') and self.reactions.get('ScanOrganic') == 'on':
            return True
        if self.reactions.get(key) != 'on':
            return False
        if isinstance(event, GameEvent):
            if key == 'ScanOrganic':  # React to the enriched projection only.
                return False
            if key == 'ReceiveText':
                channel = data.get('Channel')
                if channel in ('local', 'starsystem', 'npc', 'squadron'):
                    return self.profile.get(f'react_to_text_{channel}_var', False)
            if key == 'ProspectedAsteroid':
                materials = [m['Name'] for m in data.get('Materials', [])]
                if data.get('MotherlodeMaterial'):
                    materials.append(data['MotherlodeMaterial'])
                return any(part.strip().casefold() in name.casefold()
                           for part in self.profile.get('react_to_material', '').split(',') for name in materials)
        if isinstance(event, StatusEvent) and key in ('InDanger', 'OutOfDanger'):
            status = get_state_dict(states, 'CurrentStatus')
            if not self.profile.get('react_to_danger_mining_var') and get_state_dict(states, 'ShipInfo').get('IsMiningShip') and get_state_dict(states, 'Location').get('PlanetaryRing'):
                return False
            if not self.profile.get('react_to_danger_onfoot_var') and (status.get('flags2') or {}).get('OnFoot'):
                return False
            if not self.profile.get('react_to_danger_supercruise_var') and (status.get('flags') or {}).get('Supercruise') and get_state_dict(states, 'NavInfo').get('NavRoute'):
                return False
        return True


@dataclass(frozen=True)
class PlaybackSettings:
    voice: str
    voice_settings: dict[str, Any]
    speed: float
    postprocessing_layers: list[CharacterTTSPostprocessingConfig]

    def kwargs(self) -> dict[str, Any]:
        return {
            'voice': self.voice, 'voice_settings': self.voice_settings, 'speed': self.speed,
            'postprocessing_layers': self.postprocessing_layers,
        }


class CharacterManager:
    """Resolve model crew and plugin speakers without sharing their namespaces."""

    def __init__(self, config: Config, plugin_manager: 'PluginManager | None' = None):
        self.config = config
        self.plugin_manager = plugin_manager
        self.quests: 'Quests | None' = None

    @staticmethod
    def _name(value: object) -> str | None:
        if not isinstance(value, str):
            return None
        return value.strip() or None

    @property
    def active_crew(self) -> tuple[ResolvedCharacter, ...]:
        regular = {
            index: ResolvedCharacter(self._name(profile.get('name')), profile)
            for index, profile in enumerate(self.config.get('characters') or [])
            if isinstance(profile, dict) and not profile.get('plugin_guid') and not profile.get('externally_voiced')
        }
        primary = self.config.get('active_character_index', 0)
        if type(primary) is not int or (primary != -1 and primary not in regular):
            primary = next(iter(regular), -1)
        if primary == -1:
            fallback = cast(dict[str, Any], getDefaultCharacter(self.config))
            leader = ResolvedCharacter(self._name(fallback.get('name')), fallback)
        else:
            leader = regular[primary]

        if not self.config.get('multicrew_enabled'):
            return (leader,)
        active = self.config.get('active_characters')
        crew = [leader]
        names = {crew[0].name.casefold()} if crew[0].name else set()
        for index in active if isinstance(active, list) else []:
            if type(index) is not int or index == primary or index not in regular:
                continue
            member = regular[index]
            if member.name and member.name.casefold() not in names:
                crew.append(member)
                names.add(member.name.casefold())
        return tuple(crew)

    @property
    def primary(self) -> ResolvedCharacter:
        return self.active_crew[0]

    @property
    def primary_profile(self) -> Character:
        return cast(Character, self.primary.profile)

    @property
    def active_prompts(self) -> tuple[tuple[str | None, str], ...]:
        return tuple((member.name, member.prompt) for member in self.active_crew)

    def quest_character(self, name: str | None, actor: dict[str, Any], context: str = '') -> ResolvedCharacter:
        profile = {k: v for k, v in actor.items() if k.startswith('tts_')}
        if not profile.get('tts_provider') or profile['tts_provider'] == self.config.get('tts_provider'):
            profile['tts_voice'] = actor.get('voice')
        for effect in ('helmet', 'srv', 'damage'):
            profile.setdefault(f'tts_environment_{effect}_effects_var', False)
        prompt = actor.get('prompt') or ''
        if context:
            prompt = f'{prompt.rstrip()} {context.lstrip()}'.strip()
        profile.update(character=prompt, avatar=actor.get('avatar_url'), color=actor.get('name_color'))
        return ResolvedCharacter(name, profile)

    def call_npcs(self, states: ProjectedStates | None = None) -> tuple[ResolvedCharacter, ...]:
        if self.quests is None:
            return ()
        names: set[str] = set()
        npcs = []
        for actor, context in self.quests.call_actors((states or {}).get('Quests')):
            name = self._name(actor.get('name')) or actor['id']
            if any(c in name for c in '[]\r\n'):
                name = actor['id']
            if name.casefold() in names:
                name = f"{name} ({actor['id']})"
            if name.casefold() not in names:
                names.add(name.casefold())
                npcs.append(self.quest_character(name, actor, context))
        return tuple(npcs)

    def is_in_active_call(self, states: ProjectedStates | None = None) -> bool:
        return bool(self.call_npcs(states))

    def conversation_npcs(self, states: ProjectedStates | None = None) -> tuple[ResolvedCharacter, ...]:
        if self.quests is None:
            return ()
        names = {(member.name or 'Primary').casefold() for member in self.active_crew}
        npcs = []
        for actor, context in self.quests.conversation_actors((states or {}).get('Quests')):
            name = self._name(actor.get('name')) or actor['id']
            if any(c in name for c in '[]\r\n'):
                name = actor['id']
            if name.casefold() in names:
                name = f"{name} ({actor['id']})"
            if name.casefold() not in names:
                names.add(name.casefold())
                npcs.append(self.quest_character(name, actor, context))
        return tuple(npcs)

    def event_settings(self) -> tuple[list[str], list[str]]:
        reactions = [member.reactions for member in self.active_crew]
        enabled = {key for prefs in reactions for key, value in prefs.items() if value == 'on'}
        hidden = {key for key in reactions[0] if all(prefs.get(key) == 'hidden' for prefs in reactions)}
        return sorted(enabled), sorted(hidden)

    def responders(self, event: Event, states: ProjectedStates) -> list[str]:
        return [member.name or 'Primary' for member in self.active_crew if member.reacts_to(event, states)]

    def resolve_model(self, name: str | None = None, states: ProjectedStates | None = None) -> ResolvedCharacter | None:
        """Only unnamed lines default to primary (or first caller in call mode); explicit labels must be active."""
        call = self.call_npcs(states)
        key = self._name(name)
        if call:
            if key:
                return next((npc for npc in call if npc.name and npc.name.casefold() == key.casefold()), None)
            return call[0]
        crew = self.active_crew
        if key:
            for member in crew:
                if (member.name or 'Primary').casefold() == key.casefold():
                    return member
            return next((npc for npc in self.conversation_npcs(states) if npc.name and npc.name.casefold() == key.casefold()), None)
        return crew[0]

    def resolve_plugin(self, plugin: 'PluginBase', character_id: str | None = None) -> ResolvedCharacter | None:
        if character_id is None:
            if isinstance(plugin.character_config, dict):
                return None
            profile = plugin.character or {}
        else:
            if character_id not in plugin.characters:
                return None
            profile = plugin.characters[character_id]
        name = self._name(profile.get('name')) or self._name(plugin.plugin_manifest.name)
        return ResolvedCharacter(name, profile, plugin_guid=plugin.plugin_manifest.guid,
                                 plugin_character_id=profile.get('plugin_character_id'))

    def playback(self, character: ResolvedCharacter, states: ProjectedStates | None = None, *,
                 use_profile_voice: bool = True) -> PlaybackSettings:
        profile = character.profile
        speed = 1.0
        try:
            configured_speed = float(profile.get('tts_speed', 1.0))
            if isfinite(configured_speed) and configured_speed > 0:
                speed = configured_speed
        except (TypeError, ValueError):
            pass

        voice_settings = self._voice_settings(profile) if use_profile_voice else {'voice': ''}
        voice = voice_settings.get('voice')
        return PlaybackSettings(
            voice if isinstance(voice, str) else '', voice_settings, speed,
            [map_character_tts_postprocessing(profile.get('tts_postprocessing')),
             *self._environment_layers(character, states or {})],
        )

    def _voice_settings(self, profile: dict[str, Any]) -> dict[str, Any]:
        provider_ref = self.config.get('tts_provider') or ''
        references = profile.get('tts_voice_settings')
        stored = references.get(provider_ref) if isinstance(references, dict) else None
        overrides = dict(stored) if isinstance(stored, dict) else {}
        legacy_voice = self._name(profile.get('tts_voice'))
        if legacy_voice and overrides.get('voice') is None:
            overrides['voice'] = legacy_voice
        parts = provider_ref.split(':', 2)
        if len(parts) == 3 and parts[0] == 'plugin':
            provider = self.plugin_manager.get_plugin_provider(parts[1], parts[2]) if self.plugin_manager else None
            grids = (provider or {}).get('voice_settings_config') or []
            overrides = resolve_voice_settings(
                grids,
                self.config.get('plugin_settings', {}).get(parts[1], {}), overrides,
            )
            overrides = hydrate_file_settings(grids, overrides, strict=False)
        return deepcopy({'voice': '', **overrides})

    def _environment_layers(self, character: ResolvedCharacter, states: ProjectedStates) -> list[CharacterTTSPostprocessingConfig]:
        status = get_state_dict(states, 'CurrentStatus')
        flags = status.get('flags')
        flags2 = status.get('flags2')
        flags = flags if isinstance(flags, dict) else {}
        flags2 = flags2 if isinstance(flags2, dict) else {}
        voice_health = get_state_dict(states, 'Loadout').get('VoiceHealth')
        default = character.plugin_guid is None
        profile = character.profile
        layers = []
        if profile.get('tts_environment_damage_effects_var', default):
            if flags.get('OverHeating'):
                layers.append(deepcopy(TTS_ENVIRONMENT_EFFECTS_OVERHEATING))
            elif isinstance(voice_health, (int, float)) and voice_health <= VOICE_DAMAGE_THRESHOLD:
                layers.append(self._get_scaled_damage_tts_postprocessing(float(voice_health)))
        if profile.get('tts_environment_srv_effects_var', default) and flags.get('InSRV'):
            layers.append(deepcopy(TTS_ENVIRONMENT_EFFECTS_IN_SRV))
        if profile.get('tts_environment_helmet_effects_var', default) and flags2.get('OnFoot'):
            layers.append(deepcopy(TTS_ENVIRONMENT_EFFECTS_ON_FOOT))
        return layers

    @staticmethod
    def _get_scaled_damage_tts_postprocessing(
        voice_health: float,
    ) -> CharacterTTSPostprocessingConfig:
        intensity = 1.0 - max(0.0, min(1.0, voice_health))
        scaled = deepcopy(TTS_ENVIRONMENT_EFFECTS_OVERHEATING)
        effects = scaled.get("effects", {})

        distortion = effects.get("distortion") if isinstance(effects, dict) else None
        if isinstance(distortion, dict) and distortion.get("enabled"):
            if isinstance(distortion.get("drive"), (int, float)):
                distortion["drive"] = float(distortion["drive"]) * intensity
            if isinstance(distortion.get("mix"), (int, float)):
                distortion["mix"] = min(1.0, float(distortion["mix"]) * intensity)
            if isinstance(distortion.get("clip"), (int, float)) and float(distortion["clip"]) > 0.0:
                distortion["clip"] = max(0.05, float(distortion["clip"]) / intensity)

        glitch = effects.get("glitch") if isinstance(effects, dict) else None
        if isinstance(glitch, dict) and glitch.get("enabled"):
            if isinstance(glitch.get("probability"), (int, float)):
                glitch["probability"] = min(1.0, float(glitch["probability"]) * intensity)
            if isinstance(glitch.get("repeat_min"), (int, float)):
                glitch["repeat_min"] = max(1, int(round(float(glitch["repeat_min"]) * intensity)))
            if isinstance(glitch.get("repeat_max"), (int, float)):
                glitch["repeat_max"] = max(1, int(round(float(glitch["repeat_max"]) * intensity)))
            if isinstance(glitch.get("min_seconds"), (int, float)):
                glitch["min_seconds"] = float(glitch["min_seconds"]) * intensity
            if isinstance(glitch.get("max_seconds"), (int, float)):
                glitch["max_seconds"] = float(glitch["max_seconds"]) * intensity
            if isinstance(glitch.get("detune_base"), (int, float)):
                glitch["detune_base"] = float(glitch["detune_base"]) * intensity
            if isinstance(glitch.get("detune_peak"), (int, float)):
                glitch["detune_peak"] = float(glitch["detune_peak"]) * intensity

            repeat_min = glitch.get("repeat_min")
            repeat_max = glitch.get("repeat_max")
            if isinstance(repeat_min, int) and isinstance(repeat_max, int) and repeat_max < repeat_min:
                glitch["repeat_max"] = repeat_min

            min_seconds = glitch.get("min_seconds")
            max_seconds = glitch.get("max_seconds")
            if isinstance(min_seconds, (int, float)) and isinstance(max_seconds, (int, float)) and max_seconds < min_seconds:
                glitch["max_seconds"] = min_seconds

        return scaled
