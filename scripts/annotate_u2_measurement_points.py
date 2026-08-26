from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


SOURCE = Path(
    r"D:\qq_cache\Tencent Files\260686179\nt_qq\nt_data\Pic\2026-08\Ori\ff09ef977fd3c0533e248d1517c979eb.jpg"
)
REPORT_DIR = Path(__file__).resolve().parents[1] / "reports"
FULL_OUTPUT = REPORT_DIR / "stemlab_u2_measurement_points_annotated.png"
CLOSEUP_OUTPUT = REPORT_DIR / "stemlab_u2_measurement_points_closeup.png"


def load_font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont:
    names = [
        "msyhbd.ttc" if bold else "msyh.ttc",
        "arialbd.ttf" if bold else "arial.ttf",
    ]
    for name in names:
        path = Path(r"C:\Windows\Fonts") / name
        if path.exists():
            return ImageFont.truetype(str(path), size=size)
    return ImageFont.load_default()


def rounded_label(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int],
    text: str,
    color: tuple[int, int, int],
    font: ImageFont.FreeTypeFont,
    *,
    padding: int = 14,
) -> tuple[int, int, int, int]:
    x, y = xy
    bbox = draw.textbbox((0, 0), text, font=font, stroke_width=1)
    width = bbox[2] - bbox[0] + 2 * padding
    height = bbox[3] - bbox[1] + 2 * padding
    rect = (x, y, x + width, y + height)
    draw.rounded_rectangle(rect, radius=14, fill=(10, 10, 10, 225), outline=color, width=4)
    draw.text(
        (x + padding, y + padding - bbox[1]),
        text,
        font=font,
        fill=color,
        stroke_width=1,
        stroke_fill=(0, 0, 0),
    )
    return rect


def arrow(
    draw: ImageDraw.ImageDraw,
    start: tuple[int, int],
    end: tuple[int, int],
    color: tuple[int, int, int],
    *,
    width: int = 7,
) -> None:
    draw.line((start, end), fill=color, width=width)
    ex, ey = end
    sx, sy = start
    dx, dy = ex - sx, ey - sy
    length = max((dx * dx + dy * dy) ** 0.5, 1.0)
    ux, uy = dx / length, dy / length
    px, py = -uy, ux
    head = 22
    wing = 12
    p1 = (ex, ey)
    p2 = (int(ex - ux * head + px * wing), int(ey - uy * head + py * wing))
    p3 = (int(ex - ux * head - px * wing), int(ey - uy * head - py * wing))
    draw.polygon((p1, p2, p3), fill=color)


def annotate_full(image: Image.Image) -> Image.Image:
    out = image.convert("RGBA")
    overlay = Image.new("RGBA", out.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    title_font = load_font(58, bold=True)
    label_font = load_font(42, bold=True)
    note_font = load_font(34, bold=True)

    cyan = (0, 235, 255)
    blue = (0, 183, 255)
    green = (0, 255, 127)
    white = (245, 245, 245)
    yellow = (255, 225, 0)

    # U2 LTC2145 package vertices in the original 3000 x 4000 photograph.
    u2_polygon = [(1765, 1635), (2175, 1905), (1850, 2180), (1400, 1880)]
    draw.line(u2_polygon + [u2_polygon[0]], fill=cyan, width=10, joint="curve")
    rounded_label(draw, (2050, 1190), "U2 LTC2145 ADC", cyan, title_font)

    # Pins 39..42 are consecutive near the centre of the U2 edge that runs
    # from the package's left vertex toward its bottom vertex.
    pin_points = [
        ((1568, 2001), "39  CLKOUT−", blue),
        ((1593, 2020), "40  CLKOUT+", green),
        ((1617, 2040), "41  OGND", white),
        ((1642, 2059), "42  OVDD ≈ 1.8 V", yellow),
    ]
    label_x = 2190
    label_y_values = [1900, 2000, 2100, 2200]
    for (point, text, color), label_y in zip(pin_points, label_y_values):
        draw.ellipse(
            (point[0] - 15, point[1] - 15, point[0] + 15, point[1] + 15),
            fill=color,
            outline=(0, 0, 0),
            width=3,
        )
        rect = rounded_label(draw, (label_x, label_y), text, color, label_font)
        arrow(draw, (rect[0], (rect[1] + rect[3]) // 2), point, color)

    # All SMA connector shells are ground; mark the far-right one to keep the
    # probe ground away from the dense QFN pads.
    ground_point = (2270, 655)
    ground_rect = rounded_label(draw, (2070, 780), "示波器地：SMA 外壳", yellow, label_font)
    arrow(draw, ((ground_rect[0] + ground_rect[2]) // 2, ground_rect[1]), ground_point, yellow)

    note = "引脚区域为大致位置；测量前请放大确认，避免短接相邻引脚"
    note_bbox = draw.textbbox((0, 0), note, font=note_font, stroke_width=1)
    note_w = note_bbox[2] - note_bbox[0] + 40
    note_h = note_bbox[3] - note_bbox[1] + 30
    note_x = (out.width - note_w) // 2
    note_y = 2370
    draw.rounded_rectangle(
        (note_x, note_y, note_x + note_w, note_y + note_h),
        radius=14,
        fill=(0, 0, 0, 220),
        outline=yellow,
        width=4,
    )
    draw.text(
        (note_x + 20, note_y + 15 - note_bbox[1]),
        note,
        font=note_font,
        fill=yellow,
        stroke_width=1,
        stroke_fill=(0, 0, 0),
    )

    return Image.alpha_composite(out, overlay).convert("RGB")


def make_closeup(annotated: Image.Image) -> Image.Image:
    # Crop includes Y1, U2, the relevant package edge, and the callout boxes.
    crop = annotated.crop((1050, 900, 2980, 2350))
    canvas = Image.new("RGB", (1930, 1550), (8, 8, 8))
    canvas.paste(crop, (0, 0))
    draw = ImageDraw.Draw(canvas)
    note_font = load_font(31, bold=True)
    note = "引脚区域为大致位置；测量前请放大确认，避免短接相邻引脚"
    bbox = draw.textbbox((0, 0), note, font=note_font)
    x = (canvas.width - (bbox[2] - bbox[0])) // 2
    y = 1470 - bbox[1]
    draw.text((x, y), note, font=note_font, fill=(255, 225, 0))
    return canvas


def main() -> None:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    source = Image.open(SOURCE)
    if source.size != (3000, 4000):
        raise ValueError(f"Unexpected source size: {source.size}")
    annotated = annotate_full(source)
    annotated.save(FULL_OUTPUT, optimize=True)
    make_closeup(annotated).save(CLOSEUP_OUTPUT, optimize=True)
    print(FULL_OUTPUT)
    print(CLOSEUP_OUTPUT)


if __name__ == "__main__":
    main()
