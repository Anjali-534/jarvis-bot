"""Learn from real failures: read jarvis.log (+ rotated copies) and actions.log, split them into turns
("You said: ..." and everything Jarvis did and said until the next one), and classify every turn that failed.

    python -m jarvis.log_audit                 # the last 7 days, top 20 grouped by cause
    python -m jarvis.log_audit --days 30 --top 40
    python -m jarvis.log_audit --replay        # also re-route each failed command through today's code (no actions)

Causes: routing, skill missing, UIA selector, permissions, app not found, slow, STT mishear, service (AI/network
limits). A turn can fail for more than one reason; "needed a retry" is counted when the same command comes again
within two minutes.
"""
import argparse
import datetime as dt
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),\d+ (\w+)\s+([\w.]+): (.*)$")
CAUSES = ("routing", "skill missing", "UIA selector", "permissions", "app not found", "slow", "STT mishear", "service")


@dataclass
class Turn:
    time: dt.datetime
    said: str
    lines: list = field(default_factory=list)     # (logger, message) after "You said"
    replies: list = field(default_factory=list)   # what Jarvis said
    prev_reply: str = ""                          # Jarvis's last line before this turn (a question being answered?)
    failures: list = field(default_factory=list)  # (cause, label)

    @property
    def text(self):
        return "\n".join(m for _, m in self.lines)

    @property
    def reply(self):
        return " ".join(self.replies)


def log_files(log_dir):
    """jarvis.log.5 ... jarvis.log (oldest first)."""
    log_dir = Path(log_dir)
    rotated = sorted(log_dir.glob("jarvis.log.*"), key=lambda p: -int(p.suffix[1:]) if p.suffix[1:].isdigit() else 0)
    return [p for p in rotated + [log_dir / "jarvis.log"] if p.exists()]


def read_lines(paths, since=None):
    """(time, level, logger, message) for every log line at or after `since`; continuation lines are skipped."""
    for path in paths:
        for raw in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
            found = LINE.match(raw)
            if not found:
                continue
            when = dt.datetime.strptime(found.group(1), "%Y-%m-%d %H:%M:%S")
            if since and when < since:
                continue
            yield when, found.group(2), found.group(3), found.group(4)


NOISE = re.compile(r"^\[(?:wake|heartbeat)\]|^\[voice\] (?:Listening|Calibrat)|^Listening")
TURN_END = re.compile(r"^\[status\] ---- Waiting|Jarvis starting in the tray|^\[tray\]")


def split_turns(lines):
    turns, current, last_reply = [], None, ""
    for when, level, logger, message in lines:
        if NOISE.search(message) or logger in ("primp", "trafilatura.core"):
            continue
        if message.startswith("You said: "):
            current = Turn(when, message[len("You said: "):].strip(), prev_reply=last_reply)
            turns.append(current)
            continue
        if message.startswith("Jarvis: "):
            last_reply = message[len("Jarvis: "):]
        if current is None:
            continue
        if TURN_END.search(message):
            current = None
            continue
        current.lines.append((logger, message))
        if message.startswith("Jarvis: "):
            current.replies.append(message[len("Jarvis: "):])
    return turns


# ---------------------------------------------------------------- rules
CANT = re.compile(
    r"\b(?:can'?t|cannot|unable to|not able to|koi (?:aisa )?tool nahi|nahi?n? kar (?:sakta|sakti|sakte|paunga)|"
    r"nahi?n? (?:de|dabaa?|padh|khol|dekh) (?:sakta|sakti)|power nahi|main (?:toh )?(?:sirf|bas) (?:voice|bata)|"
    r"khud (?:hi )?(?:\w+ )?(?:kar|karna|dekh|daba|launch|save)\w*|(?:tumhe|tujhe|aapko|tu) khud)", re.IGNORECASE)
FILLER = re.compile(r"^(?:Ek sec|Ruk|Haan, ek minute|Dekhta hoon|One sec|Backup brain|Ek sec, backup)", re.IGNORECASE)
ACTION_VERB = re.compile(r"\b(?:open|close|connect|disconnect|turn|set|delete|remove|click|take|send|play|pause|resume|"
                         r"kholo|khol|band|chalao|lagao|bhejo|dabao|hatao|mita)\b", re.IGNORECASE)
