"""An organisation's logo for the documentation export, re-encoded by the backend.

Issue #694; ``docs/archive/design/PROJECT_DOCUMENTATION.md``, "Organisation
templates": the cover may carry "a logo as an image the backend re-encodes".
An Owner uploads an image; what is stored and drawn is never the uploaded
bytes but a new PNG the backend wrote from the decoded pixels:

- **Allowlisted formats, detected from the bytes** (OWASP File Upload Cheat
  Sheet): Pillow is asked to try PNG and JPEG decoders only; the name or
  content type a client claims is never read.
- **Bounded before decoding.** At most ``MAX_UPLOAD_BYTES``; the dimensions
  are read from the header and refused past ``MAX_SOURCE_SIDE`` before any
  pixel is decoded, and Pillow's decompression-bomb warning is an error.
- **Re-encoded.** The first frame only, turned upright from its EXIF
  orientation, flattened onto white (no transparency, so PDF/A needs no soft
  mask), scaled to fit ``MAX_SIDE`` and written as an 8-bit RGB PNG into a
  fresh image: no EXIF, ICC profile, text chunk or animation survives. A
  vector or a script cannot be uploaded, since SVG is not decoded at all.
- **Hashed by the backend.** ``sha256`` is computed over the re-encoded
  bytes; a digest a client sends is never read (design rule: hashes are never
  accepted from the party being recorded).

Pillow (MIT-CMU, accepted on 2026-11-20, ``.github/licence-exceptions.txt``)
is imported only when an image is re-encoded; ``png_size`` and
``display_mm`` read the stored PNG without it.
"""

from __future__ import annotations

import hashlib
import io
import re
import struct
import warnings
from dataclasses import dataclass

from services.contracts import refusals

MAX_UPLOAD_BYTES = 1_000_000
MAX_SOURCE_SIDE = 4096
MIN_SIDE = 16
# Pixels of the stored PNG: 60 mm at about 340 dpi, enough for print.
MAX_SIDE = (800, 400)
# The box the logo is drawn in on the cover, in millimetres.
BOX_MM = (60.0, 20.0)
MEDIA_TYPE = "image/png"
FORMATS = ("PNG", "JPEG")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class InvalidLogo(ValueError):
    """An upload the backend refuses; the message says why."""


@dataclass(frozen=True)
class Logo:
    """A re-encoded logo: the PNG bytes, their sha256 and size in pixels."""

    png: bytes
    sha256: str
    width: int
    height: int


def unavailable_reason() -> str | None:
    """None when Pillow loads, else why a logo cannot be re-encoded here."""
    try:
        import PIL.Image  # noqa: F401
    except ImportError as exc:  # pragma: no cover - the lock installs it
        return f"Pillow is not installed ({exc})"
    return None


def reencode(raw: bytes) -> Logo:
    """*raw* (PNG or JPEG) re-encoded as a bounded RGB PNG. Raises ``InvalidLogo``."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    if not raw:
        raise InvalidLogo(refusals.say("logo_empty"))
    if len(raw) > MAX_UPLOAD_BYTES:
        raise InvalidLogo(refusals.say("logo_too_large", limit=MAX_UPLOAD_BYTES))
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            source = Image.open(io.BytesIO(raw), formats=FORMATS)
        except (UnidentifiedImageError, Image.DecompressionBombError) as exc:
            raise InvalidLogo(refusals.say("logo_type")) from exc
        except Image.DecompressionBombWarning as exc:
            raise InvalidLogo(refusals.say("logo_too_many_pixels")) from exc
        with source:
            width, height = source.size
            if max(width, height) > MAX_SOURCE_SIDE:
                raise InvalidLogo(
                    refusals.say(
                        "logo_too_wide",
                        width=width,
                        height=height,
                        limit=MAX_SOURCE_SIDE,
                    )
                )
            if min(width, height) < MIN_SIDE:
                raise InvalidLogo(refusals.say("logo_too_small", limit=MIN_SIDE))
            try:
                source.seek(0)
                upright = ImageOps.exif_transpose(source)
                rgba = upright.convert("RGBA")
            except (OSError, ValueError, SyntaxError) as exc:
                raise InvalidLogo(refusals.say("logo_unreadable")) from exc
    rgba.thumbnail(MAX_SIDE, Image.Resampling.LANCZOS)
    # A fresh image: nothing of the upload's metadata is carried over.
    flat = Image.new("RGB", rgba.size, (255, 255, 255))
    flat.paste(rgba, mask=rgba.getchannel("A"))
    out = io.BytesIO()
    flat.save(out, format="PNG", optimize=False, compress_level=9)
    png = out.getvalue()
    return Logo(png, hashlib.sha256(png).hexdigest(), flat.width, flat.height)


def png_size(png: bytes) -> tuple[int, int]:
    """The width and height in a PNG's header; ``InvalidLogo`` if it is not one."""
    if len(png) < 24 or not png.startswith(_PNG_SIGNATURE) or png[12:16] != b"IHDR":
        raise InvalidLogo("the stored logo is not a PNG")
    width, height = struct.unpack(">II", png[16:24])
    if not width or not height:
        raise InvalidLogo("the stored logo has no pixels")
    return width, height


def display_mm(png: bytes) -> tuple[float, float]:
    """The logo's size on the cover: within ``BOX_MM``, its proportions kept."""
    width, height = png_size(png)
    box_w, box_h = BOX_MM
    scale = min(box_w / width, box_h / height)
    return round(width * scale, 2), round(height * scale, 2)
