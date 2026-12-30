from pathlib import Path
import sys
import asyncio
from threading import Event as ThreadEvent, RLock
from unittest.mock import AsyncMock, MagicMock

import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.lib.Assistant import Assistant
from src.lib.ActionManager import ActionManager
from src.lib.Event import MemoryEvent, ConversationEvent, ExternalEvent, GameEvent, PluginEvent, ProjectedEvent, StatusEvent, ToolEvent
from src.lib.Logger import ModelUsageStats, PromptUsageStats
from src.lib.Models import LLMResponse
from src.lib.CharacterManager import CharacterManager
from src.lib.PluginBase import PluginBase, PluginManifest
from src.lib.PluginHelper import PluginHelper, ContextLLMModel, ToolCall
from src.lib.PromptGenerator import PromptGenerator, StatusContext
from src.lib.PluginHooks import PluginHooks
from openai.types.chat import ChatCompletionMessageFunctionToolCall


def make_assistant(events):
    assistant = Assistant.__new__(Assistant)
    assistant.config = {
        "commander_name": "Alex",
        "game_actions_var": True,
        "web_search_actions_var": True,
        "ui_actions_var": True,
        "use_action_cache_var": False,
    }
    assistant.event_manager = MagicMock()
    assistant._turn_lock = RLock()
    assistant._generation = assistant._last_reset = 0
    assistant.background = []
    assistant.reply_pending = bool(events)
    assistant.pending = list(events)
    assistant.disabled_game_events = []
    assistant.enabled_game_events = []
    assistant.plugin_hooks = PluginHooks()
    assistant.short_term_memories = []
    assistant.event_manager.get_short_term_memory.return_value = list(reversed(events))
    assistant.event_manager.get_latest_memories.return_value = []
    assistant.action_manager = ActionManager()
    assistant.action_manager.registerAction("testAction", "Test", {}, lambda args, states: "done", "global")
    assistant.get_status_context = AsyncMock(return_value=StatusContext())
    assistant.prompt_generator = PromptGenerator("Alex", "Fly.", [], plugin_hooks=assistant.plugin_hooks)
    assistant.prompt_generator.generate_prompt = MagicMock()
    assistant.prompt_generator.generate_prompt.return_value = ([{"role": "user", "content": "context"}], PromptUsageStats())
    assistant.llmModel = MagicMock()
    assistant.llmModel.generate.return_value = (None, None, ModelUsageStats())
    assistant.tts = MagicMock()
    assistant.tts.say.return_value.wait_completed = AsyncMock()
    assistant.characters = CharacterManager(assistant.config)
    return assistant


def test_attributed_lines_queue_in_order_and_use_each_speakers_voice():
    assistant = make_assistant([])
    provider = 'plugin:provider:tts'
    assistant.config.update({
        'tts_provider': provider,
        'plugin_settings': {'provider': {'model': 'shared'}},
        'multicrew_enabled': True, 'active_characters': [1],
        'characters': [
            {'name': 'Pilot', 'tts_voice_settings': {provider: {'voice': 'pilot'}}},
            {'name': 'Navigator', 'tts_voice_settings': {provider: {'voice': 'navigator'}}},
        ],
    })
    assistant.characters.plugin_manager = MagicMock()
    assistant.characters.plugin_manager.get_plugin_provider.return_value = {'voice_settings_config': []}
    pilot_line, navigator_line = MagicMock(), MagicMock()
    assistant.tts.say.side_effect = [pilot_line, navigator_line]

    assert assistant.queue_model_line(LLMResponse(text='Ready', character_name='Pilot')) is pilot_line
    assert assistant.queue_model_line(LLMResponse(text='Departing', character_name='Navigator')) is navigator_line
    assert not pilot_line.mock_calls and not navigator_line.mock_calls
    assistant.event_manager.add_conversation_event.assert_not_called()

    calls = assistant.tts.say.call_args_list
    assert [call.args[0] for call in calls] == ['Ready', 'Departing']
    assert [call.kwargs['voice_settings'] for call in calls] == [
        {'model': 'shared', 'voice': 'pilot'}, {'model': 'shared', 'voice': 'navigator'},
    ]
    for call in calls:
        call.kwargs['on_start']()
    history = assistant.event_manager.add_conversation_event.call_args_list
    assert [(call.args[1], call.kwargs['character_name']) for call in history] == [
        ('Ready', 'Pilot'), ('Departing', 'Navigator'),
    ]


def test_openai_compatible_speaker_tags_route_separate_conversation_items():
    assistant = make_assistant([ConversationEvent(kind='user', content='Report')])
    assistant.config.update(commander_name='Alex', multicrew_enabled=True, active_characters=[0, 1], characters=[
        {'name': 'Pilot', 'avatar': 'pilot.svg'}, {'name': 'Nav', 'avatar': 'nav.svg'}, {'name': 'Standby'},
    ])
    text = '[Speaker: Pilot] Ready.\n[Speaker: Standby] No.\n[Speaker: nAv] Course set.'
    assistant.llmModel.generate.return_value = (text, None, ModelUsageStats())
    asyncio.run(assistant.reply({}))
    calls = assistant.tts.say.call_args_list
    assert [call.args[0] for call in calls] == ['Ready.', 'Course set.']
    for call in calls:
        call.kwargs['on_start']()
    assert [(call.args[1], call.kwargs['character_name'], call.kwargs['avatar_url'])
            for call in assistant.event_manager.add_conversation_event.call_args_list] == [
        ('Ready.', 'Pilot', 'pilot.svg'), ('Course set.', 'Nav', 'nav.svg')]


