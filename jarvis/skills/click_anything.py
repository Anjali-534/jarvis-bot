"""Voice control for any app, like Windows Voice Access.

* "show numbers" / "number dikhao": a numbered badge on every clickable element of the front window.
  "click 7" / "7 dabao" / "7", "double click 7", "right click 7", "type hello in 7", "hide numbers".
* "click Save" / "Submit pe click kar": clicks the element with that name (several match: numbers on just those).
  Nothing in UI Automation? A vision model looks at the window (if there's an AI key), and asks first before
  clicking anything that sends, buys or deletes.
* "show grid": a 3x3 mouse grid; a number zooms in, "click" / "click 5" clicks, "drag from 3 to 7", "zoom out".
* Mouse and keys: "move mouse left", "mouse thoda upar", "click", "right click", "press ctrl shift t",
  "ctrl shift t dabao", "hold shift" / "release shift", "go to the address bar".
"""
import difflib
import logging
import re
import threading
import time

from jarvis import actions, hinglish as hi, overlay, persona
from jarvis.router import skill

log = logging.getLogger(__name__)

NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
    "eighteen": 18, "nineteen": 19, "twenty": 20,
    "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "chhe": 6, "che": 6, "chheh": 6,
    "saat": 7, "sat": 7, "aath": 8, "aat": 8, "nau": 9, "das": 10, "dus": 10, "gyarah": 11, "barah": 12,
    "to": 2, "too": 2, "for": 4, "won": 1,  # how speech recognition often writes a lone number
}
NUMBER = r"(\d{1,3}|" + "|".join(sorted((w for w in NUMBER_WORDS if w not in ("to", "too", "won")), key=len,
                                        reverse=True)) + r")"
HOW = r"(double[\s-]?click|right[\s-]?click|click|tap|press|select|choose|open)"
HOW_HI = r"(double[\s-]?click|right[\s-]?click|click|dabao|daba do|dabaa do|daba|press|tap)"
KAR = hi.KAR


def hl(hinglish, english):
    return hinglish if persona.hinglish() else english


def to_number(word):
    word = (word or "").strip().lower()
    if word.isdigit():
        return int(word)
    return NUMBER_WORDS.get(word)


def how_of(word):
    word = re.sub(r"[\s-]+", " ", (word or "click").lower())
    if word.startswith("double"):
        return "double"
    if word.startswith("right"):
        return "right"
    return "left"


# ---------------------------------------------------------------- the mouse
def _dpi():
    from jarvis import sysinfo

    sysinfo.make_dpi_aware()


def click_at(x, y, how="left"):
    """A real mouse click (the app underneath gets it: the overlay is click-through)."""
    import win32api
    import win32con

    _dpi()
    win32api.SetCursorPos((int(x), int(y)))
    time.sleep(0.05)
    down, up = ((win32con.MOUSEEVENTF_RIGHTDOWN, win32con.MOUSEEVENTF_RIGHTUP) if how == "right"
                else (win32con.MOUSEEVENTF_LEFTDOWN, win32con.MOUSEEVENTF_LEFTUP))
    for _ in range(2 if how == "double" else 1):
        win32api.mouse_event(down, 0, 0, 0, 0)
        win32api.mouse_event(up, 0, 0, 0, 0)
        time.sleep(0.06)


def drag(start, end, steps=12):
    import win32api
    import win32con

    _dpi()
    win32api.SetCursorPos(start)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    for step in range(1, steps + 1):
        x = start[0] + (end[0] - start[0]) * step // steps
        y = start[1] + (end[1] - start[1]) * step // steps
        win32api.SetCursorPos((x, y))
        time.sleep(0.02)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


def cursor():
    import win32api

    _dpi()
    return win32api.GetCursorPos()


def move_cursor(x, y):
    import win32api

    _dpi()
    win32api.SetCursorPos((int(x), int(y)))


