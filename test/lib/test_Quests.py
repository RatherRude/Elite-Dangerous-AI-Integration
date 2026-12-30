from pathlib import Path
import sys
from zipfile import ZipFile

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from lib.DatabaseWorker import DatabaseWorker
from lib.EventManager import EventManager
from lib.Event import GameEvent, QuestEvent, StatusEvent
from lib.QuestCatalogManager import DATA, QuestCatalogManager, actions, validate_catalog
from lib.QuestPackage import export_package, import_package
from lib.StatusParser import parse_status_json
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


def test_break_of_dawn_requires_ancient_ruins(tmp_path, monkeypatch):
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

    def send(event, *, messages=0, **fields):
        decisions = quests.process(GameEvent(content=dict(event=event, **fields), historic=False))
        assert sum(d.content['action'] == 'npc_message' for d in decisions) == messages
        return quests.state.progress[intro].stage_id

    assert send('Music') == 'follow_signal'
    assert send('FSDJump', SystemAllegiance='Guardian', messages=1) == 'find_ruins'
    assert send('ApproachSettlement', Name='Other') == 'find_ruins'
    assert send('ApproachSettlement', Name_Localised='Guardian Structure') == 'find_ruins'
    assert send('ApproachSettlement', Name='Ancient Ruins', Name_Localised='Guardian Structure',
                messages=1) == 'near_ruins'
    assert send('Touchdown', messages=1) == 'landed'
    assert send('LaunchSRV', messages=1) == 'collect_orb'
    assert send('CollectCargo', Type='AncientRelic') == 'collect_orb'
    assert send('Liftoff') == 'near_ruins'
    send('Touchdown', messages=1)
    send('LaunchSRV', messages=1)
    send('CollectCargo', Type='ancientorb', messages=1)
    assert not quests.state.progress[intro].active
    assert quests.state.progress[sequel].active