def test_quest_npc_speaker_prompt_and_voice_without_multicrew():
    from src.lib.Event import QuestEvent
    from src.lib.projections.current_status import CurrentStatusState
    from src.lib.projections.quests import Quests

    assistant = make_assistant([ConversationEvent(kind='user', content='Meridian, are you there?')])
    assistant.config.update(characters=[{'name': 'Pilot', 'character': 'Fly the ship.', 'event_reactions': {'quest': 'on'}}])
    quests = assistant.characters.quests = Quests()
    quests.definitions = {'orb': {}, 'relay': {}}
    quests.actors = {'ai': dict(id='ai', name='Meridian', prompt='Guide {commander_name}.', voice='sky',
                                avatar_url='meridian.svg', name_color='#123456', tts_speed=1.2)}
    for key in quests.definitions:
        quests.process(QuestEvent(content=dict(action='initialize', quest_id=key, stage_id='start')))
        change = QuestEvent(content=dict(action='set_actor_conversation', quest_id=key, actor_id='ai', active=True, context=key))
        quests.process(change)
        assert not assistant.characters.responders(change, {})
    assistant.prompt_generator = PromptGenerator('Alex', assistant.characters, [])
    assistant.llmModel.generate.return_value = ('[Speaker: Meridian] Yes.', None, ModelUsageStats())
    asyncio.run(assistant.reply({'Quests': quests.state, 'CurrentStatus': CurrentStatusState()}))
    system = assistant.llmModel.generate.call_args.kwargs['messages'][0]['content']
    assert system.index('Pilot: Fly the ship.') < system.index('Active NPCs') < system.index('Meridian: Guide Alex.')
    assert system.count('Meridian: Guide Alex.') == 1 and 'Meridian: Guide Alex. orb\nrelay' in system
    assert '[Speaker: Pilot]' in system and len(assistant.characters.active_crew) == 1
    playback = assistant.tts.say.call_args.kwargs
    assert playback['voice'] == 'sky' and playback['speed'] == 1.2
    playback['on_start']()
    history = assistant.event_manager.add_conversation_event.call_args.kwargs
    assert history['character_name'] == 'Meridian' and history['avatar_url'] == 'meridian.svg'
    assert history['character_color'] == '#123456'
    quests.disabled.add('orb')
    assert assistant.characters.resolve_model('Meridian').prompt == 'Guide {commander_name}. relay'
    quests.process(QuestEvent(content=dict(action='set_actor_conversation', quest_id='relay', actor_id='ai', active=False)))
    assert assistant.characters.resolve_model('Meridian') is None
    assert assistant.queue_model_line(LLMResponse(text='Gone', character_name='Meridian')) is None


