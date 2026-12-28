"""The careful app agent: "In <app>, <do something>" / "<app> mein <kuch kar>".

    "notepad mein likh 'shopping list'", "calculator mein 45 into 12 kar",
    "chrome mein new tab khol aur youtube search kar lofi", "settings mein bluetooth wala page khol"

Jarvis focuses the app, reads its UI Automation tree as compact text (control type, name, enabled; at most 150
elements), sends it with the request to the AI and gets back ONE step: click element N, type text, press a key,
or done. It runs that step, reads the tree again, and repeats, at most 10 steps.

Safety, enforced here and not left to the AI:
* every step is announced in the terminal (and the action log);
* anything that sends, buys, deletes, submits or changes account settings is confirmed first;
* passwords, OTPs, PINs and card or bank details are never typed, and password boxes are never filled;
* banking and payment apps and pages are refused;
* "Hey Jarvis, ruk" (stop, bas, cancel, rehne de), Ctrl+Alt+J, or "ruk" from the phone stops it between steps
  and mid-typing (jarvis.stop_listener);
* an app that exposes nothing useful through UI Automation is reported, never clicked at random.
"""
import json
import logging
import re
import threading
import time

import config
from jarvis import actions, persona, stop_listener, turns, uia
from jarvis.router import SpokenError, skill

log = logging.getLogger(__name__)

MAX_STEPS = 10
STEP_PAUSE = 0.8
OPEN_TIMEOUT = 10
STOP = stop_listener.ABORT  # shared: Ctrl+Alt+J, "Hey Jarvis, ruk", or "ruk" from the phone
RUNNING = threading.Event()

# Apps the agent may drive (spoken name -> what to search for). Apps with their own skills (WhatsApp, Spotify,
# VS Code) and terminals are left to those skills.
APPS = {
    "notepad": "notepad", "calculator": "calculator", "calc": "calculator", "chrome": "chrome",
    "google chrome": "chrome", "edge": "edge", "microsoft edge": "edge", "firefox": "firefox", "brave": "brave",
    "settings": "settings", "windows settings": "settings", "paint": "paint", "ms paint": "paint",
    "file explorer": "file explorer", "explorer": "file explorer", "word": "word", "microsoft word": "word",
    "excel": "excel", "microsoft excel": "excel", "powerpoint": "powerpoint", "outlook": "outlook",
    "teams": "teams", "microsoft teams": "teams", "clock": "clock", "photos": "photos",
    "task manager": "task manager", "control panel": "control panel", "camera": "camera", "telegram": "telegram",
    "discord": "discord", "zoom": "zoom", "sticky notes": "sticky notes", "snipping tool": "snipping tool",
}
NOT_AGENT = {"whatsapp", "spotify", "vs code", "vscode", "code", "terminal", "cmd", "command prompt", "powershell",
             "windows terminal"}
BANKING = re.compile(r"\b(?:bank\w*|net\s?banking|paytm|phone\s?pe|phonepe|g\s?pay|google pay|bhim|upi|paypal|razorpay|"
                     r"payments?|pay|credit card|debit card|wallet|cvv|amazon pay|stripe|crypto|binance|zerodha|groww|"
                     r"upstox|trading|demat)\b", re.IGNORECASE)
SECRET = re.compile(r"\b(?:password|passcode|passwd|otp|one[- ]time|pin|cvv|card number|card no|upi pin|ifsc|"
                    r"account number|security code|2fa|verification code)\b", re.IGNORECASE)
CARD_LIKE = re.compile(r"(?:\d[ -]?){12,19}")
RISKY = re.compile(r"\b(?:send|submit|post|publish|buy|purchase|order|checkout|check out|pay|place order|delete|remove|"
                   r"erase|trash|uninstall|sign out|log ?out|sign in|log ?in|reset|format|apply|save changes|"
                   r"change password|unsubscribe|forward|reply|share|tweet|upload|confirm|accept|agree|install|"
                   r"discard|clear (?:all|history|data)|factory|account|subscribe|book|transfer)\b", re.IGNORECASE)
TEXT_TARGETS = re.compile(r"message|comment|reply|post|tweet|chat|mail|compose|caption|status", re.IGNORECASE)

