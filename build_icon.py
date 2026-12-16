"""Rasterize the geometric Bankbridge mark for native packaging."""

from PIL import Image, ImageDraw
from pathlib import Path

out = Path("build")
out.mkdir(exist_ok=True)
s = 32
img = Image.new("RGBA", (36 * s, 36 * s))
pen = ImageDraw.Draw(img)
pen.rounded_rectangle((0, 0, 36 * s - 1, 36 * s - 1), radius=9 * s, fill="#142537")
for line in [
    [(7, 25), (7, 11), (18, 23), (29, 11), (29, 25)],
    [(7, 11), (18, 15), (29, 11)],
]:
    pen.line(
        [(x * s, y * s) for x, y in line], fill="#7EE1C5", width=3 * s, joint="curve"
    )
img = img.resize((1024, 1024), Image.Resampling.LANCZOS)
img.save(out / "Bankbridge.ico")
img.save(out / "Bankbridge.icns")
img.resize((128, 128), Image.Resampling.LANCZOS).save(out / "Bankbridge.png")