def focus_target_window():
    """The numbered elements belong to the window that was in front: make sure it still is before clicking."""
    hwnd = overlay.STATE.hwnd
    if not hwnd:
        return
    try:
        from jarvis import desktop

        if overlay.foreground_hwnd() != hwnd:
            desktop.focus(hwnd)
            time.sleep(0.15)
    except Exception:
        pass


def click_target(target, how="left"):
    """Click a numbered element: a real click at its centre; UI Automation's Invoke if it has no box."""
    focus_target_window()
    left, top, right, bottom = target.rect
    if right > left and bottom > top:
        click_at(*target.center, how=how)
        return
    from jarvis import uia

    uia.click(_wrapper(target))


def _wrapper(target):
    ref = target.ref
    if hasattr(ref, "element_info"):
        return ref
    from pywinauto.controls.uiawrapper import UIAWrapper
    from pywinauto.uia_element_info import UIAElementInfo

    return UIAWrapper(UIAElementInfo(ref))


def type_into(target, text):
    from jarvis.skills import keyboard_control

    click_target(target)
    time.sleep(0.2)
    keyboard_control.insert_text(text)


# ---------------------------------------------------------------- name matching (pure, tested)
def norm(text):
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", (text or "").lower())).strip()


FILLER = re.compile(r"\b(?:the|a|an|on|button|link|tab|icon|option|menu|checkbox|wala|wali|wale|vala|vali|ko|ke|ka|ki)\b")


def name_score(query, target):
    """How well a spoken name matches an element (0..1): exact, the translated common names ("search" on a Hindi
    Windows is "खोजें"), prefix, all words, part of it, its automation id, then fuzzy for misheard words."""
    from jarvis import sysinfo

    q = norm(FILLER.sub(" ", norm(query)))
    name, aid = norm(target.name), norm(target.automation_id)
    if not q:
        return 0.0
    if name == q:
        return 1.0
    if q in sysinfo.UI_NAMES and sysinfo.ui_name_pattern(q).search(target.name or ""):
        return 0.95
    if aid and aid == q.replace(" ", ""):
        return 0.9
    if name and len(q) >= 3 and (name.startswith(q + " ") or name.startswith(q)):
        return 0.88
    q_words, n_words = q.split(), name.split()
    if n_words and all(w in n_words for w in q_words):
        return 0.85
    if name and len(q) >= 3 and q in name:
        return 0.8
    if not name:
        return 0.0
    ratio = difflib.SequenceMatcher(None, q, name).ratio()
    if ratio >= 0.75:
        return round(0.6 + 0.3 * ratio, 3)
    close = [max((difflib.SequenceMatcher(None, w, n).ratio() for n in n_words), default=0) for w in q_words]
    if close and min(close) >= 0.8:
        return 0.7
    return 0.0


MIN_SCORE = 0.7


def match_names(query, targets):
    """[(score, target)] best first, only real matches."""
    scored = [(name_score(query, t), t) for t in targets]
    return sorted([(s, t) for s, t in scored if s >= MIN_SCORE], key=lambda st: (-st[0], st[1].number))


def best_matches(query, targets):
    """The targets tied for the best score (one = click it; several = ask which)."""
    scored = match_names(query, targets)
    if not scored:
        return []
    top = scored[0][0]
    return [t for s, t in scored if s >= top - 0.001]


# ---------------------------------------------------------------- skills
@skill("show numbers",
       r"^(?:please\s+)?(?:show|display|turn on|put)\s+(?:the\s+|me\s+)?(?:numbers|number labels|labels|number tags)"
       r"(?:\s+(?:here|on (?:the |this )?screen|on this|on everything))?$",
       rf"{hi.LEAD}(?:numbers?|nambar|number\s+tags?)\s+(?:dikhao|dikha|dikha\s+do|dikhaiye|dikhado|lagao|laga\s+do|on)"
       rf"{KAR}$",
       category="click", help=["show numbers", "number dikhao"], keywords=("number dikhao", "show numbers"))
