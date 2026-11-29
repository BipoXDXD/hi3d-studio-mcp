"""Build labeled multi-view contact sheets from rendered PNG previews (Pillow)."""

from __future__ import annotations

import math
from pathlib import Path
from PIL import Image, ImageDraw


def build_contact_sheet(
    image_paths: list[str | Path],
    labels: list[str],
    out_path: str | Path,
    *,
    cols: int = 2,
    pad: int = 12,
    header_h: int = 26,
    bg_color: tuple[int, int, int] = (28, 30, 36),
) -> str:
    """Stitch multiple rendered PNG views into one clean labeled PNG contact sheet."""
    if not image_paths:
        raise ValueError("No images provided for contact sheet")
    imgs = []
    for p in image_paths:
        with Image.open(Path(p)) as opened:
            imgs.append(opened.convert("RGB"))
    tile_w = max(im.width for im in imgs)
    tile_h = max(im.height for im in imgs)
    cols = max(1, min(int(cols), len(imgs)))
    rows = int(math.ceil(len(imgs) / cols))

    sheet_w = pad + cols * (tile_w + pad)
    sheet_h = pad + rows * (tile_h + header_h + pad)
    sheet = Image.new("RGB", (sheet_w, sheet_h), bg_color)
    draw = ImageDraw.Draw(sheet)

    for idx, im in enumerate(imgs):
        r = idx // cols
        c = idx % cols
        x = pad + c * (tile_w + pad)
        y = pad + r * (tile_h + header_h + pad)
        label = labels[idx] if idx < len(labels) else f"view_{idx + 1}"
        draw.rectangle([x, y, x + tile_w, y + header_h], fill=(42, 46, 56))
        draw.text((x + 8, y + 6), label.upper(), fill=(235, 238, 245))
        sheet.paste(im, (x, y + header_h))

    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(target, format="PNG")
    return str(target)