SYSTEM = (
    "You operate ONE Windows app through UI Automation, one step at a time, for a voice assistant. "
    "Reply with ONE JSON object and nothing else, one of:\n"
    '{"action":"click","id":N}\n{"action":"type","id":N,"text":"..."}  (id null = type into the focused control)\n'
    '{"action":"key","key":"enter"}  (e.g. enter, tab, esc, ctrl+n, ctrl+t, ctrl+l, alt+left)\n'
    '{"action":"done","say":"one short sentence for the user"}\n{"action":"fail","say":"why, briefly"}\n'
    "Rules: use only ids from the element list. Keyboard shortcuts are fine when they are the obvious way "
    "(Calculator accepts typed expressions like 45*12 then enter; ctrl+t opens a browser tab, ctrl+l the address "
    "bar). When asked to write in an editor, open a NEW tab or document first (ctrl+n) and never change text that "
    "was already there. Never type passwords, OTPs, PINs, card or bank details. Never buy or pay. Reply done only "
    "when the elements show the task is complete (e.g. Calculator's display shows the result: say the result); if "
    "they show something else, fix it or fail. The task may be Hinglish: likh = write, khol = open, kar = do, "
    "aur = and, 'X into Y' / 'X guna Y' = X multiplied by Y (45 into 12 = 45*12), 'X bata Y' = X divided by Y."
)
# Editors: a writing task always starts in a new document, so the user's open files are never touched
EDITORS = {"notepad": "ctrl+n", "word": "ctrl+n", "microsoft word": "ctrl+n", "wordpad": "ctrl+n",
           "sticky notes": "ctrl+n"}
WRITING = re.compile(r"\b(?:likh\w*|write|type|note|paste|draft)\b", re.IGNORECASE)


def hl(hinglish, english):
    return hinglish if persona.hinglish() else english


def request_stop():
    """Ctrl+Alt+J, or "ruk"/"stop": the running agent stops before its next step."""
    if RUNNING.is_set():
        STOP.set()
        return True
    return False


# ---------------------------------------------------------------- parsing "notepad mein likh hello"
# only apps the agent knows: "remind me in 10 minutes" or "tell me about X" must never look like "<app> me <task>"
# Banking and payment apps are recognised only so that they are refused ("paytm mein 500 bhej").
BANKING_APPS = {"paytm", "phonepe", "phone pe", "gpay", "google pay", "bhim", "paypal", "cred", "amazon pay",
                "yono", "sbi yono", "imobile", "icici imobile", "hdfc bank", "axis mobile", "kotak", "groww", "zerodha",
                "kite", "upstox"}
_APP = (r"(?:the\s+|my\s+)?(?P<app>" + "|".join(re.escape(a) for a in sorted({*APPS, *BANKING_APPS}, key=len,
                                                                            reverse=True))
        + r")(?:\s+(?:app|application|window))?")
PATTERNS = [
    re.compile(rf"^(?:please\s+)?(?:in|inside|on)\s+{_APP}\s*,\s*(?P<task>.+)$"),
    re.compile(rf"^(?:please\s+)?(?:in|inside)\s+{_APP}\s+(?P<task>(?:write|type|open|click|search|calculate|press|"
               rf"go\s+to|turn|create|find|add|select|make|change|draw|do|compute|enter|show|start|switch|set)\b.+)$"),
    re.compile(rf"^(?:please\s+)?(?:yaar\s+|zara\s+)?{_APP}\s+(?:mein|me|main|mai|men)\s+(?P<task>.+)$"),
    re.compile(rf"^(?:please\s+)?(?:open\s+|khol\s+)?{_APP}\s+(?:and|aur|then)\s+(?:in it\s+|usme\s+|usmein\s+)?"
               rf"(?P<task>(?:write|type|likh|calculate|search|click|press)\b.+)$"),
]
PATTERNS = [re.compile(p.pattern, re.IGNORECASE) for p in PATTERNS]  # the task keeps the user's capitals


def known_app(name):
    name = re.sub(r"\s+", " ", (name or "").strip(" ,.").lower())
    name = re.sub(r"^(?:the|my)\s+", "", name)
    name = re.sub(r"\s+(?:app|application|window)$", "", name)
    if name in NOT_AGENT:
        return None
    return name if name in APPS or name in BANKING_APPS else None