def show_numbers(ctx, command, match):
    found = []
    try:
        found = overlay.collect()
    except Exception as exc:
        log.info("[click] UI Automation couldn't read the window: %s", exc)
    if len(found) < 2:
        found = vision_targets() or found
    if not found:
        return hl("Is window mein click karne layak kuch nahi dikha.", "I can't find anything to click in this window.")
    overlay.show_numbers(found)
    return hl(f"{len(found)} numbers. Bolo 'click' aur number.", f"{len(found)} numbers. Say click and a number.")


def vision_targets():
    """Numbered targets from the vision model, when UI Automation sees nothing useful."""
    from jarvis import vision

    if not vision.available():
        return []
    boxes = vision.elements()
    return overlay.order_targets([overlay.Target(0, b.label, "Vision", b.rect, "", None) for b in boxes])


@skill("hide numbers",
       r"^(?:please\s+)?(?:hide|remove|clear|turn off|close|cancel|stop showing)\s+(?:the\s+)?(?:numbers|number labels|"
       r"labels|grid|mouse grid|overlay)$",
       rf"{hi.LEAD}(?:numbers?|nambar|grid)\s+(?:hatao|hata\s+do|hata|band|chhupao|chupao|off){KAR}$",
       category="click", help=["hide numbers", "numbers hatao"])
def hide_numbers(ctx, command, match):
    overlay.hide()
    return ""


HOW_NUMBER = rf"^(?:please\s+)?{HOW}\s+(?:on\s+)?(?:number\s+)?{NUMBER}$"           # (how, n)
NUMBER_HOW = rf"^(?:number\s+)?{NUMBER}\s+(?:pe|par|per)?\s*{HOW_HI}{KAR}$"          # (n, how)
TYPE_IN = rf"^(?:please\s+)?type\s+(.+?)\s+(?:in|into|on)\s+(?:number\s+)?{NUMBER}$"  # (text, n)
IN_TYPE = (rf"^(?:number\s+)?{NUMBER}\s+(?:mein|me|main)\s+(.+?)\s+(?:likho|likh\s+do|type\s+karo|type\s+kar\s+do|"
           r"type)$")                                                                   # (n, text)
BARE = rf"^(?:number\s+)?{NUMBER}$"                                                     # (n,)


def parse_click(pattern, groups):
    """(number, how, text to type or None) from whichever click pattern matched."""
    if pattern == HOW_NUMBER:
        return to_number(groups[1]), how_of(groups[0]), None
    if pattern == NUMBER_HOW:
        return to_number(groups[0]), how_of(groups[1]), None
    if pattern == TYPE_IN:
        return to_number(groups[1]), "left", groups[0]
    if pattern == IN_TYPE:
        return to_number(groups[0]), "left", groups[1]
    return to_number(groups[0]), "left", None


@skill("click number", HOW_NUMBER, NUMBER_HOW, TYPE_IN, IN_TYPE, BARE,
       category="click", help=["click 7", "7 dabao", "double click 3", "right click 5", "type hello in 4"])
def click_number(ctx, command, match):
    current = overlay.mode()
    if current is None:
        return None  # "click 7" with nothing shown: not ours ("press 5" is a key)
    number, how, text = parse_click(match.re.pattern, match.groups())
    if number is None:
        return None
    if current == "grid":
        return grid_number(ctx, command, number, how)
    target = overlay.get(number)
    if target is None:
        return hl(f"{number} number nahi hai. 1 se {len(overlay.targets())} tak bolo.",
                  f"There's no number {number}. Say 1 to {len(overlay.targets())}.")
    overlay.hide()
    if target.kind == "Vision" and needs_confirm(ctx, target.label, command):
        return persona.line("not_done")
    if text is not None:
        type_into(target, text)
        actions.record(f"Typed into {target.label!r} (number {number})")
        return ""
    click_target(target, how)
    actions.record(f"{'Double-clicked' if how == 'double' else 'Right-clicked' if how == 'right' else 'Clicked'} "
                   f"{target.label!r} (number {number})")
    return ""


