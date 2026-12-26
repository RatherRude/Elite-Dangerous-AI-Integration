import json
from pathlib import Path
from typing import Any, Callable

import yaml
from jsonschema import Draft202012Validator

from .Config import get_cn_appdata_path
from .Database import QuestDatabase, QuestState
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
            if 'file_name' in action and not quest_audio_path(action['file_name']):
                raise ValueError('Expected an MP3 or WAV filename.')


class QuestCatalogManager:
    def __init__(self, reload_callback: Callable[[], None] | None = None, db: QuestDatabase | None = None):
        self.reload_callback = reload_callback
        self.db = db
        self.path = Path(get_cn_appdata_path()) / 'quests' / 'quests.yaml'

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

    def save_catalog(self, catalog, removed_ids=(), activation: dict[str, bool] | None = None):
        validate_catalog(catalog)
        current = self.get_catalog()
        if 'error' in current:
            raise ValueError(current['error'])
        changes = {}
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
        # A missing definition alone is not consent to erase a save.
        ids = {q['id'] for q in catalog['quests']}
        removed = set(removed_ids) - ids
        if removed or activation:
            db = self.db or QuestDatabase()
            for quest_id in removed:
                db.delete(quest_id)
            if activation:
                db.apply_changes([(key, None, active) for key, active in activation.items()
                                  if key in ids and isinstance(active, bool)])
        if self.reload_callback:
            self.reload_callback()

    def active_quests(self, states: list[QuestState], *, include_unknown: bool = False) -> list[dict[str, Any]]:
        active = [state for state in states if state["active"]]
        if not active:
            return []
        catalog = self.get_catalog().get("catalog", {})
        definitions = {
            quest["id"]: quest for quest in catalog.get("quests", [])
            if isinstance(quest, dict) and isinstance(quest.get("id"), str)
        }
        quests = []
        for state in active:
            quest_id, stage_id = state["quest_id"], state["stage_id"]
            quest = definitions.get(quest_id, {})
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
