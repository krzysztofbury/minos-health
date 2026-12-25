"""Convert the website's fonts for the Android app, with their licence.

Android reads TrueType, not WOFF2; the glyphs are unchanged. The output is
generated and ignored by Git.

    uv run --with fonttools --with brotli python scripts/build_mobile_fonts.py
"""

import argparse
import subprocess
import sys
from pathlib import Path
from typing import cast

ROOT = Path(__file__).resolve().parents[1]
FONTS = ROOT / "apps/web/fonts"
APP = ROOT / "apps/mobile/android/app/src/main"
FACES = (
    "atkinson-next-400",
    "atkinson-next-600",
    "atkinson-next-700",
    "atkinson-mono-600",
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("--app", type=Path, default=APP)
    app = cast(Path, parser.parse_args().app)
    for directory in (app / "res/font", app / "assets"):
        directory.mkdir(parents=True, exist_ok=True)
    for face in FACES:
        target = app / "res/font" / f"{face.replace('-', '_')}.ttf"
        decompress = ("-m", "fontTools.ttLib.woff2", "decompress", "-o")
        _ = subprocess.run(
            (sys.executable, *decompress, str(target), str(FONTS / f"{face}.woff2")),
            check=True,
            capture_output=True,
        )
    _ = (app / "assets/OFL.txt").write_bytes((FONTS / "OFL.txt").read_bytes())


if __name__ == "__main__":
    main()
