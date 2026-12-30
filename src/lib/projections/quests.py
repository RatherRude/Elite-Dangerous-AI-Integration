from math import asin, cos, hypot, inf, radians, remainder, sin, sqrt
from typing import Any

from pydantic import BaseModel, Field

from ..Event import Event, GameEvent, QuestEvent, StatusEvent
from ..EventManager import Projection
from ..Logger import log


class QuestProgress(BaseModel):
    stage_id: str
    active: bool
    conversations: dict[str, str] = Field(default_factory=dict)


class QuestsState(BaseModel):
    progress: dict[str, QuestProgress] = Field(default_factory=dict)


def within_surface_range(status, target) -> bool:
    latitude = status.get('Latitude')
    longitude = status.get('Longitude')
    planet_radius = status.get('PlanetRadius')
    if not (
        type(latitude) in (int, float) and -90 <= latitude <= 90
        and type(longitude) in (int, float) and -180 <= longitude <= 180
        and type(planet_radius) in (int, float) and 0 < planet_radius < inf
    ):
        return False

    radius = target['radius_m']
    if not 0 < radius < inf:
        return False
    dlat = radians(target['latitude'] - latitude)
    dlon = radians(remainder(target['longitude'] - longitude, 360))
    haversine = sin(dlat / 2) ** 2 + cos(radians(latitude)) * cos(radians(target['latitude'])) * sin(dlon / 2) ** 2
    distance = 2 * asin(sqrt(min(haversine, 1))) * planet_radius
    if 'altitude_m' in target:
        altitude = status.get('Altitude')
        if type(altitude) not in (int, float) or not abs(altitude) < inf:
            return False
        distance = hypot(distance, altitude - target['altitude_m'])
    return distance <= radius


def matches(data, condition, *, is_status=False) -> bool:
    if condition.get('operator') == 'within_surface_range':
        return is_status and data.get('event') == 'Status' and within_surface_range(data, condition['value'])
    for part in condition['path'].removeprefix('event.').split('.'):
        if isinstance(data, dict):
            data = data.get(part)
        elif isinstance(data, list) and part.isdecimal():
            try:
                data = data[int(part)]
            except (IndexError, ValueError):
                return False
        else:
            return False
    expected = condition['value']
    if data is None:
        return False
    if isinstance(data, (int, float)) or isinstance(expected, (int, float)):
        try:
            return float(data) == float(expected)
        except (TypeError, ValueError, OverflowError):
            return False
    return data == expected


class Quests(Projection[QuestsState]):
    def __init__(self):
        super().__init__()
        self.definitions: dict[str, dict[str, Any]] = {}
        self.actors: dict[str, dict[str, Any]] = {}
        self.disabled: set[str] = set()

    def apply(self, content):
        progress = self.state.progress
        action = content.get('action')
        key = content.get('quest_id')
        if action == 'reset':
            progress.clear()
        elif action == 'remove':
            progress.pop(key, None)
        elif action == 'initialize':
            progress[key] = QuestProgress(stage_id=content['stage_id'], active=content.get('active', True))
        elif action == 'advance_stage':
            if key in progress:
                progress[key].stage_id = content['stage_id']
            else:
                progress[key] = QuestProgress(stage_id=content['stage_id'], active=True)
        elif action == 'set_active' and key in progress:
            progress[key].active = content['active']
        elif action == 'set_actor_conversation' and key in progress:
            speakers = progress[key].conversations
            if content['active']:
                speakers[content['actor_id']] = content.get('context', '')
            else:
                speakers.pop(content['actor_id'], None)

    def conversation_actors(self, state: QuestsState | None = None):
        contexts: dict[str, list[str]] = {}
        for key, saved in (state or self.state).progress.items():
            if not saved.active or key in self.disabled or key not in self.definitions:
                continue
            for actor_id, context in saved.conversations.items():
                lines = contexts.setdefault(actor_id, [])
                if context and context not in lines:
                    lines.append(context)
        for actor_id, lines in contexts.items():
            if actor_id in self.actors:
                yield self.actors[actor_id], '\n'.join(lines)

    def process(self, event: Event) -> list[QuestEvent] | None:
        if isinstance(event, QuestEvent):
            self.apply(event.content)
            return
        if isinstance(event, GameEvent) and not event.historic:
            data = event.content
        elif isinstance(event, StatusEvent):
            data = event.status
        else:
            return
        is_status = isinstance(event, StatusEvent)
        emitted = []
        # Snapshot active stages before evaluating this input so a chain starts on the next input.
        for key, state in list(self.state.progress.items()):
            quest = self.definitions.get(key)
            if not state.active or not quest or key in self.disabled:
                continue
            stage = next((s for s in quest['stages'] if s['id'] == state.stage_id), None)
            if not stage:
                continue
            for source in (stage, quest.get('fallback_stage', {})):
                for step in source.get('plan', []):
                    if not all(matches(data, c, is_status=is_status) for c in step['conditions']):
                        continue
                    for action in step['actions']:
                        kind = action['action']
                        if kind == 'log':
                            log('debug', action['message'])
                            continue
                        content = dict(event='QuestEvent', **action)
                        if kind == 'advance_stage':
                            target = next(s for s in quest['stages'] if s['id'] == action['target_stage_id'])
                            content.update(quest_id=key, quest_title=quest['title'], stage_id=target['id'],
                                           stage_name=target['id'], stage_description=target['description'],
                                           stage_instructions=target['instructions'])
                        elif kind == 'set_actor_conversation':
                            content['quest_id'] = key
                        elif kind == 'set_active':
                            if action['quest_id'] in self.disabled:
                                continue
                            content.update(quest_title=self.definitions[action['quest_id']]['title'], active=action.get('active', True))
                        else:
                            actor = self.actors.get(action.get('actor_id'), {})
                            content.update(actor_name=actor.get('name'), actor_name_color=actor.get('name_color'),
                                           avatar_url=actor.get('avatar_url'), prompt=actor.get('prompt'),
                                           voice=actor.get('voice'))
                            if kind == 'npc_message':
                                content.update({k: v for k, v in actor.items() if k.startswith('tts_')})
                        emitted.append(QuestEvent(content=content))
        for decision in emitted:
            self.apply(decision.content)
        return emitted
