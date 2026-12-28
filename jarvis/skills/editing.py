"""Editing: text in the app in front ("delete last word", "replace hello with hi", "make this bold", "save as notes")
and files ("delete this file", "edit notes.txt and change 5 to 6").

Text commands use keys, so they work in any text box: Ctrl+Backspace deletes a word, Home/Shift+End selects a line.
"replace X with Y" reads the focused text through UI Automation, replaces it, and pastes the result over a select-all
(clipboard put back after), then reads it back to check. One Ctrl+Z undoes it. Where the text can't be read (Word
with its formatting...), the app agent does it instead.

Safety, as in keyboard_control: never in a terminal, never on banking sites, never in a password box. Deleting a lot
of text (or text Jarvis can't measure) and deleting or editing files always ask first. Everything is recorded for
"undo that". Files in system folders are refused (actions.guard). A text file is backed up before it's edited.
"""
import logging
import re
import shutil
import time
from datetime import datetime
from pathlib import Path

import config
from jarvis import actions, hinglish as hi, turns
from jarvis.router import SpokenError, skill
from jarvis.skills import keyboard_control as kb
from jarvis.skills import system

log = logging.getLogger(__name__)

LARGE_TEXT = 200         # deleting more characters than this asks first
MAX_BACKSPACES = 50
NUMBERS = {"a": 1, "one": 1, "ek": 1, "two": 2, "do": 2, "three": 3, "teen": 3, "four": 4, "char": 4, "chaar": 4,
           "five": 5, "paanch": 5, "panch": 5, "six": 6, "ten": 10, "das": 10}
TEXT_FILES = {".txt", ".md", ".csv", ".json", ".log", ".ini", ".cfg", ".py", ".js", ".ts", ".html", ".css", ".xml",
              ".yaml", ".yml", ".toml", ".bat", ".ps1", ".sql", ".srt"}
OFFICE_FILES = {".docx": "word", ".doc": "word", ".xlsx": "excel", ".xls": "excel", ".pptx": "powerpoint",
                ".ppt": "powerpoint"}
# the front window's program -> the app agent's name for it
AGENT_APPS = {"notepad.exe": "notepad", "winword.exe": "word", "excel.exe": "excel", "powerpnt.exe": "powerpoint",
              "chrome.exe": "chrome", "msedge.exe": "edge", "firefox.exe": "firefox", "brave.exe": "brave",
              "outlook.exe": "outlook", "olk.exe": "outlook", "mspaint.exe": "paint", "photos.exe": "photos",
              "microsoft.photos.exe": "photos"}
DELETE = r"(?:delete|remove|erase|clear|mita|mitao|mita\s+do|mita\s+de|hata|hatao|hata\s+do|hata\s+de|uda|uda\s+do)"
THIS = r"(?:this|that|the|ye|yeh|is|isko|current)"
LAST = r"(?:last|the\s+last|previous|pichla|pichhla|pichhle|aakhri|akhri)"


def hl(hinglish, english):
    from jarvis import persona

    return hinglish if persona.hinglish() else english


def count_of(word, default=1):
    if not word:
        return default
    word = word.strip().lower()
    return int(word) if word.isdigit() else NUMBERS.get(word, default)


def ready(what):
    """None if keys may go to the front window, else what to say."""
    if not system.IS_WINDOWS:
        return kb.NOT_WINDOWS
    return kb.check_window(what=what)


def undo_keys(did):
    actions.record(did, undo=lambda: system.hotkey("ctrl", "z"), undo_text="press Ctrl+Z")


# ---------------------------------------------------------------- the focused text (UI Automation)
def focused_text():
    """The text in the focused box (TextPattern, else ValuePattern), or None if it can't be read (or is a password)."""
    try:
        from pywinauto.uia_defines import IUIA

        iuia = IUIA()
        element = iuia.iuia.GetFocusedElement()
        if element is None or element.CurrentIsPassword:
            return None
        dll = iuia.UIA_dll
        try:
            pattern = element.GetCurrentPattern(dll.UIA_TextPatternId)
            if pattern:
                return pattern.QueryInterface(dll.IUIAutomationTextPattern).DocumentRange.GetText(-1)
        except Exception:
            pass
        pattern = element.GetCurrentPattern(dll.UIA_ValuePatternId)
        if pattern:
            return pattern.QueryInterface(dll.IUIAutomationValuePattern).CurrentValue
    except Exception:
        log.debug("couldn't read the focused text", exc_info=True)
    return None


