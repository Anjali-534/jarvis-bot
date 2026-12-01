"""Every AI tool's command is accepted by its own skill.

The log that started this: the AI called app_agent(app="whatsapp", task="search for contact named Anjali didi"),
which became "in whatsapp, search for contact named anjali didi", which no skill accepted, so Jarvis ignored it.
Here, for EVERY tool, sample arguments (every enum value, required-only and all) are turned into its command and
the tool's skill (or one of its also= skills) must accept it; tools with run_args are called with the arguments
directly instead.
"""
import itertools

import pytest

from jarvis import intent

SAMPLES = {
    "amount": 30, "app": "spotify", "contact": "riya", "day": "tomorrow", "delay": "10 minutes",
    "destination": "documents", "duration": "5 minutes", "event": "my 5 pm meeting", "fact": "dhruv's birthday is 12 feb",
    "label": "gym", "message": "i'll be late", "name": "my resume", "new_name": "ideas.txt", "number": "9876543210",
    "page": "display", "place": "mumbai", "project": "acme", "query": "chill lofi music", "repeat": "every weekday",
    "subject": "trip", "target": "chrome", "task": "write hello", "text": "hello", "time": "7 am", "title": "dentist",
    "to": "dhruv", "topic": "dhruv birthday", "when": "tomorrow at 5 pm", "which": "7 am",
}
PER_TOOL = {  # where the generic sample isn't what the AI would send for this tool
    "routine": {"name": "work mode"}, "save_contact": {"name": "riya"}, "contact_number": {"name": "riya"},
    "update_contact": {"name": "riya"}, "delete_contact": {"name": "riya"}, "reminder": {"when": "in 10 minutes"},
    "rename_file": {"name": "notes.txt"}, "move_file": {"name": "resume"}, "delete_file": {"name": "old notes.txt"},
    "app_agent": {"task": "search for hello"}, "set_alarm": {"time": "tomorrow at 7 am"},
}


def sample(tool, key, spec):
    if isinstance(spec, list):
        return spec[0]
    if isinstance(spec, tuple) and spec and spec[0] == "integer":
        return 30
    return PER_TOOL.get(tool, {}).get(key, SAMPLES.get(key, "test"))


def argument_sets(tool, params):
    """Required-only, all, and each enum value in turn."""
    full = {k.rstrip("?"): sample(tool, k.rstrip("?"), v) for k, v in params.items()}
    required = {k: v for k, v in full.items() if f"{k}?" not in params}
    sets = [required, full]
    for key, spec in params.items():
        if isinstance(spec, list):
            for value in spec:
                sets.append({**full, key.rstrip("?"): value})
    unique = []
    for args in sets:
        if args not in unique:
            unique.append(args)
    return unique


CASES = [(name, sk, args) for name, _, _, sk in intent.tools() for args in argument_sets(name, sk.params or {})]


@pytest.mark.parametrize("name, sk, args", CASES, ids=[f"{n}-{i}" for (n, _, _), i in
                                                       zip(CASES, itertools.count())])
def test_every_tool_command_is_accepted_by_its_skill(name, sk, args):
    if sk.run_args is not None:
        return  # called with the arguments directly (see test_direct_tools_run_with_their_arguments)
    command = intent.canonical(sk, args)
    assert command, f"{name}{args} produced no command"
    target, _ = intent.target_for(sk, command)
    assert target is not None, f"{name}{args} -> {command!r}: not accepted by {sk.name} or {sk.also}"


def test_app_agent_cannot_be_asked_for_an_app_it_rejects():
    sk = next(t[3] for t in intent.tools() if t[0] == "app_agent")
    assert "whatsapp" not in sk.params["app"]
    for app in sk.params["app"]:
        command = intent.canonical(sk, {"app": app, "task": "search for anjali didi"})
        assert intent.target_for(sk, command)[0] is not None, command


def test_direct_tools_run_with_their_arguments(monkeypatch):
    """whatsapp_message is called with the AI's arguments: no text round trip at all."""
    from helpers import make_ctx

    from jarvis.skills import whatsapp

    seen = []
    monkeypatch.setattr(whatsapp, "handle_request", lambda ctx, request: seen.append(request) or "ok")
    sk = next(t[3] for t in intent.tools() if t[0] == "whatsapp_message")
    assert sk.run_args(make_ctx(), {"contact": "Anjali Didi", "message": "hi"}) == "ok"
    assert sk.run_args(make_ctx(), {"contact": "Anjali Didi", "action": "open"}) == "ok"
    assert sk.run_args(make_ctx(), {"contact": "myself", "message": "test"}) == "ok"
    assert [(r.contact, r.message, r.action) for r in seen] == [
        ("anjali didi", "hi", "send"), ("anjali didi", None, "open"), ("__self__", "test", "send")]
