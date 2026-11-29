"""Pure-Python + Pillow local Tajima `.dst` embroidery generator & preview renderer (0 credits).

Implements the documented Tajima `.dst` binary stitch format (512-byte ASCII header +
3-byte balanced-ternary stitch records in 0.1 mm units, jump / color-change / end flags).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from hi3d_studio_mcp.protocol import ToolError

DENSITY_STEP_MM = {
    "low": 1.2,
    "medium": 0.75,
    "high": 0.45,
}


@dataclass(frozen=True)
class Stitch:
    dx: int  # 0.1 mm units (-121..121)
    dy: int  # 0.1 mm units (-121..121)
    kind: str  # "normal" | "jump" | "color_change" | "end"


def _encode_dst_triplet(dx: int, dy: int, kind: str) -> bytes:
    """Encode a single Tajima DST 3-byte record (dx, dy in 0.1 mm units, range -121..121)."""
    if kind == "end":
        return bytes((0x00, 0x00, 0xF3))
    if kind == "color_change":
        return bytes((0x00, 0x00, 0xC3))

    b0 = 0
    b1 = 0
    b2 = 0x03  # bit 0 & bit 1 always 1 on normal/jump records
    if kind == "jump":
        b2 |= 0x80

    # Balanced ternary encoding for dx and dy in [-121, 121]
    x = max(-121, min(121, int(dx)))
    y = max(-121, min(121, int(dy)))

    def _split_balanced(val: int) -> tuple[int, int, int, int, int]:
        # Decompose into coefficients for 81, 27, 9, 3, 1 each in {-1, 0, 1}
        coeffs = []
        v = val
        for _ in range(5):
            r = v % 3
            if r == 2:
                r = -1
                v = (v + 1) // 3
            else:
                v = (v - r) // 3
            coeffs.append(r)
        return coeffs[0], coeffs[1], coeffs[2], coeffs[3], coeffs[4]

    x1, x3, x9, x27, x81 = _split_balanced(x)
    y1, y3, y9, y27, y81 = _split_balanced(y)

    # Tajima bit mapping
    if x1 == 1:
        b0 |= 0x01
    elif x1 == -1:
        b0 |= 0x02
    if x9 == 1:
        b0 |= 0x04
    elif x9 == -1:
        b0 |= 0x08
    if y9 == -1:
        b0 |= 0x10
    elif y9 == 1:
        b0 |= 0x20
    if y1 == -1:
        b0 |= 0x40
    elif y1 == 1:
        b0 |= 0x80

    if x3 == 1:
        b1 |= 0x01
    elif x3 == -1:
        b1 |= 0x02
    if x27 == 1:
        b1 |= 0x04
    elif x27 == -1:
        b1 |= 0x08
    if y27 == -1:
        b1 |= 0x10
    elif y27 == 1:
        b1 |= 0x20
    if y3 == -1:
        b1 |= 0x40
    elif y3 == 1:
        b1 |= 0x80

    if x81 == 1:
        b2 |= 0x04
    elif x81 == -1:
        b2 |= 0x08
    if y81 == -1:
        b2 |= 0x10
    elif y81 == 1:
        b2 |= 0x20

    return bytes((b0, b1, b2))


def _move_with_jumps(cur_x: int, cur_y: int, dst_x: int, dst_y: int, out: list[Stitch], *, max_step: int = 80) -> tuple[int, int]:
    """Emit jump stitches to reach (dst_x, dst_y) in steps <= 121 (0.1 mm units)."""
    while cur_x != dst_x or cur_y != dst_y:
        dx = max(-max_step, min(max_step, dst_x - cur_x))
        dy = max(-max_step, min(max_step, dst_y - cur_y))
        out.append(Stitch(dx, dy, "jump"))
        cur_x += dx
        cur_y += dy
    return cur_x, cur_y


def _build_dst_header(
    label: str,
    stitch_count: int,
    color_changes: int,
    min_x: int,
    max_x: int,
    min_y: int,
    max_y: int,
) -> bytes:
    clean_label = "".join(ch for ch in label if 32 <= ord(ch) < 127)[:16].ljust(16)
    fields = [
        f"LA:{clean_label}\r",
        f"ST:{stitch_count:7d}\r",
        f"CO:{color_changes:3d}\r",
        f"+X:{max(0, max_x):5d}\r",
        f"-X:{max(0, -min_x):5d}\r",
        f"+Y:{max(0, max_y):5d}\r",
        f"-Y:{max(0, -min_y):5d}\r",
        "AX:+    0\r",
        "AY:+    0\r",
        "MX:+    0\r",
        "MY:+    0\r",
        "PD:******\r",
        "\x1a",
    ]
    raw = "".join(fields).encode("ascii", errors="replace")
    if len(raw) < 512:
        raw += b" " * (512 - len(raw))
    return raw[:512]


def generate_embroidery_dst(
    image_path: str | Path,
    out_dst_path: str | Path,
    *,
    preview_path: str | Path | None = None,
    width_mm: float = 80.0,
    color_count: int = 4,
    density: str = "medium",
    remove_background: bool = True,
) -> dict[str, Any]:
    """Convert an image into a real Tajima `.dst` stitch file and optional PNG preview."""
    src = Path(image_path)
    if not src.is_file():
        raise ToolError(f"Image not found: {src}")

    step_mm = DENSITY_STEP_MM.get(density.lower(), DENSITY_STEP_MM["medium"])
    width_mm = max(10.0, min(300.0, float(width_mm)))
    n_colors = max(1, min(16, int(color_count)))

    with Image.open(src) as opened:
        img = opened.convert("RGBA")
    aspect = img.height / max(img.width, 1)
    height_mm = width_mm * aspect

    # Grid resolution matches stitch row spacing
    grid_h = max(16, min(240, int(round(height_mm / step_mm))))
    grid_w = max(16, min(240, int(round(width_mm / step_mm))))
    small = img.resize((grid_w, grid_h), Image.Resampling.LANCZOS)

    def _pixels(im: Image.Image) -> list[Any]:
        fn = getattr(im, "get_flattened_data", None)
        return list(fn() if callable(fn) else im.getdata())

    # Determine foreground mask via alpha or gradient-aware border flood-fill
    rgba_px = _pixels(small)
    alpha_mask = [p[3] > 64 for p in rgba_px]
    if remove_background and all(alpha_mask):
        row_bg = [
            tuple((rgba_px[y * grid_w][k] + rgba_px[y * grid_w + (grid_w - 1)][k]) // 2 for k in range(3))
            for y in range(grid_h)
        ]

        def _l1(c1: tuple[int, int, int], c2: tuple[int, int, int]) -> int:
            return abs(c1[0] - c2[0]) + abs(c1[1] - c2[1]) + abs(c1[2] - c2[2])

        def _chroma(c: tuple[int, int, int]) -> int:
            return max(c) - min(c)

        bg_seen = [False] * (grid_w * grid_h)
        q: deque[tuple[int, int]] = deque()
        for x in range(grid_w):
            for y in (0, grid_h - 1):
                i = y * grid_w + x
                if not bg_seen[i] and _l1(rgba_px[i][:3], row_bg[y]) <= 135:
                    bg_seen[i] = True
                    q.append((x, y))
        for y in range(1, grid_h - 1):
            for x in (0, grid_w - 1):
                i = y * grid_w + x
                if not bg_seen[i]:
                    bg_seen[i] = True
                    q.append((x, y))
        while q:
            cx, cy = q.popleft()
            cur = rgba_px[cy * grid_w + cx][:3]
            for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
                if 0 <= nx < grid_w and 0 <= ny < grid_h:
                    ni = ny * grid_w + nx
                    if not bg_seen[ni]:
                        nxt = rgba_px[ni][:3]
                        d_row = _l1(nxt, row_bg[ny])
                        d_step = _l1(nxt, cur)
                        neutral_vignette = _chroma(row_bg[ny]) <= 18 and _chroma(nxt) <= 18 and d_step <= 24 and d_row <= 150
                        if d_row <= 54 or (d_step <= 26 and d_row <= 115) or neutral_vignette:
                            bg_seen[ni] = True
                            q.append((nx, ny))
        alpha_mask = [not b for b in bg_seen]

        # Despeckle tiny isolated background/bokeh islands
        seen_fg = [False] * (grid_w * grid_h)
        islands: list[list[int]] = []
        for sy in range(grid_h):
            for sx in range(grid_w):
                si = sy * grid_w + sx
                if alpha_mask[si] and not seen_fg[si]:
                    comp: list[int] = []
                    dq: deque[tuple[int, int]] = deque([(sx, sy)])
                    seen_fg[si] = True
                    while dq:
                        px, py = dq.popleft()
                        comp.append(py * grid_w + px)
                        for nx, ny in ((px - 1, py), (px + 1, py), (px, py - 1), (px, py + 1)):
                            if 0 <= nx < grid_w and 0 <= ny < grid_h:
                                ni = ny * grid_w + nx
                                if alpha_mask[ni] and not seen_fg[ni]:
                                    seen_fg[ni] = True
                                    dq.append((nx, ny))
                    islands.append(comp)
        if islands:
            largest = max(len(c) for c in islands)
            min_keep = max(8, int(0.004 * grid_w * grid_h), int(0.03 * largest))
            cleaned = [False] * (grid_w * grid_h)
            for comp in islands:
                if len(comp) >= min_keep:
                    for ci in comp:
                        cleaned[ci] = True
            alpha_mask = cleaned

    # Quantize ONLY foreground pixels (no dithering) so regions stay solid and clean for embroidery
    fg_pixels = [rgba_px[i][:3] for i, is_fg in enumerate(alpha_mask) if is_fg]
    if not fg_pixels:
        fg_pixels = [p[:3] for p in rgba_px]
    fg_strip = Image.new("RGB", (len(fg_pixels), 1))
    fg_strip.putdata(fg_pixels)
    quant = fg_strip.quantize(colors=n_colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    pal_raw = quant.getpalette() or []

    palette_rgb: list[tuple[int, int, int]] = []
    for ci in range(n_colors):
        base = ci * 3
        if base + 2 < len(pal_raw):
            palette_rgb.append((pal_raw[base], pal_raw[base + 1], pal_raw[base + 2]))
        else:
            palette_rgb.append((128, 128, 128))

    # Map each pixel to nearest foreground palette color (perceptual RGB weights)
    q_indices = [0] * len(rgba_px)
    for idx, is_fg in enumerate(alpha_mask):
        if not is_fg:
            continue
        r, g, b = rgba_px[idx][:3]
        best_c = 0
        best_d = 10**9
        for ci, (pr, pg, pb) in enumerate(palette_rgb):
            dr, dg, db = r - pr, g - pg, b - pb
            d = 3 * dr * dr + 6 * dg * dg + db * db
            if d < best_d:
                best_d = d
                best_c = ci
        q_indices[idx] = best_c

    # 3x3 majority smoothing on foreground color labels to eliminate salt-and-pepper stitch breaks
    for _ in range(2):
        smoothed = list(q_indices)
        for gy in range(grid_h):
            for gx in range(grid_w):
                idx = gy * grid_w + gx
                if not alpha_mask[idx]:
                    continue
                counts = [0] * n_colors
                for dy in (-1, 0, 1):
                    ny = gy + dy
                    if 0 <= ny < grid_h:
                        row = ny * grid_w
                        for dx in (-1, 0, 1):
                            nx = gx + dx
                            if 0 <= nx < grid_w and alpha_mask[row + nx]:
                                counts[q_indices[row + nx]] += 1
                smoothed[idx] = max(range(n_colors), key=lambda c: counts[c])
        q_indices = smoothed

    # Build horizontal tatami fill stitch runs per color layer
    stitches: list[Stitch] = []
    preview_segments: list[tuple[tuple[int, int, int], list[tuple[float, float]]]] = []
    cur_x = 0
    cur_y = 0
    min_x = max_x = 0
    min_y = max_y = 0
    used_colors: list[dict[str, Any]] = []
    stitch_len_units = max(15, min(45, int(round(3.0 * 10))))  # ~3.0 mm tatami stitch length

    def _to_units(gx: int, gy: int) -> tuple[int, int]:
        # Center at (0, 0); +Y upward in DST
        ux = int(round(((gx / max(grid_w - 1, 1)) - 0.5) * width_mm * 10.0))
        uy = int(round((0.5 - (gy / max(grid_h - 1, 1))) * height_mm * 10.0))
        return ux, uy

    first_layer = True
    for ci in range(n_colors):
        layer_runs: list[tuple[int, int, int]] = []  # (gy, x_start, x_end)
        for gy in range(grid_h):
            row_off = gy * grid_w
            x = 0
            while x < grid_w:
                idx = row_off + x
                if alpha_mask[idx] and q_indices[idx] == ci:
                    x0 = x
                    while x < grid_w and alpha_mask[row_off + x] and q_indices[row_off + x] == ci:
                        x += 1
                    if x - x0 >= 1:
                        layer_runs.append((gy, x0, x - 1))
                else:
                    x += 1

        if not layer_runs:
            continue

        if not first_layer:
            stitches.append(Stitch(0, 0, "color_change"))
        first_layer = False

        color_rgb = palette_rgb[ci]
        color_hex = f"#{color_rgb[0]:02X}{color_rgb[1]:02X}{color_rgb[2]:02X}"
        layer_stitch_count = 0

        for run_idx, (gy, x0, x1) in enumerate(layer_runs):
            # Alternate scan direction for shorter jumps
            if run_idx % 2 == 1:
                x0, x1 = x1, x0
            sx, sy = _to_units(x0, gy)
            ex, ey = _to_units(x1, gy)

            if abs(sx - cur_x) > 45 or abs(sy - cur_y) > 45:
                cur_x, cur_y = _move_with_jumps(cur_x, cur_y, sx, sy, stitches)
            else:
                dx, dy = sx - cur_x, sy - cur_y
                if dx or dy:
                    stitches.append(Stitch(dx, dy, "normal"))
                    cur_x, cur_y = sx, sy
                    layer_stitch_count += 1

            # Tatami stepping across the horizontal run
            total_dx = ex - cur_x
            steps = max(1, int(math.ceil(abs(total_dx) / stitch_len_units))) if total_dx else 0
            seg_pts: list[tuple[float, float]] = [(cur_x / 10.0, cur_y / 10.0)]
            for s in range(1, steps + 1):
                nx = cur_x + int(round((ex - cur_x) / (steps - s + 1)))
                dx = nx - cur_x
                if dx != 0:
                    stitches.append(Stitch(dx, 0, "normal"))
                    cur_x = nx
                    layer_stitch_count += 1
                    seg_pts.append((cur_x / 10.0, cur_y / 10.0))
            if len(seg_pts) > 1:
                preview_segments.append((color_rgb, seg_pts))

            min_x = min(min_x, cur_x)
            max_x = max(max_x, cur_x)
            min_y = min(min_y, cur_y)
            max_y = max(max_y, cur_y)

        used_colors.append({"index": len(used_colors) + 1, "hex": color_hex, "stitches": layer_stitch_count})

    stitches.append(Stitch(0, 0, "end"))

    out_path = Path(out_dst_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    header = _build_dst_header(
        label=out_path.stem,
        stitch_count=len(stitches),
        color_changes=max(0, len(used_colors) - 1),
        min_x=min_x,
        max_x=max_x,
        min_y=min_y,
        max_y=max_y,
    )
    body = b"".join(_encode_dst_triplet(st.dx, st.dy, st.kind) for st in stitches)
    out_path.write_bytes(header + body)

    preview_file: str | None = None
    if preview_path is not None:
        p_path = Path(preview_path)
        p_path.parent.mkdir(parents=True, exist_ok=True)
        canvas_w = 640
        canvas_h = max(240, int(round(canvas_w * (height_mm / width_mm))))
        im_prev = Image.new("RGB", (canvas_w, canvas_h), (242, 240, 236))
        draw = ImageDraw.Draw(im_prev)
        pad = 24
        scale_x = (canvas_w - 2 * pad) / max(width_mm, 1e-3)
        scale_y = (canvas_h - 2 * pad) / max(height_mm, 1e-3)
        for col, pts in preview_segments:
            px_pts = [
                (pad + (x + width_mm / 2.0) * scale_x, pad + (height_mm / 2.0 - y) * scale_y)
                for x, y in pts
            ]
            draw.line(px_pts, fill=col, width=2)
        im_prev.save(p_path, format="PNG")
        preview_file = str(p_path)

    return {
        "path": str(out_path),
        "bytes": out_path.stat().st_size,
        "format": "dst",
        "width_mm": round(width_mm, 1),
        "height_mm": round(height_mm, 1),
        "density": density,
        "total_stitches": len(stitches),
        "colors": used_colors,
        "preview_path": preview_file,
    }
