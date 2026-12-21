"""Reliable routing (Groq 400 tool_use_failed repair, retries, lenient schemas, the capability guard, taking turns
between Groq and Gemini), the tu/tum grammar fix, and the editing commands (keys and UI Automation mocked).

Regression from a real log (2026-12-02), after "photos ko delete karna hai":
    You said: sabka main karungi to tum kya karoge deleted
    [ai] Groq (qwen/qwen3.8-27b) routing: HTTP 400 ... tool web_search ... missing properties: 'query'
    Jarvis: Main sirf bata sakta hoon ki kya karna hai, par khud delete nahi kar sakta.
    Jarvis: Tu delete kar lo, main yahan hoon.
"""
import json

import pytest
from helpers import StreamResponse, gemini_stream, make_ctx, openai_stream

import config
from jarvis import actions, grammar, http, intent
from jarvis.router import handle
from jarvis.skills import ai, app_agent, editing, files, system

GROQ = "https://api.groq.com/openai/v1"
PHOTOS_TURN = {"you": "photos ko delete karna hai", "skill": "ai", "understood": "photos ko delete karna hai",
               "jarvis": "Photos app mein delete ka icon dabao."}
REGRESSION = "sabka main karungi to tum kya karoge deleted"


class Response:
    def __init__(self, data=None, status=200, text=None):
        self.status_code, self._data = status, data
        self.text = text if text is not None else json.dumps(data)

    def json(self):
        return self._data


