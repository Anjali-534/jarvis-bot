"""Factual questions are checked on the web before answering (skills/facts.py); "pakka nahi hoon" if not confirmed.
The search engine and the AI are faked: the AI may only use what the search returned."""
import pytest
from helpers import make_ctx, openai_stream

import config
from jarvis import http, router
from jarvis.router import handle
from jarvis.skills import browse, facts

PAGES = {
    "godaan": [{"title": "Godaan - Wikipedia", "href": "https://en.wikipedia.org/wiki/Godaan",
                "body": "Godaan is a Hindi novel by Munshi Premchand, published in 1936."}],
    "capital australia": [{"title": "Canberra - Wikipedia", "href": "https://en.wikipedia.org/wiki/Canberra",
                           "body": "Canberra is the capital city of Australia."}],
    "taj mahal": [{"title": "Taj Mahal", "href": "https://en.wikipedia.org/wiki/Taj_Mahal",
                   "body": "The Taj Mahal was built between 1632 and 1653 by Shah Jahan."}],
}
# what the (fake) AI says, given the search results it was handed
ANSWERS = {"Munshi Premchand": "Godaan was written by Munshi Premchand, in 1936.",
           "Canberra is the capital": "The capital of Australia is Canberra, not Sydney.",
           "1632 and 1653": "The Taj Mahal was built between 1632 and 1653."}


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setattr(config, "AI_API_KEY", "groq-test-key")
    monkeypatch.setattr(config, "AI_BASE_URL", "https://api.groq.com/openai/v1")
    monkeypatch.setattr(config, "AI_MODEL", "qwen/qwen3.8-27b")
    monkeypatch.setattr(config, "SEARCH_PROVIDER", "ddgs")
    state = {"searches": [], "prompts": [], "pages": PAGES}

    def ddgs_text(query):
        state["searches"].append(query)
        for key, hits in state["pages"].items():
            if all(word in query.lower() for word in key.split()):
                return [dict(h) for h in hits]
        return []

    def post_stream(url, payload, headers=None, timeout=None):
        prompt = "\n".join(m["content"] for m in payload["messages"])
        state["prompts"].append(prompt)
        reply = next((answer for found, answer in ANSWERS.items() if found in prompt), browse.NO_ANSWER)
        return openai_stream(reply)

    monkeypatch.setattr(browse, "ddgs_text", ddgs_text)
    monkeypatch.setattr(browse, "download", lambda url, timeout=4: None)
    monkeypatch.setattr(http, "post_stream", post_stream)
    return state


@pytest.mark.parametrize("question, answer", [
    ("who wrote godaan", "Munshi Premchand"),
    ("who wrote godaan?", "Munshi Premchand"),
    ("godaan kisne likha", "Munshi Premchand"),
    ("what is the capital of australia", "Canberra"),
    ("capital of australia", "Canberra"),
    ("australia ki rajdhani kya hai", "Canberra"),
    ("when was the taj mahal built", "1632 and 1653"),
    ("taj mahal kab bana", "1632 and 1653"),
])
def test_facts_are_searched_before_answering(web, question, answer):
    ctx = make_ctx()
    assert handle(ctx, question) == "fact check"
    assert web["searches"], "it must search before answering"
    assert answer in " ".join(ctx.voice.said)
    assert "using only" in web["prompts"][0].lower()  # the AI answered from the results, not from memory


def test_the_answer_comes_from_the_results_not_memory(web):
    """If the web says something, that's what is spoken (the fake AI only knows what it was handed)."""
    web["pages"] = {"godaan": [{"title": "Godaan", "href": "https://example.com/godaan",
                                "body": "Godaan is a Hindi novel by Munshi Premchand."}]}
    ctx = make_ctx()
    handle(ctx, "who wrote godaan")
    assert "Munshi Premchand" in ctx.voice.said[-1]
    assert "Godaan is a Hindi novel by Munshi Premchand" in web["prompts"][0]