def needs_confirm(ctx, label, command):
    """A vision-found element that sends, buys or deletes: ask first. True when the user said no."""
    from jarvis import vision

    if not vision.is_risky(label, command):
        return False
    return not ctx.confirm(hl(f"'{label}' pe click karun? Ye kuch bhej ya delete kar sakta hai.",
                              f"Click '{label}'? It may send, buy or delete something."))


def grid_number(ctx, command, number, how):
    """In the grid: a bare number zooms in, "click N" clicks the cell's centre."""
    try:
        if re.match(r"^(?:number\s+)?\S+$", command) or command.startswith("zoom"):
            overlay.zoom(number)
            return ""
        x, y = overlay.center(overlay.cell_rect(number))
    except ValueError:
        return hl("Grid mein 1 se 9 tak number hain.", "The grid has numbers 1 to 9.")
    overlay.hide()
    click_at(x, y, how)
    actions.record(f"Clicked grid cell {number}")
    return ""


# "click my picture" / "click a photo" means take a photo (the camera), not a click on the screen
CLICK_NAME = re.compile(r"^(?:please\s+)?(double[\s-]?click|right[\s-]?click|click|tap)\s+(?:on\s+)?(?:the\s+)?"
                        r"(?!(?:my|a|me a|meri|mera|ek|our|us a)\s+(?:picture|photo|pic|selfie|photograph|snap)s?\b)"
                        r"(.+?)(?:\s+(?:button|link|tab|icon|option|menu item|checkbox))?$")


@skill("click name", CLICK_NAME.pattern,
       rf"{hi.LEAD}(.+?)\s+(?:wale\s+|wala\s+|wali\s+)?(?:button\s+|link\s+|tab\s+)?(?:pe|par|per|ko)\s+"
       rf"(double[\s-]?click|right[\s-]?click|click){KAR}$",
       rf"{hi.LEAD}(.+?)\s+(?:wala\s+|wale\s+)?(?:button|link|tab|option)\s+(?:dabao|daba\s+do|press){KAR}$",
       category="click", help=["click Save", "click on Sign in", "Submit pe click kar", "right click Recycle Bin"],
       tool="click", params={"target": "the visible name of the button / link / box to click, e.g. Save, Sign in",
                             "how?": ["click", "double click", "right click"]},
       command=lambda a: f"{a.get('how') or 'click'} {a.get('target', '')}".strip(),
       keywords=("pe click", "par click", "click kar", "button daba"))
def click_name(ctx, command, match):
    first, second = (match.group(1) or ""), (match.group(2) if match.re.groups >= 2 else "") or ""
    if re.match(r"(?:double|right)?[\s-]?click|tap", first) and not re.search(r"\b(?:pe|par|per)\b", command):
        how, name = how_of(first), second
    elif re.match(r"(?:double|right)?[\s-]?click", second):
        how, name = how_of(second), first
    else:
        how, name = "left", first
    name = name.strip(" .")
    if not name or name in ("here", "it", "there", "this", "now", "yahan", "wahan"):
        return None  # "click here" is a plain mouse click
    if to_number(name) is not None and overlay.mode():
        return None  # "click 7" while numbers show: that skill already declined it
    from jarvis.skills import keyboard_control

    if name in keyboard_control.KEYS:
        return None  # "enter dabao" is a key
    try:
        found = overlay.collect()
    except Exception as exc:
        log.info("[click] UI Automation couldn't read the window: %s", exc)
        found = []
    matches = best_matches(name, found)
    if len(matches) == 1:
        click_target_now(matches[0], how)
        actions.record(f"Clicked {matches[0].label!r}")
        return ""
    if len(matches) > 1:
        overlay.renumber(matches[:20])
        return hl(f"{len(matches)} '{name}' mile. Kaunsa? Number bolo.",
                  f"I see {len(matches)} called '{name}'. Which one? Say the number.")
    return click_by_vision(ctx, command, name, how)


def click_target_now(target, how):
    overlay.STATE.hwnd = overlay.foreground_hwnd()
    click_target(target, how)