def test_call_mode_prompt_tools_reactions_and_pause_resume_hangup(monkeypatch):
    from src.lib.Event import QuestEvent
    from src.lib.actions.actions_call import register_call_actions
    from src.lib.projections.current_status import CurrentStatusState
    from src.lib.projections.quests import Quests

    user_event = ConversationEvent(kind='user', content='Hello?', responded_at=None)
    assistant = make_assistant([user_event])
    assistant.config.update(
        commander_name='Alex',
        vision_provider='test',
        characters=[{
            'name': 'Pilot',
            'character': 'Fly the ship for {commander_name}.',
            'event_reactions': {'FSDJump': 'on', 'InDanger': 'on', 'quest': 'on', 'Screenshot': 'on'},
        }],
    )
    quests = assistant.characters.quests = Quests()
    quests.definitions = {'relay': {'id': 'relay', 'title': 'Relay', 'stages': []}}
    quests.actors = {
        'vale': dict(id='vale', name='Inez Vale', prompt='Security chief for {commander_name}.',
                     voice='vale_voice', avatar_url='vale.png', name_color='#e8b76a'),
        'rook': dict(id='rook', name='Kit Rook', prompt='Freight dispatcher.',
                     voice='rook_voice', avatar_url='rook.png', name_color='#b5db82'),
        'meridian': dict(id='meridian', name='Meridian', prompt='Guardian sentinel.',
                         voice='meridian_voice', avatar_url='meridian.png', name_color='#7fe6ff'),
    }
    quests.process(QuestEvent(content=dict(action='initialize', quest_id='relay', stage_id='start')))
    quests.process(QuestEvent(content=dict(
        action='set_actor_conversation', quest_id='relay', actor_id='meridian', active=True, context='Standing by.',
    )))

    # Register ship, web search, memory, UI, and call actions
    assistant.action_manager.registerAction('setSpeed', 'Set speed', {}, lambda a, s: 'ok', 'ship')
    assistant.action_manager.registerAction('web_search_agent', 'Search', {}, lambda a, s: 'ok', 'web')
    assistant.action_manager.registerAction('remember_memories', 'Memories', {}, lambda a, s: 'ok', 'web')
    assistant.action_manager.registerAction('showUI', 'Show UI', {}, lambda a, s: 'ok', 'ui')
    register_call_actions(assistant.action_manager, assistant.event_manager, quests)

    assistant.prompt_generator = PromptGenerator('Alex', assistant.characters, ['FSDJump', 'InDanger'])
    states = {'Quests': quests.state, 'CurrentStatus': CurrentStatusState(flags={'InMainShip': True})}

    # 1. Start call with Vale (first) and Rook
    start_evt = QuestEvent(content=dict(
        action='start_call', quest_id='relay', actor_ids=['vale', 'rook'], context='Emergency briefing.',
    ))
    quests.process(start_evt)
    assert quests.is_call_active()
    assert not assistant.characters.responders(start_evt, states)

    # Game, status, quest, plugin, and screenshot reactions must NOT trigger during active call mode
    assistant.plugin_hooks.register_event('Tower', lambda e: True, lambda e: 'Tower notice')
    for blocked_event in [
        GameEvent(content={'event': 'FSDJump', 'timestamp': ''}, historic=False),
        StatusEvent(status={'event': 'InDanger'}),
        QuestEvent(content={'action': 'advance_stage', 'quest_id': 'relay', 'stage_id': 'next'}),
        PluginEvent(plugin_event_name='Tower', plugin_event_content={'text': 'hi'}),
    ]:
        assistant.pending = [blocked_event]
        assert not assistant.should_reply(states)

    describe = MagicMock(return_value='View')
    monkeypatch.setattr('src.lib.Assistant.get_visuals', describe)
    assistant.on_event(GameEvent(content={'event': 'Screenshot'}, historic=False), states)
    assert not assistant.background

    # User speech still replies during active call mode
    assistant.pending = [user_event]
    assert assistant.should_reply(states)
    assistant.reply_pending = True
    assistant.llmModel.generate.return_value = (
        '[Speaker: Inez Vale] Copy.\n[Speaker: Pilot] Ignored.\n[Speaker: Meridian] Ignored.\n[Speaker: Kit Rook] Ready.',
        None, ModelUsageStats(),
    )
    asyncio.run(assistant.reply(states))

    call_kwargs = assistant.llmModel.generate.call_args.kwargs
    system = call_kwargs['messages'][0]['content']
    tool_names = {tool['function']['name'] for tool in call_kwargs['tools']}
    assert 'Inez Vale' in system and 'Kit Rook' in system and 'Emergency briefing.' in system
    assert 'Pilot' not in system and 'Meridian' not in system
    assert 'execute tools' not in system.lower()
    assert 'Only react to game events marked with' not in system
    assert tool_names == {'web_search_agent', 'pause_call', 'hang_up_call'}

    # Only call speakers are voiced; untagged defaults to first caller (Vale)
    assert [c.args[0] for c in assistant.tts.say.call_args_list] == ['Copy.', 'Ready.']
    assert [c.kwargs['voice'] for c in assistant.tts.say.call_args_list] == ['vale_voice', 'rook_voice']
    assert assistant.characters.resolve_model(None, states).name == 'Inez Vale'
    assert assistant.characters.resolve_model('Pilot', states) is None
    assert assistant.characters.resolve_model('Meridian', states) is None

    # 2. Pause (mute) call -> normal mode + reactions + full tool list + resume_call & hang_up_call
    quests.process(QuestEvent(content=dict(action='pause_call')))
    assert quests.is_call_paused() and not quests.is_call_active()

    assistant.pending = [GameEvent(content={'event': 'FSDJump', 'timestamp': ''}, historic=False)]
    assert assistant.should_reply(states)

    paused_tools = {tool['function']['name'] for tool in assistant._reply_tools(states)}
    assert {'testAction', 'setSpeed', 'web_search_agent', 'remember_memories', 'showUI', 'resume_call', 'hang_up_call'} <= paused_tools
    assert 'pause_call' not in paused_tools

    assistant.reply_pending = True
    assistant.llmModel.generate.reset_mock()
    assistant.llmModel.generate.return_value = ('[Speaker: Pilot] Standing by.', None, ModelUsageStats())
    asyncio.run(assistant.reply(states))
    paused_system = assistant.llmModel.generate.call_args.kwargs['messages'][0]['content']
    assert 'Pilot: Fly the ship for Alex.' in paused_system
    assert 'Meridian: Guardian sentinel.' in paused_system
    assert 'Inez Vale' not in paused_system
    assert 'execute tools' in paused_system

    # 3. Resume call -> back to call mode
    quests.process(QuestEvent(content=dict(action='resume_call')))
    assert quests.is_call_active()
    resumed_tools = {tool['function']['name'] for tool in assistant._reply_tools(states)}
    assert resumed_tools == {'web_search_agent', 'pause_call', 'hang_up_call'}
    assistant.pending = [GameEvent(content={'event': 'FSDJump', 'timestamp': ''}, historic=False)]
    assert not assistant.should_reply(states)

    # 4. Hang up call -> normal mode without any call actions
    quests.process(QuestEvent(content=dict(action='hang_up_call')))
    assert not quests.has_call()
    normal_tools = {tool['function']['name'] for tool in assistant._reply_tools(states)}
    assert not ({'pause_call', 'resume_call', 'hang_up_call'} & normal_tools)
    assert {'testAction', 'setSpeed', 'web_search_agent', 'showUI'} <= normal_tools


def test_native_provider_owns_dialogue_parsing():
    assistant = make_assistant([ConversationEvent(kind='user', content='Report')])
    assistant.config.update(multicrew_enabled=True, active_characters=[0, 1],
                            characters=[{'name': 'Pilot'}, {'name': 'Nav'}])
    assistant.llmModel = CrewModel('crew')
    lines = [LLMResponse(text='The label reads [Speaker: Pilot].', character_name='Nav'),
             LLMResponse(text='Ready.')]
    assistant.llmModel.generate_reply = lambda context: iter(lines)
    asyncio.run(assistant.reply({}))
    for call in assistant.tts.say.call_args_list:
        call.kwargs['on_start']()
    assert [(call.args[1], call.kwargs['character_name'])
            for call in assistant.event_manager.add_conversation_event.call_args_list] == [
        (lines[0].text, 'Nav'), (lines[1].text, 'Pilot')]


