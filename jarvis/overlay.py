"""Click anything, in any app (like Windows Voice Access): numbered badges over the front window's clickable elements,
and a 3x3 mouse grid for places without UI Automation elements (games, canvases, remote desktops).

    targets = collect()                # the front window's clickable / focusable elements, in reading order
    show_numbers(targets)              # a badge with a number on each (transparent, click-through, always on top)
    get(7).center                      # where to click
    show_grid(); zoom(5); cell_rect(3) # the grid: a number zooms into that cell, "click" clicks the centre
    hide()

The overlay never takes the keyboard focus or the mouse (WS_EX_NOACTIVATE | WS_EX_TRANSPARENT): clicks and keys go
to the app underneath. Coordinates are physical screen pixels; the process is made per-monitor DPI aware so they
agree with UI Automation and the mouse at 125-200% scaling and across monitors.
"""
import logging
import queue
import threading
import time
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

MAX_TARGETS = 200
HIDE_AFTER = 120          # seconds without a command: the overlay goes away by itself
ROW = 14                  # elements whose tops are this close (pixels) are on the same row for the numbering
KEY = "#ff00fe"           # the overlay's transparent colour (never drawn otherwise)

# UI Automation control type ids
BUTTON, CHECKBOX, COMBOBOX, EDIT, HYPERLINK, IMAGE, LISTITEM, LIST, MENU, MENUBAR, MENUITEM = (
    50000, 50002, 50003, 50004, 50005, 50006, 50007, 50008, 50009, 50010, 50011)
RADIO, SCROLLBAR, SLIDER, SPINNER, TAB, TABITEM, TEXT, TOOLBAR, TREEITEM, CUSTOM, GROUP, THUMB = (
    50013, 50014, 50015, 50016, 50018, 50019, 50020, 50021, 50024, 50025, 50026, 50027)
DATAITEM, DOCUMENT, SPLITBUTTON, WINDOW, PANE, HEADERITEM, TITLEBAR = 50029, 50030, 50031, 50032, 50033, 50035, 50037
TYPE_NAMES = {BUTTON: "Button", CHECKBOX: "CheckBox", COMBOBOX: "ComboBox", EDIT: "Edit", HYPERLINK: "Hyperlink",
              IMAGE: "Image", LISTITEM: "ListItem", MENUITEM: "MenuItem", RADIO: "RadioButton", SLIDER: "Slider",
              SPINNER: "Spinner", TABITEM: "TabItem", TEXT: "Text", TREEITEM: "TreeItem", CUSTOM: "Custom",
              GROUP: "Group", DATAITEM: "DataItem", SPLITBUTTON: "SplitButton", HEADERITEM: "HeaderItem",
              PANE: "Pane", DOCUMENT: "Document"}
CLICKABLE = {BUTTON, CHECKBOX, COMBOBOX, EDIT, HYPERLINK, LISTITEM, MENUITEM, RADIO, SLIDER, SPINNER, TABITEM,
             TREEITEM, DATAITEM, SPLITBUTTON, HEADERITEM}
FOCUSABLE_ONLY = {CUSTOM, GROUP, IMAGE, TEXT, PANE}   # clickable when the app marks them keyboard-focusable

# UI Automation property ids
P_RECT, P_TYPE, P_NAME, P_FOCUSABLE, P_ENABLED, P_ID, P_OFFSCREEN, P_CLASS = (
    30001, 30003, 30005, 30009, 30010, 30011, 30022, 30012)


@dataclass
class Target:
    number: int
    name: str
    kind: str
    rect: tuple                 # (left, top, right, bottom), physical screen pixels
    automation_id: str = ""
    ref: object = field(default=None, repr=False, compare=False)   # the IUIAutomationElement (or a wrapper)

    @property
    def center(self):
        left, top, right, bottom = self.rect
        return (left + right) // 2, (top + bottom) // 2

    @property
    def label(self):
        return self.name or self.automation_id or self.kind


