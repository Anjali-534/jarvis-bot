"""Windows UI Automation (pywinauto, "uia" backend): read an app's controls and act on them by element, not by
blind typing or screen coordinates.

Used by the WhatsApp Desktop driver (jarvis.wa_desktop) and the app agent (jarvis.skills.app_agent). Every real
side effect goes through this module, so tests replace it and nothing on the desktop is touched.

    window = find_window("notepad")            # a top-level window wrapper, or None
    nodes = snapshot(window)                   # [Node(id=1, type="Button", name="Add New Tab", ...), ...]
    print(as_text(nodes))                      # compact text for the AI: '1 Button "Add New Tab"'
    click(nodes[0]); set_text(node, "hello"); press("ctrl+n")
"""
import logging
import re
import time
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

MAX_NODES = 150        # elements sent to the AI
MAX_VISITED = 1500     # elements walked to find them (WebView apps have deep trees)
INTERACTIVE = {"Button", "Edit", "Document", "MenuItem", "TabItem", "ListItem", "Hyperlink", "CheckBox",
               "RadioButton", "ComboBox", "Slider", "TreeItem", "DataItem", "SplitButton", "Spinner", "Menu",
               "ToolBar", "Tab", "List", "Custom"}
SKIP_TYPES = {"TitleBar", "ScrollBar", "Thumb", "Separator", "Image"}
CHROME_NAMES = {"minimize", "maximize", "restore", "close", "system"}  # window frame buttons: never offered


class UIAError(Exception):
    """UI Automation isn't available or the element went away."""


@dataclass
class Node:
    id: int
    type: str
    name: str
    enabled: bool = True
    value: str = ""
    automation_id: str = ""
    class_name: str = ""
    password: bool = False
    ref: object = field(default=None, repr=False, compare=False)   # the pywinauto wrapper

    def line(self):
        text = f'{self.id} {self.type} "{self.name[:60]}"'
        if self.value and not self.password:
            text += f' value="{self.value[:40]}"'
        if self.password:
            text += " [password field]"
        if not self.enabled:
            text += " (disabled)"
        return text


def _desktop():
    try:
        from pywinauto import Desktop
    except ImportError as exc:
        raise UIAError("pywinauto isn't installed") from exc
    return Desktop(backend="uia")


def windows():
    """Top-level windows as (title, process name, wrapper)."""
    from jarvis import desktop

    result = []
    for wrapper in _desktop().windows():
        try:
            title = wrapper.window_text() or ""
            exe = desktop._process_name(wrapper.element_info.process_id)
        except Exception:
            continue
        if title:
            result.append((title, exe, wrapper))
    return result


def find_window(title=None, exe=None, timeout=0.0, title_re=None):
    """The first top-level window whose process is one of `exe` (a name or a tuple), whose title matches
    `title_re` (a full match), or whose title contains `title` (case-insensitive)."""
    deadline = time.monotonic() + timeout
    exes = {e.lower() for e in ((exe,) if isinstance(exe, str) else (exe or ()))}
    pattern = re.compile(title_re, re.IGNORECASE) if isinstance(title_re, str) else title_re
    while True:
        for win_title, win_exe, wrapper in windows():
            if exes and win_exe in exes:
                return wrapper
            if pattern is not None and pattern.fullmatch(win_title):
                return wrapper
            if title and title.lower() in win_title.lower():
                return wrapper
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.5)


def window_for_handle(hwnd):
    """The UIA wrapper of a top-level window found by jarvis.desktop (its hwnd)."""
    try:
        return _desktop().window(handle=hwnd).wrapper_object()
    except UIAError:
        raise
    except Exception as exc:
        raise UIAError(str(exc)) from exc


def focus(wrapper):
    try:
        if wrapper.is_minimized():
            wrapper.restore()
        wrapper.set_focus()
    except Exception as exc:
        log.debug("[uia] focus failed: %s", exc)
    time.sleep(0.3)


def is_foreground(wrapper):
    try:
        import win32gui

        return win32gui.GetForegroundWindow() == wrapper.handle
    except Exception:
        return False


def bring_to_front(wrapper, tries=3):
    """Make the window the foreground one (keys and typing go there). False if Windows won't allow it."""
    from jarvis import desktop

    for _ in range(tries):
        if is_foreground(wrapper):
            return True
        try:
            desktop.focus(wrapper.handle)  # restores, and uses the Alt-key trick when Windows blocks focus
        except Exception:
            focus(wrapper)
        time.sleep(0.4)
    return is_foreground(wrapper)


