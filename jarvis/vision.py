"""Find things on screen with a vision model when UI Automation can't see them (some Electron, Java and game windows).

    vision.available()                       # "gemini" | "groq" | None (no key: the fallback is off)
    vision.locate("the blue Submit button")  # [Box(label, (l, t, r, b))] in screen pixels, best first
    vision.elements()                        # everything clickable it can see in the front window (for numbers)

A screenshot of the front window (only that window, never the whole desktop) goes to Gemini (GEMINI_API_KEY, or the
main key when the main AI is Gemini) or Groq (GROQ_VISION_MODEL, else the main AI_MODEL) and comes back as bounding
boxes normalised to 0-1000, which are mapped back to the screen. Clicking something that sends, buys or deletes always asks
first (see RISKY).
"""
import base64
import io
import json
import logging
import re
from dataclasses import dataclass

import config
from jarvis import http

log = logging.getLogger(__name__)

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
def groq_vision_model():
    """GROQ_VISION_MODEL if set, else the main Groq model (qwen3.x reads images; llama-4-scout was retired)."""
    return getattr(config, "GROQ_VISION_MODEL", "") or config.AI_MODEL
MAX_SIDE = 1600       # screenshots are scaled down to this (fewer tokens, faster)
TIMEOUT = 20

RISKY = re.compile(
    r"\b(?:send|sent|submit|post|publish|buy|purchase|order|checkout|check out|pay|payment|place order|donate|"
    r"transfer|delete|remove|erase|uninstall|discard|trash|unsubscribe|deactivate|confirm|bhejo|bhej|kharido|"
    r"khareed|mita|hatao|delete kar)\b", re.IGNORECASE)


@dataclass
class Box:
    label: str
    rect: tuple   # (left, top, right, bottom), screen pixels

    @property
    def center(self):
        return (self.rect[0] + self.rect[2]) // 2, (self.rect[1] + self.rect[3]) // 2


def available():
    """Which vision service the keys allow, or None. VISION_CLICK=false turns it off."""
    if not getattr(config, "VISION_CLICK", True):
        return None
    if getattr(config, "GEMINI_API_KEY", ""):
        return "gemini"
    key = getattr(config, "AI_API_KEY", "")
    base = getattr(config, "AI_BASE_URL", "")
    if key and "generativelanguage.googleapis.com" in base:
        return "gemini"
    if key and "groq.com" in base:
        return "groq"
    return None


def is_risky(*texts):
    return any(RISKY.search(t or "") for t in texts)


# ---------------------------------------------------------------- boxes (pure, tested)
def _json_list(text):
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end < start:
        return []
    try:
        data = json.loads(text[start:end + 1])
    except ValueError:
        return []
    return data if isinstance(data, list) else []


def parse_boxes(text, rect):
    """The model's JSON ([{"label", "box_2d": [ymin, xmin, ymax, xmax]}] on a 0-1000 scale) -> [Box] on screen.
    Boxes that are empty, inverted or off the image are dropped."""
    left, top, right, bottom = rect
    width, height = right - left, bottom - top
    boxes = []
    for item in _json_list(text):
        if not isinstance(item, dict):
            continue
        raw = item.get("box_2d") or item.get("box") or item.get("bbox")
        if not (isinstance(raw, (list, tuple)) and len(raw) == 4):
            continue
        try:
            ymin, xmin, ymax, xmax = (max(0.0, min(1000.0, float(v))) for v in raw)
        except (TypeError, ValueError):
            continue
        if xmax <= xmin or ymax <= ymin:
            continue
        box = (left + round(xmin * width / 1000), top + round(ymin * height / 1000),
               left + round(xmax * width / 1000), top + round(ymax * height / 1000))
        boxes.append(Box(str(item.get("label") or "").strip()[:80], box))
    return boxes


# ---------------------------------------------------------------- the screenshot
def window_rect(hwnd=None):
    from jarvis import overlay

    return overlay.window_rect(hwnd or overlay.foreground_hwnd())


def screenshot(rect):
    """PNG bytes of that part of the screen, scaled so the long side is at most MAX_SIDE."""
    from PIL import ImageGrab

    image = ImageGrab.grab(bbox=rect, all_screens=True)
    scale = min(1.0, MAX_SIDE / max(image.size))
    if scale < 1.0:
        image = image.resize((int(image.width * scale), int(image.height * scale)))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


# ---------------------------------------------------------------- asking the model
LOCATE = ("Find '{what}' in this screenshot of an app window. Return ONLY a JSON list, best match first, at most 5: "
          '[{{"label": "<the visible text or a short description>", "box_2d": [ymin, xmin, ymax, xmax]}}] with '
          "coordinates normalised to 0-1000. Return [] if it isn't there.")
ELEMENTS = ("List the clickable things in this screenshot of an app window (buttons, links, tabs, icons, text boxes, "
            "menu items), at most 40. Return ONLY a JSON list: "
            '[{"label": "<visible text or short description>", "box_2d": [ymin, xmin, ymax, xmax]}] with '
            "coordinates normalised to 0-1000.")


def _ask_gemini(prompt, png):
    key = getattr(config, "GEMINI_API_KEY", "") or config.AI_API_KEY
    model = getattr(config, "GEMINI_MODEL", "") or "gemini-2.5-flash"
    if "generativelanguage.googleapis.com" in getattr(config, "AI_BASE_URL", "") and not config.GEMINI_API_KEY:
        model = config.AI_MODEL
    payload = {"contents": [{"role": "user", "parts": [
        {"inline_data": {"mime_type": "image/png", "data": base64.b64encode(png).decode()}},
        {"text": prompt}]}],
        "generationConfig": {"temperature": 0, "maxOutputTokens": 2048, "responseMimeType": "application/json"}}
    response = http.post_json(f"{GEMINI_BASE}/models/{model}:generateContent", payload,
                              headers={"x-goog-api-key": key}, timeout=TIMEOUT)
    if response.status_code >= 400:
        raise RuntimeError(f"Gemini vision HTTP {response.status_code}: {(response.text or '')[:200]}")
    data = response.json()
    parts = ((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
    return "".join(p.get("text", "") for p in parts)


def _ask_groq(prompt, png):
    payload = {"model": groq_vision_model(), "temperature": 0, "max_completion_tokens": 2048, "messages": [
        {"role": "user", "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(png).decode()}}]}]}
    response = http.post_json(f"{config.AI_BASE_URL}/chat/completions", payload,
                              headers={"Authorization": f"Bearer {config.AI_API_KEY}"}, timeout=TIMEOUT)
    if response.status_code >= 400:
        raise RuntimeError(f"Groq vision HTTP {response.status_code}: {(response.text or '')[:200]}")
    return response.json()["choices"][0]["message"]["content"] or ""


def ask(prompt, rect):
    service = available()
    if service is None:
        return []
    png = screenshot(rect)
    text = (_ask_gemini if service == "gemini" else _ask_groq)(prompt, png)
    return parse_boxes(text, rect)


def locate(what, hwnd=None):
    """Boxes for a description, in the front window. [] if not found or no vision service."""
    rect = window_rect(hwnd)
    try:
        return ask(LOCATE.format(what=what.replace("'", "")), rect)
    except Exception as exc:
        log.warning("[vision] couldn't look for %r: %s", what, exc)
        return []


def elements(hwnd=None):
    rect = window_rect(hwnd)
    try:
        return ask(ELEMENTS, rect)
    except Exception as exc:
        log.warning("[vision] couldn't read the window: %s", exc)
        return []