def paste(text):
    from jarvis import wa_desktop

    wa_desktop.paste(text)


def front_app():
    """The app agent's name for the window in front ("notepad", "word"), or None."""
    window = kb.front_window()
    return AGENT_APPS.get(window.exe) if window is not None else None


# ---------------------------------------------------------------- the operations
def delete_words(ctx, count=1):
    problem = ready("delete words")
    if problem:
        return problem
    count = max(1, min(20, count))
    for _ in range(count):
        system.hotkey("ctrl", "backspace")
    undo_keys(f"Deleted {count} word{'s' if count > 1 else ''}")
    return ""


def delete_line(ctx, last=False):
    problem = ready("delete a line")
    if problem:
        return problem
    if last:
        system.hotkey("ctrl", "end")
    system.press("end")
    system.hotkey("shift", "home")
    system.press("delete")       # the line's text
    system.press("backspace")    # ...and the line break before it
    undo_keys("Deleted the last line" if last else "Deleted the line")
    return ""


def delete_all(ctx):
    problem = ready("delete everything")
    if problem:
        return problem
    text = focused_text()
    size = len(text.strip()) if text is not None else None
    if size == 0:
        return hl("Yahan pehle se kuch likha nahi hai.", "There's nothing written there.")
    if size is None or size > LARGE_TEXT:
        what = (hl(f"{size} characters", f"{size} characters") if size is not None
                else hl("jitna bhi likha hai", "whatever is written there"))
        if not ctx.confirm(hl(f"Sab delete kar doon? ({what})", f"Delete everything? ({what})")):
            actions.note("Didn't delete all the text (you said no)")
            return hl("Theek hai, kuch delete nahi kiya.", "Okay, I didn't delete anything.")
    system.hotkey("ctrl", "a")
    system.press("delete")
    undo_keys("Deleted all the text")
    return ""


def backspace(ctx, count):
    problem = ready("press backspace")
    if problem:
        return problem
    count = max(1, min(MAX_BACKSPACES, count))
    system.press("backspace", count)
    undo_keys(f"Pressed Backspace {count} times")
    return ""


def new_line(ctx):
    problem = ready("press enter")
    if problem:
        return problem
    system.press("enter")
    undo_keys("Started a new line")
    return ""


def style(ctx, which):
    keys = {"bold": "b", "italic": "i", "underline": "u"}[which]
    problem = ready(f"make it {which}")
    if problem:
        return problem
    system.hotkey("ctrl", keys)
    undo_keys(f"Made the selection {which}")
    return ""


def replace(ctx, old, new):
    """Replace old with new in the focused text; the app agent where the text can't be read."""
    old, new = (old or "").strip(), (new or "").strip()
    if not old:
        return hl("Kya replace karun?", "What should I replace?")
    problem = ready("replace text")
    if problem:
        return problem
    text = focused_text()
    if text is None:
        app = front_app()
        if app is None:
            return hl("Ye text main padh nahi pa raha, isliye replace nahi kiya.",
                      "I can't read the text there, so I didn't replace anything.")
        from jarvis.skills import app_agent

        return app_agent.run(ctx, app, f"replace every '{old}' with '{new}'")
    found = len(re.findall(re.escape(old), text, re.IGNORECASE))
    if not found:
        return hl(f"Isme '{old}' kahin nahi mila.", f"I couldn't find '{old}' there.")
    updated = re.sub(re.escape(old), lambda m: new, text, flags=re.IGNORECASE)
    system.hotkey("ctrl", "a")
    paste(updated.replace("\r\n", "\n"))
    time.sleep(0.2)
    after = focused_text()
    if after is not None and re.sub(r"\s+", " ", after).strip() != re.sub(r"\s+", " ", updated).strip():
        log.info("[editing] the text after replacing doesn't match what was pasted")
        return hl("Replace kiya, par text check nahi ho paya. Ek baar dekh lo; 'undo that' bolo to wapas.",
                  "I replaced it, but couldn't confirm the result. Please check; say undo that to revert.")
    undo_keys(f"Replaced {found} '{old}' with '{new}'")
    return hl(f"{found} jagah '{old}' ko '{new}' kar diya.", f"Replaced {found} '{old}' with '{new}'.")