@pytest.mark.parametrize('use_srv', [False, True])
def test_salvage_claim_follows_second_receipt_and_requires_the_wreck(use_srv, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    manager = QuestCatalogManager()
    quests = manager.quests
    catalog = manager.get_catalog()['catalog']
    receipt = 'second_receipt'
    salvage = 'salvage_claim'
    quests.actors = {actor['id']: actor for actor in catalog['actors']}
    quests.definitions = {quest['id']: quest for quest in catalog['quests']}
    for key, stage in [(receipt, 'find_rook'), (salvage, 'reach_wreck')]:
        quests.process(QuestEvent(content=dict(action='initialize', quest_id=key, stage_id=stage, active=key == receipt)))

    def send(event, **fields):
        decisions = quests.process(GameEvent(content=dict(event=event, **fields), historic=False))
        return [d.content for d in decisions if d.content['action'] == 'npc_message']

    assert [message.get('actor_id') for message in send('Docked', MarketID=3230448384)] == [None, 'rook', 'meridian']
    assert not quests.state.progress[receipt].active
    progress = quests.state.progress[salvage]
    assert progress.active

    site = dict(StarSystem='HIP 16613', SystemAddress=83785257618, Body='HIP 16613 1 a', BodyID=10)
    landing = dict(**site, PlayerControlled=True)
    assert [message['actor_id'] for message in send('FSDJump', SystemAddress=site['SystemAddress'])] == ['rook']
    assert not send('Touchdown', **landing)
    assert not send('Touchdown', **(landing | {'BodyID': 11}), NearestDestination='The Bug Killer')
    assert progress.stage_id == 'reach_wreck'
    send('Touchdown', **landing, NearestDestination='The Bug Killer')
    assert progress.stage_id == 'inspect_wreck'

    send('Liftoff', **landing)
    assert progress.stage_id == 'reach_wreck'
    send('Touchdown', **landing, NearestDestination='The Bug Killer')
    if use_srv:
        send('LaunchSRV', PlayerControlled=True)
        assert not send('DockSRV')
        assert progress.stage_id == 'inspect_wreck'
        send('LaunchSRV', PlayerControlled=True)
        assert not send('DataScanned', Type='$Datascan_DataPoint;')
        assert progress.stage_id == 'scan_wreck'
        assert [message['actor_id'] for message in send('DatalinkScan', Message='$DATAPOINT_GAMEPLAY_complete;')] == ['rook']
        assert not send('DatalinkScan', Message='$DATAPOINT_GAMEPLAY_complete;')
        assert not send('Embark', **site, SRV=True, Taxi=False)
        messages = send('DockSRV')
    else:
        assert not send('Disembark', **site, SRV=True, Taxi=False)
        assert [message['actor_id'] for message in send('Disembark', **site, SRV=False, Taxi=False)] == ['rook']
        messages = send('Embark', **site, SRV=False, Taxi=False)
    assert [message['actor_id'] for message in messages] == ['sable']
    assert (DATA / messages[0]['avatar_url']).is_file()
    assert progress.stage_id == 'return_cleve'

    assert not send('Docked', MarketID=3230448128)
    assert [message['actor_id'] for message in send('Docked', MarketID=3230448384)] == ['rook', 'meridian', 'vale']
    assert not progress.active
    assert not send('Docked', MarketID=3230448384)


@pytest.mark.parametrize('eject_sensor', [False, True])
def test_second_opinion_requires_both_landings_without_requiring_cargo(eject_sensor, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    manager = QuestCatalogManager()
    quests = manager.quests
    catalog = manager.get_catalog()['catalog']
    salvage = 'salvage_claim'
    opinion = 'second_opinion'
    price = 'price_of_a_name'
    quests.actors = {actor['id']: actor for actor in catalog['actors']}
    quests.definitions = {quest['id']: quest for quest in catalog['quests']}
    for key, stage in [(salvage, 'return_cleve'), (opinion, 'pelt_briefing'), (price, 'dock_lave')]:
        quests.process(QuestEvent(content=dict(action='initialize', quest_id=key, stage_id=stage, active=key == salvage)))

    def send(event, **fields):
        decisions = quests.process(GameEvent(content=dict(event=event, **fields), historic=False))
        return [d.content['actor_id'] for d in decisions if d.content['action'] == 'npc_message']

    assert send('Docked', MarketID=3230448384) == ['rook', 'meridian', 'vale']
    assert not quests.state.progress[salvage].active
    progress = quests.state.progress[opinion]
    assert progress.active
    assert send('Music') == ['pelt']
    assert (DATA / quests.actors['pelt']['avatar_url']).is_file()
    assert [actor['id'] for actor, _ in quests.conversation_actors()] == ['pelt']

    scout = dict(SystemAddress=250978732363, BodyID=14, PlayerControlled=True)
    interceptor = dict(SystemAddress=9465168078097, BodyID=12, PlayerControlled=True)
    assert not send('Touchdown', **interceptor)
    assert not send('FSDJump', SystemAddress=scout['SystemAddress'])
    assert not send('Touchdown', **(scout | {'PlayerControlled': False}))
    assert not send('Touchdown', **(scout | {'BodyID': 11}))
    assert progress.stage_id == 'scout_wreck'
    assert send('Touchdown', **scout) == ['pelt']
    assert progress.stage_id == 'interceptor_wreck'
    assert not send('Interdicted', Submitted=True, IsPlayer=False)
    assert not send('Touchdown', **scout)
    assert not send('EjectCargo', Type='water', Count=1)
    if eject_sensor:
        assert send('EjectCargo', Type='unknownartifact', Count=1) == ['pelt']
    assert progress.active
    assert send('Touchdown', **interceptor) == ['pelt', 'meridian']
    assert not progress.active
    assert not progress.conversations
    assert not send('Touchdown', **interceptor)
    assert quests.state.progress[price].active


def test_price_of_a_name_follows_the_station_and_system_route(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    manager = QuestCatalogManager()
    quests = manager.quests
    catalog = manager.get_catalog()['catalog']
    quest_id = 'price_of_a_name'
    sequel = 'flying_by_hand'
    quests.actors = {actor['id']: actor for actor in catalog['actors']}
    quests.definitions = {quest['id']: quest for quest in catalog['quests']}
    quests.process(QuestEvent(content=dict(action='initialize', quest_id=quest_id, stage_id='dock_lave', active=True)))
    quests.process(QuestEvent(content=dict(action='initialize', quest_id=sequel, stage_id='meet_mack', active=False)))
    progress = quests.state.progress[quest_id]

    def send(event, **fields):
        decisions = quests.process(GameEvent(content=dict(event=event, **fields), historic=False))
        return [d.content['actor_id'] for d in decisions if d.content['action'] == 'npc_message']

    assert not send('Docked', MarketID=3230448640)
    assert send('Docked', MarketID=128106744) == ['rook']
    assert not send('Docked', MarketID=3230448384)
    assert progress.stage_id == 'dock_russell'
    assert send('Docked', MarketID=3230448640) == ['ash']
    assert (DATA / quests.actors['ash']['avatar_url']).is_file()
    assert not send('FSDJump', SystemAddress=285338470723)
    assert not send('FSDTarget', SystemAddress=263299523748)
    assert send('FSDJump', SystemAddress=263299523748) == ['ash']
    assert not send('FSDJump', SystemAddress=3932277478114)
    assert send('FSDJump', SystemAddress=285338470723) == ['ash', 'meridian']
    assert [actor['id'] for actor, _ in quests.conversation_actors()] == ['meridian']
    assert send('EscapeInterdiction', IsPlayer=False) == ['ash']
    assert progress.stage_id == 'reach_leesti'
    assert progress.active
    assert send('FSDJump', SystemAddress=3932277478114) == ['ash']
    assert not progress.active
    assert quests.state.progress[sequel].active
    assert not list(quests.conversation_actors())
    assert not send('FSDJump', SystemAddress=3932277478114)


@pytest.mark.parametrize('public', [True, False])
def test_remaining_campaign_reaches_both_endings(public, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    manager = QuestCatalogManager()
    quests = manager.quests
    catalog = manager.get_catalog()['catalog']
    quests.actors = {actor['id']: actor for actor in catalog['actors']}
    quests.definitions = {quest['id']: quest for quest in catalog['quests']}
    for key, quest in quests.definitions.items():
        quests.process(QuestEvent(content=dict(
            action='initialize', quest_id=key, stage_id=quest['initial_stage_id'], active=key == 'flying_by_hand')))

    def send(event, **fields):
        decisions = quests.process(GameEvent(content=dict(event=event, **fields), historic=False))
        messages = [d.content for d in decisions if d.content['action'] == 'npc_message']
        assert all('actor_id' not in message for message in messages
                   if message['transcription'].startswith('AUDIO RECEIVED:'))
        return messages

    def expect(quest, stage):
        progress = quests.state.progress[quest]
        assert progress.active and progress.stage_id == stage

    send('Docked', MarketID=128126968)
    send('Undocked', MarketID=128126968)
    send('FSDJump', SystemAddress=6681123623626)
    send('Docked', MarketID=128676487 if public else 3229756160)
    send('Music')
    expect('support_one', 'resupply_maia')

    send('Docked', MarketID=128672445)
    send('Undocked', MarketID=128672445)
    send('SupercruiseExit', SystemAddress=224644818084, BodyID=0)
    expect('support_one', 'listen_merope')
    send('SupercruiseExit', SystemAddress=224644818084, BodyID=46)
    send('Docked', MarketID=128672445)
    send('Music')
    expect('the_broker', 'witch_head')

    send('FSDJump', SystemAddress=22793921684)
    send('Docked', MarketID=128753743)
    expect('empty_berth', 'reach_archive')
    archive = dict(SystemAddress=1350473599315, BodyID=6)
    send('Touchdown', **archive, PlayerControlled=True)
    if public:
        send('LaunchSRV', PlayerControlled=True)
    else:
        send('Disembark', **archive, SRV=False, Taxi=False)
    assert any('Two knocks' in m['transcription'] for m in send('Music'))
    assert not send('Embark', **archive, SRV=True, Taxi=False)
    expect('empty_berth', 'secure_recording')
    if public:
        send('DockSRV')
    else:
        send('Embark', **archive, SRV=False, Taxi=False)
    send('Music')
    send('Music')
    expect('the_man_who_signed', 'meet_kess')

    send('Docked', MarketID=3228207616)
    send('SupercruiseExit', SystemAddress=2007460844050, Body='Darwin Research Facility')
    send('SupercruiseEntry', SystemAddress=2007460844050)
    expect('dissenting_vote', 'choose_relay')
    send('Docked', MarketID=128017664 if public else 3230448128)
    send('Music')
    assert send('FSDJump', SystemAddress=216054883492)[0]['actor_id'] == 'ward'
    send('Docked', MarketID=128819092)
    send('Undocked', MarketID=128819092)
    send('Music')
    expect('answering_signal', 'first_reading')

    send('Touchdown', SystemAddress=3657399440018, BodyID=9, PlayerControlled=True)
    assert not quests.state.progress['the_doorbell'].active
    if public:
        send('CollectCargo', Type='unknownartifact2')
        assert not quests.state.progress['the_doorbell'].active
        send('CollectCargo', Type='UnknownArtifact')
        expect('the_doorbell', 'mack_calls')
        assert [m.get('actor_id') for m in send('Music')] == ['dyer']
        send('Touchdown', SystemAddress=2175124097363, BodyID=21, PlayerControlled=True)
        expect('the_doorbell', 'reach_structure')
        send('Touchdown', SystemAddress=44820285763, BodyID=17, PlayerControlled=True)
        expect('the_doorbell', 'inspect_iris')
        assert not send('LaunchSRV', PlayerControlled=True)
        expect('the_doorbell', 'inspect_iris')
    survey = dict(SystemAddress=2175107320139, BodyID=16, PlayerControlled=True)
    messages = send('Touchdown', **survey)
    assert any(m.get('actor_id') == 'quill' for m in messages) == public
    send('Liftoff', **survey)
    send('FSDJump', SystemAddress=2875614897689)
    expect('last_delivery', 'choose_handoff')
    port, other = (128966616, 128967128) if public else (128967128, 128966616)
    messages = send('Docked', MarketID=port)
    assert any(m.get('actor_id') == 'quill' for m in messages) == public
    assert not send('Docked', MarketID=other)
    assert not send('Undocked', MarketID=other)
    send('Undocked', MarketID=port)
    assert not send('Disembark', MarketID=3223939072)
    send('Docked', MarketID=3223939072)
    assert not send('Disembark', MarketID=other)
    messages = send('Disembark', MarketID=3223939072)
    assert len(messages) == 2 and 'shutter' in messages[0]['transcription']
    assert ('sent me a card' in messages[1]['transcription']) == public
    assert not send('Disembark', MarketID=3223939072)
    expect('last_delivery', 'closing_time')
    assert not quests.state.progress['sensor_reference'].active
    [(actor, context)] = list(quests.conversation_actors())
    assert actor['id'] == 'meridian'
    assert ('public channel' in context) == public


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


@pytest.mark.parametrize('altitude', [None, 0])
def test_coordinate_choice_advances_on_live_status_in_range(story, altitude):
    target = dict(latitude=0, longitude=179.9999, radius_m=5)
    if altitude is not None:
        target['altitude_m'] = altitude
    story['quests'][0]['stages'][0]['plan'][0]['conditions'] = [
        dict(source='event', operator='within_surface_range', value=target),
        dict(source='event', path='BodyName', operator='equals', value='Target Body'),
    ]
    manager = QuestCatalogManager()
    manager.save_catalog(story)
    quests = manager.quests
    quests.definitions = {q['id']: q for q in manager.get_catalog()['catalog']['quests']}
    quests.process(QuestEvent(content=dict(action='initialize', quest_id='first', stage_id='start')))

    # Across the date line, about 3.5 m away on a 1,000 km radius body.
    nearby = dict(Latitude=0, Longitude=-179.9999, PlanetRadius=1_000_000, BodyName='Target Body')

    def send(**fields):
        return quests.process(StatusEvent(status=parse_status_json(nearby | fields)))

    assert not quests.process(GameEvent(content=dict(event='Status', **nearby), historic=False))
    assert not send(PlanetRadius=None)
    assert not send(BodyName='Another Body')
    assert not send(Longitude=-179.9997)
    if altitude is not None:
        assert not send()
        assert not send(Altitude=4)  # 4 m vertically and 3.5 m horizontally exceeds 5 m.
    decisions = send(Altitude=3 if altitude is not None else None)
    assert any(d.content['action'] == 'advance_stage' for d in decisions)
    assert quests.state.progress['first'].stage_id == 'end'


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


def test_start_call_validation_lifecycle_and_package_roundtrip(story, tmp_path):
    second_actor = dict(
        id='copilot', name='Copilot', voice='ember',
        avatar_url=str(tmp_path / 'copilot.png'), name_color='#abcdef', prompt='Co-pilot',
    )
    (tmp_path / 'copilot.png').write_bytes(b'portrait2')
    story['actors'].append(second_actor)
    story['quests'][0]['stages'][0]['plan'][0]['actions'].insert(0, dict(
        action='start_call', actor_ids=['pilot', 'copilot'], context='Discuss the route.',
    ))
    validate_catalog(story)

    # Reject unknown actor ID in actor_ids
    bad = yaml.safe_load(yaml.safe_dump(story))
    bad['quests'][0]['stages'][0]['plan'][0]['actions'][0]['actor_ids'] = ['missing_actor']
    with pytest.raises(ValueError, match='unknown actor_id'):
        validate_catalog(bad)

    # Trigger start_call via projection and verify pause/resume/hangup/reset
    manager = QuestCatalogManager()
    manager.save_catalog(story)
    quests = manager.quests
    quests.definitions = {q['id']: q for q in story['quests']}
    quests.actors = {a['id']: a for a in story['actors']}
    quests.process(QuestEvent(content=dict(action='initialize', quest_id='first', stage_id='start', active=True)))

    decisions = quests.process(GameEvent(content=dict(event='Docked'), historic=False))
    call_event = next(d.content for d in decisions if d.content['action'] == 'start_call')
    assert call_event['actor_ids'] == ['pilot', 'copilot']
    assert [p['id'] for p in call_event['participants']] == ['pilot', 'copilot']
    assert quests.is_call_active()
    assert [actor['id'] for actor, _ in quests.call_actors()] == ['pilot', 'copilot']

    quests.process(QuestEvent(content=dict(action='pause_call')))
    assert quests.is_call_paused() and not quests.is_call_active()
    assert list(quests.call_actors()) == []

    quests.process(QuestEvent(content=dict(action='resume_call')))
    assert quests.is_call_active()
    assert [actor['id'] for actor, _ in quests.call_actors()] == ['pilot', 'copilot']

    quests.process(QuestEvent(content=dict(action='hang_up_call')))
    assert not quests.has_call()

    # Package export & import bundles and remaps actor_ids
    path = tmp_path / 'call_story.edquest'
    assert export_package(path, story, ['first']) == 2
    with ZipFile(path) as archive:
        assert {'avatars/pilot.png', 'avatars/copilot.png'} <= set(archive.namelist())
    imported = import_package(path, story)
    imported_call = list(actions(imported['quests'][2]))[0]
    assert imported_call['action'] == 'start_call'
    assert imported_call['actor_ids'] == ['pilot_2', 'copilot_2']
    assert imported_call['context'] == 'Discuss the route.'
