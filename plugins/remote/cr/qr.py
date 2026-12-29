"""Writes qr.png and link.txt for OBS to show. When the remote is off they're
blanked, so an old link never shows up on cam."""
import os

import qrcode
from PIL import Image, ImageDraw, ImageFont

from . import config

QR_PNG = config.path("qr.png")
LINK_TXT = config.path("link.txt")
CAPTION_RATIO = 0.17


def _font(name, size):
    for p in (name, os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", name)):
        try:
            return ImageFont.truetype(p, size)
        except Exception:
            pass
    try:
        return ImageFont.load_default(size)
    except TypeError:
        return ImageFont.load_default()


def _with_caption(img, text, font_name):
    w = img.width
    strip = int(w * CAPTION_RATIO)
    out = Image.new("RGBA", (w, w + strip), (13, 11, 20, 255))
    out.paste(img, (0, 0))
    d = ImageDraw.Draw(out)
    size = int(strip * 0.5)
    f = _font(font_name, size)
    while size > 10:
        f = _font(font_name, size)
        box = d.textbbox((0, 0), text, font=f)
        if box[2] - box[0] <= w * 0.92:
            break
        size -= 2
    box = d.textbbox((0, 0), text, font=f)
    x = (w - (box[2] - box[0])) / 2 - box[0]
    y = w + (strip - (box[3] - box[1])) / 2 - box[1]
    d.text((x, y), text, font=f, fill=(245, 160, 64, 255))
    return out


def write(url, size_px=600, caption="", caption_font="segoeuib.ttf"):
    q = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=3, box_size=10)
    q.add_data(url)
    q.make(fit=True)
    img = q.make_image(fill_color="black", back_color="white").convert("RGBA")
    img = img.resize((size_px, size_px), Image.NEAREST)
    if caption:
        img = _with_caption(img, caption, caption_font)
    img.save(QR_PNG)
    with open(LINK_TXT, "w", encoding="utf-8") as f:
        f.write(url)


def blank(size_px=600, caption=""):
    h = size_px + (int(size_px * CAPTION_RATIO) if caption else 0)
    Image.new("RGBA", (size_px, h), (0, 0, 0, 0)).save(QR_PNG)
    with open(LINK_TXT, "w", encoding="utf-8") as f:
        f.write("")