def groq_tool(name, **args):
    return Response({"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}}]})


def tool_failed(generation, message="tool call validation failed"):
    body = {"error": {"message": message, "type": "invalid_request_error", "code": "tool_use_failed",
                      "failed_generation": generation}}
    return Response(status=400, text=json.dumps(body))


@pytest.fixture
def backends(monkeypatch):
    """Groq main (router and chat), Gemini backup. Queue responses in backends['groq'] / ['gemini']."""
    monkeypatch.setattr(config, "AI_ROUTING", True)
    monkeypatch.setattr(config, "AI_API_KEY", "groq-test-key")
    monkeypatch.setattr(config, "AI_PROVIDER", "openai")
    monkeypatch.setattr(config, "AI_BASE_URL", GROQ)
    monkeypatch.setattr(config, "AI_MODEL", "qwen/qwen3.8-27b")
    monkeypatch.setattr(config, "AI_ROUTER_MODEL", "")
    monkeypatch.setattr(config, "AI_ROUTER_FALLBACK_MODEL", "")
    monkeypatch.setattr(config, "AI_REASONING_EFFORT", "none")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "gemini-test-key")
    queues = {"groq": [], "gemini": [], "calls": []}

    def post(url, payload, headers=None, timeout=None):
        who = "gemini" if "generativelanguage.googleapis.com" in url else "groq"
        queues["calls"].append({"who": who, "payload": payload})
        if not queues[who]:
            pytest.fail(f"unexpected request to {who}")
        response = queues[who].pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(http, "post_json", post)
    monkeypatch.setattr(http, "post_stream", post)
    monkeypatch.setattr(http, "get_json", lambda *a, **k: {"data": []})
    return queues


def offered(call):
    return [t["function"]["name"] for t in call["payload"]["tools"]]


# ---------------------------------------------------------------- repairing malformed tool calls
@pytest.mark.parametrize("generation, expected", [
    ('<tool_call>\n<function=web_search>\n<parameters>\n{"query": "delete all photos"}\n</parameter>\n</function>\n'
     '</tool_call>', ("web_search", {"query": "delete all photos"})),  # seen live from qwen
    ("<function=set_alarm>\n<parameter=time>\n6 am\n</parameter>\n</function>", ("set_alarm", {"time": "6 am"})),
    ('{"name": "volume", "arguments": "{\\"direction\\": \\"down\\"}"}', ("volume", {"direction": "down"})),
    ("I think you should search the web", None),
])
def test_failed_generations_are_parsed(generation, expected):
    assert intent.parse_failed_generation(generation) == expected


def test_missing_query_is_filled_with_the_command():
    body = json.dumps({"error": {"message": "parameters for tool web_search did not match schema: errors: "
                                            "[missing properties: 'query']", "code": "tool_use_failed",
                                 "failed_generation": "<function=web_search>\n<parameters>\n{}\n</parameter>"}})
    decision = intent.repair_failed_call(400, body, ["web_search"], "gold ka rate kya hai")
    assert decision == ("tool", "web_search", {"query": "gold ka rate kya hai"})


@pytest.mark.parametrize("invented, real", [("keyboard_action", "keyboard_shortcut"), ("app_task", "app_agent"),
                                            ("webollar", "web_search"), ("web_serch", "web_search")])
def test_invented_tool_names_map_to_the_offered_tool(invented, real):
    names = ["keyboard_shortcut", "app_agent", "web_search"]
    args = {"action": "undo"} if real == "keyboard_shortcut" else {"app": "notepad", "task": "x"} \
        if real == "app_agent" else {"query": "x"}
    assert intent.repair_call(invented, args, names, "undo karo")[1] == real


def test_wrong_types_are_coerced():
    decision = intent.repair_call("volume", {"direction": "DOWN", "amount": "20"}, ["volume"], "awaaz kam")
    assert decision == ("tool", "volume", {"direction": "down", "amount": 20})


def test_a_call_that_cant_be_made_valid_is_not_run():
    assert intent.repair_call("set_alarm", {}, ["set_alarm"], "alarm") is None          # time is required
    assert intent.repair_call("commentary", {"x": 1}, ["web_search"], "hi") is None     # nothing like it offered
    assert intent.repair_call("delete_file", {}, ["delete_file"], "delete it") is None  # risky: no default name


def test_a_400_is_repaired_and_runs(backends, monkeypatch):
    seen = []
    monkeypatch.setattr(app_agent, "run", lambda ctx, app, task: seen.append((app, task)) or "Ho gaya.")
    backends["groq"].append(tool_failed('<function=app_task>\n<parameters>\n{"app": "notepad", "task": "write hi"}'
                                        "\n</parameter>", "attempted to call tool 'app_task' which was not in "
                                                          "request.tools"))
    assert intent.resolve(make_ctx(), "notepad mein hi likh ke dikhao") == "app agent"
    assert seen == [("notepad", "write hi")]


def test_unrepairable_retries_once_then_the_fallback_model_then_keywords(backends):
    broken = '<function=???>'
    backends["groq"] += [tool_failed(broken), tool_failed(broken), tool_failed(broken)]
    decision = intent.decide(make_ctx(), "iphone ka price google kar")
    models = [c["payload"]["model"] for c in backends["calls"]]
    assert models == [config.GROQ_ROUTER_MODEL, config.GROQ_ROUTER_MODEL, config.GROQ_ROUTER_FALLBACK]
    assert decision == ("tool", "web_search", {"query": "iphone ka price google kar"})  # keywords, not chat


def test_the_fallback_model_gets_a_reasoning_effort_it_accepts(backends):
    backends["groq"] += [tool_failed("<function=???>"), tool_failed("<function=???>"), groq_tool("timer",
                                                                                                 duration="5 minutes")]
    assert intent.decide(make_ctx(), "paanch minute ka timer chala") == ("tool", "timer", {"duration": "5 minutes"})
    assert backends["calls"][-1]["payload"]["reasoning_effort"] == "low"  # gpt-oss rejects "none"


def test_single_text_params_are_optional_and_default_to_the_command():
    schemas = {name: s for name, _, s, _ in intent.tools()}
    assert schemas["web_search"]["required"] == [] and "default" in schemas["web_search"]["properties"]["query"][
        "description"]
    assert schemas["take_note"]["required"] == []
    assert schemas["type_text"]["required"] == ["text"]      # risky: never "type the whole command"
    assert schemas["delete_file"]["required"] == ["name"]


def test_on_groq_the_router_uses_the_benchmarked_model(backends, monkeypatch):
    assert intent.router_model() == config.GROQ_ROUTER_MODEL
    monkeypatch.setattr(config, "AI_BASE_URL", "https://api.openai.com/v1")
    assert intent.router_model() == config.AI_MODEL and intent.router_fallback_model() == ""
    monkeypatch.setattr(config, "AI_ROUTER_MODEL", "my/router")
    assert intent.router_model() == "my/router"


# ---------------------------------------------------------------- Jarvis knows what it can do
def test_capabilities_come_from_the_registry_and_reach_both_prompts():
    from jarvis import router

    text = intent.capability_text()
    assert "delete files" in text.replace("/", " ").replace("move zip delete", "delete") or "delete" in text
    assert "Never say you can't" in text
    for category in {sk.category for sk in router.SKILLS} - intent.CAPABILITY_SKIP:
        assert category in intent.CATEGORY_SUMMARY, f"add a one-line summary for {category!r}"
    assert "Never say you can't" in ai.system_prompt()
    assert "Never say you can't" in intent.system_text(make_ctx())


def test_regression_sabka_deleted_is_done_not_refused(backends, monkeypatch):
    """The real log: after "photos ko delete karna hai", the reply said Jarvis can't delete. The capability guard
    re-routes once with the tools that can delete, and the app agent does it."""
    seen = []
    monkeypatch.setattr(app_agent, "run", lambda ctx, app, task: seen.append((app, task)) or "Delete kar diya.")
    ctx = make_ctx()
    ctx.state["turns"] = [PHOTOS_TURN]
    backends["groq"] += [
        groq_tool("reply", text="Main sirf bata sakta hoon, par khud delete nahi kar sakta. Tu delete kar lo."),
        groq_tool("app_agent", app="photos", task="delete the photo that is open"),
    ]
    handle(ctx, REGRESSION)
    assert seen == [("photos", "delete the photo that is open")]
    assert not any("nahi kar sakta" in s for s in ctx.voice.said)
    forced = offered(backends["calls"][1])
    assert {"delete_file", "app_agent"} <= set(forced) and "web_search" not in forced


@pytest.mark.parametrize("provider", ["groq", "gemini"])
def test_the_chat_guard_reroutes_a_refusal_from_either_ai(backends, monkeypatch, provider):
    seen = []
    monkeypatch.setattr(app_agent, "run", lambda ctx, app, task: seen.append((app, task)) or "Ho gaya.")
    refusal = "Main ye delete nahi kar sakta. Tu khud kar le."
    if provider == "groq":
        backends["groq"].append(openai_stream(refusal))
    else:
        backends["groq"].append(StreamResponse(status_code=429, text='{"error":{"message":"tokens per minute"}}'))
        backends["gemini"].append(gemini_stream(refusal))
    backends["groq"].append(groq_tool("app_agent", app="photos", task="delete this photo"))
    ctx = make_ctx()
    assert ai.ai(ctx, "photos app mein ye photo delete karo") == ""
    assert seen == [("photos", "delete this photo")] and refusal.split(".")[0] not in " ".join(ctx.voice.said)


def test_a_refusal_about_something_jarvis_cant_do_stands(backends):
    backends["groq"].append(openai_stream("Pizza order nahi kar sakta, par Swiggy khol sakta hoon."))
    ctx = make_ctx()
    ai.ai(ctx, "ek pizza le aao yaar")
    assert any("Pizza order" in s for s in ctx.voice.said) and len(backends["calls"]) == 1


# ---------------------------------------------------------------- taking turns: Groq, Gemini, Groq...
def test_calls_alternate_between_groq_and_gemini_without_announcing(backends, monkeypatch):
    monkeypatch.setattr(config, "AI_ALTERNATE", True)
    monkeypatch.setattr(ai, "_turn", {"next": 0})
    backends["groq"].append(openai_stream("Groq here, all good."))
    backends["gemini"].append(gemini_stream("Gemini here, all good."))
    ctx = make_ctx()
    ai.ai(ctx, "say something nice about mondays")
    ai.ai(ctx, "say something nice about tuesdays")
    assert [c["who"] for c in backends["calls"]] == ["groq", "gemini"]
    assert not any("backup" in s.lower() for s in ctx.voice.said)


def test_taking_turns_still_falls_over(backends, monkeypatch):
    monkeypatch.setattr(config, "AI_ALTERNATE", True)
    monkeypatch.setattr(ai, "_turn", {"next": 1})  # Gemini's turn, but it's down
    backends["gemini"] += [StreamResponse(status_code=503, text="unavailable")] * 2  # once more, then Groq
    backends["groq"].append(openai_stream("Groq covered it."))
    ctx = make_ctx()
    ai.ai(ctx, "say something nice about mondays")
    assert "Groq covered it." in ctx.voice.said


# ---------------------------------------------------------------- tu / tum
@pytest.mark.parametrize("before, after", [
    ("Tu delete kar lo, main yahan hoon.", "Tu delete kar le, main yahan hoon."),
    ("Tu khud kar do.", "Tu khud kar de."),
    ("Tu button dabao aur save karo.", "Tu button daba aur save kar."),
    ("Tera kaam ho gaya, ab photo kholo.", "Tera kaam ho gaya, ab photo khol."),
    ("Tu do minute ruk ja.", "Tu do minute ruk ja."),         # "do" = two
    ("Tum delete kar lo.", "Tum delete kar lo."),             # tum stays tum
    ("Aap save kar lo.", "Aap save kar lo."),
    ("Main kar dunga, tum bas dekho.", "Main kar dunga, tum bas dekho."),
    ("Delete kar lo.", "Delete kar lo."),                      # nobody addressed as tu
])
def test_tu_with_tum_imperatives_is_fixed(before, after):
    assert grammar.fix_imperatives(before) == after


def test_the_fix_runs_on_spoken_replies():
    assert grammar.fix("Tu delete kar lo, main yahan hoon.").startswith("Tu delete kar le")


# ---------------------------------------------------------------- editing commands (keys mocked)
@pytest.fixture
def temp_is_safe(monkeypatch, tmp_path):
    """pytest's temp folder is under AppData, which Jarvis rightly refuses: allow it for these tests only."""
    for name in ("is_protected", "is_system"):
        real = getattr(actions, name)
        monkeypatch.setattr(actions, name, lambda path, real=real: False if str(path).startswith(str(tmp_path)) else
                            real(path))


@pytest.fixture
def keys(monkeypatch):
    """Windows, a plain window in front; records key presses. editing.text['now'] is the focused text."""
    class Pressed(list):
        pass

    pressed = Pressed()
    monkeypatch.setattr(system, "IS_WINDOWS", True)
    monkeypatch.setattr(system, "press", lambda key, presses=1: pressed.append((key, presses)))
    monkeypatch.setattr(system, "hotkey", lambda *k: pressed.append(k))
    monkeypatch.setattr(editing.kb, "front_window", lambda: None)
    state = {"now": "hello world jarvis"}
    monkeypatch.setattr(editing, "focused_text", lambda: state["now"])

    def paste(text):
        pressed.append(("paste", text))
        state["now"] = text

    monkeypatch.setattr(editing, "paste", paste)
    monkeypatch.setattr(editing.time, "sleep", lambda s: None)
    pressed.text = state
    return pressed


@pytest.mark.parametrize("command, expected", [
    ("delete last word", [("ctrl", "backspace")]),
    ("delete this word", [("ctrl", "backspace")]),
    ("ye word mita do", [("ctrl", "backspace")]),
    ("delete last 3 words", [("ctrl", "backspace")] * 3),
    ("delete this line", [("end", 1), ("shift", "home"), ("delete", 1), ("backspace", 1)]),
    ("last line hata do", [("ctrl", "end"), ("end", 1), ("shift", "home"), ("delete", 1), ("backspace", 1)]),
    ("backspace 5 times", [("backspace", 5)]),
    ("5 baar backspace", [("backspace", 5)]),
    ("new line", [("enter", 1)]),
    ("make this bold", [("ctrl", "b")]),
    ("bold kar do", [("ctrl", "b")]),
    ("make it italic", [("ctrl", "i")]),
    ("undo", [("ctrl", "z")]),
    ("redo", [("ctrl", "y")]),
    ("save it", [("ctrl", "s")]),
])
def test_editing_keys(keys, command, expected):
    handle(make_ctx(), command)
    assert list(keys) == expected


@pytest.mark.parametrize("command", ["delete everything", "select all and delete", "sab delete kar do"])
def test_deleting_a_little_text_needs_no_question(keys, command):
    ctx = make_ctx()
    handle(ctx, command)
    assert list(keys) == [("ctrl", "a"), ("delete", 1)] and not ctx.voice.said


def test_deleting_a_lot_of_text_asks_first(keys):
    keys.text["now"] = "x" * 500
    ctx = make_ctx(["nahi"])
    handle(ctx, "sab delete kar do")
    assert list(keys) == [] and "500" in ctx.voice.said[0]
    handle(make_ctx(["haan"]), "delete everything")
    assert list(keys) == [("ctrl", "a"), ("delete", 1)]


def test_text_that_cant_be_measured_asks_first(keys, monkeypatch):
    monkeypatch.setattr(editing, "focused_text", lambda: None)
    handle(make_ctx(["no"]), "delete everything")
    assert list(keys) == []


@pytest.mark.parametrize("command", ["replace hello with hi", "isme hello ko hi kar de"])
def test_replace_pastes_the_new_text_and_checks_it(keys, command):
    ctx = make_ctx()
    handle(ctx, command)
    assert list(keys) == [("ctrl", "a"), ("paste", "hi world jarvis")]
    assert "'hello'" in ctx.voice.last and actions.last_undoable() is not None


def test_replace_keeps_the_capitals_spoken(keys):
    keys.text["now"] = "Hello World"
    handle(make_ctx(), "replace World with Team")
    assert keys[-1] == ("paste", "Hello Team")


def test_replace_says_when_the_text_isnt_there(keys):
    ctx = make_ctx()
    handle(ctx, "replace banana with apple")
    assert list(keys) == [] and "banana" in ctx.voice.last


def test_replace_where_text_cant_be_read_uses_the_app_agent(keys, monkeypatch):
    import types

    seen = []
    monkeypatch.setattr(editing, "focused_text", lambda: None)
    monkeypatch.setattr(editing.kb, "front_window", lambda: types.SimpleNamespace(exe="winword.exe", is_banking=False,
                                                                                  is_terminal=False, title="Doc"))
    monkeypatch.setattr(app_agent, "run", lambda ctx, app, task: seen.append((app, task)) or "Done.")
    handle(make_ctx(), "replace hello with hi")
    assert seen == [("word", "replace every 'hello' with 'hi'")]


def test_editing_keys_are_refused_in_a_terminal(keys, monkeypatch):
    import types

    monkeypatch.setattr(editing.kb, "front_window", lambda: types.SimpleNamespace(exe="windowsterminal.exe",
                                                                                  is_banking=False, is_terminal=True,
                                                                                  title="Terminal"))
    ctx = make_ctx()
    handle(ctx, "delete last word")
    assert list(keys) == [] and "terminal" in ctx.voice.last


def test_save_as_fills_the_dialog(keys, monkeypatch):
    from jarvis import uia

    typed, state = [], {"open": True}
    monkeypatch.setattr(uia, "set_text", lambda box, text: typed.append(text))
    monkeypatch.setattr(uia, "find", lambda *a, **k: [])
    monkeypatch.setattr(editing, "_dialog_box", lambda: (object(), "box" if state["open"] else None))
    real_press = system.press

    def press(key, presses=1):
        real_press(key, presses)
        if key == "enter":
            state["open"] = False

    monkeypatch.setattr(system, "press", press)
    ctx = make_ctx()
    handle(ctx, "save as Shopping List")
    assert keys[0] == ("ctrl", "shift", "s") and typed == ["Shopping List"] and "Shopping List" in ctx.voice.last


# ---------------------------------------------------------------- files
def test_delete_this_file_uses_the_explorer_selection_and_asks(keys, monkeypatch, tmp_path, temp_is_safe):
    target = tmp_path / "jarvis-test.txt"
    target.write_text("x")
    trashed = []
    monkeypatch.setattr(editing, "explorer_selection", lambda: [target])
    monkeypatch.setattr(files, "trash", trashed.append)
    ctx = make_ctx(["haan"])
    handle(ctx, "ye file delete kar")
    assert trashed == [target] and "Recycle Bin" in ctx.voice.said[0]
    assert "Recycle Bin" in actions.last_undoable().undo_text


def test_delete_this_file_without_explorer_asks_which(keys, monkeypatch):
    monkeypatch.setattr(editing, "explorer_selection", lambda: None)
    ctx = make_ctx()
    handle(ctx, "delete this file")
    assert "Explorer" in ctx.voice.last


def test_system_folders_are_never_touched(keys, monkeypatch):
    from pathlib import Path

    monkeypatch.setattr(editing, "explorer_selection", lambda: [Path(r"C:\Windows\System32\drivers\etc\hosts")])
    ctx = make_ctx(["haan"])
    handle(ctx, "delete this file")
    assert "system folders" in ctx.voice.last


def test_edit_a_text_file_with_a_backup_and_undo(keys, monkeypatch, tmp_path, temp_is_safe):
    path = tmp_path / "notes.txt"
    path.write_text("price 5\nqty 5\n", encoding="utf-8")
    monkeypatch.setattr(files, "resolve", lambda ctx, query, verb="open", wants_dir=None:
                        files.Entry(str(path), path.stat().st_mtime, False))
    ctx = make_ctx(["haan"])
    handle(ctx, "notes.txt mein 5 ko 6 kar de")
    assert path.read_text(encoding="utf-8") == "price 6\nqty 6\n"
    assert "2" in ctx.voice.said[0] and len(list(editing.backup_dir().iterdir())) == 1
    handle(make_ctx(["haan"]), "undo that")
    assert path.read_text(encoding="utf-8") == "price 5\nqty 5\n"


def test_edit_a_file_asks_and_no_changes_nothing(keys, monkeypatch, tmp_path, temp_is_safe):
    path = tmp_path / "notes.txt"
    path.write_text("a", encoding="utf-8")
    monkeypatch.setattr(files, "resolve", lambda *a, **k: files.Entry(str(path), 0, False))
    handle(make_ctx(["nahi"]), "edit notes.txt and change a to b")
    assert path.read_text(encoding="utf-8") == "a"


def test_office_files_are_edited_by_the_app_agent_after_asking(keys, monkeypatch, tmp_path, temp_is_safe):
    path = tmp_path / "report.docx"
    path.write_bytes(b"PK")
    seen, opened = [], []
    monkeypatch.setattr(files, "resolve", lambda *a, **k: files.Entry(str(path), 0, False))
    monkeypatch.setattr(files, "open_path", opened.append)
    monkeypatch.setattr(app_agent, "run", lambda ctx, app, task: seen.append((app, task)) or "Done.")
    handle(make_ctx(["haan"]), "edit report.docx and change 2025 to 2026")
    assert opened == [path] and seen == [("word", "replace every '2025' with '2026', then save")]


def test_delete_the_file_x_finds_x(monkeypatch):
    asked = []
    monkeypatch.setattr(files, "resolve", lambda ctx, query, verb="open", wants_dir=None: asked.append(query) or
                        (_ for _ in ()).throw(files.SpokenError("stop")))
    handle(make_ctx(), "delete the file budget")
    handle(make_ctx(), "delete jarvis-test file")
    assert asked == ["budget", "jarvis-test"]


# ---------------------------------------------------------------- the AI's edit_text tool
def test_the_edit_text_tool_runs_directly(keys, backends):
    backends["groq"].append(groq_tool("edit_text", action="replace", text="hello", new_text="hi"))
    assert intent.resolve(make_ctx(), "pehla shabd hello hai usko hi bana do") == "edit text"
    assert keys[-1] == ("paste", "hi world jarvis")


def test_a_file_made_after_the_last_index_scan_is_still_found(monkeypatch, tmp_path, temp_is_safe):
    """Live: "delete jarvis-test file" right after creating it on the Desktop said it couldn't find it."""
    made = tmp_path / "jarvis-test.txt"
    made.write_text("x")
    monkeypatch.setattr(files, "known_folders", lambda: {"Desktop": tmp_path})
    monkeypatch.setattr(files, "index_roots", lambda: [])  # the index knows nothing about it yet
    entry = files.resolve(make_ctx(), "jarvis-test", "open")
    assert entry.path == str(made)