def test_crew_reactions_and_prompt_agree_on_per_character_filters():
    from src.lib.projections.current_status import CurrentStatusState

    event = StatusEvent(status={'event': 'InDanger'}, responded_at=None)
    prior = ConversationEvent(kind='assistant', character_name='Nav', content='Ready.', responded_at=1)
    assistant = make_assistant([prior, event])
    assistant.config.update(multicrew_enabled=True, active_characters=[0, 1], characters=[
        {'name': 'Pilot', 'character': 'Fly for {commander_name}.', 'event_reactions': {'InDanger': 'hidden'}},
        {'name': 'Nav', 'character': 'Guide {commander_name}.', 'event_reactions': {'InDanger': 'on'},
         'react_to_danger_onfoot_var': False},
        {'name': 'Standby', 'event_reactions': {'InDanger': 'on'}, 'react_to_danger_onfoot_var': True},
    ])
    assert assistant.characters.event_settings() == (['InDanger'], [])
    assert not assistant.should_reply({'CurrentStatus': {'flags2': {'OnFoot': True}}})
    states = {'CurrentStatus': CurrentStatusState()}
    assert assistant.should_reply(states)
    assistant.prompt_generator = PromptGenerator('Wrong', 'Stale profile', [])
    asyncio.run(assistant.reply(states))
    prompt = assistant.llmModel.generate.call_args.kwargs['messages']
    assert 'Fly for Alex.' in prompt[0]['content'] and 'Guide Alex.' in prompt[0]['content']
    assert '[Speaker: Pilot]' in prompt[0]['content']
    assert prompt[-2]['content'] == '[Speaker: Nav] Ready.'
    assert 'IMPORTANT for Nav:' in prompt[-1]['content']
    assistant.config['characters'][1]['event_reaction_enabled_var'] = False
    assert not assistant.should_reply(states)


def test_memory_summary_receives_recorded_speaker_names():
    assistant = make_assistant([])
    assistant.embeddingModel = MagicMock()
    assistant.embeddingModel.create_embedding.return_value = ('model', [])
    asyncio.run(assistant.summarize_memory([
        ConversationEvent(kind='assistant', character_name='Pilot', content='Standing by.'),
        ConversationEvent(kind='assistant', character_name='Tower', plugin_guid='tower', content='Pad clear.'),
    ], assistant._memory_generation))
    transcript = assistant.llmModel.generate.call_args.kwargs['messages'][1]['content']
    assert 'Pilot: Standing by.' in transcript
    assert '[Character dialogue] Tower said: Pad clear.' in transcript


def test_screenshot_uses_selected_primary_reaction(monkeypatch):
    assistant = make_assistant([])
    assistant.config.update(characters=[{'event_reactions': {}}, {'event_reactions': {'Screenshot': 'on'}}],
                            active_character_index=1, vision_provider='test')
    describe = MagicMock(return_value='View of a station')
    monkeypatch.setattr('src.lib.Assistant.get_visuals', describe)
    assistant.on_event(GameEvent(content={'event': 'Screenshot'}, historic=False), {})
    describe.assert_not_called()
    asyncio.run(assistant.background.pop()())
    describe.assert_called_once()


@pytest.mark.parametrize("event", [
    GameEvent(content={"event": "FSDJump", "timestamp": ""}, historic=False),
    StatusEvent(status={"event": "InDanger"}),
    ProjectedEvent(content={"event": "Idle"}),
    ExternalEvent(content={"event": "ExternalMessage"}),
    PluginEvent(plugin_event_name="EdCoPilotEvent", plugin_event_content={"text": "hello"}),
])
def test_event_replies_do_not_offer_tools_even_with_older_user_history(event):
    event.responded_at = None
    assistant = make_assistant([
        ConversationEvent(kind="user", content="earlier request", responded_at=1),
        ToolEvent(request=[], results=[], responded_at=1),
        event,
    ])

    asyncio.run(assistant.reply({}))

    assert assistant.llmModel.generate.call_args.kwargs["tools"] == []


@pytest.mark.parametrize("event", [
    ConversationEvent(kind="user", content="do something", responded_at=None),
    ToolEvent(request=[], results=[], responded_at=None),
])
def test_user_requests_and_tool_followups_offer_enabled_tools(event):
    assistant = make_assistant([event])

    asyncio.run(assistant.reply({}))

    assert [tool["function"]["name"] for tool in assistant.llmModel.generate.call_args.kwargs["tools"]] == ["testAction"]


def test_unavailable_model_tool_call_is_not_executed_or_turned_into_a_followup():
    assistant = make_assistant([])
    action = ChatCompletionMessageFunctionToolCall(
        id="call_test", type="function", function={"name": "testAction", "arguments": "{}"},
    )
    assistant.action_manager.runAction = MagicMock()

    assistant.execute_actions([action], {}, available_tools=[])

    assistant.action_manager.runAction.assert_not_called()
    assistant.event_manager.add_tool_call.assert_not_called()
    assistant.tts.say.assert_not_called()


@pytest.mark.parametrize("action_type,toggle", [
    ("global", "game_actions_var"),
    ("web", "web_search_actions_var"),
    ("ui", "ui_actions_var"),
])
def test_toggle_disabled_during_model_request_prevents_execution(action_type, toggle):
    assistant = make_assistant([ConversationEvent(kind="user", content="do something", responded_at=None)])
    method = MagicMock(return_value="done")
    assistant.action_manager.registerAction("testAction", "Test", {}, method, action_type)
    action = ChatCompletionMessageFunctionToolCall(
        id="call_test", type="function", function={"name": "testAction", "arguments": "{}"},
    )

    def generate(**kwargs):
        assert [tool["function"]["name"] for tool in kwargs["tools"]] == ["testAction"]
        assistant.config = {**assistant.config, toggle: False}
        return None, [action], ModelUsageStats()

    assistant.llmModel.generate.side_effect = generate

    asyncio.run(assistant.reply({}))

    method.assert_not_called()
    assistant.event_manager.add_tool_call.assert_not_called()


