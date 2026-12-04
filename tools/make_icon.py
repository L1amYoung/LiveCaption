"""Draw the app icon (live_caption/ui/icon.ico + icon.png): a warm charcoal rounded square with two
caption lines (ivory, sage) and a clay "live" dot, in the design's colours. Re-run after changing it:
    python tools/make_icon.py
"""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "live_caption" / "ui"
S = 1024
BG, IVORY, SAGE, CLAY = "#211d1a", "#f3ede4", "#b9d0bd", "#e0a585"

img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle([40, 40, S - 40, S - 40], radius=230, fill=BG)
d.ellipse([200, 250, 330, 380], fill=CLAY)                      # live dot
d.rounded_rectangle([200, 500, 824, 610], radius=55, fill=IVORY)  # caption line 1
d.rounded_rectangle([200, 680, 640, 790], radius=55, fill=SAGE)   # caption line 2

img.save(OUT / "icon.png")
img.save(OUT / "icon.ico", sizes=[(16, 16), (20, 20), (24, 24), (32, 32), (40, 40), (48, 48), (64, 64), (128, 128), (256, 256)])
print("saved", OUT / "icon.ico")
