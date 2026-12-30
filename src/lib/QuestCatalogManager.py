import json
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator

from .Config import get_cn_appdata_path
from .EventManager import EventManager
from .projections.quests import Quests, QuestsState
from .Logger import log

DATA = Path(__file__).resolve().parent.parent / 'data'
SCHEMA = Draft202012Validator(json.loads((DATA / 'quests.schema.json').read_text(encoding='utf-8')))


def quest_audio_path(name: str) -> Path | None:
    if any(c in name for c in '/\\:') or Path(name).suffix.lower() not in ('.mp3', '.wav'):
        return None
    local = Path(get_cn_appdata_path()) / 'quests' / 'audio' / name
    return local if local.is_file() else DATA / 'audio' / name


def actions(quest):
    for stage in [*quest['stages'], quest.get('fallback_stage', {})]:
        for step in stage.get('plan', []):
            yield from step['actions']


def validate_catalog(catalog):
    error = next(SCHEMA.iter_errors(catalog), None)
    if error:
        raise ValueError(f'{error.json_path}: {error.message[:300]}')
    quests = catalog['quests']
    actors = catalog.get('actors', [])
    quest_ids = {q['id'] for q in quests}
    actor_ids = {a['id'] for a in actors}
    if len(quest_ids) != len(quests) or len(actor_ids) != len(actors):
        raise ValueError('Quest and actor IDs must be unique within their lists.')
    for quest in quests:
        stages = {s['id'] for s in quest['stages']}
        if len(stages) != len(quest['stages']) or '__fallback__' in stages:
            raise ValueError(f"{quest['id']}: duplicate or reserved stage ID.")
        if 'initial_stage_id' in quest and quest['initial_stage_id'] not in stages:
            raise ValueError(f"{quest['id']}: unknown initial stage.")
        for action in actions(quest):
            for key, ids in [('actor_id', actor_ids), ('quest_id', quest_ids), ('target_stage_id', stages)]:
                if action.get(key) is not None and action[key] not in ids:
                    raise ValueError(f"{quest['id']}: unknown {key} {action[key]}.")
            for actor_id in action.get('actor_ids') or ():
                if actor_id not in actor_ids:
                    raise ValueError(f"{quest['id']}: unknown actor_id {actor_id}.")
            if 'file_name' in action and not quest_audio_path(action['file_name']):
                raise ValueError('Expected an MP3 or WAV filename.')


class QuestCatalogManager:
    def __init__(self, events: EventManager | None = None):
        self.path = Path(get_cn_appdata_path()) / 'quests' / 'quests.yaml'
        self.events = events
        self.quests = Quests()
        if events is not None:
            events.register_projection(self.quests)
            result = self.get_catalog()
            if 'catalog' in result:
                self.sync(result['catalog'], disabled=result['local'].get('disabled_quests', []))

    def sync(self, catalog, removed_ids=(), activation=None, *, reset=False, disabled=None):
        if self.events is None:
            return
        with self.events.processing_lock:
            if disabled is not None:
                self.quests.disabled = set(disabled)
            self.quests.definitions = {q['id']: q for q in catalog['quests']}
            self.quests.actors = {a['id']: a for a in catalog.get('actors', [])}
            self.quests.refresh_call_participants()
            progress = self.quests.state.progress
            changes = [{'action': 'reset'}] if reset else []
            for key in set(removed_ids) - self.quests.definitions.keys():
                if key in progress:
                    changes.append(dict(action='remove', quest_id=key))
            for key, quest in self.quests.definitions.items():
                active = (activation or {}).get(key)
                if reset or key not in progress:
                    changes.append(dict(action='initialize', quest_id=key,
                                        stage_id=quest.get('initial_stage_id') or quest['stages'][0]['id'],
                                        active=active if isinstance(active, bool) else quest.get('active', False)))
                elif key not in self.quests.disabled and isinstance(active, bool) and active != progress[key].active:
                    changes.append(dict(action='set_active', quest_id=key, quest_title=quest['title'], active=active))
            if changes:
                for change in changes:
                    self.events.add_quest_event(dict(event='QuestEvent', **change))
                self.events.process()

    def get_catalog(self) -> dict[str, Any]:
        try:
            defaults = yaml.safe_load((DATA / 'quests.yaml').read_text(encoding='utf-8'))
            local = yaml.safe_load(self.path.read_text(encoding='utf-8')) if self.path.exists() else {}
            catalog = {'version': defaults['version']}
            for key in ('actors', 'quests'):
                removed = set(local.get('removed_' + key, []))
                entries = {item['id']: item for item in defaults.get(key, []) if item['id'] not in removed}
                entries.update((item['id'], item) for item in local.get(key, []))
                catalog[key] = list(entries.values())
            for actor in catalog['actors']:
                actor.setdefault('prompt', '')
                actor.setdefault('name_color', '#2196F3')
            validate_catalog(catalog)
            return {'catalog': catalog, 'path': str(self.path), 'defaults': defaults, 'local': local}
        except Exception as e:
            log('error', f'Cannot load quests: {e}')
            return {'error': str(e), 'path': str(self.path)}

    def save_catalog(self, catalog, removed_ids=(), activation: dict[str, bool] | None = None, disabled=None):
        validate_catalog(catalog)
        current = self.get_catalog()
        if 'error' in current:
            raise ValueError(current['error'])
        if disabled is None:
            disabled = current['local'].get('disabled_quests', [])
        ids = {quest['id'] for quest in catalog['quests']}
        changes = {'disabled_quests': sorted(set(disabled) & ids)}
        for key in ('actors', 'quests'):
            defaults = {item['id']: item for item in current['defaults'].get(key, [])}
            items = catalog.get(key, [])
            changes[key] = [item for item in items if defaults.get(item['id']) != item]
            hidden = set(current['local'].get('removed_' + key, [])) | defaults.keys()
            changes['removed_' + key] = sorted(hidden - {item['id'] for item in items})
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix('.tmp')
        temp.write_text(yaml.safe_dump(changes, sort_keys=False, allow_unicode=True), encoding='utf-8')
        temp.replace(self.path)
        self.sync(catalog, removed_ids, activation, disabled=changes['disabled_quests'])

    def active_quests(self, state: QuestsState | None = None, *, include_unknown: bool = False) -> list[dict[str, Any]]:
        quests = []
        for quest_id, saved in (state or self.quests.state).progress.items():
            if not saved.active or quest_id in self.quests.disabled:
                continue
            stage_id = saved.stage_id
            quest = self.quests.definitions.get(quest_id, {})
            if not quest and not include_unknown:
                continue
            stage = next((s for s in quest.get("stages", []) if isinstance(s, dict) and s.get("id") == stage_id), {})
            quests.append({
                "id": quest_id,
                "title": quest.get("title", quest_id),
                "description": quest.get("description"),
                "stage_id": stage_id,
                "stage_title": stage.get("description", stage_id),
                "instructions": stage.get("instructions"),
            })
        return quests