def test_replacement_starts_before_obsolete_request_releases_and_keeps_unanswered_context():
    original = ConversationEvent(kind='user', content='Original request', responded_at=None, processed_at=1)
    replacement = ConversationEvent(kind='user', content='Correction', responded_at=None, processed_at=2)
    assistant = make_assistant([original])
    old_entered, release_old = ThreadEvent(), ThreadEvent()
    new_entered, release_new = ThreadEvent(), ThreadEvent()
    prompts = []

    def prompt(**kwargs):
        pending = [event.content for event in kwargs['pending_events']]
        return [{'role': 'user', 'content': pending}], PromptUsageStats()

    def generate(messages, **kwargs):
        pending = messages[0]['content']
        prompts.append(pending)
        if pending == ['Original request']:
            old_entered.set()
            assert release_old.wait(3)
            return 'Obsolete speech', None, ModelUsageStats()
        new_entered.set()
        assert release_new.wait(3)
        return 'Updated reply', None, ModelUsageStats()

    assistant.prompt_generator.generate_prompt.side_effect = prompt
    assistant.llmModel.generate.side_effect = generate
    async def scenario():
        old = asyncio.create_task(assistant.reply({}))
        try:
            assert await asyncio.to_thread(old_entered.wait, 3)
            assistant.interrupt_response()
            assistant.tts.abort.assert_called_once_with(preserve_retained=True)
            assert not assistant.is_replying and await assistant.reply({}) is None
            assistant.event_manager.get_short_term_memory.return_value = [replacement, original]
            assistant.on_event(replacement, {})
            new = asyncio.create_task(assistant.reply({}))
            assert await asyncio.to_thread(new_entered.wait, 3)
            assert await assistant.reply({}) is None
            release_old.set()
            await asyncio.wait_for(old, 3)
            assert assistant.is_replying
            assistant.tts.say.assert_not_called()
            assistant.event_manager.add_conversation_event.assert_not_called()
        finally:
            release_old.set()
            release_new.set()
        await asyncio.wait_for(new, 3)
        assert not assistant.is_replying

    asyncio.run(scenario())
    assert prompts == [['Original request'], ['Original request', 'Correction']]
    assert assistant.tts.say.call_args.args == ('Updated reply',)
    assistant.tts.say.call_args.kwargs['on_start']()
    assert assistant.event_manager.add_conversation_event.call_args.kwargs['processed_at'] == 2


def test_interruption_between_submission_and_on_start_does_not_record_or_complete_stale_line():
    assistant = make_assistant([])
    assistant.queue_model_line(LLMResponse(text='Obsolete'), reasons=['user'], processed_at=1)
    callbacks = assistant.tts.say.call_args.kwargs
    assert not callbacks['drop_if']()
    assistant.interrupt_response()
    callbacks['on_start']()
    callbacks['on_complete']()
    assert callbacks['drop_if']()
    assistant.event_manager.add_assistant_speaking.assert_not_called()
    assistant.event_manager.add_conversation_event.assert_not_called()
    assistant.event_manager.add_assistant_complete_event.assert_not_called()


@pytest.mark.parametrize('invalidate', ['interrupt_response', 'clear_conversation_state', 'reset_runtime_state'])
def test_invalidation_drops_late_model_tools(invalidate):
    request = ConversationEvent(kind='user', content='Run a test', responded_at=None)
    assistant = make_assistant([request])
    entered, release = ThreadEvent(), ThreadEvent()
    action = ChatCompletionMessageFunctionToolCall(
        id='call_test', type='function', function={'name': 'testAction', 'arguments': '{}'},
    )

    def generate(**kwargs):
        entered.set()
        assert release.wait(3)
        return None, [action], ModelUsageStats()

    assistant.action_manager.runAction = MagicMock()
    assistant.llmModel.generate.side_effect = generate
    async def scenario():
        worker = asyncio.create_task(assistant.reply({}))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            getattr(assistant, invalidate)()
            assistant.tts.abort.assert_called_once_with(preserve_retained=invalidate == 'interrupt_response')
            assert not assistant.is_replying and await assistant.reply({}) is None
        finally:
            release.set()
            await asyncio.wait_for(worker, 3)

    asyncio.run(scenario())
    assistant.action_manager.runAction.assert_not_called()
    assistant.event_manager.add_assistant_acting.assert_not_called()
    assistant.event_manager.add_tool_call.assert_not_called()


def test_tool_batch_drops_progress_and_results_from_inflight_tool_and_skips_remaining_tools():
    assistant = make_assistant([ConversationEvent(kind='user', content='Execute both', responded_at=None)])
    entered, release = ThreadEvent(), ThreadEvent()
    first, second = [ChatCompletionMessageFunctionToolCall(
        id=call_id, type='function', function={'name': 'testAction', 'arguments': '{}'},
    ) for call_id in ['first', 'second']]

    def run_action(action, states, processing_callback):
        entered.set()
        assert release.wait(3)
        processing_callback(action.id, action.function.name, 'Stale progress')
        return {'content': 'Stale result'}

    assistant.action_manager.runAction = MagicMock(side_effect=run_action)
    assistant.llmModel.generate.return_value = (None, [first, second], ModelUsageStats())
    async def scenario():
        worker = asyncio.create_task(assistant.reply({}))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            assistant.interrupt_response()
        finally:
            release.set()
            await asyncio.wait_for(worker, 3)

    asyncio.run(scenario())
    assert [call.args[0].id for call in assistant.action_manager.runAction.call_args_list] == ['first']
    assistant.event_manager.add_assistant_acting.assert_called_once_with()
    assistant.event_manager.add_tool_processing.assert_not_called()
    assistant.event_manager.add_tool_call.assert_not_called()


