from pathlib import Path
import sys
from zipfile import ZipFile

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from lib.DatabaseWorker import DatabaseWorker
from lib.EventManager import EventManager
from lib.Event import GameEvent, QuestEvent
from lib.QuestCatalogManager import DATA, QuestCatalogManager, actions, validate_catalog
from lib.QuestPackage import export_package, import_package
from lib.projections.quests import matches


@pytest.fixture
def story(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    actor = dict(id='pilot', name='Pilot', voice='sky', tts_provider='demo', tts_speed=1.2,
                 tts_voice_settings={'plugin:demo:tts': {'voice': 'pilot', 'style': 'calm'}},
                 tts_postprocessing={'volume': 0.75, 'effects': {'lowpass': {'enabled': True, 'cutoff': 5000}}},
                 tts_environment_srv_effects_var=True,
                 avatar_url=str(tmp_path / 'pilot.png'), name_color='#123456', prompt='Hello')
    (tmp_path / 'pilot.png').write_bytes(b'portrait')
    audio = tmp_path / 'quests' / 'audio'
    audio.mkdir(parents=True)
    (audio / 'intro.wav').write_bytes(b'clip')
    start = dict(id='start', description='Start', instructions='Fly', plan=[dict(
        conditions=[dict(source='event', path='event', operator='equals', value='Docked')],
        actions=[dict(action='npc_message', actor_id='pilot', transcription='Welcome'),
                 dict(action='advance_stage', target_stage_id='end'),
                 dict(action='set_active', quest_id='next')])])
    end = dict(id='end', description='End', instructions='Done')
    fallback = dict(description='Fallback', instructions='', plan=[dict(conditions=[], actions=[
        dict(action='play_sound', file_name='intro.wav', actor_id='pilot', transcription='Hi'),
        dict(action='set_active', quest_id='first')])])
    return dict(version='1', actors=[actor], quests=[
        dict(id='first', title='First', description='', active=True, stages=[start, end]),
        dict(id='next', title='Next', description='', stages=[dict(end)], fallback_stage=fallback)])


@pytest.mark.parametrize('site', [
    {'Name': 'Ancient Ruins'},
    {'Name_Localised': 'Guardian Structure'},
])
def test_break_of_dawn_guardian_sites(site, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    manager = QuestCatalogManager()
    quests = manager.quests
    intro = 'ancient_orb_pilgrimage_intro'
    sequel = 'ancient_orb_pilgrimage'
    for quest in manager.get_catalog()['catalog']['quests']:
        key = quest['id']
        quests.definitions[key] = quest
        quests.process(QuestEvent(content=dict(action='initialize', quest_id=key,
                                               stage_id=quest['initial_stage_id'], active=key == intro)))

    def send(event, **fields):
        quests.process(GameEvent(content=dict(event=event, **fields), historic=False))
        return quests.state.progress[intro].stage_id

    assert send('Music') == 'follow_signal'
    assert send('FSDJump', SystemAllegiance='Guardian') == 'find_ruins'
    assert send('ApproachSettlement', Name='Other') == 'find_ruins'
    assert send('ApproachSettlement', **site) == 'near_ruins'
    assert send('Touchdown') == 'landed'
    assert send('LaunchSRV') == 'collect_orb'
    assert send('CollectCargo', Type='AncientRelic') == 'collect_orb'
    assert send('Liftoff') == 'near_ruins'
    send('Touchdown')
    send('LaunchSRV')
    send('CollectCargo', Type='ancientorb')
    assert not quests.state.progress[intro].active
    assert quests.state.progress[sequel].active


def test_chain_survives_restart_after_summarizing_without_replaying_dialogue(story, tmp_path):
    path = str(tmp_path / 'progress.db')
    story['quests'][0]['stages'][0]['plan'][0]['actions'].insert(0, dict(
        action='set_actor_conversation', actor_id='pilot', active=True, context='Just docked.'))
    story['quests'][1]['fallback_stage']['plan'][0]['conditions'] = [dict(source='event', path='event', operator='equals', value='Docked')]
    QuestCatalogManager().save_catalog(story)
    worker = DatabaseWorker(path)
    try:
        events = EventManager([], start_timer=False, storage=worker)
        catalog = QuestCatalogManager(events)
        decisions = []
        events.register_sideeffect(lambda event, states: decisions.append(event.content) if isinstance(event, QuestEvent) else None)
        events.add_game_event({'event': 'Docked', 'id': '1'})
        events.add_game_event({'event': 'Docked', 'id': '2'})
        events.process()
        assert [d['action'] for d in decisions] == ['set_actor_conversation', 'npc_message', 'advance_stage', 'set_active', 'play_sound', 'set_active']
        assert decisions[1]['tts_speed'] == 1.2
        assert decisions[1]['tts_voice_settings'] == story['actors'][0]['tts_voice_settings']
        assert decisions[1]['tts_postprocessing'] == story['actors'][0]['tts_postprocessing']
        catalog.save_catalog(story, activation={'first': False})
        assert decisions[-1]['action'] == 'set_active' and not decisions[-1]['active']
        decisions.clear()
        for i in range(110):
            events.add_game_event({'event': 'Music', 'id': str(i)})
        events.process()
        events.short_term_memory.memorize_before(events.processed[-1].processed_at)
    finally:
        worker.close()
    worker = DatabaseWorker(path)
    try:
        events = EventManager([], start_timer=False, storage=worker)
        events.register_sideeffect(lambda *args: decisions.append('unexpected'))
        catalog = QuestCatalogManager(events)
        progress = catalog.quests.state.progress
        assert progress['first'].stage_id == 'end' and not progress['first'].active
        assert progress['next'].active and not decisions
        assert not list(catalog.quests.conversation_actors())
        catalog.save_catalog(story, activation={'first': True})
        assert list(catalog.quests.conversation_actors()) == [(story['actors'][0], 'Just docked.')]
        empty = dict(version='1', quests=[])
        catalog.save_catalog(empty, ['first'])
        assert set(progress) == {'next'}
        catalog.sync(story, reset=True)
        assert progress['first'].stage_id == 'start' and not progress['next'].active
        assert not list(catalog.quests.conversation_actors())
    finally:
        worker.close()


def test_disable_is_local_and_blocks_triggers_and_chains(story, tmp_path):
    manager = QuestCatalogManager()
    defaults = manager.get_catalog()['catalog']
    key = defaults['quests'][0]['id']
    manager.save_catalog(defaults, disabled=[key])
    local = yaml.safe_load(manager.path.read_text(encoding='utf-8'))
    assert local['quests'] == [] and local['disabled_quests'] == [key]
    manager.save_catalog(story, disabled=['first', 'next'])
    worker = DatabaseWorker(str(tmp_path / 'progress.db'))
    try:
        events = EventManager([], start_timer=False, storage=worker)
        manager = QuestCatalogManager(events)
        progress = manager.quests.state.progress
        events.add_game_event({'event': 'Docked'})
        events.process()
        assert manager.active_quests() == []
        assert progress['first'].active and progress['first'].stage_id == 'start'
        manager.save_catalog(story, disabled=['next'])
        events.add_game_event({'event': 'Docked'})
        events.process()
        assert progress['first'].stage_id == 'end' and not progress['next'].active
        manager.save_catalog(story, disabled=['first'])
        manager.save_catalog(story, disabled=[])
        assert manager.active_quests()[0]['stage_id'] == 'end'
    finally:
        worker.close()


def test_package_roundtrip_cycle_collision_and_media(story, tmp_path):
    story['quests'][0]['stages'][0]['plan'][0]['actions'][0] = dict(
        action='set_actor_conversation', actor_id='pilot', active=True, context='New arrival')
    path = tmp_path / 'story.edquest'
    assert export_package(path, story, ['first']) == 2
    with ZipFile(path) as archive:
        assert set(archive.namelist()) == {'quests.yaml', 'avatars/pilot.png', 'audio/intro.wav'}
        assert str(tmp_path).encode() not in archive.read('quests.yaml')
    result = import_package(path, story)
    assert len(story['quests']) == 2
    first, second = result['quests'][2:]
    assert list(actions(first))[-1]['quest_id'] == second['id'] == 'next_2'
    assert list(actions(first))[0]['context'] == 'New arrival'
    assert list(actions(second))[-1]['quest_id'] == first['id'] == 'first_2'
    actor = result['actors'][-1]
    assert actor['id'] == list(actions(first))[0]['actor_id'] == list(actions(second))[0]['actor_id'] == 'pilot_2'
    assert actor['voice'] == 'sky' and actor['tts_provider'] == 'demo' and actor['tts_speed'] == 1.2
    assert actor['tts_voice_settings'] == story['actors'][0]['tts_voice_settings']
    assert actor['tts_postprocessing'] == story['actors'][0]['tts_postprocessing']
    assert actor['tts_environment_srv_effects_var'] is True
    portrait = Path(actor['avatar_url'])
    assert portrait.parent == tmp_path / 'quests' / 'avatars' and portrait.read_bytes() == b'portrait'
    assert (tmp_path / 'quests' / 'audio' / list(actions(second))[0]['file_name']).read_bytes() == b'clip'
    QuestCatalogManager().save_catalog(result)
    assert QuestCatalogManager().get_catalog()['catalog']['quests'] == result['quests']


def test_condition_can_read_a_journal_list_item():
    condition = dict(path='MicroResources.0.Name', value='memorychip')
    assert matches({'MicroResources': [{'Name': 'memorychip'}]}, condition)
    assert not matches({'MicroResources': []}, condition)


def test_unknown_avatar_is_bundled_and_travels_with_quest(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    catalog = QuestCatalogManager().get_catalog()['catalog']
    unknown = next(actor for actor in catalog['actors'] if actor['id'] == 'unknown')
    assert unknown['avatar_url'] == 'assets/quests/unknown.png'
    portrait = (DATA / unknown['avatar_url']).read_bytes()
    path = tmp_path / 'signal.edquest'
    export_package(path, catalog, ['ancient_orb_pilgrimage_intro'])
    imported = import_package(path, dict(version='1', quests=[]))
    actor = next(a for a in imported['actors'] if a['id'] == 'unknown')
    assert Path(actor['avatar_url']).read_bytes() == portrait


def test_main_character_roundtrip_without_actor_or_profile(story, tmp_path):
    for quest in story['quests']:
        for action in actions(quest):
            action.pop('actor_id', None)
    path = tmp_path / 'main.edquest'
    assert export_package(path, story, ['first']) == 2
    with ZipFile(path) as archive:
        assert yaml.safe_load(archive.read('quests.yaml'))['actors'] == []
    imported = import_package(path, dict(version='1', quests=[]))
    assert all('actor_id' not in a for q in imported['quests'] for a in actions(q))
    story['quests'][0]['stages'][0]['plan'][0]['actions'][0] = dict(
        action='set_actor_conversation', active=True)
    with pytest.raises(ValueError):
        validate_catalog(story)


def test_reject_package_with_external_avatar(story, tmp_path):
    path = tmp_path / 'bad.edquest'
    story['actors'][0]['avatar_url'] = '../pilot.png'
    with ZipFile(path, 'w') as archive:
        archive.writestr('quests.yaml', yaml.safe_dump(story))
    with pytest.raises(ValueError, match='asset name'):
        import_package(path, story)
    assert not (tmp_path / 'quests' / 'avatars').exists()
