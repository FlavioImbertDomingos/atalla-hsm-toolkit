#!/usr/bin/env python3
"""
Render docs/3d/index.html into the README animation (docs/img/atalla-toolkit-3d.gif) and a
still (docs/img/atalla-toolkit-3d.png).

The page exposes window.renderAt(t). This script steps that clock frame by frame in headless
Chrome, so the result does not depend on how fast the machine renders, then encodes with ffmpeg.

    pip install playwright && playwright install chromium     # plus ffmpeg on PATH
    python3 scripts/render_animation.py
    python3 scripts/render_animation.py --fps 12 --width 960 --three-dir node_modules/three   # offline

--three-dir serves three.js from a local copy (npm install three@0.170.0) instead of the CDN.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "docs" / "3d" / "index.html"
OUT = ROOT / "docs" / "img"
CDN = "https://cdn.jsdelivr.net/npm/three@0.170.0/"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fps", type=int, default=10)
    ap.add_argument("--width", type=int, default=1280, help="capture width; the GIF is scaled to --gif-width")
    ap.add_argument("--height", type=int, default=720)
    ap.add_argument("--gif-width", type=int, default=1000)
    ap.add_argument("--colors", type=int, default=160, help="GIF palette size; fewer colours, smaller file")
    ap.add_argument("--frames-dir", help="keep the captured frames here (to re-encode without re-rendering)")
    ap.add_argument("--still-at", type=float, default=21.0, help="time (s) of the PNG still")
    ap.add_argument("--three-dir", help="local three.js package to use instead of the CDN")
    ap.add_argument("--chrome", help="path to a Chrome/Chromium binary (default: Playwright's)")
    args = ap.parse_args()
    if not shutil.which("ffmpeg"):
        raise SystemExit("ffmpeg not found on PATH")
    OUT.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        frames = Path(args.frames_dir or tmp)
        frames.mkdir(parents=True, exist_ok=True)
        browser = pw.chromium.launch(
            executable_path=args.chrome,
            args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"],
        )
        page = browser.new_page(viewport={"width": args.width, "height": args.height}, device_scale_factor=1)
        if args.three_dir:
            local = Path(args.three_dir).resolve()

            def serve(route):
                rel = route.request.url[len(CDN) :]
                route.fulfill(path=str(local / rel), content_type="text/javascript")

            page.route(CDN + "**", serve)
        page.goto(PAGE.as_uri() + "?capture=1")
        page.wait_for_function("window.READY === true", timeout=60_000)
        total = page.evaluate("window.ANIMATION_SECONDS")
        n = int(total * args.fps)
        for i in range(n):
            page.evaluate(f"window.renderAt({i / args.fps})")
            page.screenshot(path=str(frames / f"f{i:04d}.png"))  # lossless, so still areas stay identical
            if i % 50 == 0:
                print(f"frame {i}/{n}", flush=True)
        page.evaluate(f"window.renderAt({args.still_at})")
        page.screenshot(path=str(OUT / "atalla-toolkit-3d.png"))
        browser.close()

        gif = OUT / "atalla-toolkit-3d.gif"
        vf = f"fps={args.fps},scale={args.gif_width}:-1:flags=lanczos"
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-framerate",
                str(args.fps),
                "-i",
                str(frames / "f%04d.png"),
                "-vf",
                f"{vf},palettegen=max_colors={args.colors}:stats_mode=diff",
                str(frames / "pal.png"),
            ],
            check=True,
        )
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-framerate",
                str(args.fps),
                "-i",
                str(frames / "f%04d.png"),
                "-i",
                str(frames / "pal.png"),
                "-lavfi",
                f"{vf}[x];[x][1:v]paletteuse=dither=none:diff_mode=rectangle",
                "-loop",
                "0",
                str(gif),
            ],
            check=True,
        )
        print(f"wrote {gif} ({gif.stat().st_size / 1e6:.1f} MB) and {OUT / 'atalla-toolkit-3d.png'}")


if __name__ == "__main__":
    main()
