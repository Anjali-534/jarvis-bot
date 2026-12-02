"""Installing, removing and updating apps with winget (Windows Package Manager).

    "install VLC" / "spotify install kar"  -> winget search -> confirm the exact package -> winget install
    "uninstall Zoom"                       -> winget list   -> confirm -> winget uninstall
    "update all my apps"                   -> winget upgrade (how many) -> confirm -> winget upgrade --all
    "is VLC installed?"                    -> winget list

Installs run silently with the agreements accepted, in the background (Jarvis keeps listening); if the package needs
admin rights, Windows shows its own UAC prompt to you. A notification says when it's done.
"""
import logging
import re
import subprocess
import threading

from jarvis import actions, hinglish as hi, notify
from jarvis.router import skill
from jarvis.skills import system

log = logging.getLogger(__name__)

COMMON = ["--accept-source-agreements", "--disable-interactivity"]
UNSTABLE = re.compile(r"\b(?:nightly|beta|preview|dev|canary|insider|alpha|rc)\b", re.IGNORECASE)
SEARCH_SECONDS, INSTALL_SECONDS = 60, 1800


def hl(hinglish, english):
    from jarvis import persona

    return hinglish if persona.hinglish() else english


def winget(*args, timeout=SEARCH_SECONDS):
    """Run winget; returns its output text ("" if it isn't available)."""
    try:
        done = subprocess.run(["winget", *args], capture_output=True, timeout=timeout,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as exc:
        log.info("[winget] %s failed: %s", args[:1], exc)
        return ""
    return (done.stdout or b"").decode("utf-8", "replace")


def parse_table(text):
    """winget's table -> [{"name", "id", "version", "available", "source"}], using the header's column positions."""
    lines = [l.rstrip("\r") for l in text.splitlines()]
    header = next((i for i, l in enumerate(lines) if re.match(r"^\s*Name\s+Id\s+Version", l)), None)
    if header is None:
        return []
    columns = [(m.group(0).lower(), m.start()) for m in re.finditer(r"\S+", lines[header])]
    rows = []
    for line in lines[header + 1:]:
        if not line.strip() or set(line.strip()) <= {"-"} or re.match(r"^\d+ (?:upgrades|packages)", line):
            continue
        row = {}
        for index, (name, start) in enumerate(columns):
            end = columns[index + 1][1] if index + 1 < len(columns) else None
            row[name] = line[start:end].strip()
        if row.get("name") and row.get("id"):
            rows.append(row)
    return rows


def best_package(query, rows):
    """The package the user most likely means: exact or leading name match, from the winget source, stable."""
    wanted = query.lower().strip()
    squashed = re.sub(r"[^a-z0-9]", "", wanted)

    def score(row):
        name = row["name"].lower()
        in_id = bool(squashed) and squashed in re.sub(r"[^a-z0-9]", "", row["id"].lower())
        value = 3 if name == wanted else 2 if name.startswith(wanted) else 1 if wanted in name or in_id else 0
        if not value:
            return 0  # the name or Id must match what was said
        value += 1 if row.get("source") == "winget" else 0
        value -= 3 if UNSTABLE.search(row["name"]) or UNSTABLE.search(row["id"]) else 0
        return value

    ranked = sorted(rows, key=score, reverse=True)
    return ranked[0] if ranked and score(ranked[0]) > 0 else None


def in_background(ctx, args, done_text, failed_text):
    """Run a long winget command without blocking Jarvis; say and show how it went."""
    def run():
        output = winget(*args, timeout=INSTALL_SECONDS)
        ok = bool(re.search(r"successfully (?:installed|uninstalled)|no (?:applicable|available) upgrade|"
                            r"no installed package", output, re.IGNORECASE))
        text = done_text if ok else failed_text
        log.info("[winget] %s -> %s", args[:3], "ok" if ok else output[-300:])
        notify.toast("Apps", text)
        try:
            ctx.say(text, wait=False)
        except Exception:
            pass

    threading.Thread(target=run, name="winget", daemon=True).start()


def find_installed(name):
    return parse_table(winget("list", "--name", name, *COMMON))


@skill("install app", r"^(?:please\s+)?(?:install|download and install|get me)\s+(?:the\s+)?(.+?)(?:\s+app)?$",
       rf"{hi.LEAD}(.+?)\s+(?:app\s+)?(?:install|instal|download)\s*{hi.KAR}$",
       category="apps", help=["install VLC", "spotify install kar"],
       tool="install_app", params={"app": "the app's name"}, command="install {app}", risky=True, confirms=True,
       keywords=("install kar", "install karo"))
def install_app(ctx, command, match):
    if not system.IS_WINDOWS:
        return "Sorry, that only works on Windows."
    query = match.group(1).strip(" .")
    if re.search(r"\b(?:updates?|language|font|printer)\b", query):
        return None  # Windows updates, languages... are settings
    installed = find_installed(query)
    if installed:
        row = installed[0]
        return hl(f"{row['name']} pehle se installed hai (version {row.get('version', '?')}).",
                  f"{row['name']} is already installed (version {row.get('version', '?')}).")
    package = best_package(query, parse_table(winget("search", "--name", query, *COMMON)))
    if package is None:
        return hl(f"winget mein {query} naam ka app nahi mila.", f"I couldn't find {query} in winget.")
    if not ctx.confirm(hl(f"{package['name']} ({package['id']}, {package.get('source', '')}) install karun?",
                          f"Install {package['name']} ({package['id']} from {package.get('source', '')})?")):
        return hl("Theek hai, install nahi kiya.", "Okay, I didn't install it.")
    args = ["install", "--id", package["id"], "--exact", "--silent", "--accept-package-agreements", *COMMON]
    if package.get("source"):
        args += ["--source", package["source"]]
    actions.record(f"Started installing {package['name']} ({package['id']})")
    in_background(ctx, args, hl(f"{package['name']} install ho gaya ✓", f"{package['name']} is installed ✓"),
                  hl(f"{package['name']} install nahi ho paya. Logs mein wajah hai.",
                     f"{package['name']} didn't install. The log has the reason."))
    return hl(f"{package['name']} install shuru kar diya. Ho jaane pe bata dunga; Windows permission maange to haan "
              "daba dena.", f"Installing {package['name']} now. I'll tell you when it's done; if Windows asks for "
                            "permission, say yes there.")


@skill("uninstall app", r"^(?:please\s+)?(?:uninstall|remove)\s+(?:the\s+)?(.+?)\s+app$",
       r"^(?:please\s+)?uninstall\s+(?:the\s+)?(.+?)$",
       rf"{hi.LEAD}(.+?)\s+(?:app\s+)?(?:uninstall|un-?install|hata\s+do\s+laptop\s+se)\s*{hi.KAR}$",
       category="apps", help=["uninstall Zoom", "zoom uninstall kar"],
       tool="uninstall_app", params={"app": "the app's name"}, command="uninstall {app}", risky=True,
       confirms=True, keywords=("uninstall kar",))
def uninstall_app(ctx, command, match):
    if not system.IS_WINDOWS:
        return "Sorry, that only works on Windows."
    query = match.group(1).strip(" .")
    package = best_package(query, find_installed(query))
    if package is None:
        return hl(f"{query} installed nahi mila.", f"I couldn't find {query} installed.")
    if not ctx.confirm(hl(f"{package['name']} ko laptop se uninstall kar doon?",
                          f"Uninstall {package['name']} from this laptop?")):
        return hl("Theek hai, uninstall nahi kiya.", "Okay, I left it installed.")
    args = ["uninstall", "--id", package["id"], "--exact", "--silent", *COMMON]
    actions.record(f"Started uninstalling {package['name']} ({package['id']})")
    in_background(ctx, args, hl(f"{package['name']} uninstall ho gaya ✓", f"{package['name']} is uninstalled ✓"),
                  hl(f"{package['name']} uninstall nahi ho paya.", f"{package['name']} didn't uninstall."))
    return hl(f"{package['name']} uninstall kar raha hoon.", f"Uninstalling {package['name']}.")


@skill("update apps", r"^(?:please\s+)?(?:update|upgrade)\s+(?:all\s+)?(?:my\s+|the\s+)?(?:apps|applications|programs|software)$",
       rf"{hi.LEAD}(?:saare|sare|sab|mere)\s+(?:apps?|software)\s+(?:update|upgrade)\s*{hi.KAR}$",
       category="apps", help=["update all my apps", "saare apps update kar"], risky=True, confirms=True,
       keywords=("apps update", "update all"))
def update_apps(ctx, command, match):
    if not system.IS_WINDOWS:
        return "Sorry, that only works on Windows."
    rows = [r for r in parse_table(winget("upgrade", *COMMON)) if r.get("available")]
    if not rows:
        return hl("Saare apps up to date hain ✓", "All your apps are up to date ✓")
    names = ", ".join(r["name"] for r in rows[:4]) + (hl(f" aur {len(rows) - 4} aur", f" and {len(rows) - 4} more")
                                                      if len(rows) > 4 else "")
    if not ctx.confirm(hl(f"{len(rows)} apps ke update hain ({names}). Sab update kar doon?",
                          f"{len(rows)} apps have updates ({names}). Update them all?")):
        return hl("Theek hai, update nahi kiya.", "Okay, I left them.")
    actions.record(f"Started updating {len(rows)} apps")
    in_background(ctx, ["upgrade", "--all", "--silent", "--accept-package-agreements", *COMMON],
                  hl("Apps update ho gaye ✓", "Your apps are updated ✓"),
                  hl("Kuch apps update nahi ho paye; logs dekh lena.", "Some apps didn't update; see the log."))
    return hl(f"{len(rows)} apps update kar raha hoon. Ho jaane pe bataunga.",
              f"Updating {len(rows)} apps. I'll tell you when it's done.")


@skill("is app installed", r"^(?:please\s+)?(?:is|do i have)\s+(.+?)\s+installed\??$",
       r"^(?:please\s+)?do i have\s+(.+?)(?:\s+on\s+(?:this|my)\s+(?:laptop|pc|computer))?\??$",
       rf"{hi.LEAD}(?:kya\s+)?(.+?)\s+installed\s+(?:hai|he)\??$",
       category="apps", help=["is VLC installed?", "kya VLC installed hai"], keywords=("installed hai",))
def is_installed(ctx, command, match):
    if not system.IS_WINDOWS:
        return "Sorry, that only works on Windows."
    query = match.group(1).strip(" .?")
    rows = find_installed(query)
    if not rows:
        return hl(f"Nahi, {query} installed nahi hai. 'Install {query}' bolo to daal doon.",
                  f"No, {query} isn't installed. Say 'install {query}' and I'll add it.")
    row = rows[0]
    newer = row.get("available")
    return hl(f"Haan, {row['name']} {row.get('version', '')} installed hai" + (f"; {newer} available hai." if newer else "."),
              f"Yes, {row['name']} {row.get('version', '')} is installed" + (f"; {newer} is available." if newer else "."))