FAKE_ACTION = re.compile(r"\b(?:calling|opening|pausing|resuming|playing|sending|setting|deleting|closing)\b[^.]*\bnow\b|"
                         r"\b(?:khul chuka|ho gaya hai|kar diya)\b", re.IGNORECASE)
NEGATED = re.compile(r"\b(?:isn't|not|nahi|nahin|couldn't|didn't)\b", re.IGNORECASE)
DECLINED = re.compile(r"^(?:Theek hai, nahi \w+|Theek hai, chhod diya|Okay, chhod diya|Chal, rehne dete hain|Okay, I didn't|"
                      r"Theek hai, cancel)", re.IGNORECASE)
CONFIRM_Q = re.compile(r"\?\s*$|Kar doon\?|sahi\?|bolo toh kar dunga", re.IGNORECASE)
CLEAR_NO = re.compile(r"^(?:no|nope|nahi|nahin|na|mat|cancel|rehne do|chhodo)\b", re.IGNORECASE)
WAKE_RESIDUE = re.compile(r"^(?:service|jar|jarvis|travis|jarvi)$|^service\b|\bservice$", re.IGNORECASE)
GARBLED = re.compile(r"sentence aadha|cut off|samajh nahi aaya|samajh hi nahi|kya bol rahi|thoda context", re.IGNORECASE)


def _words(text):
    return set(re.findall(r"[a-z0-9]+", (text or "").lower()))


def _capable(command):
    """Skills whose keywords or patterns cover the command (lazy: the registry is only loaded when asked)."""
    try:
        from jarvis import intent

        return intent.keyword_tools(command, min_words=1)
    except Exception:
        return []


CAPABLE_HINTS = re.compile(r"\b(?:open|kholo|khol|photo|picture|delete|contact|default browser|search|whatsapp|"
                           r"message|bluetooth|volume|alarm|click|resume|pause)\b", re.IGNORECASE)