SAVE_AS_KEYS = {"word": ("f12",), "excel": ("f12",), "powerpoint": ("f12",)}
FILE_NAME = re.compile(r"^file name:?$", re.IGNORECASE)
EXISTS = re.compile(r"already exists|replace it\?", re.IGNORECASE)


def _dialog_box():
    """The Save As dialog's "File name" box in the front window, or None."""
    import win32gui

    from jarvis import uia

    window = uia.window_for_handle(win32gui.GetForegroundWindow())
    found = uia.find(window, kind="Edit", name=FILE_NAME) if window is not None else []
    return (window, found[0]) if found else (window, None)


def save_as(ctx, name):
    name = (name or "").strip(" .\"'")
    if not name:
        return hl("Kis naam se save karun?", "What name should I save it as?")
    if re.search(r"[\\/:*?\"<>|]", name):
        return hl("File ke naam mein \\ / : * ? \" < > | nahi chalte.", "File names can't contain \\ / : * ? \" < > |.")
    problem = ready("save as")
    if problem:
        return problem
    from jarvis import uia

    system.hotkey(*SAVE_AS_KEYS.get(front_app(), ("ctrl", "shift", "s")))
    deadline, box = time.monotonic() + 5, None
    while box is None and time.monotonic() < deadline:
        time.sleep(0.3)
        window, box = _dialog_box()
    if box is None:
        return hl("Save As ka dialog nahi khula, isliye kuch save nahi kiya.",
                  "The Save As dialog didn't open, so I didn't save anything.")
    uia.set_text(box, name)
    system.press("enter")
    time.sleep(0.8)
    window, still = _dialog_box()
    texts = " ".join(uia._value(e) or e.element_info.name or "" for e in uia.find(window, kind="Text")) if window else ""
    if EXISTS.search(texts):
        try:
            replace_it = ctx.confirm(hl(f"{name} pehle se hai. Uske upar save kar doon?",
                                        f"{name} already exists. Replace it?"))
        except turns.Cancelled:  # don't leave the dialogs standing there
            with turns.undoing("Save nahi kiya, dialog band kar diya", "It wasn't saved; I closed the dialog"):
                system.press("esc")
                time.sleep(0.3)
                system.press("esc")
            raise
        if replace_it:
            system.hotkey("alt", "y")
        else:
            system.press("esc")
            time.sleep(0.3)
            system.press("esc")
            return hl("Theek hai, save nahi kiya.", "Okay, I didn't save it.")
        time.sleep(0.8)
        window, still = _dialog_box()
    if still is not None:
        return hl("Save As dialog abhi bhi khula hai; naam check kar lo.",
                  "The Save As dialog is still open; please check the name.")
    actions.record(f"Saved the file as {name}")
    return hl(f"{name} naam se save kar diya.", f"Saved as {name}.")


# ---------------------------------------------------------------- files
def explorer_selection():
    """The files selected in the File Explorer window in front: a list of paths, or None if it isn't Explorer."""
    try:
        import win32com.client
        import win32gui

        hwnd = win32gui.GetForegroundWindow()
        for window in win32com.client.Dispatch("Shell.Application").Windows():
            try:
                if int(window.HWND) == hwnd:
                    return [Path(item.Path) for item in window.Document.SelectedItems()]
            except Exception:
                continue
    except Exception:
        log.debug("couldn't read Explorer's selection", exc_info=True)
    return None


def delete_selected(ctx):
    from jarvis.skills import files

    selected = explorer_selection()
    if selected is None:
        return hl("Kaunsi file? File Explorer mein file select karke bolo, ya uska naam bolo.",
                  "Which file? Select it in File Explorer and ask again, or say its name.")
    if len(selected) != 1:
        return hl("Ek hi file select karo, phir bolo." if selected else "Explorer mein koi file select nahi hai.",
                  "Select just one file, then ask again." if selected else "Nothing is selected in File Explorer.")
    path = actions.guard(selected[0], "delete")
    kind = "folder" if path.is_dir() else "file"
    if not ctx.confirm(hl(f"{path.name} ko Recycle Bin mein bhej doon?",
                          f"Move the {kind} {path.name} to the Recycle Bin?")):
        actions.note(f"Didn't delete {path} (you said no)")
        return hl("Theek hai, delete nahi kiya.", "Okay, I didn't delete it.")
    with turns.finish(f"{path.name} Recycle Bin mein chali gayi thi",
                      f"{path.name} had already gone to the Recycle Bin"):
        files.trash(path)
        files.drop_from_index(path)
    actions.record(f"Sent {path} to the Recycle Bin", undo=lambda: files.restore_from_bin(path),
                   undo_text=f"restore {path.name} from the Recycle Bin")
    return hl(f"{path.name} Recycle Bin mein bhej di. 'Undo that' bolo to wapas aa jayegi.",
              f"Moved {path.name} to the Recycle Bin. Say undo that to bring it back.")