def test_tool_is_not_admitted_if_interrupted_while_preparing_its_description():
    assistant = make_assistant([ConversationEvent(kind='user', content='Run a test', responded_at=None)])
    entered, release = ThreadEvent(), ThreadEvent()
    action = ChatCompletionMessageFunctionToolCall(
        id='call_test', type='function', function={'name': 'testAction', 'arguments': '{}'},
    )

    def describe(action, states):
        entered.set()
        assert release.wait(3)
        return 'Obsolete action description'

    assistant.action_manager.getActionDesc = MagicMock(side_effect=describe)
    assistant.action_manager.runAction = MagicMock()
    assistant.llmModel.generate.return_value = (None, [action], ModelUsageStats())
    async def scenario():
        worker = asyncio.create_task(assistant.reply({}))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            assistant.interrupt_response()
        finally:
            release.set()
            await asyncio.wait_for(worker, 3)

    asyncio.run(scenario())
    assistant.tts.say.assert_not_called()
    assistant.action_manager.runAction.assert_not_called()
    assistant.event_manager.add_assistant_acting.assert_not_called()
    assistant.event_manager.add_tool_call.assert_not_called()


def test_plugin_retention_is_opt_in_and_only_interrupting_audible_lines_invalidate():
    assistant = make_assistant([ConversationEvent(kind='user', content='In progress')])
    assistant.event_manager.get_current_state.return_value = ([], {})
    helper = PluginHelper.__new__(PluginHelper)
    helper._assistant = assistant
    class CommentaryPlugin(PluginBase):
        def __init__(self):
            super().__init__(PluginManifest('{"guid":"commentary","name":"Commentary"}'))
            self.character = {'name': 'Commentary', 'avatar': 'commentary.png'}

    plugin = CommentaryPlugin()
    assistant._reply_task = MagicMock()

    helper.queue_utterance(plugin, LLMResponse(text='Silent'), speak=False, interrupt=True)
    helper.queue_utterance(plugin, LLMResponse(text='Ordinary'))
    ordinary = assistant.tts.say.call_args.kwargs
    helper.queue_utterance(plugin, LLMResponse(text='Retained'), retain_on_interrupt=True)
    retained = assistant.tts.say.call_args.kwargs
    assert ordinary['retain_on_interrupt'] is False and retained['retain_on_interrupt'] is True
    assert assistant.is_replying
    assistant.tts.abort.assert_not_called()

    helper.queue_utterance(plugin, LLMResponse(text='Interrupting'), interrupt=True)
    assistant.tts.abort.assert_called_once_with(preserve_retained=True)
    assert not assistant.is_replying and asyncio.run(assistant.reply({})) is None
    assert ordinary['drop_if']() and not retained['drop_if']()
    ordinary['on_start']()
    retained['on_start']()
    retained['on_start']()
    history = assistant.event_manager.add_conversation_event.call_args_list
    assert [(call.args[1], call.kwargs['plugin_guid'], call.kwargs['avatar_url']) for call in history] == [
        ('Silent', 'commentary', None), ('Retained', 'commentary', 'commentary.png'),
    ]
    assistant.clear_conversation_state()
    assert retained['drop_if']()


class CrewModel(ContextLLMModel):
    def generate(self, messages, tools=None, tool_choice=None):
        pytest.fail("Conversation went through the legacy message API")

    def generate_reply(self, context):
        self.context = context
        yield LLMResponse(text="Checking.", character_name="Pilot")
        yield ModelUsageStats(model_name="pilot", total_tokens=12)
        yield ToolCall(id="lookup", name="testAction", arguments={"system": "Sol"})
        yield LLMResponse(text="Ready.", character_name="Nav")
        yield ModelUsageStats(model_name="navigator", total_tokens=7)