def click_by_vision(ctx, command, name, how):
    """Nothing in UI Automation: ask the vision model. None (not mine) when there's no vision service."""
    from jarvis import vision

    if not vision.available():
        return None
    boxes = vision.locate(name)
    if not boxes:
        return hl(f"Screen pe '{name}' nahi dikha.", f"I can't see '{name}' on the screen.")
    box = boxes[0]
    if needs_confirm(ctx, box.label or name, command):
        return persona.line("not_done")
    click_at(*box.center, how=how)
    actions.record(f"Clicked {box.label or name!r} (found by looking at the screen)")
    return ""


@skill("show grid",
       r"^(?:please\s+)?(?:show|open|display|turn on)\s+(?:the\s+|a\s+)?(?:mouse\s+)?grid$",
       rf"{hi.LEAD}(?:mouse\s+)?grid\s+(?:dikhao|dikha|dikha\s+do|lagao|kholo|on){KAR}$",
       category="click", help=["show grid", "grid dikhao"])
def show_grid(ctx, command, match):
    overlay.show_grid()
    return hl("Grid on. Number bolo zoom ke liye, ya 'click 5'.", "Grid on. Say a number to zoom in, or click 5.")


@skill("grid",
       rf"^(?:please\s+)?(?:zoom(?:\s+in)?\s+(?:to\s+)?(?:number\s+)?){NUMBER}$",
       r"^(?:please\s+)?(?:zoom out|go back|back|undo zoom|bahar|wapas)$",
       rf"^(?:please\s+)?drag\s+(?:from\s+)?(?:number\s+)?{NUMBER}\s+(?:to|till|tak)\s+(?:number\s+)?{NUMBER}$",
       rf"^{NUMBER}\s+(?:se|from)\s+{NUMBER}\s+(?:tak\s+)?drag{KAR}$",
       category="click", help=["zoom 5", "zoom out", "drag from 3 to 7"])
def grid(ctx, command, match):
    current = overlay.mode()
    if current is None:
        return None
    numbers = [to_number(g) for g in match.groups() if g and to_number(g) is not None]
    if "drag" in command and len(numbers) == 2:
        try:
            if current == "grid":
                start, end = (overlay.center(overlay.cell_rect(n)) for n in numbers)
            else:
                a, b = overlay.get(numbers[0]), overlay.get(numbers[1])
                if a is None or b is None:
                    return hl("Wo number nahi hain.", "Those numbers aren't on screen.")
                start, end = a.center, b.center
        except ValueError:
            return hl("Grid mein 1 se 9 tak number hain.", "The grid has numbers 1 to 9.")
        overlay.hide()
        drag(start, end)
        actions.record(f"Dragged from {numbers[0]} to {numbers[1]}")
        return ""
    if current != "grid":
        return None
    if numbers:
        try:
            overlay.zoom(numbers[0])
        except ValueError:
            return hl("Grid mein 1 se 9 tak number hain.", "The grid has numbers 1 to 9.")
        return ""
    overlay.zoom_out()
    return ""


@skill("mouse click",
       r"^(?:please\s+)?(left[\s-]?click|double[\s-]?click|right[\s-]?click|click)(?:\s+(?:here|there|it|now))?$",
       rf"{hi.LEAD}(?:yahan|yaha|idhar|wahan)?\s*(double[\s-]?click|right[\s-]?click|click){KAR}$",
       category="click", help=["click", "double click", "right click"])
def mouse_click(ctx, command, match):
    how = how_of(match.group(1))
    if overlay.mode() == "grid":
        x, y = overlay.center(overlay.grid_region())
        overlay.hide()
        click_at(x, y, how)
        actions.record("Clicked the middle of the grid")
        return ""
    x, y = cursor()
    click_at(x, y, how)
    return ""


