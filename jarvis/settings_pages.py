"""Every Windows 11 Settings page (ms-settings: URIs) with English and Hinglish keywords, and the lookup.

    find("night light")          -> Page("nightlight", "Night light", ...)
    find("default browser")      -> Page("defaultapps", ...)
    find("screen ki roshni")     -> Page("display", ...)
"""
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Page:
    uri: str          # after "ms-settings:" ("" = the Settings home page)
    title: str
    keywords: tuple


def _p(uri, title, *keywords):
    return Page(uri, title, tuple(k.lower() for k in keywords))


PAGES = [
    # ---------------------------------------------------------------- system
    _p("", "Settings", "settings", "main settings", "windows settings", "system settings"),
    _p("display", "Display", "display", "screen", "resolution", "scale", "brightness", "roshni", "screen ki roshni",
       "multiple displays", "monitor", "orientation", "rotate screen"),
    _p("nightlight", "Night light", "night light", "blue light", "eye comfort", "raat ki roshni", "warm screen"),
    _p("display-advanced", "Advanced display", "advanced display", "refresh rate", "display information"),
    _p("display-advancedgraphics", "Graphics", "graphics", "gpu", "graphics preference", "graphics settings"),
    _p("display-hdr", "HDR", "hdr", "high dynamic range"),
    _p("sound", "Sound", "sound", "audio", "speakers", "output device", "input device", "awaaz", "aawaz",
       "sound settings"),
    _p("sound-devices", "Sound devices", "sound devices", "audio devices", "all sound devices"),
    _p("apps-volume", "Volume mixer", "volume mixer", "app volume", "volume", "per app volume"),
    _p("notifications", "Notifications", "notifications", "notification", "alerts", "popups", "toast",
       "notification band"),
    _p("quiethours", "Focus", "focus", "focus assist", "do not disturb", "dnd", "quiet hours", "focus session"),
    _p("powersleep", "Power & battery", "power", "sleep", "power and battery", "screen timeout", "screen off",
       "sleep timer", "power mode", "lid", "power button"),
    _p("batterysaver", "Battery saver", "battery", "battery saver", "energy saver", "battery bacha"),
    _p("batterysaver-usagedetails", "Battery usage", "battery usage", "battery by app", "battery details"),
    _p("storagesense", "Storage", "storage", "disk", "disk space", "space", "storage sense", "jagah", "kitni jagah",
       "storage kitna", "drive", "cleanup"),
    _p("storagepolicies", "Storage Sense", "storage sense settings", "auto cleanup", "storage policy"),
    _p("savelocations", "Where new content is saved", "save locations", "default save location"),
    _p("disksandvolumes", "Disks & volumes", "disks", "volumes", "partitions", "disks and volumes"),
    _p("multitasking", "Multitasking", "multitasking", "snap", "snap windows", "alt tab", "virtual desktops"),
    _p("project", "Projecting to this PC", "projection", "project to this pc", "miracast receive"),
    _p("crossdevice", "Nearby sharing", "nearby sharing", "share nearby"),
    _p("clipboard", "Clipboard", "clipboard", "clipboard history"),
    _p("remotedesktop", "Remote Desktop", "remote desktop", "rdp"),
    _p("about", "About", "about", "about pc", "pc name", "device specifications", "system info", "specs",
       "windows version", "rename pc"),
    _p("activation", "Activation", "activation", "product key", "windows license", "activate windows"),
    _p("troubleshoot", "Troubleshoot", "troubleshoot", "troubleshooter", "fix problems"),
    _p("recovery", "Recovery", "recovery", "reset pc", "reset this pc", "go back", "advanced startup"),
    _p("optionalfeatures", "Optional features", "optional features", "features", "add feature"),
    _p("developers", "For developers", "developer", "developer mode", "for developers"),
    _p("tabletmode", "Tablet", "tablet", "tablet mode"),
    _p("display-advancedgraphics-default", "Default graphics", "default graphics settings"),
    # ---------------------------------------------------------------- bluetooth & devices
    _p("bluetooth", "Bluetooth & devices", "bluetooth", "devices", "bluetooth devices", "pair", "pairing",
       "headphones", "earbuds", "connect device"),
    _p("connecteddevices", "Devices", "connected devices", "all devices", "other devices"),
    _p("printers", "Printers & scanners", "printer", "printers", "scanner", "scanners", "print"),
    _p("mousetouchpad", "Mouse", "mouse", "mouse speed", "pointer speed", "scroll speed", "cursor speed",
       "mouse settings", "primary button"),
    _p("devices-touchpad", "Touchpad", "touchpad", "trackpad", "gestures", "tap to click"),
    _p("pen", "Pen & Windows Ink", "pen", "stylus", "windows ink"),
    _p("autoplay", "AutoPlay", "autoplay", "auto play", "usb autoplay"),
    _p("usb", "USB", "usb", "usb notifications"),
    _p("mobile-devices", "Mobile devices", "phone", "mobile", "phone link", "your phone", "mobile devices"),
    _p("camera", "Cameras", "cameras", "webcam settings", "camera devices"),
    _p("keyboard", "Keyboard", "keyboard", "keyboard settings", "keys", "input"),
    _p("typing", "Typing", "typing", "autocorrect", "spell check", "text suggestions", "touch keyboard"),
    _p("devices-touch", "Touch", "touch", "touchscreen", "touch gestures"),
    _p("gaming-controller", "Controllers", "controller", "gamepad"),
    # ---------------------------------------------------------------- network
    _p("network", "Network & internet", "network", "internet", "net", "network settings", "connection"),
    _p("network-wifi", "Wi-Fi", "wifi", "wi-fi", "wi fi", "wireless", "wifi networks"),
    _p("network-wifisettings", "Manage known networks", "known networks", "saved networks", "forget network",
       "saved wifi"),
    _p("network-ethernet", "Ethernet", "ethernet", "lan", "cable"),
    _p("network-vpn", "VPN", "vpn", "virtual private network"),
    _p("network-mobilehotspot", "Mobile hotspot", "hotspot", "mobile hotspot", "share internet"),
    _p("network-airplanemode", "Airplane mode", "airplane mode", "flight mode", "aeroplane mode"),
    _p("network-proxy", "Proxy", "proxy"),
    _p("network-dialup", "Dial-up", "dial up", "dial-up"),
    _p("network-advancedsettings", "Advanced network settings", "advanced network", "network adapters",
       "network reset", "adapter"),
    _p("datausage", "Data usage", "data usage", "data limit", "metered", "kitna data"),
    _p("network-status", "Network status", "network status", "internet status"),
    # ---------------------------------------------------------------- personalization
    _p("personalization", "Personalization", "personalization", "personalise", "personalize", "customize"),
    _p("personalization-background", "Background", "background", "wallpaper", "desktop background", "slideshow"),
    _p("colors", "Colors", "colors", "colours", "accent color", "dark mode", "light mode", "transparency", "rang"),
    _p("themes", "Themes", "theme", "themes", "desktop icons"),
    _p("lockscreen", "Lock screen", "lock screen", "lockscreen", "lock screen picture", "screen saver"),
    _p("personalization-textinput", "Text input", "text input", "emoji panel", "touch keyboard theme"),
    _p("personalization-start", "Start", "start", "start menu", "start settings", "recommended"),
    _p("personalization-start-places", "Start folders", "start folders", "folders on start"),
    _p("taskbar", "Taskbar", "taskbar", "task bar", "taskbar alignment", "taskbar left", "taskbar center",
       "system tray", "taskbar icons", "widgets button", "search box"),
    _p("fonts", "Fonts", "fonts", "font", "install font"),
    _p("personalization-glance", "Dynamic lighting", "dynamic lighting", "rgb", "lighting"),
    _p("devicestyle", "Device usage", "device usage"),
    # ---------------------------------------------------------------- apps
    _p("appsfeatures", "Installed apps", "apps", "installed apps", "apps and features", "uninstall",
       "programs", "app list", "apps features", "remove app"),
    _p("appsfeatures-app", "App settings", "app settings", "advanced app options"),
    _p("defaultapps", "Default apps", "default apps", "default app", "default browser", "default program",
       "open with", "default pdf", "default music", "file associations"),
    _p("maps", "Offline maps", "maps", "offline maps"),
    _p("appsforwebsites", "Apps for websites", "apps for websites"),
    _p("videoplayback", "Video playback", "video playback", "hdr video"),
    _p("startupapps", "Startup apps", "startup", "startup apps", "startup programs", "boot apps",
       "apps at login", "chalu hote hi"),
    _p("advanced-apps", "Advanced app settings", "advanced app settings", "app installer", "choose where to get apps"),
    # ---------------------------------------------------------------- accounts
    _p("yourinfo", "Your info", "accounts", "account", "your info", "profile", "microsoft account", "profile picture"),
    _p("emailandaccounts", "Email & accounts", "email accounts", "email and accounts", "mail accounts"),
    _p("signinoptions", "Sign-in options", "sign in", "sign-in", "password", "pin", "windows hello", "face unlock",
       "fingerprint", "login options", "dynamic lock"),
    _p("otherusers", "Other users", "other users", "family", "add user", "guest"),
    _p("family-group", "Family", "family group", "parental controls"),
    _p("backup", "Windows backup", "backup", "windows backup", "onedrive backup"),
    _p("workplace", "Access work or school", "work or school", "work account", "school account"),
    _p("sync", "Sync", "sync", "sync settings"),
    # ---------------------------------------------------------------- time & language
    _p("dateandtime", "Date & time", "date", "time", "date and time", "time zone", "timezone", "clock", "samay",
       "time sahi"),
    _p("regionlanguage", "Language & region", "language", "languages", "add language", "hindi", "bhasha",
       "display language", "region and language", "keyboard language"),
    _p("regionformatting", "Region", "region", "country", "regional format", "date format", "currency format"),
    _p("speech", "Speech", "speech", "voice typing", "speech recognition", "voices"),
    _p("keyboard-advanced", "Advanced keyboard settings", "input method", "language bar", "switch input"),
    # ---------------------------------------------------------------- gaming
    _p("gaming-gamebar", "Game Bar", "gaming", "game bar", "xbox game bar"),
    _p("gaming-gamedvr", "Captures", "captures", "game recording", "screen recording"),
    _p("gaming-gamemode", "Game Mode", "game mode"),
    # ---------------------------------------------------------------- accessibility
    _p("easeofaccess", "Accessibility", "accessibility", "ease of access"),
    _p("easeofaccess-display", "Text size", "text size", "bigger text", "font size", "make text bigger"),
    _p("easeofaccess-visualeffects", "Visual effects", "visual effects", "animations", "scrollbars"),
    _p("easeofaccess-mousepointer", "Mouse pointer and touch", "mouse pointer", "pointer size", "cursor size",
       "cursor colour", "cursor color"),
    _p("easeofaccess-cursor", "Text cursor", "text cursor", "cursor thickness"),
    _p("easeofaccess-magnifier", "Magnifier", "magnifier", "zoom screen"),
    _p("easeofaccess-colorfilter", "Color filters", "color filters", "colour filters", "colorblind", "grayscale"),
    _p("easeofaccess-highcontrast", "Contrast themes", "contrast", "high contrast", "contrast themes"),
    _p("easeofaccess-narrator", "Narrator", "narrator", "screen reader"),
    _p("easeofaccess-audio", "Audio (accessibility)", "mono audio", "accessibility audio"),
    _p("easeofaccess-closedcaptioning", "Captions", "captions", "subtitles", "closed captions", "live captions"),
    _p("easeofaccess-speechrecognition", "Speech (accessibility)", "voice access"),
    _p("easeofaccess-keyboard", "Keyboard (accessibility)", "sticky keys", "filter keys", "on screen keyboard",
       "toggle keys"),
    _p("easeofaccess-mouse", "Mouse keys", "mouse keys"),
    _p("easeofaccess-eyecontrol", "Eye control", "eye control"),
    # ---------------------------------------------------------------- privacy & security
    _p("privacy", "Privacy & security", "privacy", "privacy and security", "permissions"),
    _p("windowsdefender", "Windows Security", "security", "windows security", "antivirus", "defender", "virus",
       "firewall"),
    _p("findmydevice", "Find my device", "find my device", "lost laptop"),
    _p("privacy-general", "General privacy", "advertising id", "general privacy"),
    _p("privacy-speech", "Online speech recognition", "online speech", "speech privacy"),
    _p("privacy-speechtyping", "Inking & typing personalization", "inking", "typing personalization"),
    _p("privacy-feedback", "Diagnostics & feedback", "diagnostics", "feedback", "telemetry", "diagnostic data"),
    _p("privacy-activityhistory", "Activity history", "activity history", "timeline"),
    _p("search-permissions", "Search permissions", "search permissions", "safe search", "search history"),
    _p("cortana-windowssearch", "Searching Windows", "searching windows", "search indexing", "indexing"),
    _p("privacy-location", "Location", "location", "gps", "location access", "jagah ka pata"),
    _p("privacy-webcam", "Camera permissions", "camera", "webcam", "camera permission", "camera access"),
    _p("privacy-microphone", "Microphone permissions", "microphone", "mic", "mic permission", "microphone access"),
    _p("privacy-voiceactivation", "Voice activation", "voice activation"),
    _p("privacy-notifications", "Notification access", "notification access"),
    _p("privacy-accountinfo", "Account info access", "account info access"),
    _p("privacy-contacts", "Contacts access", "contacts access", "contacts permission"),
    _p("privacy-calendar", "Calendar access", "calendar access", "calendar permission"),
    _p("privacy-phonecalls", "Phone calls access", "phone calls access"),
    _p("privacy-callhistory", "Call history access", "call history access"),
    _p("privacy-email", "Email access", "email access"),
    _p("privacy-tasks", "Tasks access", "tasks access"),
    _p("privacy-messaging", "Messaging access", "messaging access", "sms access"),
    _p("privacy-radios", "Radios access", "radios"),
    _p("privacy-customdevices", "Other devices access", "other devices access"),
    _p("privacy-appdiagnostics", "App diagnostics", "app diagnostics"),
    _p("privacy-automaticfiledownloads", "Automatic file downloads", "automatic file downloads"),
    _p("privacy-documents", "Documents access", "documents access", "documents permission"),
    _p("privacy-downloadsfolder", "Downloads folder access", "downloads access"),
    _p("privacy-musiclibrary", "Music library access", "music access"),
    _p("privacy-pictures", "Pictures access", "pictures access", "photos access"),
    _p("privacy-videos", "Videos access", "videos access"),
    _p("privacy-broadfilesystemaccess", "File system access", "file system access"),
    _p("privacy-screenshotborders", "Screenshot borders", "screenshot borders"),
    _p("privacy-graphicscaptureprogrammatic", "Screenshots and apps", "screenshot access", "screen capture access"),
    _p("privacy-backgroundapps", "Background apps", "background apps"),
    # ---------------------------------------------------------------- windows update
    _p("windowsupdate", "Windows Update", "update", "updates", "windows update", "check for updates",
       "update check", "update kar"),
    _p("windowsupdate-history", "Update history", "update history", "installed updates"),
    _p("windowsupdate-restartoptions", "Restart options", "restart options", "active hours"),
    _p("windowsupdate-options", "Advanced update options", "advanced update options", "optional updates"),
    _p("windowsinsider", "Windows Insider Program", "insider", "insider program", "preview builds"),
    _p("delivery-optimization", "Delivery Optimization", "delivery optimization"),
    # ---------------------------------------------------------------- mixed reality & others
    _p("holographic", "Mixed reality", "mixed reality", "vr", "holographic"),
    _p("copilot", "Copilot", "copilot"),
]