def backup_dir():
    return config.LOCAL_DIR / "backups"


def _read_text(path):
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    raise SpokenError(hl("Ye file text nahi lagti, isliye edit nahi ki.", "That doesn't look like a text file."))


def edit_file(ctx, name, old, new):
    """Change old to new inside a file: text files directly (backup + undo), Office files through the app agent."""
    from jarvis.skills import files

    old, new = (old or "").strip(), (new or "").strip()
    if not old:
        return hl("File mein kya badlun?", "What should I change in the file?")
    entry = files.resolve(ctx, name, "edit")
    path = actions.guard(Path(entry.path), "edit")
    suffix = path.suffix.lower()
    if suffix in OFFICE_FILES:
        app = OFFICE_FILES[suffix]
        if not ctx.confirm(hl(f"{path.name} khol ke '{old}' ko '{new}' kar doon?",
                              f"Open {path.name} and change '{old}' to '{new}'?")):
            return hl("Theek hai, kuch nahi badla.", "Okay, I didn't change anything.")
        files.open_path(path)
        turns.sleep(3)
        from jarvis.skills import app_agent

        return app_agent.run(ctx, app, f"replace every '{old}' with '{new}', then save")
    if suffix not in TEXT_FILES:
        return hl(f"{path.name} jaisi file main seedha edit nahi karta.", f"I don't edit {suffix or 'those'} files directly.")
    text, encoding = _read_text(path)
    found = text.count(old) or len(re.findall(re.escape(old), text, re.IGNORECASE))
    if not found:
        return hl(f"{path.name} mein '{old}' nahi mila.", f"I couldn't find '{old}' in {path.name}.")
    if not ctx.confirm(hl(f"{path.name} mein {found} jagah '{old}' ko '{new}' kar doon?",
                          f"Change {found} '{old}' to '{new}' in {path.name}?")):
        return hl("Theek hai, kuch nahi badla.", "Okay, I didn't change anything.")
    backup_dir().mkdir(parents=True, exist_ok=True)
    backup = backup_dir() / f"{path.stem}.{datetime.now():%Y%m%d-%H%M%S}{path.suffix}"
    flags = 0 if old in text else re.IGNORECASE
    updated = re.sub(re.escape(old), lambda m: new, text, flags=flags)
    with turns.finish(f"{path.name} badal di thi", f"{path.name} had already been changed"):
        shutil.copy2(path, backup)
        with open(path, "w", encoding="utf-8" if encoding == "utf-8-sig" else encoding, newline="") as out:
            out.write(updated)

    def undo():
        shutil.copy2(backup, path)

    actions.record(f"Changed {found} '{old}' to '{new}' in {path} (backup: {backup.name})", undo=undo,
                   undo_text=f"put {path.name} back as it was")
    return hl(f"{path.name} mein {found} jagah badal diya. 'Undo that' bolo to wapas.",
              f"Changed {found} in {path.name}. Say undo that to put it back.")


# ---------------------------------------------------------------- skills
@skill("delete word",
       rf"^(?:please\s+)?{DELETE}\s+(?:{THIS}\s+|{LAST}\s+)?(?:(\d+|two|three|four|five)\s+)?words?(?:\s+i\s+(?:just\s+)?typed)?$",
       rf"{hi.LEAD}(?:{THIS}\s+|{LAST}\s+)?(?:(\d+|do|teen|char|chaar|paanch)\s+)?words?\s+(?:ko\s+)?{DELETE}{hi.KAR}$",
       category="editing", help=["delete last word", "delete last 3 words", "ye word mita do"],
       keywords=("word mita", "word hata", "word delete"))
def delete_word_skill(ctx, command, match):
    return delete_words(ctx, count_of(match.group(1)))