DIRECTIONS = {"left": (-1, 0), "baayen": (-1, 0), "baaye": (-1, 0), "bayen": (-1, 0), "left side": (-1, 0),
              "right": (1, 0), "daayen": (1, 0), "daaye": (1, 0), "dayen": (1, 0),
              "up": (0, -1), "upar": (0, -1), "oopar": (0, -1), "upwards": (0, -1),
              "down": (0, 1), "neeche": (0, 1), "niche": (0, 1), "downwards": (0, 1)}
_DIR = "|".join(sorted(map(re.escape, DIRECTIONS), key=len, reverse=True))
AMOUNT = r"(?:\s+(?:by\s+)?(\d{1,4})(?:\s*(?:pixels?|px))?|\s+(a little|a bit|slightly|thoda|thodi|a lot|zyada|jyada|bahut|more))?"


@skill("mouse",
       rf"^(?:please\s+)?move\s+(?:the\s+)?(?:mouse|cursor|pointer)\s+(?:to\s+the\s+)?({_DIR}){AMOUNT}$",
       rf"^(?:please\s+)?(?:mouse|cursor)\s+(?:ko\s+)?(?:thoda\s+|zyada\s+)?({_DIR}){AMOUNT}(?:\s+(?:karo|kar do|le jao|"
       rf"le\s+jaao|kar|move karo|khisakao))?$",
       r"^(?:please\s+)?move\s+(?:the\s+)?(?:mouse|cursor|pointer)\s+to\s+(?:the\s+)?(center|centre|middle)(?:\s+of the "
       r"screen)?()()$",
       r"^(?:mouse|cursor)\s+(?:ko\s+)?(beech|center|centre|middle)\s+(?:mein|me)\s+(?:le\s+jao|karo|lao)()()$",
       category="click", help=["move mouse left", "mouse thoda upar karo", "move the mouse to the center"])