# ---------------------------------------------------------------- reading the window (pure parts are tested)
def order_targets(items, limit=MAX_TARGETS):
    """Number elements in reading order (rows top to bottom, left to right), dropping duplicates: an element with
    exactly the same box as one already kept (a list item and its text) and empty or invisible boxes.
    items: [Target] (numbers are reassigned)."""
    kept, boxes = [], set()
    for item in items:
        left, top, right, bottom = item.rect
        if right - left < 3 or bottom - top < 3:
            continue
        if item.rect in boxes:
            continue
        boxes.add(item.rect)
        kept.append(item)
    rows = []  # group into rows by top edge
    for item in sorted(kept, key=lambda t: (t.rect[1], t.rect[0])):
        if rows and abs(item.rect[1] - rows[-1][0]) <= ROW:
            rows[-1][1].append(item)
        else:
            rows.append((item.rect[1], [item]))
    ordered = [t for _, row in rows for t in sorted(row, key=lambda t: t.rect[0])][:limit]
    for number, item in enumerate(ordered, 1):
        item.number = number
    return ordered


def visible_in(rect, bounds):
    """The part of rect inside bounds (both (l, t, r, b)), or None if they don't overlap."""
    left, top = max(rect[0], bounds[0]), max(rect[1], bounds[1])
    right, bottom = min(rect[2], bounds[2]), min(rect[3], bounds[3])
    return (left, top, right, bottom) if right > left and bottom > top else None


def is_target(kind, focusable, enabled, offscreen, name):
    if offscreen or not enabled:
        return False
    if kind in CLICKABLE:
        return True
    return kind in FOCUSABLE_ONLY and bool(focusable) and bool(name)


def foreground_hwnd():
    import win32gui

    return win32gui.GetForegroundWindow()


def window_rect(hwnd):
    import win32gui

    return tuple(win32gui.GetWindowRect(hwnd))


def collect(hwnd=None, limit=MAX_TARGETS):
    """The clickable / focusable elements of a window (default: the one in front), numbered in reading order.
    One cached UI Automation call (FindAllBuildCache) reads every property at once: fast even on web pages."""
    from jarvis import sysinfo

    sysinfo.make_dpi_aware()
    hwnd = hwnd or foreground_hwnd()
    if not hwnd:
        return []
    from pywinauto.uia_defines import IUIA

    iuia = IUIA()
    automation = iuia.iuia
    root = automation.ElementFromHandle(hwnd)
    cache = automation.CreateCacheRequest()
    for prop in (P_RECT, P_TYPE, P_NAME, P_FOCUSABLE, P_ENABLED, P_ID, P_OFFSCREEN):
        cache.AddProperty(prop)
    found = root.FindAllBuildCache(iuia.tree_scope["descendants"], automation.ControlViewCondition, cache)
    bounds = window_rect(hwnd)
    items = []
    for index in range(found.Length):
        element = found.GetElement(index)
        try:
            kind = element.CachedControlType
            name = (element.CachedName or "").replace("\n", " ").strip()
            if not is_target(kind, element.CachedIsKeyboardFocusable, element.CachedIsEnabled,
                             element.CachedIsOffscreen, name):
                continue
            r = element.CachedBoundingRectangle
            rect = visible_in((r.left, r.top, r.right, r.bottom), bounds)
            if rect is None:
                continue
            items.append(Target(0, name[:80], TYPE_NAMES.get(kind, str(kind)), rect,
                                element.CachedAutomationId or "", element))
        except Exception:
            continue
    return order_targets(items, limit)


