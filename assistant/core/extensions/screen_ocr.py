"""NEMESIS extension — "read my screen": screenshot + Windows OCR via winsdk.

Captures the primary monitor with Pillow's ImageGrab (the exact technique the
built-in screenshot command uses, but kept entirely in memory — nothing is
written to disk), then runs the frame through the Windows.Media.Ocr engine
wrapped by ``winsdk``. The recognized text is returned (truncated sensibly)
and the first ~300 chars are spoken aloud via ctx._notifier.

winsdk is imported lazily at call time, so this module imports cleanly even
when the package is missing — and every failure path returns a graceful
"screen reading isn't available right now" response instead of raising.
"""
from __future__ import annotations

import asyncio
from io import BytesIO
from typing import Optional

from assistant.core.commands import CommandResult

_PHRASES = (
    "read my screen",
    "read the screen",
    "read this error",
    "read the error",
    "ocr",
    "what does my screen say",
)

_UNAVAILABLE = "Screen reading isn't available right now."


def _owns(text: str) -> bool:
    """True when this utterance unambiguously asks to read the screen."""
    words = text.split()
    if "ocr" in words:  # exact token only — "record" must never trigger.
        return True
    return any(p in text for p in _PHRASES if len(p) > 3)


async def _ocr_async(png_bytes: bytes) -> str:
    """Decode PNG bytes and OCR them via Windows.Media.Ocr (winsdk)."""
    from winsdk.windows.globalization import Language
    from winsdk.windows.graphics import imaging
    from winsdk.windows.media import ocr
    from winsdk.windows.storage import streams

    # In-memory stream so nothing ever touches disk.
    stream = streams.InMemoryRandomAccessStream()
    writer = streams.DataWriter(stream)
    writer.write_bytes(png_bytes)
    await writer.store_async()
    stream.seek(0)

    decoder = await imaging.BitmapDecoder.create_async(stream)
    bitmap = await decoder.get_software_bitmap_async()

    engine = ocr.OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        engine = ocr.OcrEngine.try_create_from_language(Language("en-US"))
    if engine is None:  # last resort: any language the system can OCR.
        for lang in ocr.OcrEngine.available_recognizer_languages:
            engine = ocr.OcrEngine.try_create_from_language(lang)
            if engine is not None:
                break
    if engine is None:
        raise RuntimeError("no Windows OCR language available")

    result = await engine.recognize_async(bitmap)
    return " ".join(line.text for line in result.lines)


def _ocr_bytes(png_bytes: bytes) -> str:
    """Synchronous wrapper around the async winsdk OCR pipeline."""
    return asyncio.run(_ocr_async(png_bytes))


def _capture_png() -> Optional[bytes]:
    """Grab the primary monitor as in-memory PNG bytes; None when unavailable."""
    try:
        from PIL import ImageGrab
    except ImportError:
        return None
    if ImageGrab is None:
        return None
    buf = BytesIO()
    ImageGrab.grab().save(buf, format="PNG")
    return buf.getvalue()


def handle(text: str, ctx) -> Optional[CommandResult]:
    """Read the screen aloud when asked; return None for other utterances."""
    if not _owns(text):
        return None
    try:
        import winsdk  # noqa: F401 — lazy so the module imports without it
    except ImportError:
        return CommandResult(True, _UNAVAILABLE)
    try:
        png = _capture_png()
        if png is None:
            return CommandResult(True, _UNAVAILABLE)
        recognized = _ocr_bytes(png)
    except Exception:
        return CommandResult(True, _UNAVAILABLE)

    recognized = " ".join(recognized.split())
    if not recognized:
        if ctx._notifier:
            try:
                ctx._notifier("Screen", "I can't read any text on your screen right now.")
            except Exception:
                pass
        return CommandResult(True, "I can't read any text on your screen right now.")

    spoken = recognized[:300]
    try:
        if ctx._notifier:
            ctx._notifier("Screen", "Your screen says: " + spoken)
    except Exception:
        pass
    return CommandResult(True, "Your screen says: " + recognized[:800])
