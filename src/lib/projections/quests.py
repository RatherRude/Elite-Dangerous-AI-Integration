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


class CallParticipant(BaseModel):
    id: str
    name: str
    name_color: str = '#2196F3'
    avatar_url: str = ''


class ActiveCall(BaseModel):
    quest_id: str | None = None
    actor_ids: list[str] = Field(default_factory=list)
    participants: list[CallParticipant] = Field(default_factory=list)
    context: str = ''
    paused: bool = False


class QuestsState(BaseModel):
    progress: dict[str, QuestProgress] = Field(default_factory=dict)
    active_call: ActiveCall | None = None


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

    def _build_participants(self, actor_ids: list[str], raw_participants: Any = None) -> list[CallParticipant]:
        fallback: dict[str, dict[str, Any]] = {}
        if isinstance(raw_participants, list):
            for entry in raw_participants:
                if isinstance(entry, dict) and isinstance(entry.get('id'), str):
                    fallback[entry['id']] = entry
        participants: list[CallParticipant] = []
        for actor_id in actor_ids:
            actor = self.actors.get(actor_id) or fallback.get(actor_id)
            if not isinstance(actor, dict):
                continue
            participants.append(CallParticipant(
                id=actor_id,
                name=str(actor.get('name') or actor_id),
                name_color=str(actor.get('name_color') or '#2196F3'),
                avatar_url=str(actor.get('avatar_url') or ''),
            ))
        return participants

    def refresh_call_participants(self) -> None:
        call = self.state.active_call
        if call is None:
            return
        if call.quest_id and call.quest_id in self.disabled:
            self.state.active_call = None
            return
        if self.actors:
            valid_ids = [actor_id for actor_id in call.actor_ids if actor_id in self.actors]
            if not valid_ids:
                self.state.active_call = None
                return
            call.actor_ids = valid_ids
            call.participants = self._build_participants(valid_ids)

    def apply(self, content):
        progress = self.state.progress
        action = content.get('action')
        key = content.get('quest_id')
        if action == 'reset':
            progress.clear()
            self.state.active_call = None
        elif action == 'remove':
            progress.pop(key, None)
            if self.state.active_call is not None and self.state.active_call.quest_id == key:
                self.state.active_call = None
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
        elif action == 'start_call':
            raw_ids = content.get('actor_ids')
            actor_ids = list(dict.fromkeys(
                actor_id for actor_id in (raw_ids if isinstance(raw_ids, list) else [])
                if isinstance(actor_id, str) and actor_id
            ))
            if actor_ids:
                self.state.active_call = ActiveCall(
                    quest_id=key if isinstance(key, str) else None,
                    actor_ids=actor_ids,
                    participants=self._build_participants(actor_ids, content.get('participants')),
                    context=str(content.get('context') or ''),
                    paused=False,
                )
        elif action == 'pause_call':
            if self.state.active_call is not None:
                self.state.active_call.paused = True
        elif action == 'resume_call':
            if self.state.active_call is not None:
                self.state.active_call.paused = False
        elif action == 'hang_up_call':
            self.state.active_call = None

    def _resolve_state(self, state: QuestsState | dict[str, Any] | None = None) -> QuestsState:
        if state is None:
            return self.state
        if isinstance(state, dict):
            return QuestsState.model_validate(state)
        return state

    def effective_call(self, state: QuestsState | dict[str, Any] | None = None) -> ActiveCall | None:
        call = self._resolve_state(state).active_call
        if call is None:
            return None
        if call.quest_id and call.quest_id in self.disabled:
            return None
        if not call.actor_ids:
            return None
        return call

    def has_call(self, state: QuestsState | dict[str, Any] | None = None) -> bool:
        return self.effective_call(state) is not None

    def is_call_active(self, state: QuestsState | dict[str, Any] | None = None) -> bool:
        call = self.effective_call(state)
        return call is not None and not call.paused

    def is_call_paused(self, state: QuestsState | dict[str, Any] | None = None) -> bool:
        call = self.effective_call(state)
        return call is not None and call.paused

    def call_actors(self, state: QuestsState | dict[str, Any] | None = None):
        call = self.effective_call(state)
        if call is None or call.paused:
            return
        for actor_id in call.actor_ids:
            if actor_id in self.actors:
                yield self.actors[actor_id], call.context

    def conversation_actors(self, state: QuestsState | None = None):
        contexts: dict[str, list[str]] = {}
        for key, saved in self._resolve_state(state).progress.items():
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
                        elif kind == 'start_call':
                            actor_ids = list(dict.fromkeys(action.get('actor_ids') or []))
                            content.update(
                                quest_id=key,
                                quest_title=quest['title'],
                                actor_ids=actor_ids,
                                participants=[p.model_dump() for p in self._build_participants(actor_ids)],
                            )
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