def test_nothing_found_looks_again_then_says_not_sure_plainly(web, monkeypatch):
    monkeypatch.setattr(config, "PERSONALITY", "friend")
    ctx = make_ctx()
    handle(ctx, "who invented the zorblax engine")  # nothing found online, twice
    assert len(web["searches"]) == 2  # the quick check, then one more look
    assert any(line.startswith(("Ruk, thoda aur dekh", "Ek sec, aur dhang se dekh")) for line in ctx.voice.said)
    assert ctx.voice.last in ("Pakka nahi hoon yaar, online bhi confirm nahi mila.",
                              "Sach bolun toh pakka nahi hoon, aur online bhi clear nahi mila.")
    assert "google" not in ctx.voice.last.lower() and "offer" not in ctx.state


def test_a_failed_search_is_tried_again_and_answered_by_voice(web, monkeypatch):
    """The live failure: the search provider gave nothing once (rate limit), the second look found Canberra."""
    opened = []
    monkeypatch.setattr(browse.webbrowser, "open", opened.append)
    real = browse.ddgs_text
    calls = []
    monkeypatch.setattr(browse, "ddgs_text", lambda query: (calls.append(query), real(query) if len(calls) > 1 else [])[1])
    ctx = make_ctx()
    assert handle(ctx, "what's the capital of australia") == "fact check"
    assert len(calls) == 2 and "Canberra" in ctx.voice.last and opened == []


def test_results_that_dont_answer_arent_searched_twice_for_the_same_words(web):
    web["pages"] = {"zorblax": [{"title": "Zorblax fan page", "href": "https://example.com/z", "body": "Nice engine."}]}
    ctx = make_ctx()
    handle(ctx, "who invented the zorblax engine")
    assert len(web["searches"]) == 1  # results and pages were read already: the same search would say the same


def test_results_that_dont_answer_never_get_guessed(web):
    """The search found pages, but they don't say: the AI's "couldn't find" is held back, "not sure" is said."""
    web["pages"] = {"zorblax": [{"title": "Zorblax fan page", "href": "https://example.com/z", "body": "Nice engine."}]}
    ctx = make_ctx()
    handle(ctx, "who invented the zorblax engine")
    assert browse.NO_ANSWER not in ctx.voice.said
    assert ctx.voice.last.startswith("I'm not sure, and I couldn't confirm it online")


def test_haan_after_not_sure_never_opens_the_browser(web, monkeypatch):
    opened = []
    monkeypatch.setattr(browse.webbrowser, "open", opened.append)
    monkeypatch.setattr(config, "AI_ROUTING", False)
    ctx = make_ctx()
    handle(ctx, "who invented the zorblax engine")
    handle(ctx, "haan")
    assert opened == []


def test_asking_for_google_directly_still_opens_it(web, monkeypatch):
    opened = []
    monkeypatch.setattr(browse.webbrowser, "open", opened.append)
    assert handle(make_ctx(), "search who invented the zorblax engine on google") == "google in browser"
    assert opened and "zorblax" in opened[0]


@pytest.mark.parametrize("phrase, expected", [
    ("who wrote godaan", "fact check"), ("who founded infosys", "fact check"), ("who invented the telephone", "fact check"),
    ("what is the capital of australia", "fact check"), ("when was india's constitution adopted", "fact check"),
    ("how many states are there in india", "fact check"), ("in which year did the titanic sink", "fact check"),
    ("godaan kisne likha", "fact check"), ("australia ki rajdhani kya hai", "fact check"),
    ("india mein kitne states hain", "fact check"),
    # not world facts: they stay where they were
    ("how many emails do i have", "ai"), ("when is my next meeting", "next meeting"),
    ("who is sachin tendulkar", "wikipedia"), ("what is python", "wikipedia"),
    ("write a poem about rain", "ai"), ("what is 25 times 4", "calculator"),
])
def test_routing(recorded_skills, phrase, expected):
    assert handle(make_ctx(), phrase) == expected


def test_without_an_ai_key_the_search_snippet_is_read(web, monkeypatch):
    monkeypatch.setattr(config, "AI_API_KEY", "")
    ctx = make_ctx()
    handle(ctx, "who wrote godaan")
    assert "Munshi Premchand" in ctx.voice.last


def test_fact_check_is_before_wikipedia_and_the_ai():
    names = [s.name for s in router.SKILLS]
    assert names.index("fact check") < names.index("wikipedia") < names.index("chat direct")
    assert names.index("fact check") < names.index("web question")
    assert facts.clean("jarvis, can you tell me who wrote godaan?") == "who wrote godaan"
