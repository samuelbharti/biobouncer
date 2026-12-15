"""Render the README header and overview, the landing page scene, and the social
card to PNG.

The sources are SVG files in docs-hub/assets/. They name the brand web fonts
(Bricolage Grotesque, Source Sans 3, JetBrains Mono), which an SVG shown through
an <img> tag cannot load, so each one is rendered to PNG through headless Chrome
or Edge with the fonts loaded from Google Fonts. The render needs a network
connection for the fonts.

Run it from the repo root after editing an SVG:

    python tools/render_images.py

The header, the overview, and the scene render at twice their size, for sharp
text on high density screens. The social card renders at 1200 x 630, the size
the landing page and the package sites declare for it, and is copied to the R
and Python sites as well. When Pillow is installed, each PNG is reduced to a 256 colour
palette, which cuts the files to about a tenth of their size.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "docs-hub" / "assets"

# (source, output, width, height, scale, extra copies of the output)
IMAGES = [
    ("header.svg", "header.png", 1280, 400, 2, []),
    ("overview.svg", "overview.png", 1200, 620, 2, []),
    ("hero-scene.svg", "hero-scene.png", 684, 400, 2, []),
    (
        "social-card.svg",
        "social-card.png",
        1200,
        630,
        1,
        [
            ROOT / "pkg-py" / "docs" / "assets" / "social-card.png",
            ROOT / "pkg-r" / "pkgdown" / "assets" / "social-card.png",
        ],
    ),
]

FONTS = (
    "https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,"
    "600..800&family=Source+Sans+3:wght@400;600&family=JetBrains+Mono:wght@400;600"
    "&display=block"
)

BROWSERS = [
    r"C:/Program Files/Google/Chrome/Application/chrome.exe",
    r"C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "google-chrome",
    "chromium",
    "chromium-browser",
]


def _browser() -> str:
    for candidate in BROWSERS:
        found = shutil.which(candidate) or (
            candidate if Path(candidate).is_file() else None
        )
        if found:
            return found
    sys.exit("No Chrome, Chromium, or Edge found to render the images.")


def _render(browser: str, work: Path, svg: Path, out: Path, w: int, h: int, scale: int):
    page = work / f"{svg.stem}.html"
    page.write_text(
        '<!doctype html><html><head><meta charset="utf-8">'
        f'<link href="{FONTS}" rel="stylesheet">'
        "<style>html,body{margin:0;padding:0;background:transparent}"
        "svg{display:block}</style></head>"
        f"<body>{svg.read_text(encoding='utf-8')}</body></html>",
        encoding="utf-8",
    )
    # The transparent background keeps the rounded corners of the header and the
    # scene clear; without it the browser paints them white.
    run = subprocess.run(
        [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--hide-scrollbars",
            f"--user-data-dir={work / 'profile'}",
            f"--force-device-scale-factor={scale}",
            "--default-background-color=00000000",
            "--virtual-time-budget=8000",
            f"--window-size={w},{h}",
            f"--screenshot={out}",
            page.as_uri(),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if not out.is_file():
        sys.exit(f"Rendering {svg.name} failed.\n{run.stderr.strip()}")


def _check_fonts() -> None:
    # Without the web fonts the browser falls back to system fonts and still
    # writes a PNG, so stop before rendering anything off-brand.
    try:
        with urllib.request.urlopen(FONTS, timeout=20) as response:
            response.read()
    except OSError as exc:
        sys.exit(f"The brand fonts could not be loaded from Google Fonts: {exc}")


def _shrink(path: Path) -> None:
    try:
        from PIL import Image
    except ModuleNotFoundError:
        print("  Pillow is not installed, so the PNGs keep their full size.")
        return
    with Image.open(path) as image:
        palette = image.quantize(
            colors=256,
            method=Image.Quantize.FASTOCTREE,
            dither=Image.Dither.FLOYDSTEINBERG,
        )
    palette.save(path, optimize=True)


def main() -> None:
    browser = _browser()
    _check_fonts()
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for source, output, w, h, scale, copies in IMAGES:
            out = ASSETS / output
            out.unlink(missing_ok=True)
            _render(browser, work, ASSETS / source, out, w, h, scale)
            _shrink(out)
            print(f"  wrote {out.relative_to(ROOT)}")
            for copy in copies:
                shutil.copyfile(out, copy)
                print(f"  copied to {copy.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
