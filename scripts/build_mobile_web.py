"""Copy the website's own pages, scripts and fonts into the Android app.

The app shows the site's rendered pages, so it bundles the files the site's
edge serves for them. The output is generated and ignored by Git.

    uv run --with fonttools --with brotli python scripts/build_mobile_web.py
"""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path
from typing import cast

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "apps/mobile/android/app/src/main"
sys.path.insert(0, str(ROOT))

from scripts.build_site import render_site  # noqa: E402

UNUSED = (".xml", ".txt", "social-preview-v2.jpg", "agents.html", "index.html")
FACES = (
    "atkinson-next-400",
    "atkinson-next-600",
    "atkinson-next-700",
    "atkinson-mono-600",
)


def site_files() -> dict[str, bytes]:
    files = {
        name: content.encode() if isinstance(content, str) else content
        for name, content in render_site("validation").items()
        if name == "fonts/OFL.txt" or not name.endswith(UNUSED)
    }
    files["sources.js"] = (ROOT / "infra/ansible/files/sources.js").read_bytes()
    return files


def write_fonts(output: Path) -> None:
    """Android reads TrueType, not WOFF2; the glyphs are unchanged."""
    output.mkdir(parents=True, exist_ok=True)
    for face in FACES:
        source = ROOT / f"apps/web/fonts/{face}.woff2"
        target = output / f"{face.replace('-', '_')}.ttf"
        decompress = ("-m", "fontTools.ttLib.woff2", "decompress", "-o")
        _ = subprocess.run(
            (sys.executable, *decompress, str(target), str(source)),
            check=True,
            capture_output=True,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("--app", type=Path, default=APP)
    app = cast(Path, parser.parse_args().app)
    web = app / "assets/web"
    shutil.rmtree(web, ignore_errors=True)
    for name, content in site_files().items():
        target = web / name
        target.parent.mkdir(parents=True, exist_ok=True)
        _ = target.write_bytes(content)
    write_fonts(app / "res/font")


if __name__ == "__main__":
    main()
