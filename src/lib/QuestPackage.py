"""Portable quest definitions and their referenced media. Never extract archive paths."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZipFile, ZIP_DEFLATED

import yaml

from .Config import get_cn_appdata_path
from .QuestCatalogManager import DATA, actions, quest_audio_path, validate_catalog

MAX_SIZE = 128 * 1024 * 1024
IMAGES = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg', '.avif'}


def export_package(path: Path, catalog: dict, selected: list[str]) -> int:
    validate_catalog(catalog)
    quests = {q['id']: q for q in catalog['quests']}
    pending = list(selected)
    included = {}
    actors = set()
    media = {}
    while pending:
        key = pending.pop()
        if key in included:
            continue
        included[key] = quests[key]
        for action in actions(quests[key]):
            if 'quest_id' in action:
                pending.append(action['quest_id'])
            if action.get('actor_id'):
                actors.add(action['actor_id'])
            for actor_id in action.get('actor_ids') or ():
                actors.add(actor_id)
            if 'file_name' in action:
                name = action['file_name']
                media['audio/' + name] = quest_audio_path(name)
    if not included:
        raise ValueError('Select at least one quest.')
    cast = [dict(a) for a in catalog.get('actors', []) if a['id'] in actors]
    for actor in cast:
        if actor['avatar_url']:
            source = Path(actor['avatar_url'])
            if source.parent == Path('assets/quests'):
                source = DATA / source
            if source.suffix.lower() not in IMAGES or not source.is_file():
                raise ValueError(f"Select a local avatar for {actor['name']} before exporting.")
            actor['avatar_url'] = 'avatars/' + actor['id'] + source.suffix.lower()
            media[actor['avatar_url']] = source
    package = {'version': catalog['version'], 'actors': cast, 'quests': list(included.values())}
    data = yaml.safe_dump(package, allow_unicode=True, sort_keys=False).encode()
    if len(data) > 2**21 or len(data) + sum(p.stat().st_size for p in media.values()) > MAX_SIZE:
        raise ValueError('Quest package exceeds size limit.')
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        staging = Path(temp.name)
    try:
        with ZipFile(staging, 'w', ZIP_DEFLATED) as archive:
            archive.writestr('quests.yaml', data)
            for name, source in media.items():
                archive.write(source, name)
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)
    return len(included)


def import_package(path: Path, catalog: dict) -> dict:
    result = deepcopy(catalog)
    root = Path(get_cn_appdata_path()) / 'quests'
    files = {}
    with ZipFile(path) as archive:
        if (archive.getinfo('quests.yaml').file_size > 2**21 or
                sum(entry.file_size for entry in archive.infolist()) > MAX_SIZE):
            raise ValueError('Quest package exceeds size limit.')
        raw = archive.read('quests.yaml')
        if any(isinstance(t, yaml.tokens.AliasToken) for t in yaml.scan(raw)):
            raise ValueError('YAML aliases are not supported in quest packages.')
        package = yaml.safe_load(raw)
        validate_catalog(package)
        if not package['quests']:
            raise ValueError('No quests in package.')

        def asset(folder, name):
            suffix = Path(name).suffix.lower()
            if not name or any(c in name for c in '/\\:') or (folder == 'avatars' and suffix not in IMAGES):
                raise ValueError('Invalid quest asset name.')
            content = archive.read(f'{folder}/{name}')
            target = root / folder / (sha256(content).hexdigest() + suffix)
            files[target] = content
            return target

        # Map IDs before following references so cycles and fallback actions work too.
        mapping = {}
        for group in ('actors', 'quests'):
            used = {item['id'] for item in result.setdefault(group, [])}
            mapping[group] = {}
            for item in package.get(group, []):
                old = item['id']
                n = 1
                while item['id'] in used:
                    n += 1
                    item['id'] = f'{old}_{n}'
                mapping[group][old] = item['id']
                used.add(item['id'])
                result[group].append(item)
        for actor in package.get('actors', []):
            if actor['avatar_url']:
                actor['avatar_url'] = str(asset('avatars', actor['avatar_url'].removeprefix('avatars/')))
        for quest in package['quests']:
            for action in actions(quest):
                if action.get('actor_id'):
                    action['actor_id'] = mapping['actors'][action['actor_id']]
                if action.get('actor_ids'):
                    action['actor_ids'] = [mapping['actors'][actor_id] for actor_id in action['actor_ids']]
                if 'quest_id' in action:
                    action['quest_id'] = mapping['quests'][action['quest_id']]
                if 'file_name' in action:
                    action['file_name'] = asset('audio', action['file_name']).name
    validate_catalog(result)
    for target, content in files.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            target.write_bytes(content)
    return result