_FILLER = re.compile(r"\b(?:the|my|ka|ki|ke|wala|wali|page|settings?|setting|kholo|khol|open|dikhao|show)\b")


def _norm(text):
    return re.sub(r"\s+", " ", _FILLER.sub(" ", re.sub(r"[^a-z0-9\s-]", " ", (text or "").lower()))).strip()


def find(query):
    """The best page for what was said, or None. A page's own name wins, then an exact keyword; then the keyword
    with the most words in common (whole words), longer keywords first. On a tie, the page that covers more of what
    was said ("microphone permissions": Microphone, not the general Privacy page that also has "permissions")."""
    said = _norm(query)
    if not said:
        return None
    for page in PAGES:
        if said == _norm(page.title):
            return page
    best, best_score = None, 0.0
    words = set(said.split())
    for page in PAGES:
        known = set(_norm(page.title).split()).union(*(k.split() for k in page.keywords))
        coverage = 0.1 * len(words & known) / len(words)
        for keyword in page.keywords:
            if said == keyword:
                return page
            kw_words = set(keyword.split())
            common = len(words & kw_words)
            if not common:
                continue
            if keyword in said:  # the whole keyword appears in what was said
                score = 2 + len(kw_words) * 0.5
            else:
                score = common / max(len(kw_words), len(words))
            score += coverage
            if score > best_score:
                best, best_score = page, score
    return best if best_score >= 0.5 else None


def uri(page):
    return f"ms-settings:{page.uri}"
