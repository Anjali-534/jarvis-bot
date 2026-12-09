"""Every fixed Hinglish line Jarvis can say: the friend persona's phrases and the Hinglish side of every
hl(hinglish, english) / `x if persona.hinglish() else y` in the code. Used to check that each one has a proper
Devanagari version for the Hindi voice."""
import ast
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
_FIELD = re.compile(r"\{[^{}]*\}")


def _text(node):
    """A string or f-string's literal text (placeholders become a space), else None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else " " for v in node.values)
    return None


def _is_hinglish_test(node):
    return isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) == "hinglish"


def code_lines():
    lines = []
    for path in sorted((ROOT / "jarvis").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "hl" and node.args:
                text = _text(node.args[0])
            elif isinstance(node, ast.IfExp) and _is_hinglish_test(node.test):
                text = _text(node.body)
            else:
                continue
            if text and re.search(r"[A-Za-z]", text):
                lines.append(text)
    return lines


def persona_lines(female_user=True):
    """The friend lines filled in as they're said (verb endings for a male Jarvis and a female or male user)."""
    from jarvis import persona

    forms = {"ta": "ta", "ga": "ga", "a": "a", "u_a": "i" if female_user else "a",
             "u_ta": "ti" if female_user else "ta"}
    out = []
    templates = [t for entry in persona.PHRASES.values() for t in entry.get(persona.FRIEND, [])]
    templates += [t for options in persona.AQI_FRIEND.values() for t in options]
    for template in templates:
        for key, value in forms.items():
            template = template.replace("{" + key + "}", value)
        out.append(_FIELD.sub(" ", template))  # {name}, {place}, {aqi}
    return out


def emotion_lines():
    """Jarvis's reactions (jarvis.emotion) and the songs' own Hinglish lyrics."""
    from jarvis import emotion
    from jarvis.skills import songs

    out = [_FIELD.sub(" ", t.replace("{ta}", "ta")) for entry in emotion.LINES.values() for t in entry["hi"]]
    return out + [line for style in songs.FALLBACK.values() for line in style["hi"]]


def spoken_hinglish_lines():
    return ([_FIELD.sub(" ", line) for line in code_lines()] + persona_lines(True) + persona_lines(False)
            + emotion_lines())
