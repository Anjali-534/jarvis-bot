"""Reading text in a picture on this laptop, with Windows' own OCR engine (offline: nothing is sent anywhere).

    ocr.available() -> True on Windows 10/11 with an OCR language installed
    ocr.read(image_bytes) -> the text ("" if none)
    ocr.hindi_hint() -> how to add Windows' Hindi OCR, the first time it's missing (then None, for good)

Used when a picture or a scanned PDF page may not go to the AI (UPLOAD_SEND), or the vision model couldn't read
it. It reads the languages installed in Windows (Settings, Time & language); usually English. When Windows' Hindi
OCR is installed too, a picture is read both ways and the Devanagari reading wins if the text is mostly Hindi.
"""
import asyncio
import io
import logging
import re

log = logging.getLogger(__name__)

HINT_KEY = "ocr:hindi-hint"
HINDI_HINT = ("To read Hindi text in photos without the AI, add Windows' Hindi OCR: Settings > Time & language > "
              "Language & region > Add a language > Hindi (\u0939\u093f\u0928\u094d\u0926\u0940), and keep "
              "'Optical character recognition' ticked under Optional language features. English can stay your "
              "display language. Then restart Jarvis.")
_DEVANAGARI = re.compile("[\u0900-\u097f]")


def _engine():
    from winrt.windows.media.ocr import OcrEngine

    return OcrEngine.try_create_from_user_profile_languages()


def languages():
    """The OCR languages installed in Windows: ["en-US"], ["en-US", "hi"]..."""
    try:
        from winrt.windows.media.ocr import OcrEngine

        return [lang.language_tag for lang in OcrEngine.available_recognizer_languages]
    except Exception:
        return []


def has_hindi():
    return any(tag.lower().split("-")[0] == "hi" for tag in languages())


def _hindi_engine():
    from winrt.windows.globalization import Language
    from winrt.windows.media.ocr import OcrEngine

    tag = next(t for t in languages() if t.lower().split("-")[0] == "hi")
    return OcrEngine.try_create_from_language(Language(tag))


def hindi_hint():
    """HINDI_HINT the first time Hindi OCR is found missing (said once, ever), else None."""
    from jarvis import cache

    if has_hindi() or cache.get(HINT_KEY, 10 * 365 * 86400):
        return None
    cache.put(HINT_KEY, True)
    return HINDI_HINT


def pick(english, hindi):
    """The better of two readings: the Hindi engine's when a good share of what it read is Devanagari."""
    letters = [c for c in hindi if c.isalpha()]
    if letters and len(_DEVANAGARI.findall(hindi)) >= 0.3 * len(letters):
        return hindi
    return english or hindi


def available():
    try:
        return _engine() is not None
    except Exception:
        return False


def _png(image_bytes):
    """PNG bytes no bigger than the engine allows (it refuses sides over its max dimension)."""
    from PIL import Image
    from winrt.windows.media.ocr import OcrEngine

    limit = int(OcrEngine.max_image_dimension or 4000)
    with Image.open(io.BytesIO(image_bytes)) as image:
        image = image.convert("RGB")
        if max(image.size) > limit:
            image.thumbnail((limit, limit))
        out = io.BytesIO()
        image.save(out, "PNG")
        return out.getvalue()


async def _read(png, engine=None):
    from winrt.windows.graphics.imaging import BitmapDecoder, BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    writer.write_bytes(png)
    await writer.store_async()
    writer.detach_stream()
    stream.seek(0)
    decoder = await BitmapDecoder.create_async(stream)
    bitmap = SoftwareBitmap.convert(await decoder.get_software_bitmap_async(), BitmapPixelFormat.BGRA8)
    result = await (engine or _engine()).recognize_async(bitmap)
    return "\n".join(line.text for line in result.lines)


reads = 0  # how many pictures were read (the chat window shows the Hindi tip after a turn that used OCR)


def read(image_bytes):
    """The text Windows OCR finds in the picture, line by line; "" if none or OCR isn't available."""
    global reads
    reads += 1
    try:
        png = _png(image_bytes)
        text = asyncio.run(_read(png)).strip()
    except Exception as exc:
        log.info("[ocr] couldn't read the picture: %s", exc)
        return ""
    if has_hindi():
        try:
            text = pick(text, asyncio.run(_read(png, _hindi_engine())).strip())
        except Exception as exc:
            log.info("[ocr] the Hindi reading failed: %s", exc)
    return text