def mouse(ctx, command, match):
    direction = match.group(1).lower()
    x, y = cursor()
    if direction in ("center", "centre", "middle", "beech"):
        left, top, right, bottom = overlay.monitor_rect_for()
        move_cursor((left + right) // 2, (top + bottom) // 2)
        return ""
    amount = match.group(2)
    word = (match.group(3) or "").lower() or ("thoda" if "thoda" in command else "zyada" if "zyada" in command else "")
    from jarvis import sysinfo

    step = int(amount) if amount else int({"": 100, "a little": 40, "a bit": 40, "slightly": 40, "thoda": 40,
                                           "thodi": 40}.get(word, 300) * sysinfo.scaling())
    dx, dy = DIRECTIONS[direction]
    move_cursor(x + dx * step, y + dy * step)
    return ""


# ---------------------------------------------------------------- keys
VK = {"shift": 0x10, "ctrl": 0x11, "control": 0x11, "alt": 0x12, "win": 0x5B, "windows": 0x5B}
HELD = {}
RELEASE_AFTER = 30.0   # a held key lets go by itself


def _key(vk, up=False):
    import win32api

    win32api.keybd_event(vk, 0, 2 if up else 0, 0)


def release_all():
    for name, (vk, timer) in list(HELD.items()):
        timer.cancel()
        _key(vk, up=True)
        HELD.pop(name, None)


@skill("hold key",
       r"^(?:please\s+)?(?:hold|press and hold|hold down|keep holding)\s+(?:the\s+)?(shift|ctrl|control|alt|windows|win)"
       r"(?:\s+key)?$",
       rf"{hi.LEAD}(shift|ctrl|control|alt)\s+(?:daba\s+ke\s+rakho|dabaye\s+rakho|daba\s+kar\s+rakho|hold\s+karo){KAR}$",
       category="click", help=["hold shift", "release shift"])
def hold_key(ctx, command, match):
    name = match.group(1).lower()
    vk = VK[name]
    if name in HELD:
        return ""
    _key(vk)
    timer = threading.Timer(RELEASE_AFTER, lambda: (_key(vk, up=True), HELD.pop(name, None)))
    timer.daemon = True
    timer.start()
    HELD[name] = (vk, timer)
    return hl(f"{name.title()} daba ke rakha hai. 'release {name}' bolo.", f"Holding {name}. Say release {name}.")


@skill("release key",
       r"^(?:please\s+)?(?:release|let go(?: of)?|unhold|stop holding)(?:\s+(?:the\s+)?(shift|ctrl|control|alt|windows|"
       r"win|all keys|keys|everything|all))?(?:\s+key)?$",
       rf"{hi.LEAD}(shift|ctrl|control|alt|keys?)\s+(?:chhodo|chodo|chhod\s+do|release){KAR}$",
       category="click", help=["release shift"])
def release_key(ctx, command, match):
    name = (match.group(1) or "all").lower()
    if name in ("all", "all keys", "keys", "key", "everything") or name not in HELD:
        release_all()
    else:
        vk, timer = HELD.pop(name)
        timer.cancel()
        _key(vk, up=True)
    return ""


MODS = {"ctrl": "ctrl", "control": "ctrl", "alt": "alt", "shift": "shift", "win": "win", "windows": "win",
        "window": "win", "super": "win"}
_MOD = "|".join(sorted(MODS, key=len, reverse=True))
NAMED = {"tab": "tab", "enter": "enter", "escape": "esc", "esc": "esc", "delete": "delete", "backspace": "backspace",
         "home": "home", "end": "end", "up": "up", "down": "down", "left": "left", "right": "right",
         "space": "space", "page up": "pageup", "page down": "pagedown", "insert": "insert", "plus": "+",
         "minus": "-", "equals": "=", **{f"f{n}": f"f{n}" for n in range(1, 13)}}
_NAMED = "|".join(sorted(map(re.escape, NAMED), key=len, reverse=True))
COMBO = rf"((?:(?:{_MOD})\s*(?:\+|plus|and)?\s*)+)({_NAMED}|[a-z0-9])"


def combo_keys(mods_text, key):
    """'ctrl shift', 't' -> ['ctrl', 'shift', 't'] (order kept, no repeats)."""
    mods = []
    for word in re.findall(_MOD, mods_text):
        if MODS[word] not in mods:
            mods.append(MODS[word])
    return mods + [NAMED.get(key, key)]


BLOCKED_COMBOS = {("ctrl", "alt", "delete")}


@skill("key combo",
       rf"^(?:please\s+)?(?:press|hit|type|do)\s+{COMBO}$",
       rf"{hi.LEAD}{COMBO}\s+(?:dabao|daba\s+do|daba|press\s+karo|press){KAR}$",
       rf"^{COMBO}$",
       category="click", help=["press ctrl shift t", "ctrl a dabao", "press alt tab"])
def key_combo(ctx, command, match):
    from jarvis.skills import keyboard_control, system

    keys = combo_keys(match.group(1), match.group(2))
    if tuple(keys) in BLOCKED_COMBOS:
        return hl("Ye combination main nahi dabata.", "I don't press that combination.")
    problem = keyboard_control.check_window(allow_terminal=True, what="press keys")
    if problem:
        return problem
    system.hotkey(*keys)
    actions.record("Pressed " + "+".join(k.title() for k in keys))
    return ""


BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe", "arc.exe"}


@skill("address bar",
       r"^(?:please\s+)?(?:go\s+to|focus(?:\s+on)?|select|click(?:\s+on)?|jump\s+to)\s+(?:the\s+)?(?:address|url|search|"
       r"location)\s+bar$",
       rf"{hi.LEAD}(?:address|url)\s+bar\s+(?:pe|par|per|mein|me)\s+(?:jao|chalo|le\s+chalo|click){KAR}$",
       category="click", help=["go to the address bar", "address bar pe jao"])
def address_bar(ctx, command, match):
    from jarvis import desktop
    from jarvis.skills import system

    window = desktop.active_window()
    exe = (window.exe if window else "") or ""
    if exe in BROWSERS:
        system.hotkey("ctrl", "l")
        return ""
    if exe == "explorer.exe":
        system.hotkey("alt", "d")
        return ""
    return hl("Is window mein address bar nahi hai.", "This window doesn't have an address bar.")
