"""What kind of Windows this is, so nothing assumes the developer's laptop: Windows 10 or 11, Home or Pro, the display
language (UI Automation names are translated: a Hindi Windows says "खोजें", not "Search"), where Desktop really is
(OneDrive often moves it), display scaling per monitor, how many monitors, dark or light theme, admin rights.

Every function is safe to call anywhere: on error (or off Windows) it returns a neutral default.
"""
import ctypes
import functools
import locale
import logging
import os
import platform
import re
import sys
from pathlib import Path

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"


def _reg(path, name, hive="HKLM", default=None):
    if not IS_WINDOWS:
        return default
    import winreg

    root = {"HKLM": winreg.HKEY_LOCAL_MACHINE, "HKCU": winreg.HKEY_CURRENT_USER}[hive]
    try:
        with winreg.OpenKey(root, path) as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return default


CURRENT_VERSION = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"


@functools.lru_cache(maxsize=1)
def windows_build():
    build = _reg(CURRENT_VERSION, "CurrentBuildNumber") or (platform.version().split(".")[-1] if IS_WINDOWS else "0")
    try:
        return int(build)
    except (TypeError, ValueError):
        return 0


def windows_version():
    """'11' or '10' (Windows 11 still reports 10.0 everywhere; the build number tells them apart), '' off Windows."""
    if not IS_WINDOWS:
        return ""
    return "11" if windows_build() >= 22000 else "10"


@functools.lru_cache(maxsize=1)
def edition():
    """'Home', 'Pro', 'Enterprise', 'Education'... from EditionID ("Core" is Home, "CoreSingleLanguage" too)."""
    value = _reg(CURRENT_VERSION, "EditionID") or ""
    if value.startswith("Core"):
        return "Home" + (" Single Language" if "SingleLanguage" in value else "")
    for name in ("Professional", "Enterprise", "Education", "ServerStandard"):
        if value.startswith(name):
            return {"Professional": "Pro", "ServerStandard": "Server"}.get(name, name)
    return value or "unknown"


@functools.lru_cache(maxsize=1)
def ui_language():
    """The Windows display language as a tag: 'en-US', 'hi-IN', 'de-DE'... (not the keyboard or region)."""
    if IS_WINDOWS:
        try:
            lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            buffer = ctypes.create_unicode_buffer(85)
            if ctypes.windll.kernel32.LCIDToLocaleName(lang_id, buffer, 85, 0):
                return buffer.value
        except Exception:
            pass
        preferred = _reg(r"Control Panel\Desktop", "PreferredUILanguages", "HKCU")
        if preferred:
            return preferred[0] if isinstance(preferred, (list, tuple)) else str(preferred)
    return (locale.getlocale()[0] or "en_US").replace("_", "-")


def is_english_ui():
    return ui_language().lower().startswith("en")


def known_folders():
    """{"desktop": Path, "documents": ..., "downloads": ..., "pictures": ..., "music": ..., "videos": ..., "home": ...}"""
    folders = {"home": Path.home()}
    try:
        from jarvis.skills import files

        folders.update({name.lower(): Path(path) for name, path in files.known_folders().items()})
    except Exception:
        pass
    for name in ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos"):
        folders.setdefault(name.lower(), Path.home() / name)
    folders.setdefault("temp", Path(os.environ.get("TEMP", Path.home())))
    return folders


def onedrive_desktop():
    """True when OneDrive backs up (and so moved) the Desktop."""
    return "onedrive" in str(known_folders().get("desktop", "")).lower()