def _value(wrapper):
    try:
        return str(wrapper.iface_value.CurrentValue or "")
    except Exception:
        return ""


def _is_password(wrapper):
    try:
        return bool(wrapper.element_info.element.CurrentIsPassword)
    except Exception:
        return False


def node_of(wrapper, number=0):
    info = wrapper.element_info
    kind = info.control_type or ""
    return Node(number, kind, (info.name or "").replace("\n", " ").strip(), bool(getattr(info, "enabled", True)),
                _value(wrapper) if kind in ("Edit", "ComboBox", "Document") else "", info.automation_id or "",
                info.class_name or "", _is_password(wrapper) if kind == "Edit" else False, wrapper)


def snapshot(window, limit=MAX_NODES, visited=MAX_VISITED):
    """The window's useful controls, breadth-first: interactive ones, and text that has a name."""
    nodes, queue, seen = [], [window], 0
    while queue and len(nodes) < limit and seen < visited:
        wrapper = queue.pop(0)
        seen += 1
        try:
            info = wrapper.element_info
            kind = info.control_type or ""
            if kind in SKIP_TYPES:
                continue
            if wrapper is not window and getattr(info, "visible", True) is False:
                continue
            name = (info.name or "").strip()
            if wrapper is not window and (kind in INTERACTIVE and (name or kind in ("Edit", "Document"))
                                          or kind == "Text" and name) and name.lower() not in CHROME_NAMES:
                nodes.append(node_of(wrapper, len(nodes) + 1))
            queue.extend(wrapper.children())
        except Exception:
            continue
    return nodes


def as_text(nodes):
    return "\n".join(node.line() for node in nodes)


@dataclass
class Row:
    """One element as read in a single cached UI Automation call: its type, name, automation id and box, plus a
    way to get the full pywinauto wrapper (for clicking or reading live values)."""
    kind: str
    name: str
    automation_id: str
    rect: tuple
    element: object = field(default=None, repr=False)
    _wrapper: object = field(default=None, repr=False)

    def wrapper(self):
        if self._wrapper is None:
            from pywinauto.controls.uiawrapper import UIAWrapper
            from pywinauto.uia_element_info import UIAElementInfo

            self._wrapper = UIAWrapper(UIAElementInfo(self.element))
        return self._wrapper


def _cached_rows(window, kind=None):
    """Every descendant's type, name, id and box in ONE cross-process call (FindAllBuildCache). Reading them one
    by one costs 4-5 calls per element: minutes on a big WhatsApp chat on a slow laptop (seen live: 7 minutes).
    WhatsApp's tree holds its web content twice, so copies at the same place with the same name are dropped."""
    from pywinauto.uia_defines import IUIA

    iuia = IUIA()
    automation, dll = iuia.iuia, iuia.UIA_dll
    element = window.element_info.element
    if kind:
        condition = automation.CreatePropertyCondition(dll.UIA_ControlTypePropertyId, iuia.known_control_types[kind])
    else:
        condition = iuia.true_condition
    cache = automation.CreateCacheRequest()
    for prop in (dll.UIA_ControlTypePropertyId, dll.UIA_NamePropertyId, dll.UIA_AutomationIdPropertyId,
                 dll.UIA_BoundingRectanglePropertyId):
        cache.AddProperty(prop)
    found = element.FindAllBuildCache(iuia.tree_scope["descendants"], condition, cache)
    types = iuia.known_control_type_ids
    rows, seen = [], set()
    for index in range(found.Length):
        item = found.GetElement(index)
        try:
            r = item.CachedBoundingRectangle
            row = Row(types.get(item.CachedControlType, ""), item.CachedName or "", item.CachedAutomationId or "",
                      (r.left, r.top, r.right, r.bottom), item)
        except Exception:
            continue
        key = (row.kind, row.name, row.automation_id, row.rect)
        if key in seen:
            continue
        seen.add(key)
        rows.append(row)
    return rows


def rows(window, kind=None, limit=MAX_VISITED * 4):
    """Fast read of a window's elements as Rows, in tree order (see _cached_rows). Falls back to walking wrappers
    when the window isn't a live UI Automation element (tests' fakes)."""
    try:
        return _cached_rows(window, kind)[:limit]
    except Exception:
        pass
    found = []
    for wrapper in find(window, kind=kind, limit=limit):
        info = wrapper.element_info
        try:
            rect = info.rectangle
            box = (rect.left, rect.top, rect.right, rect.bottom)
        except Exception:
            box = (0, 0, 0, 0)
        found.append(Row(info.control_type or "", info.name or "", getattr(info, "automation_id", "") or "", box,
                         None, wrapper))
    return found


