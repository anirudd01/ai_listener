"""Draws the tray icon: a gradient waveform on a dark circle (assets/icon-tray.svg), greyed out when paused."""

from PIL import Image, ImageDraw, ImageOps

_SUPERSAMPLE = 256  # Drawn on a 256 px grid (the SVG's viewBox), then scaled down for smooth edges.

# (x, half-height) of each bar on the 256 grid, centred vertically at y=128.
_BARS = ((56, 12), (84, 36), (112, 64), (140, 44), (168, 24), (196, 10))
_BAR_WIDTH = 16

_ACTIVE = {"bg_inner": "#334155", "bg_outer": "#0f172a", "bar_left": "#fb923c", "bar_right": "#ec4899"}
_PAUSED = {"bg_inner": "#6b7280", "bg_outer": "#374151", "bar_left": "#d1d5db", "bar_right": "#d1d5db"}


def _gradient(size: int, start: str, end: str, radial: bool) -> Image.Image:
    """Returns an RGB gradient: radial (centre top-left) or horizontal (left to right)."""
    if radial:
        # PIL's radial gradient is 256x256, black at the centre; crop so the light spot sits top-left.
        mask = Image.radial_gradient("L").resize((size * 2, size * 2)).crop(
            (int(size * 0.7), int(size * 0.75), int(size * 1.7), int(size * 1.75))
        )
    else:
        mask = Image.linear_gradient("L").rotate(90).resize((size, size))
    return ImageOps.colorize(mask, start, end)


def draw_waveform_icon(size: int = 64, paused: bool = False) -> Image.Image:
    """Returns the tray icon as an RGBA image of the given size."""
    palette = _PAUSED if paused else _ACTIVE
    s = _SUPERSAMPLE
    image = Image.new("RGBA", (s, s), (0, 0, 0, 0))

    circle = Image.new("L", (s, s), 0)
    ImageDraw.Draw(circle).ellipse((8, 8, s - 8, s - 8), fill=255)
    image.paste(_gradient(s, palette["bg_inner"], palette["bg_outer"], radial=True), (0, 0), circle)

    bars = Image.new("L", (s, s), 0)
    draw = ImageDraw.Draw(bars)
    half_width = _BAR_WIDTH // 2
    for x, half_height in _BARS:
        draw.rounded_rectangle(
            (x - half_width, 128 - half_height - half_width, x + half_width, 128 + half_height + half_width),
            radius=half_width,
            fill=255,
        )
    image.paste(_gradient(s, palette["bar_left"], palette["bar_right"], radial=False), (0, 0), bars)

    return image.resize((size, size), Image.Resampling.LANCZOS)