def monitors():
    """[{"x", "y", "width", "height", "scale"}] for every monitor, primary first. scale: 1.0 = 100%, 1.5 = 150%."""
    if not IS_WINDOWS:
        return []
    from ctypes import wintypes

    found = []
    try:
        shcore = ctypes.windll.shcore
    except Exception:
        shcore = None

    def visit(hmonitor, hdc, rect, data):
        r = rect.contents
        scale = 1.0
        if shcore is not None:
            dpi_x, dpi_y = ctypes.c_uint(), ctypes.c_uint()
            if shcore.GetDpiForMonitor(hmonitor, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)) == 0:
                scale = dpi_x.value / 96
        found.append({"x": r.left, "y": r.top, "width": r.right - r.left, "height": r.bottom - r.top,
                      "scale": round(scale, 2), "primary": r.left == 0 and r.top == 0})
        return True

    callback = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(wintypes.RECT),
                                  ctypes.c_double)
    try:
        ctypes.windll.user32.EnumDisplayMonitors(None, None, callback(visit), 0)
    except Exception as exc:
        log.debug("[sysinfo] monitors: %s", exc)
    return sorted(found, key=lambda m: not m["primary"])


def scaling():
    """The primary monitor's scale (1.25 = 125%)."""
    found = monitors()
    return found[0]["scale"] if found else 1.0


def theme():
    """'dark' or 'light' (the apps' theme)."""
    value = _reg(r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "AppsUseLightTheme", "HKCU", 1)
    return "light" if value else "dark"


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def make_dpi_aware():
    """Per-monitor DPI awareness: coordinates from UI Automation and the mouse then agree at 125-200% scaling.
    Call before creating any window. Harmless if already set."""
    if not IS_WINDOWS:
        return False
    try:
        return bool(ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)))  # PER_MONITOR_AWARE_V2
    except Exception:
        try:
            return ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0
        except Exception:
            return False


def summary():
    """A short dict for reports and the problem report (nothing personal: no user or machine names)."""
    found = monitors()
    return {
        "windows": f"{windows_version()} {edition()} (build {windows_build()})" if IS_WINDOWS else platform.platform(),
        "language": ui_language(),
        "desktop": "OneDrive" if onedrive_desktop() else "local",
        "monitors": len(found) or 1,
        "scaling": ", ".join(f"{int(m['scale'] * 100)}%" for m in found) or "100%",
        "theme": theme(),
        "admin": is_admin(),
        "python": platform.python_version(),
    }


# ---------------------------------------------------------------- UI names in other display languages
# UI Automation names are translated with the Windows UI. Prefer control types and automation ids; where a name is
# the only handle, match these translations too (en, hi, and a few common ones).
UI_NAMES = {
    "search": ["search", "खोजें", "खोज", "suchen", "rechercher", "buscar", "pesquisar", "cerca", "検索"],
    "close": ["close", "बंद करें", "schließen", "fermer", "cerrar", "fechar", "chiudi", "閉じる"],
    "minimize": ["minimize", "छोटा करें", "minimieren", "réduire", "minimizar", "riduci a icona", "最小化"],
    "maximize": ["maximize", "बड़ा करें", "maximieren", "agrandir", "maximizar", "ingrandisci", "最大化"],
    "settings": ["settings", "सेटिंग्स", "einstellungen", "paramètres", "configuración", "configurações",
                 "impostazioni", "設定"],
    "save": ["save", "सहेजें", "speichern", "enregistrer", "guardar", "salvar", "salva", "保存"],
    "send": ["send", "भेजें", "senden", "envoyer", "enviar", "invia", "送信"],
    "on": ["on", "चालू", "ein", "activé", "activado", "ativado", "attivato", "オン"],
    "off": ["off", "बंद", "aus", "désactivé", "desactivado", "desativado", "disattivato", "オフ"],
    "back": ["back", "वापस", "zurück", "précédent", "atrás", "voltar", "indietro", "戻る"],
    "address bar": ["address and search bar", "address bar", "पता और खोज बार", "adress- und suchleiste",
                    "barre d'adresse", "barra de direcciones"],
}


def ui_name_pattern(key):
    """A regex matching an English UI name in every language we know (for UI Automation name matching)."""
    names = UI_NAMES.get(key.lower(), [key])
    return re.compile("|".join(rf"(?:^|\b){re.escape(n)}(?:\b|$)" for n in names), re.IGNORECASE)