def parse(command):
    """(app, task) for 'In notepad, write hello' / 'notepad mein likh hello', or None."""
    for pattern in PATTERNS:
        match = pattern.match(command.strip())
        if match is None:
            continue
        app = known_app(match.group("app"))
        task = match.group("task").strip(" ,.")
        if app and task:
            return app, task
    return None


# ---------------------------------------------------------------- the app's window
def app_window(app):
    """The app's UIA window, opening the app if it isn't running."""
    from jarvis.skills import app_index, apps

    wins = app_index.windows_for(APPS[app])
    if not wins:
        target = apps.APPS.get(app) or apps.APPS.get(APPS[app])
        if target:
            apps.launch(target)
        elif not app_index.open_app(None, APPS[app]):
            return None
        deadline = time.monotonic() + OPEN_TIMEOUT
        while not wins and time.monotonic() < deadline:
            time.sleep(0.5)
            wins = app_index.windows_for(APPS[app])
    if not wins:
        return None
    win = wins[0]
    if win.is_banking:
        raise SpokenError(hl("Ye banking ya payment page lag raha hai, wahan main kuch nahi karunga.",
                             "That looks like a banking or payment page, so I won't touch it."))
    return uia.window_for_handle(win.hwnd)


# ---------------------------------------------------------------- asking the AI for the next step
def _parse_json(text):
    match = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not match:
        return None
    try:
        value = json.loads(match.group())
    except ValueError:
        return None
    return value if isinstance(value, dict) and value.get("action") else None


def ask_ai(prompt):
    """The AI's reply text for one step (main AI, then the backup). Replaced in tests."""
    from jarvis import http
    from jarvis.skills import ai

    def openai():
        body = {"model": config.AI_ROUTER_MODEL or config.AI_MODEL, "temperature": 0, "max_tokens": 200,
                "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
                "response_format": {"type": "json_object"}}
        response = http.post_json(f"{config.AI_BASE_URL}/chat/completions", body,
                                  headers={"Authorization": f"Bearer {config.AI_API_KEY}"}, timeout=config.AI_TIMEOUT)
        if response.status_code >= 400:
            return response.status_code, getattr(response, "text", "") or ""
        return 200, response.json()["choices"][0]["message"].get("content") or ""

    def gemini(model=None, key=None):
        return ai.ask_gemini(SYSTEM, [], prompt, max_tokens=200, model=model, key=key)

    main = gemini if ai.provider() == "gemini" else openai
    status, text = ai.failover(main, lambda: gemini(config.GEMINI_MODEL, config.GEMINI_API_KEY), "app agent")
    return text if status < 400 else ""


def next_step(app, task, nodes, history):
    prompt = (f"App: {app}\nTask: {task}\nSteps done so far:\n"
              + ("\n".join(f"{i}. {h}" for i, h in enumerate(history, 1)) or "none")
              + f"\n\nElements now:\n{uia.as_text(nodes)}")
    return _parse_json(ask_ai(prompt))


# ---------------------------------------------------------------- checking and running one step
def describe(action, node):
    kind = action["action"]
    if kind == "click":
        return f'click {node.type} "{node.name}"'
    if kind == "type":
        where = f' into {node.type} "{node.name}"' if node else ""
        return f'type "{action.get("text", "")}"{where}'
    if kind == "key":
        return f"press {action.get('key')}"
    return kind


def is_secret(action, node):
    text = str(action.get("text") or "")
    return bool(SECRET.search(text) or CARD_LIKE.search(text)
                or (node is not None and (node.password or SECRET.search(node.name))))


def is_risky(action, node, last_typed):
    kind = action["action"]
    if kind == "click" and node is not None:
        return bool(RISKY.search(node.name))
    if kind == "key":
        key = str(action.get("key", "")).lower().replace(" ", "")
        if key in ("ctrl+enter", "alt+s", "shift+delete", "ctrl+shift+delete"):
            return True
        if key == "enter" and last_typed is not None and TEXT_TARGETS.search(last_typed.name):
            return True  # Enter in a message / comment / mail box sends it
    return False


def run_step(action, node):
    kind = action["action"]
    if kind == "click":
        uia.click(node)
    elif kind == "type":
        if node is not None:
            uia.set_text(node, str(action.get("text", "")), replace=node.type == "Edit" and not node.value)
        else:
            uia.type_text(str(action.get("text", "")))
    elif kind == "key":
        uia.press(str(action.get("key", "")))


