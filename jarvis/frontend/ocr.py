"""Reading text in a picture on this laptop, with Windows' own OCR engine (offline: nothing is sent anywhere).

    ocr.available() -> True on Windows 10/11 with an OCR language installed
    ocr.read(image_bytes) -> the text ("" if none)

Used when a picture or a scanned PDF page may not go to the AI (UPLOAD_SEND), or the vision model couldn't read
it. It reads the languages installed in Windows (Settings, Time & language); usually English.
"""
import asyncio
import io
import logging

log = logging.getLogger(__name__)


def _engine():
    from winrt.windows.media.ocr import OcrEngine

    return OcrEngine.try_create_from_user_profile_languages()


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


async def _read(png):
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
    result = await _engine().recognize_async(bitmap)
    return "\n".join(line.text for line in result.lines)


def read(image_bytes):
    """The text Windows OCR finds in the picture, line by line; "" if none or OCR isn't available."""
    try:
        return asyncio.run(_read(_png(image_bytes))).strip()
    except Exception as exc:
        log.info("[ocr] couldn't read the picture: %s", exc)
        return ""