def classify(turn, capable=_capable):
    """Fill turn.failures with (cause, label) pairs."""
    text, reply, said = turn.text, turn.reply, turn.said
    out = turn.failures
    real = [r for r in turn.replies if not FILLER.match(r)]

    # routing: the AI router
    if re.search(r"AI router HTTP 4\d\d.*tool_use_failed|tool call validation failed", text):
        out.append(("routing", "AI router sent a malformed tool call (HTTP 400)"))
    if "didn't produce a command its skill accepts" in text:
        out.append(("routing", "AI picked a tool but its command didn't fit the skill"))
    # routing: answered "can't" for something a skill does / skill missing
    if real and CANT.search(" ".join(real)):
        if capable(said) or CAPABLE_HINTS.search(said):
            out.append(("routing", "said 'can't' for something Jarvis can do"))
        else:
            out.append(("skill missing", f"can't: {said[:60]}"))
    # routing: chat claimed to act without any action
    if any(FAKE_ACTION.search(r) and not NEGATED.search(r) for r in real) and "[action]" not in text and "understood as" not in text:
        out.append(("routing", "chat claimed it did something it didn't"))
    # routing: specific misroutes
    if re.search(r"isn't playing any sound", reply):
        out.append(("routing", "'reduce the volume to N%' taken as an app's volume"))
    if re.search(r"Playing (?:resume|pause)\b", reply):
        out.append(("routing", "'resume YouTube' played a song called 'resume'"))
    opened = re.search(r"\[action\] (?:Opened|Searched the Start menu for) (.+)", text)
    if opened and (_words(opened.group(1)) - _words(said) - {"for", "the", "code", "visual", "studio"}):
        out.append(("routing", f"opened the wrong thing ({opened.group(1)[:40]})"))
    elif opened and re.search(r"\bfolder\b|\bin desktop\b", said, re.IGNORECASE) and "Start menu" in text:
        out.append(("routing", "a folder request went to the Start menu"))
    elif opened and re.search(r"\bmein\b.*\bfolder\b", said, re.IGNORECASE):
        out.append(("routing", "'open folder in <app>' opened an app instead"))
    typed = re.search(r"\(understood as: type (.+)\)", text)
    if typed and not re.search(r"\b(?:type|likho|likh|write|dobara likho)\b", said, re.IGNORECASE):
        out.append(("routing", "chat or an instruction taken as text to type"))
    web = re.search(r"\(understood as: search the web for (.+)\)", text)
    if web and ACTION_VERB.search(said) and not re.search(r"\b(?:search|google|batao|bata|kya|kaun|where|what|how|"
                                                         r"bolkar|number)\b", said, re.IGNORECASE):
        out.append(("routing", "an action was sent to web search"))
    if re.search(r"naam ka koi chat nahi mila", reply) and re.search(r"\b(?:per|pe|par|ko|message|karo)\b",
                                                                      re.search(r"WhatsApp mein (.+?) naam", reply).group(1)
                                                                      if re.search(r"WhatsApp mein (.+?) naam", reply) else "",
                                                                      re.IGNORECASE):
        out.append(("routing", "the whole sentence was used as the WhatsApp contact name"))
    # routing: a yes/no answer that wasn't understood
    if real and DECLINED.match(real[0]) and CONFIRM_Q.search(turn.prev_reply or "") and not CLEAR_NO.match(said):
        out.append(("routing", "an answer to Jarvis's question wasn't understood (Hinglish yes, another name)"))

    # UIA selector
    if re.search(r"couldn't find \w+'s (?:search box|message box)|stopped instead of typing blindly", reply):
        out.append(("UIA selector", "WhatsApp search box not found"))
    if re.search(r"Message box mein wo nahi dikha", reply):
        out.append(("UIA selector", "WhatsApp message box read-back didn't match"))
    if re.search(r"aakhri bheja hua message .* nahi hai|last sent message isn't", reply):
        out.append(("UIA selector", "sent message not found in the chat after Enter"))

    # app / target not found
    found = re.search(r"couldn't find anything called (.+?)\.", reply)
    if found:
        out.append(("app not found", f"'{found.group(1)}' not found (delete/open by vague name)"))
    if re.search(r"naam ka koi chat nahi mila", reply) and not any("WhatsApp contact name" in l for _, l in out):
        out.append(("app not found", "WhatsApp chat not found"))
    if re.search(r"Bluetooth mein .* nahi dikha", reply):
        out.append(("app not found", "Bluetooth device not found"))
    if re.search(r"khul nahi raha|couldn't open|isn't installed", reply):
        out.append(("app not found", "app didn't open / not installed"))
    if re.search(r"couldn't build the app index", text):
        out.append(("app not found", "app index couldn't be built"))
    if re.search(r"haven't saved any WhatsApp contacts", reply):
        out.append(("app not found", "no saved contacts for a WhatsApp name"))

    # permissions
    if re.search(r"access (?:is )?denied|requires elevation|administrator|permission denied|PermissionError", text,
                 re.IGNORECASE):
        out.append(("permissions", "access denied / needs admin"))
    if re.search(r"Google sign-in has expired|sign-in didn't finish", reply):
        out.append(("permissions", "Google sign-in expired"))

    # slow
    for step, seconds in re.findall(r"(wa:[^|]+?) (\d+\.\d+)s", text):
        if float(seconds) >= 5:
            out.append(("slow", f"WhatsApp step over 5 s ({step.strip()})"))
    if re.search(r"Timed out waiting|TimeoutError|timed out", text, re.IGNORECASE) and "Neural voice" not in text:
        out.append(("slow", "timed out"))

    # service limits
    if re.search(r"HTTP 429|Rate limit", text):
        out.append(("service", "Groq rate limit (429)"))
    if re.search(r"Abhi online kuch haath nahi laga|search failed", reply):
        out.append(("service", "web search returned nothing"))

    # STT
    acknowledged = said.strip().lower() == "jarvis" and real and len(real[0]) < 25  # "Jarvis" -> "Haan ji?"
    if WAKE_RESIDUE.search(said.strip()) and not acknowledged:
        out.append(("STT mishear", "'Jarvis' heard as 'service' / only the wake word"))
    if real and GARBLED.search(" ".join(real)):
        out.append(("STT mishear", "garbled sentence (AI couldn't make sense of it)"))
    asked = [i for i, r in enumerate(turn.replies) if CONFIRM_Q.search(r) and not FILLER.match(r)]
    if asked and asked[-1] + 1 < len(turn.replies) and DECLINED.match(turn.replies[asked[-1] + 1]):
        out.append(("STT mishear", "the yes/no answer wasn't heard"))
    if any(re.match(r"Sunai nahi diya", r) for r in turn.replies):
        out.append(("STT mishear", "answer not heard"))
    # dedupe, keep order
    seen = set()
    turn.failures[:] = [f for f in out if not (f in seen or seen.add(f))]
    return turn.failures