# ---------------------------------------------------------------- the grid (pure maths, tested)
def grid_cells(rect, size=3):
    """The size x size cells of rect, numbered 1..9 left to right, top to bottom: [(l, t, r, b)]."""
    left, top, right, bottom = rect
    width, height = right - left, bottom - top
    cells = []
    for row in range(size):
        for col in range(size):
            cells.append((left + width * col // size, top + height * row // size,
                          left + width * (col + 1) // size, top + height * (row + 1) // size))
    return cells


def center(rect):
    return (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2


def cell(rect, number, size=3):
    """Cell `number` (1-based) of rect; ValueError if out of range."""
    cells = grid_cells(rect, size)
    if not 1 <= number <= len(cells):
        raise ValueError(f"the grid has cells 1 to {len(cells)}")
    return cells[number - 1]


def monitor_rect_for(hwnd=None):
    """The monitor (work area included) holding the window, else the primary screen: (l, t, r, b)."""
    import win32api

    try:
        monitor = win32api.MonitorFromWindow(hwnd or foreground_hwnd(), 2)  # MONITOR_DEFAULTTONEAREST
        return tuple(win32api.GetMonitorInfo(monitor)["Monitor"])
    except Exception:
        return 0, 0, win32api.GetSystemMetrics(0), win32api.GetSystemMetrics(1)


def virtual_screen():
    import win32api

    x, y = win32api.GetSystemMetrics(76), win32api.GetSystemMetrics(77)
    return x, y, x + win32api.GetSystemMetrics(78), y + win32api.GetSystemMetrics(79)


# ---------------------------------------------------------------- state
class _State:
    def __init__(self):
        self.mode = None          # "numbers" | "grid" | None
        self.targets = []
        self.grid = None          # current region (l, t, r, b)
        self.grid_history = []    # regions zoomed out of ("back")
        self.hwnd = None          # the window the numbers belong to
        self.last_used = 0.0
        self.lock = threading.RLock()


STATE = _State()


def mode():
    if STATE.mode and time.monotonic() - STATE.last_used > HIDE_AFTER:
        hide()
    return STATE.mode


def targets():
    return list(STATE.targets)


def get(number):
    """The numbered target, or None."""
    return next((t for t in STATE.targets if t.number == int(number)), None)


def touch():
    STATE.last_used = time.monotonic()


def number_for(name):
    """The badge number of the first target whose name contains `name` (case-insensitive), else None."""
    wanted = (name or "").lower()
    for target in STATE.targets:
        if target.name.lower() == wanted:
            return target.number
    return next((t.number for t in STATE.targets if wanted in t.name.lower()), None)


# ---------------------------------------------------------------- drawing
class _Painter:
    """One Tk thread owns a borderless, transparent, click-through, topmost window over the whole virtual screen."""

    def __init__(self):
        self.requests = queue.Queue()
        self.ready = threading.Event()
        self.hwnd = None
        self.thread = threading.Thread(target=self._run, name="click-overlay", daemon=True)
        self.thread.start()
        self.ready.wait(5)

    def _run(self):
        import tkinter as tk

        from jarvis import sysinfo

        sysinfo.make_dpi_aware()
        root = tk.Tk()
        root.withdraw()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.configure(bg=KEY)
        root.attributes("-transparentcolor", KEY)
        x0, y0, x1, y1 = virtual_screen()
        root.geometry(f"{x1 - x0}x{y1 - y0}+{x0}+{y0}")
        canvas = tk.Canvas(root, bg=KEY, highlightthickness=0, bd=0)
        canvas.pack(fill="both", expand=True)
        root.update_idletasks()
        self.hwnd = int(root.wm_frame(), 16)
        self.origin = (x0, y0)
        _click_through(self.hwnd)
        self.ready.set()

        def serve():
            try:
                while True:
                    action, payload = self.requests.get_nowait()
                    if action == "draw":
                        canvas.delete("all")
                        payload(canvas, self.origin)
                        _show_no_activate(self.hwnd)
                        root.lift()
                    elif action == "clear":
                        canvas.delete("all")
                        root.withdraw()
            except queue.Empty:
                pass
            root.after(30, serve)

        root.after(30, serve)
        root.mainloop()

    def draw(self, painter):
        self.requests.put(("draw", painter))

    def clear(self):
        self.requests.put(("clear", None))


_painter = None
_painter_lock = threading.Lock()


def painter():
    global _painter
    with _painter_lock:
        if _painter is None or not _painter.thread.is_alive():
            _painter = _Painter()
        return _painter


def _click_through(hwnd):
    """Layered + transparent to the mouse + never activated + not in Alt+Tab."""
    import win32con
    import win32gui

    style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
    style |= (win32con.WS_EX_LAYERED | win32con.WS_EX_TRANSPARENT | win32con.WS_EX_TOOLWINDOW |
              win32con.WS_EX_TOPMOST | 0x08000000)  # WS_EX_NOACTIVATE
    win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, style)


def _show_no_activate(hwnd):
    import win32con
    import win32gui

    win32gui.ShowWindow(hwnd, win32con.SW_SHOWNOACTIVATE)
    win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0,
                          win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE)


def _badge(canvas, x, y, text, big=False):
    font = ("Segoe UI", 16 if big else 9, "bold")
    item = canvas.create_text(x, y, text=text, font=font, fill="#000000", anchor="nw")
    left, top, right, bottom = canvas.bbox(item)
    pad = 3 if not big else 6
    box = canvas.create_rectangle(left - pad, top - 1, right + pad, bottom + 1, fill="#ffd400", outline="#1a1a1a",
                                  width=1)
    canvas.tag_raise(item, box)


def badge_position(target, origin):
    """Top-left corner of the element (inside the screen), relative to the overlay."""
    left, top, _, _ = target.rect
    return left - origin[0] + 1, top - origin[1] + 1


def show_numbers(found=None, hwnd=None):
    """Number the targets (default: everything clickable in the front window) and draw the badges. Returns them."""
    with STATE.lock:
        found = collect(hwnd) if found is None else found
        STATE.targets, STATE.mode, STATE.grid = list(found), "numbers", None
        STATE.hwnd = hwnd or _safe_foreground()
        touch()

    def draw(canvas, origin):
        for target in found:
            x, y = badge_position(target, origin)
            _badge(canvas, x, y, str(target.number))

    painter().draw(draw)
    return found


def renumber(subset):
    """Show numbers on just these targets (several matched a name), numbered 1..n again."""
    for number, target in enumerate(subset, 1):
        target.number = number
    return show_numbers(list(subset), STATE.hwnd)


def show_grid(region=None):
    with STATE.lock:
        STATE.mode, STATE.targets = "grid", []
        STATE.grid = tuple(region or monitor_rect_for())
        STATE.grid_history = []
        touch()
    _draw_grid()
    return STATE.grid


def zoom(number):
    """Zoom the grid into one cell (it becomes the new 3x3 grid). Returns the new region."""
    with STATE.lock:
        if STATE.grid is None:
            raise ValueError("no grid")
        new = cell(STATE.grid, int(number))
        if new[2] - new[0] < 9 or new[3] - new[1] < 9:
            return STATE.grid  # as small as it sensibly gets
        STATE.grid_history.append(STATE.grid)
        STATE.grid = new
        touch()
    _draw_grid()
    return STATE.grid


def zoom_out():
    with STATE.lock:
        if STATE.grid_history:
            STATE.grid = STATE.grid_history.pop()
        touch()
    _draw_grid()
    return STATE.grid


def grid_region():
    return STATE.grid


def cell_rect(number):
    if STATE.grid is None:
        raise ValueError("no grid")
    return cell(STATE.grid, int(number))


def _draw_grid():
    region = STATE.grid

    def draw(canvas, origin):
        ox, oy = origin
        left, top, right, bottom = region
        canvas.create_rectangle(left - ox, top - oy, right - ox - 1, bottom - oy - 1, outline="#0a84ff", width=3)
        for number, c in enumerate(grid_cells(region), 1):
            canvas.create_rectangle(c[0] - ox, c[1] - oy, c[2] - ox, c[3] - oy, outline="#0a84ff", width=2)
            x, y = center(c)
            big = (c[2] - c[0]) > 120
            _badge(canvas, x - ox - (10 if big else 5), y - oy - (14 if big else 7), str(number), big=big)

    painter().draw(draw)


def hide():
    with STATE.lock:
        was = STATE.mode
        STATE.mode, STATE.targets, STATE.grid, STATE.grid_history = None, [], None, []
    if _painter is not None:
        _painter.clear()
    return was


def _safe_foreground():
    try:
        return foreground_hwnd()
    except Exception:
        return None