@skill("delete line",
       rf"^(?:please\s+)?{DELETE}\s+({THIS}|{LAST})\s+line$",
       rf"{hi.LEAD}({THIS}|{LAST})\s+line\s+(?:ko\s+)?{DELETE}{hi.KAR}$",
       category="editing", help=["delete this line", "delete last line", "last line hata do"],
       keywords=("line mita", "line hata", "line delete"))
def delete_line_skill(ctx, command, match):
    return delete_line(ctx, last=bool(re.match(LAST, match.group(1))))


@skill("delete all text",
       rf"^(?:please\s+)?(?:select\s+(?:all|everything)\s+and\s+{DELETE}|{DELETE}\s+(?:everything|all(?:\s+(?:the\s+)?text)?|"
       r"the\s+whole\s+text|all\s+of\s+it))$",
       rf"{hi.LEAD}(?:sab|sabkuch|sab\s+kuch|saara|sara|pura|poora)(?:\s+(?:text|likha\s+hua))?\s+(?:ko\s+)?{DELETE}{hi.KAR}$",
       category="editing", help=["delete everything", "select all and delete", "sab delete kar do"],
       keywords=("sab delete", "sab mita", "select all and delete"))
def delete_all_skill(ctx, command, match):
    return delete_all(ctx)


@skill("backspace", r"^(?:please\s+)?backspace\s+(\d{1,2}|once|twice|two|three|four|five|ten)(?:\s+times)?$",
       r"^(?:please\s+)?(\d{1,2}|do|teen|char|paanch|das)\s+(?:baar|bar|times)\s+backspace(?:\s+(?:dabao|daba\s+do|maaro|kar\w*))?$",
       category="editing", help=["backspace 5 times", "5 baar backspace"])
def backspace_skill(ctx, command, match):
    word = match.group(1)
    return backspace(ctx, {"once": 1, "twice": 2}.get(word) or count_of(word))


@skill("new line", r"^(?:please\s+)?(?:new|next)\s+line$", r"^(?:nayi|nai|agli)\s+line(?:\s+(?:karo|kar\s+do|do))?$",
       category="editing", help=["new line", "nayi line"])
def new_line_skill(ctx, command, match):
    return new_line(ctx)


@skill("text style", r"^(?:please\s+)?make\s+(?:this|it|that|the\s+text|this\s+text|the\s+selection)\s+(bold|italic|underlined?)$",
       r"^(?:please\s+)?(bold|italic|underline)\s+(?:this|it|that|the\s+text)$",
       rf"{hi.LEAD}(?:ise|isko|ye|yeh|is\s+text\s+ko)?\s*(bold|italic|underline)\s*{hi.KAR}$",
       category="editing", help=["make this bold", "bold kar do"], keywords=("bold kar", "italic kar"))
def style_skill(ctx, command, match):
    return style(ctx, match.group(1).lower().replace("underlined", "underline"))


@skill("replace text", r"^(?:please\s+)?replace\s+(.+?)\s+(?:with|by)\s+(.+?)(?:\s+(?:here|in this|in this document))?$",
       r"^(?:please\s+)?change\s+(?:the\s+word\s+)(.+?)\s+to\s+(.+)$",
       rf"{hi.LEAD}(?:isme|ismein|is\s+mein|yahan)\s+(.+?)\s+ko\s+(.+?)\s+(?:kar|se\s+replace\s+kar|me\s+badal|mein\s+badal|"
       rf"badal){hi.KAR}$",
       category="editing", help=["replace hello with hi", "isme hello ko hi kar de"],
       keywords=("replace kar", "replace with"))
def replace_skill(ctx, command, match):
    if re.search(r"\.\w{2,4}\b", command) and re.search(r"\b(?:in|mein)\s+\S+\.\w{2,4}\b", command):
        return None  # "replace X with Y in notes.txt": the file skill
    original = ctx.state.get("original") or command
    found = match.re.search(original) if original.lower() == command else None
    old, new = (found or match).group(1), (found or match).group(2)
    return replace(ctx, old, new)


@skill("save as", r"^(?:please\s+)?save\s+(?:it\s+|this\s+|the\s+file\s+)?as\s+(.+)$",
       r"^(.+?)\s+(?:naam|name)\s+se\s+save\s+kar\w*(?:\s+(?:do|de))?$",
       category="editing", help=["save as shopping list", "shopping list naam se save karo"],
       keywords=("save as", "naam se save"))
