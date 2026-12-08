"""Conversation mode ("baat karte raho": no wake word until "bas" or 2 minutes of quiet) and "test wake word".

"bas" / "stop listening" while conversation mode is on is handled by the listening loop itself (assistant.step).
"""
import logging

from jarvis import hinglish as hi, persona
from jarvis.router import skill

log = logging.getLogger(__name__)

TEST_SECONDS = 10


def hl(hinglish, english):
    return hinglish if persona.hinglish() else english


def _assistant(ctx):
    return ctx.state.get("assistant")


@skill("conversation on",
       r"^(?:please\s+)?(?:turn\s+on|start|enable|switch\s+on)\s+(?:the\s+)?conversation\s+mode$",
       r"^(?:please\s+)?conversation\s+mode\s+(?:on|start|chalu|chaalu)(?:\s+(?:kar|karo|kar\s+do|kar\s+de))?$",
       r"^(?:please\s+)?(?:keep\s+listening|let'?s\s+talk|let'?s\s+chat)$",
       r"^(?:please\s+)?(?:chat|talk)\s+mode\s+(?:on|start|chalu|chaalu)(?:\s+(?:kar|karo|kar\s+do|kar\s+de))?$",
       r"^(?:please\s+)?(?:turn\s+on|start)\s+(?:the\s+)?chat\s+mode$",
       rf"{hi.LEAD}(?:chalo\s+)?(?:chat|baat|baatein)\s+(?:karte|karti|karenge)\s+(?:hain|h)(?:\s+(?:na|yaar|thodi))*$",
       rf"{hi.LEAD}(?:baat|baatein)\s+(?:karte|karti)\s+(?:raho|rahte\s+hain|hain)(?:\s+(?:na|yaar))*$",
       category="general", help=["conversation mode on", "baat karte raho"])
def conversation_on(ctx, command, match):
    assistant = _assistant(ctx)
    if assistant is None or not assistant.wake_enabled:
        return hl("Abhi main bina wake word ke hi sun raha hoon.", "I'm already listening without the wake word.")
    assistant.start_conversation()
    return persona.line("conversation_on")


@skill("conversation off",
       r"^(?:please\s+)?(?:turn\s+off|stop|end|disable|switch\s+off)\s+(?:the\s+)?conversation\s+mode$",
       r"^(?:please\s+)?conversation\s+mode\s+(?:off|band|bandh|stop)(?:\s+(?:kar|karo|kar\s+do|kar\s+de))?$",
       category="general", help=["conversation mode off", "conversation mode band kar"])
def conversation_off(ctx, command, match):
    assistant = _assistant(ctx)
    if assistant is not None:
        assistant.end_conversation("you turned it off")
    return persona.line("conversation_off")


@skill("train my voice",
       r"^(?:please\s+)?(?:re-?train|train|learn)\s+(?:my\s+voice|the\s+wake\s?word|hey\s+jarvis|on\s+my\s+voice)"
       r"(?:\s+again)?$",
       rf"{hi.LEAD}(?:meri|mera)\s+(?:awaaz|aawaz|awaz|voice)\s+(?:seekh|sikh|pehchan|pehchaan|train)\w*"
       rf"(?:\s+(?:lo|le|lena|karo|kar|kar\s+lo))*$",
       rf"{hi.LEAD}wake\s?word\s+(?:train|dobara\s+train)\s*{hi.KAR}$",
       category="general", help=["train my voice", "meri awaaz seekh lo", "retrain my voice"])
def train_my_voice(ctx, command, match):
    from jarvis import wake_training

    if not callable(getattr(ctx.voice, "listen", None)) or getattr(ctx.voice, "mic", None) is None:
        return hl("Iske liye microphone chahiye.", "This needs the microphone.")
    return wake_training.voice_session(ctx)