def test_context_provider_builds_its_own_reply_and_interleaves_usage_and_actions(monkeypatch):
    earlier = ConversationEvent(kind="assistant", content="Standing by", character_name="Pilot", responded_at=1)
    request = ConversationEvent(kind="user", content="Report", responded_at=None, processed_at=2)
    assistant = make_assistant([earlier, request])
    assistant.config.update(
        commander_name="Alex", multicrew_enabled=True, active_characters=[1], active_character_index=0, use_action_cache_var=True,
        characters=[{"name": "Pilot", "character": "Fly."}, {"name": "Nav", "character": "Plot."}],
    )
    assistant.llmModel = CrewModel("crew")
    assistant.plugin_hooks.status_generators.append(lambda states: [("Traffic", "Clear")])
    assistant.get_status_context.return_value = StatusContext(systems={"Sol": {"name": "Sol"}})
    assistant.event_manager.get_latest_memories.return_value = [MemoryEvent(content="Earlier", metadata={}, embedding=[])]
    assistant.action_manager.predict_action = MagicMock()
    states = {"Location": {"StarSystem": "Sol"}}
    order = []
    lines = [MagicMock(wait_completed=AsyncMock()), MagicMock(wait_completed=AsyncMock())]

    def queue(response, states, **kwargs):
        order.append(response.character_name)
        return lines[0] if response.character_name == "Pilot" else lines[1]

    assistant.queue_model_line = queue
    assistant.action_manager.registerAction("testAction", "Test", {}, lambda args, states: order.append(args["system"]), "global")
    monkeypatch.setattr("src.lib.Assistant.log_llm_usage", lambda key, **kw: order.append(kw["model_usage"].total_tokens))
    asyncio.run(assistant.reply(states))

    assert order == ["Pilot", 12, "Sol", "Nav", 7]
    lines[1].wait_completed.assert_awaited_once()
    assistant.prompt_generator.generate_prompt.assert_not_called()
    assistant.action_manager.predict_action.assert_not_called()
    assistant.event_manager.add_tool_call.assert_called_once()
    context = assistant.llmModel.context
    assert context.commander_name == "Alex"
    assert context.characters == (("Pilot", "Fly."), ("Nav", "Plot."))
    assert context.events == [earlier, request]
    assert context.pending_events == [request] and context.pending_events[0] is context.events[1]
    assert context.memories[0].content == "Earlier"
    assert context.status.systems["Sol"]["name"] == "Sol"
    assert context.plugin_status == [("Traffic", "Clear")]
    assert context.tools == [{"name": "testAction", "description": "Test", "parameters": {}}]
    context.events[1].content = "Changed"
    context.projected_states["Location"].clear()
    context.tools[0]["parameters"]["changed"] = True
    assert request.content == "Report"
    assert states["Location"]["StarSystem"] == "Sol"
    assert assistant.action_manager.actions["testAction"]["tool"]["function"]["parameters"] == {}


def test_interrupted_context_provider_is_closed_and_late_results_are_discarded():
    assistant = make_assistant([ConversationEvent(kind="user", content="Report", responded_at=None)])
    assistant.config.update(commander_name="Alex", characters=[{"name": "Pilot"}])
    assistant.get_status_context.return_value = StatusContext()
    assistant.llmModel = CrewModel("crew")
    closed = ThreadEvent()

    def reply(context):
        try:
            assistant.interrupt_response()
            yield ToolCall(id="stale", name="testAction", arguments={})
            pytest.fail("Interrupted stream advanced")
        finally:
            closed.set()

    assistant.llmModel.generate_reply = reply
    asyncio.run(assistant.reply({}))
    assert closed.wait(2)
    assistant.event_manager.add_tool_call.assert_not_called()
    assistant.tts.say.assert_not_called()


def test_legacy_cached_action_runs_without_formatting_a_prompt():
    assistant = make_assistant([ConversationEvent(kind="user", content="Report", responded_at=None)])
    assistant.config["use_action_cache_var"] = True
    action = ChatCompletionMessageFunctionToolCall(
        id="cached", type="function", function={"name": "testAction", "arguments": "{}"},
    )
    assistant.action_manager.predict_action = MagicMock(return_value=[action])
    asyncio.run(assistant.reply({}))
    assistant.event_manager.add_tool_call.assert_called_once()
    assistant.llmModel.generate.assert_not_called()
    assistant.prompt_generator.generate_prompt.assert_not_called()


def test_legacy_provider_renders_captured_context_once_and_reports_prompt_usage(monkeypatch):
    from src.lib.projections.current_status import CurrentStatusState

    event = PluginEvent(plugin_event_name="Tower", plugin_event_content={"text": "Pad clear."})
    assistant = make_assistant([event, ConversationEvent(kind="user", content="Report", responded_at=None)])
    assistant.config.update(characters=[{"name": "Pilot", "character": "Assist {commander_name}."}])
    hooks = assistant.plugin_hooks
    status = MagicMock(return_value=[("Traffic", "Quiet")])
    prompt = MagicMock(return_value="Pad clear.")
    hooks.status_generators.append(status)
    hooks.register_event("Tower", lambda event: True, prompt)
    formatter = PromptGenerator("Wrong", "Stale profile", [], plugin_hooks=hooks)
    assistant.prompt_generator = formatter
    usage = MagicMock()
    monkeypatch.setattr("src.lib.Assistant.log_llm_usage", usage)
    asyncio.run(assistant.reply({"CurrentStatus": CurrentStatusState()}))

    messages = assistant.llmModel.generate.call_args.kwargs["messages"]
    assert messages[0]["role"] == "system" and "Assist Alex." in messages[0]["content"]
    assert "Quiet" in messages[1]["content"]
    assert sum("Pad clear." in m["content"] for m in messages) == 1
    assert messages[-1] == {"role": "user", "content": "Report"}
    assert formatter.previous_prompt_json
    assert formatter.commander_name == "Wrong"
    assert formatter.character_prompt == "Stale profile"
    status.assert_called_once()
    prompt.assert_called_once()
    assert usage.call_args.kwargs["prompt_usage"].system_chars == len(messages[0]["content"])


def test_legacy_provider_verifies_action_after_dispatch_with_original_system_prompt():
    event = ConversationEvent(kind="user", content="Report", responded_at=None)
    assistant = make_assistant([event])
    assistant.config["use_action_cache_var"] = True
    manager = assistant.action_manager
    manager.predict_action = MagicMock(return_value=None)
    manager.has_action_in_cache = MagicMock(return_value="suggested")
    manager.confirm_action_in_cache = MagicMock()
    action = ChatCompletionMessageFunctionToolCall(
        id="call", type="function", function={"name": "testAction", "arguments": "{}"},
    )
    assistant.llmModel.generate.return_value = (None, [action], ModelUsageStats())
    asyncio.run(assistant.reply({}))
    assistant.event_manager.add_tool_call.assert_called_once()
    manager.confirm_action_in_cache.assert_called_once()
    first, verification = assistant.llmModel.generate.call_args_list
    assert verification.kwargs["messages"] == [first.kwargs["messages"][0], {"role": "user", "content": "Report"}]
    assert verification.kwargs["tools"] == first.kwargs["tools"]