def save_as_skill(ctx, command, match):
    original = ctx.state.get("original") or command
    found = match.re.search(original) if original.lower() == command else None
    return save_as(ctx, (found or match).group(1))


@skill("delete this file", r"^(?:please\s+)?(?:delete|remove|trash)\s+(?:this|the\s+selected|selected|that)\s+(?:file|folder)s?$",
       rf"{hi.LEAD}(?:ye|yeh|is|isko|is\s+file\s+ko|ye\s+wali)\s*(?:file|folder)?\s+(?:ko\s+)?{DELETE}{hi.KAR}$",
       category="editing", help=["delete this file", "ye file delete kar"], risky=True, confirms=True)
def delete_this_file_skill(ctx, command, match):
    if not re.search(r"\b(?:file|folder|isko|is)\b", command):
        return None
    return delete_selected(ctx)


@skill("edit file",
       r"^(?:please\s+)?(?:edit|open)\s+(?:my\s+|the\s+)?(.+?\.\w{2,4})\s+and\s+(?:change|replace)\s+(.+?)\s+(?:to|with)\s+(.+)$",
       r"^(?:please\s+)?(?:in|inside)\s+(?:my\s+|the\s+)?(.+?\.\w{2,4})\s*,?\s+(?:change|replace)\s+(.+?)\s+(?:to|with)\s+(.+)$",
       r"^(?:please\s+)?replace\s+(?P<old>.+?)\s+with\s+(?P<new>.+?)\s+in\s+(?P<file>\S+\.\w{2,4})$",
       rf"{hi.LEAD}(.+?\.\w{{2,4}})\s+(?:mein|me|main)\s+(.+?)\s+ko\s+(.+?)\s+(?:kar|badal){hi.KAR}$",
       category="editing", help=["edit notes.txt and change 5 to 6", "notes.txt mein 5 ko 6 kar de"],
       risky=True, confirms=True, keywords=("file edit", "file mein badal"))
def edit_file_skill(ctx, command, match):
    original = ctx.state.get("original") or command
    found = match.re.search(original) if original.lower() == command else None
    m = found or match
    if "file" in m.re.groupindex:
        name, old, new = m.group("file"), m.group("old"), m.group("new")
    else:
        name, old, new = m.group(1), m.group(2), m.group(3)
    return edit_file(ctx, name.strip(" .\"'"), old.strip(" \"'"), new.strip(" .\"'"))


# ---------------------------------------------------------------- the AI's tool
ACTIONS = ["delete_word", "delete_line", "delete_last_line", "delete_all", "backspace", "new_line", "replace",
           "bold", "italic", "underline", "save_as"]


def edit_args(ctx, args):
    """The edit_text tool, run with the AI's arguments directly."""
    action = str(args.get("action") or "").strip().lower()
    text, new_text = str(args.get("text") or ""), str(args.get("new_text") or "")
    count = count_of(str(args.get("count") or ""), 1)
    if action == "delete_word":
        return delete_words(ctx, count)
    if action in ("delete_line", "delete_last_line"):
        return delete_line(ctx, last=action == "delete_last_line")
    if action == "delete_all":
        return delete_all(ctx)
    if action == "backspace":
        return backspace(ctx, count)
    if action == "new_line":
        return new_line(ctx)
    if action == "replace":
        return replace(ctx, text, new_text)
    if action in ("bold", "italic", "underline"):
        return style(ctx, action)
    if action == "save_as":
        return save_as(ctx, text)
    return None


@skill("edit text", r"(?!)", category="editing", tool="edit_text", run_args=edit_args,
       help=["delete last word", "replace hello with hi", "ye line hata do"],
       also=("delete word", "delete line", "delete all text", "backspace", "new line", "text style", "replace text",
             "save as"),
       params={"action": ACTIONS, "text?": "replace: the text to find; save_as: the file name",
               "new_text?": "replace: the new text", "count?": ("integer", "how many words / backspaces")},
       command=lambda args: f"edit text: {args.get('action', '')} {args.get('text', '')} {args.get('new_text', '')}",
       keywords=("ye word", "last word", "ye line", "last line", "bold kar", "replace"))
def edit_text(ctx, command, match):
    return None