def stopped():
    return hl("Ruk gaya.", "Stopped.")


def run(ctx, app, task):
    """The step loop, with "Hey Jarvis, ruk" listened for alongside. Returns what to say."""
    with stop_listener.listening(ctx):
        try:
            return _run(ctx, app, task)
        except stop_listener.Aborted:  # "ruk" while it was typing
            return stopped()


def _run(ctx, app, task):
    """The step loop. Returns what to say."""
    if app in BANKING_APPS or BANKING.search(f"{app} {task}"):
        actions.note(f"Refused app agent in {app}: {task} (banking/payment)")
        return hl("Banking ya payment wala kaam main apps mein nahi karta. Wo aap khud karo.",
                  "I don't do banking or payment tasks inside apps. Please do that one yourself.")
    if not (config.AI_API_KEY or config.GEMINI_API_KEY):
        return "The app agent needs the AI. Add an AI key in Settings first."
    try:
        window = app_window(app)
    except uia.UIAError as exc:
        return f"I can't read that app's controls ({exc})."
    if window is None:
        return hl(f"{app.title()} khul nahi raha.", f"I couldn't open {app.title()}.")
    STOP.clear()
    RUNNING.set()
    history, last_typed = [], None
    not_front = hl(f"{app.title()} saamne nahi aa raha, isliye andaaze se type nahi kiya.",
                   f"I couldn't bring {app.title()} to the front, so I stopped instead of typing into another window.")
    try:
        uia.focus(window)
        if app in EDITORS and WRITING.search(task):  # a new tab/document first: never write into an open file
            if not uia.bring_to_front(window):
                return not_front
            uia.press(EDITORS[app])
            said = f"press {EDITORS[app]} (new document)"
            log.info("[agent] %s step 0: %s", app, said)
            history.append(said)
            turns.sleep(STEP_PAUSE)
        for step in range(1, MAX_STEPS + 1):
            if STOP.is_set():
                return stopped()
            nodes = uia.snapshot(window)
            if sum(1 for n in nodes if n.type != "Text") < 2:
                return hl(f"{app.title()} UI Automation se kuch kaam ka nahi dikhata, isliye main andaaze se click "
                          "nahi karunga.", f"{app.title()} doesn't expose anything I can use through UI Automation, "
                                           "so I won't guess where to click.")
            action = next_step(app, task, nodes, history)
            if STOP.is_set():
                return stopped()
            if action is None:
                return hl("Agla step samajh nahi aaya, isliye ruk gaya.", "I couldn't work out the next step, so I stopped.")
            kind = action.get("action")
            if kind == "done":
                actions.note(f"App agent in {app}: {task} (done in {step - 1} steps)")
                return action.get("say") or hl("Ho gaya.", "Done.")
            if kind == "fail":
                return action.get("say") or hl("Ye mujhse nahi ho paya.", "I couldn't do that.")
            if kind not in ("click", "type", "key"):
                return hl("AI ne ajeeb step diya, isliye ruk gaya.", "The AI suggested something odd, so I stopped.")
            node = None
            if action.get("id") is not None:
                node = next((n for n in nodes if str(n.id) == str(action.get("id"))), None)
                if node is None:
                    return hl("AI ne galat element bataya, isliye ruk gaya.",
                              "The AI pointed at an element that isn't there, so I stopped.")
            elif kind == "click":
                return hl("Click ke liye element nahi mila, isliye ruk gaya.", "There was nothing to click, so I stopped.")
            if kind == "type" and is_secret(action, node):
                actions.note(f"App agent refused to type a secret in {app}")
                return hl("Password, OTP ya payment details main kabhi type nahi karta. Wo aap khud bharo.",
                          "I never type passwords, OTPs or payment details. Please fill that in yourself.")
            if kind == "key":
                try:
                    uia.key_sequence(str(action.get("key", "")))
                except ValueError:
                    return hl("AI ne ajeeb key bataya, isliye ruk gaya.", "The AI suggested an odd key, so I stopped.")
            said = describe(action, node)
            log.info("[agent] %s step %d: %s", app, step, said)
            if is_risky(action, node, last_typed):
                answer = ctx.ask(hl(f"Step {step}: {said}. Karun?", f"Step {step}: {said}. Go ahead?"))
                if stop_listener.is_stop(answer) or not _yes(answer):
                    return hl("Theek hai, us step se pehle ruk gaya.", "Okay, I stopped before that step.")
            if STOP.is_set():
                return stopped()
            if kind in ("type", "key") and not uia.bring_to_front(window):
                return not_front  # keys go to the foreground window: never to one we didn't mean
            run_step(action, node)
            actions.note(f"App agent in {app}: {said}")
            history.append(said)
            if kind == "type":
                last_typed = node
            turns.sleep(STEP_PAUSE)
        return hl(f"{MAX_STEPS} steps ho gaye, kaam poora nahi hua. Aakhri step tha: {history[-1]}.",
                  f"I stopped after {MAX_STEPS} steps without finishing. The last step was: {history[-1]}.")
    finally:
        RUNNING.clear()
        STOP.clear()