def _native_find_all(window, kind=None):
    """UI Automation's own FindAll in one cached call (see _cached_rows), as pywinauto wrappers."""
    return [row.wrapper() for row in _cached_rows(window, kind)]


def find(window, kind=None, name=None, class_part=None, limit=MAX_VISITED):
    """Descendants matching a control type, a name regex and/or part of the class name, in tree order."""
    pattern = re.compile(name, re.IGNORECASE) if isinstance(name, str) else name
    found = []
    try:
        candidates = _native_find_all(window, kind)
    except Exception:  # not a real UIA element (tests), or the native call failed: walk the tree instead
        candidates = None
    if candidates is None:
        try:
            candidates = window.descendants(control_type=kind) if kind else window.descendants()
        except Exception as exc:
            raise UIAError(str(exc)) from exc
    for wrapper in candidates[:limit]:
        info = wrapper.element_info
        if pattern and not pattern.search(info.name or ""):
            continue
        if class_part and class_part not in (info.class_name or ""):
            continue
        found.append(wrapper)
    return found


# ---------------------------------------------------------------- actions
def click(node_or_wrapper):
    wrapper = getattr(node_or_wrapper, "ref", None) or node_or_wrapper
    try:
        wrapper.invoke()
        return
    except Exception:
        pass
    try:
        wrapper.select()
        return
    except Exception:
        pass
    wrapper.click_input()


def click_real(node_or_wrapper):
    """A real mouse click at the element's centre, for controls that ignore UIA's Invoke (WhatsApp's chat rows,
    web text boxes). The window must already be in front."""
    wrapper = getattr(node_or_wrapper, "ref", None) or node_or_wrapper
    wrapper.click_input()


_SPECIAL = set("{}+^%~()")


def escape_keys(text):
    """Literal text for pywinauto.keyboard.send_keys ("45*12" stays "45*12", "(a)" becomes "{(}a{)}")."""
    return "".join("{" + ch + "}" if ch in _SPECIAL else ch for ch in text)


def type_text(text):
    """Type into whatever has the keyboard focus."""
    from pywinauto import keyboard

    from jarvis import stop_listener

    for piece in stop_listener.chunks(text):  # "Hey Jarvis, ruk" stops it mid-text (raises Aborted)
        keyboard.send_keys(escape_keys(piece), with_spaces=True, with_tabs=True, with_newlines=False, pause=0.01)


def set_text(node_or_wrapper, text, replace=True):
    """Put text into an edit box: the Value pattern when the control has one, else focus it and type."""
    wrapper = getattr(node_or_wrapper, "ref", None) or node_or_wrapper
    if replace:
        try:
            wrapper.set_edit_text(text)
            return
        except Exception:
            pass
    try:
        wrapper.set_focus()
    except Exception:
        click(wrapper)
    if replace:
        press("ctrl+a")
    type_text(text)


KEYS = {"enter": "{ENTER}", "tab": "{TAB}", "esc": "{ESC}", "escape": "{ESC}", "backspace": "{BACKSPACE}",
        "delete": "{DELETE}", "up": "{UP}", "down": "{DOWN}", "left": "{LEFT}", "right": "{RIGHT}",
        "home": "{HOME}", "end": "{END}", "pageup": "{PGUP}", "pagedown": "{PGDN}", "space": "{SPACE}",
        **{f"f{i}": f"{{F{i}}}" for i in range(1, 13)}}
MODIFIERS = {"ctrl": "^", "control": "^", "alt": "%", "shift": "+"}


def key_sequence(spec):
    """'ctrl+n' -> '^n', 'enter' -> '{ENTER}', 'ctrl+shift+t' -> '^+t'. ValueError for anything else."""
    parts = [p.strip().lower() for p in (spec or "").replace(" ", "").split("+") if p.strip()]
    if not parts:
        raise ValueError("no key")
    *mods, key = parts
    if any(m not in MODIFIERS for m in mods):
        raise ValueError(f"unknown modifier in {spec!r}")
    if key in KEYS:
        main = KEYS[key]
    elif len(key) == 1 and key.isprintable():
        main = escape_keys(key)
    else:
        raise ValueError(f"unknown key {key!r}")
    return "".join(MODIFIERS[m] for m in mods) + main


def press(spec):
    from pywinauto import keyboard

    keyboard.send_keys(key_sequence(spec))
