from ..ActionManager import ActionManager
from ..EventManager import EventManager
from ..projections.quests import Quests


def register_call_actions(
    actionManager: ActionManager,
    eventManager: EventManager,
    quests: Quests,
) -> None:
    def pause_call(args, projected_states):
        if not quests.is_call_active(projected_states.get('Quests')):
            return "No active call to pause."
        eventManager.add_quest_event({"event": "QuestEvent", "action": "pause_call"})
        return "Call paused (muted). Control returned to the ship AI until resumed."

    def resume_call(args, projected_states):
        if not quests.is_call_paused(projected_states.get('Quests')):
            return "No paused call to resume."
        eventManager.add_quest_event({"event": "QuestEvent", "action": "resume_call"})
        return "Call resumed. You are back on the comms call."

    def hang_up_call(args, projected_states):
        if not quests.has_call(projected_states.get('Quests')):
            return "No active call to hang up."
        eventManager.add_quest_event({"event": "QuestEvent", "action": "hang_up_call"})
        return "Call ended. Returned to normal ship AI mode."

    actionManager.registerAction(
        "pause_call",
        "Pause or mute the current comms call and temporarily return control to the ship AI. The call can be resumed later.",
        {"type": "object", "properties": {}},
        pause_call,
        action_type="call",
        is_enabled=quests.is_call_active,
        cache_prefill={
            "pause call": {},
            "pause the call": {},
            "mute call": {},
            "mute the call": {},
            "put the call on hold": {},
        },
    )

    actionManager.registerAction(
        "resume_call",
        "Resume or unmute the paused comms call and return to speaking with the callers.",
        {"type": "object", "properties": {}},
        resume_call,
        action_type="call",
        is_enabled=quests.is_call_paused,
        cache_prefill={
            "resume call": {},
            "resume the call": {},
            "unmute call": {},
            "unmute the call": {},
            "return to the call": {},
        },
    )

    actionManager.registerAction(
        "hang_up_call",
        "Hang up and end the current comms call, returning to normal mode.",
        {"type": "object", "properties": {}},
        hang_up_call,
        action_type="call",
        is_enabled=quests.has_call,
        cache_prefill={
            "hang up": {},
            "hang up the call": {},
            "end call": {},
            "end the call": {},
            "disconnect call": {},
        },
    )