def _yes(answer):
    from jarvis.router import is_yes

    return is_yes(answer or "")


# ---------------------------------------------------------------- skills
@skill("app agent", *[p.pattern for p in PATTERNS], category="apps",
       help=["notepad mein likh shopping list", "calculator mein 45 into 12 kar", "In Chrome, open a new tab and search lofi",
             "settings mein bluetooth wala page khol"],
       # only apps the agent can drive (WhatsApp, Spotify, VS Code have their own tools): never a command it rejects
       params={"app": sorted(set(APPS.values())), "task": "what to do inside it"},
       command="in {app}, {task}", run_args=lambda ctx, args: agent_args(ctx, args),
       keywords=("mein likh", "mein type", "notepad mein", "calculator mein", "chrome mein", "settings mein",
                 "in notepad", "in calculator", "in chrome"))
def app_agent(ctx, command, match):
    original = ctx.state.get("original") or ""
    parsed = parse(original if original.lower() == command else command)  # keep capitals for typing
    if not parsed:
        return None
    app, task = parsed
    if APPS.get(app) == "settings":  # the settings agent opens the right page first
        from jarvis.skills import settings_agent

        done = settings_agent.settings_task(ctx, task, task)
        if done is not None:
            return done
    log.info("[agent] %s: %s (Ctrl+Alt+J or 'ruk' stops it)", app, task)
    return run(ctx, app, task)


@skill("take photo", r"^(?:please\s+)?(?:click|take|capture)\s+(?:a\s+|my\s+|one\s+)?(?:picture|photo|pic|selfie)"
       r"(?:\s+of\s+me)?$",
       r"^(?:meri\s+|ek\s+)?(?:photo|picture|selfie|pic)\s+(?:khicho|khiccho|kheecho|khinch\s+do|khich\s+do|le\s+lo|"
       r"click\s+karo|click\s+kar\s+do)$",
       category="apps", help=["click my picture", "meri photo khicho"])
def take_photo(ctx, command, match):
    """The Camera app takes one photo (the app agent drives it). Nothing is uploaded: it lands in Pictures."""
    return run(ctx, "camera", "take a photo")


def agent_args(ctx, args):
    """The app_agent tool with the AI's arguments. An app with its own skill (the AI once sent app="whatsapp",
    task="search for contact named ...") goes to that skill instead of being dropped."""
    app = known_app(str(args.get("app", ""))) or str(args.get("app", "")).strip().lower()
    task = str(args.get("task", "")).strip()
    if not task:
        return None
    if app in APPS or app in BANKING_APPS:
        log.info("[agent] %s: %s (Ctrl+Alt+J or 'Hey Jarvis, ruk' stops it)", app, task)
        return run(ctx, app, task)
    from jarvis import router

    handled = router._try_skills(ctx, f"{task} on {app}")
    return "" if handled else None


@skill("stop app agent", r"^(?:please\s+)?(?:ruk|ruko|ruk ja|ruk jao|stop|bas|stop it|abort|cancel|rehne de|rehne do)(?:\s+(?:na|yaar|jarvis))*[.!]?$",
       category="apps", help=["ruk / stop (while the app agent works)"])
def stop_agent(ctx, command, match):
    if not request_stop():
        return None
    return hl("Ruk raha hoon.", "Stopping.")
