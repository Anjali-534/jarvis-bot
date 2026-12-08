"""Help when something's wrong: "report a problem" (a redacted zip on the Desktop) and "run a system check"."""
import logging

from jarvis import hinglish as hi, persona
from jarvis.router import skill

log = logging.getLogger(__name__)


def hl(hinglish, english):
    return hinglish if persona.hinglish() else english


@skill("report problem",
       r"^(?:please\s+)?(?:report|send|make|create)\s+(?:a\s+)?(?:problem|bug|issue|error)(?:\s+report)?$",
       r"^(?:please\s+)?(?:make|create|send)\s+(?:a\s+)?(?:bug|problem|crash)\s+report$",
       rf"{hi.LEAD}(?:problem|bug|issue|error)\s+report\s+(?:banao|bana\s+do|bhejo|karo){hi.KAR}$",
       category="general", help=["report a problem", "problem report banao"])
def report_problem(ctx, command, match):
    from jarvis import report

    what = ctx.ask(hl("Ek line mein batao kya gadbad hui? Ya 'skip' bolo.",
                      "In one line, what went wrong? Or say skip."), timeout=10, phrase_limit=20)
    if what.strip(" .").lower() in ("skip", "no", "nahi", "kuch nahi", "nothing"):
        what = ""
    path = report.make_report(what)
    try:
        report.reveal(path)
    except Exception:
        log.debug("couldn't show the report in Explorer", exc_info=True)
    return hl(f"Report Desktop pe save ho gaya: {path.name}. Personal baatein hata di hain. GitHub issue ya email mein "
              "attach kar do.",
              f"Saved {path.name} on your Desktop, with personal content removed. Attach it to a GitHub issue or an "
              "email.")


@skill("system check",
       r"^(?:please\s+)?(?:run\s+(?:a\s+)?|do\s+(?:a\s+)?)?(?:system|setup|pc|laptop)\s+check(?:up)?$",
       r"^(?:please\s+)?check\s+(?:if\s+)?(?:everything|my setup|the setup)\s+(?:is\s+)?(?:working|ok|okay|fine)$",
       r"^(?:please\s+)?check\s+(?:my\s+|the\s+|this\s+)?(?:system|setup|pc|laptop|computer)$",
       rf"{hi.LEAD}(?:system|setup)\s+check\s+(?:karo|kar\s+do|kar){hi.KAR}$",
       category="general", help=["run a system check", "system check karo"])
def system_check(ctx, command, match):
    from jarvis import system_check as checks

    results = checks.run_all()
    log.info("[support] system check:\n%s", checks.as_text(results))
    bad = [c for c in results if not c.ok]
    if not bad:
        return hl("Sab theek hai: mic, speakers, app control, search, winget, notifications, internet.",
                  "Everything checks out: mic, speakers, app control, search, winget, notifications and internet.")
    names = ", ".join(c.name for c in bad)
    return hl(f"Ye dekhna padega: {names}. Settings mein System check pe one-click fix hai.",
              f"These need attention: {names}. Settings > System check has one-click fixes.")