def test_silent_provider_wakes_chat_after_releasing_the_turn():
    assistant = make_assistant([ConversationEvent(kind="user", content="Report", responded_at=None)])
    assistant.config.update(commander_name="Alex", characters=[{"name": "Pilot"}])
    assistant.get_status_context.return_value = StatusContext()
    assistant.llmModel = CrewModel("crew")
    assistant.llmModel.generate_reply = MagicMock(return_value=iter(()))

    asyncio.run(assistant.reply({}))

    assistant.llmModel.generate_reply.assert_called_once()
    assistant.tts.say.assert_not_called()
    assert not assistant.is_replying


def test_cancel_blocked_provider_closes_on_its_thread_without_waiting_for_sdk():
    import threading

    assistant = make_assistant([ConversationEvent(kind="user", content="Report", responded_at=None)])
    assistant.config.update(commander_name="Alex", characters=[{"name": "Pilot"}])
    assistant.get_status_context.return_value = StatusContext()
    assistant.llmModel = CrewModel("crew")
    started, release, closed = ThreadEvent(), ThreadEvent(), ThreadEvent()
    threads = []

    def generate(context):
        threads.append(threading.get_ident())
        try:
            yield LLMResponse(text="First line")
            started.set()
            assert release.wait(5)
            yield LLMResponse(text="Obsolete")
        finally:
            threads.append(threading.get_ident())
            closed.set()

    assistant.llmModel.generate_reply = generate

    async def scenario():
        task = asyncio.create_task(assistant.reply({}))
        assert await asyncio.to_thread(started.wait, 2)
        assert assistant.tts.say.call_args.args == ("First line",)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 1)
        assert not assistant.is_replying and not closed.is_set()

    try:
        asyncio.run(scenario())
    finally:
        release.set()
    assert closed.wait(2)
    assert threads[0] == threads[1] != threading.get_ident()
    assistant.tts.say.assert_called_once()


def test_interruption_during_context_collection_skips_provider():
    assistant = make_assistant([ConversationEvent(kind="user", content="Report", responded_at=None)])

    async def scenario():
        started = asyncio.Event()

        async def collect(states):
            started.set()
            await asyncio.Future()

        assistant.get_status_context = collect
        reply = asyncio.create_task(assistant.reply({"Location": {"StarSystem": "Sol"}}))
        await started.wait()
        assistant.interrupt_response()
        await reply

    asyncio.run(asyncio.wait_for(scenario(), 2))
    assert not assistant.is_replying
    assistant.llmModel.generate.assert_not_called()
    assistant.tts.say.assert_not_called()


@pytest.mark.parametrize("invalidate", ["reset_runtime_state", "clear_conversation_state", "delete_logbook"])
def test_summary_invalidated_before_memory_commit(monkeypatch, invalidate):
    from src.lib.EventManager import EventManager

    assistant = make_assistant([])
    manager = assistant.event_manager
    manager.add_memory_event = EventManager.add_memory_event.__get__(manager)
    assistant.embeddingModel = MagicMock()
    entered, release = ThreadEvent(), ThreadEvent()

    def block():
        entered.set()
        assert release.wait(5)

    def summarize(memory):
        if invalidate != "delete_logbook":
            block()
        return "old conversation", {"time_until": 1}

    def embed(*args, **kwargs):
        if invalidate == "delete_logbook":
            block()
        return "model", [1.0]

    assistant._summarize = summarize
    monkeypatch.setattr("src.lib.Assistant.create_embedding_with_usage", embed)

    async def scenario():
        task = asyncio.create_task(assistant.summarize_memory([], assistant._memory_generation))
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            getattr(assistant, invalidate)()
        finally:
            release.set()
        await task

    asyncio.run(scenario())
    if invalidate == "delete_logbook":
        manager.long_term_memory.delete_all.assert_called_once()
    manager.long_term_memory.store.assert_not_called()
    manager.incoming.put.assert_not_called()
    manager.short_term_memory.memorize_before.assert_not_called()


def test_repeated_interruptions_bound_provider_workers_until_iterators_close():
    import threading

    assistant = make_assistant([ConversationEvent(kind="user", content="Report", responded_at=None)])
    assistant.config.update(characters=[{"name": "Pilot"}])
    assistant.llmModel = CrewModel("crew")
    started, closed = [], []
    release = ThreadEvent()

    def generate(context):
        started.append(threading.get_ident())
        try:
            assert release.wait(5)
            yield LLMResponse(text="Obsolete")
        finally:
            closed.append(threading.get_ident())

    assistant.llmModel.generate_reply = generate

    async def scenario():
        try:
            for index in range(6):
                assistant.reply_pending = True
                task = asyncio.create_task(assistant.reply({}))
                await asyncio.sleep(0)
                while len(started) < min(index + 1, 2):
                    await asyncio.sleep(0.001)
                assistant.interrupt_response()
                await asyncio.wait_for(task, 1)
            assert len(started) == 2
            assert not closed
        finally:
            release.set()
        async with assistant._model_slots, assistant._model_slots:
            assert sorted(started) == sorted(closed)

    asyncio.run(asyncio.wait_for(scenario(), 3))
    assistant.tts.say.assert_not_called()