def mark_retries(turns, window=120):
    """A command said again (mostly the same words) within `window` seconds: the first try didn't work."""
    for before, after in zip(turns, turns[1:]):
        a, b = _words(before.said) - {"jarvis", "please"}, _words(after.said) - {"jarvis", "please"}
        if not a or not b or (after.time - before.time).total_seconds() > window:
            continue
        if len(a & b) / len(a | b) >= 0.5 and not CONFIRM_Q.search(before.reply[-80:] if before.reply else ""):
            cause = before.failures[0][0] if before.failures else "routing"
            before.failures.append((cause, "needed a retry"))


def analyse(log_dir, days=7, now=None):
    now = now or dt.datetime.now()
    paths = log_files(log_dir)
    newest = None
    for when, *_ in read_lines(paths[-1:]):
        newest = when
    end = min(now, newest) if newest else now  # the newest line (Jarvis may not have run lately)
    since = now - dt.timedelta(days=days)
    turns = split_turns(read_lines(paths, since))
    for turn in turns:
        classify(turn)
    mark_retries(turns)
    return turns, since, end


def group(turns):
    """{(cause, label): [turns]} for every failure."""
    groups = defaultdict(list)
    for turn in turns:
        for failure in turn.failures:
            groups[failure].append(turn)
    return groups


def report(turns, since, end, top=20):
    groups = group(turns)
    failed = [t for t in turns if t.failures]
    lines = [f"Commands {since:%Y-%m-%d %H:%M} to {end:%Y-%m-%d %H:%M}: {len(turns)} heard, {len(failed)} with a "
             f"problem ({len(failed) * 100 // max(1, len(turns))}%).", "", "By cause:"]
    by_cause = Counter()
    for (cause, _), items in groups.items():
        by_cause[cause] += len(items)
    for cause, count in by_cause.most_common():
        lines.append(f"  {cause:<14} {count}")
    lines += ["", f"Top {top}:"]
    ranked = sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    for rank, ((cause, label), items) in enumerate(ranked[:top], 1):
        example = items[0].said
        lines.append(f"{rank:>2}. [{cause}] {label}  x{len(items)}  e.g. \"{example[:70]}\"")
    return "\n".join(lines)


def replay(turns):
    """Re-route each failed command through today's skills without running anything: which skill takes it now?"""
    from jarvis import audit

    results = []
    for turn in turns:
        if turn.failures and not all(c in ("slow", "service", "permissions") for c, _ in turn.failures):
            results.append((turn.said, audit.route_only(turn.said)))
    return results


def main(argv=None):
    import config

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--top", type=int, default=20)
    parser.add_argument("--log-dir", default=str(config.LOG_DIR))
    parser.add_argument("--replay", action="store_true", help="re-route failed commands through today's code")
    parser.add_argument("--all", action="store_true", help="list every failed turn")
    args = parser.parse_args(argv)
    turns, since, end = analyse(args.log_dir, args.days)
    print(report(turns, since, end, args.top))
    if args.all:
        print("\nEvery failed turn:")
        for turn in turns:
            if turn.failures:
                print(f"  {turn.time:%m-%d %H:%M} \"{turn.said}\" -> {turn.reply[:90]!r}")
                for cause, label in turn.failures:
                    print(f"      [{cause}] {label}")
    if args.replay:
        print("\nReplayed through today's code (nothing run):")
        for said, routed in replay(turns):
            print(f"  \"{said[:60]}\" -> {routed}")


if __name__ == "__main__":
    main()