@skill("count wake word", r"^(?:please\s+)?(?:test|check|count)\s+(?:the\s+|my\s+)?wake\s?word\s+(\d{1,2})\s+times$",
       rf"{hi.LEAD}(?:hey\s+jarvis|wake\s?word)\s+(\d{{1,2}})\s+(?:baar|bar|times)\s+(?:test|check|gin)\w*{hi.KAR}$",
       category="general", help=["test wake word 10 times", "hey jarvis 10 baar test karo"])
def count_wake_word(ctx, command, match):
    voice = ctx.voice
    if not callable(getattr(voice, "count_wake_hits", None)) or getattr(voice, "wake", None) is None:
        return hl("Offline wake word abhi chal nahi raha.", "The offline wake word isn't running.")
    expected = max(1, min(30, int(match.group(1))))
    ctx.say(hl(f"Theek hai. Ab {expected} baar 'Hey Jarvis' bolo, har baar thoda ruk ke. Main gin raha hoon.",
               f"Okay. Say 'Hey Jarvis' {expected} times, pausing between them. I'm counting."))
    wait = getattr(voice, "wait_idle", None)
    if wait:
        wait()
    result = voice.count_wake_hits(expected, seconds=max(30, expected * 5))
    if result is None:
        return hl("Wake word model load nahi hua.", "The wake word model didn't load.")
    log.info("[wake count] result: %s of %d (confirmed from the transcript: %d, near misses: %d)",
             result["hits"], expected, result["confirmed"], result["near"])
    return hl(f"{expected} mein se {result['hits']} baar suna." + (f" {result['near']} baar lagbhag." if result["near"]
                                                                  else ""),
              f"I heard {result['hits']} of {expected}." + (f" {result['near']} near misses." if result["near"] else ""))


@skill("test wake word", r"^(?:please\s+)?(?:test|check)\s+(?:the\s+)?wake\s?word$",
       rf"{hi.LEAD}wake\s?word\s+(?:test|check)\s*{hi.KAR}$",
       category="general", help=["test wake word", "wake word test karo"])
def test_wake_word(ctx, command, match):
    voice = ctx.voice
    if not callable(getattr(voice, "wake_scores", None)) or getattr(voice, "wake", None) is None:
        return hl("Offline wake word abhi chal nahi raha, isliye test nahi kar sakta.",
                  "The offline wake word isn't running, so there's nothing to test.")
    need = voice.wake.sensitivity
    ctx.say(hl(f"{TEST_SECONDS} second tak sun raha hoon. 'Hey Jarvis' bolo, do-teen baar.",
               f"Listening for {TEST_SECONDS} seconds. Say 'Hey Jarvis' two or three times."))
    wait = getattr(voice, "wait_idle", None)
    if wait:
        wait()

    def show(second, peak):
        bar = "#" * int(peak * 20)
        log.info("[wake test] %4.1f s  %.2f %-20s%s", second, peak, bar, "  <- heard" if peak >= need else "")

    best = voice.wake_scores(TEST_SECONDS, show)
    if best is None:
        return hl("Wake word model load nahi hua.", "The wake word model didn't load.")
    log.info("[wake test] best %.2f, needs %.2f", best, need)
    if best >= need:
        return hl(f"Sun liya ✓ Sabse zyada score {best:.2f}, chahiye tha {need:.2f}.",
                  f"Heard it ✓ Best score {best:.2f}; it needs {need:.2f}.")
    if best >= 0.2:
        return hl(f"Lagbhag suna: score {best:.2f}, chahiye {need:.2f}. Thoda saaf aur paas se bolo; aise near-miss "
                  "pe main transcript bhi check karta hoon.",
                  f"Almost: best score {best:.2f}, it needs {need:.2f}. Speak a little closer; on near misses like "
                  "this I also check the transcript.")
    return hl(f"Nahi suna: score sirf {best:.2f}. Mic sahi hai? Settings mein microphone check kar lo.",
              f"Didn't hear it: best score {best:.2f}. Is the right microphone selected in Settings?")
