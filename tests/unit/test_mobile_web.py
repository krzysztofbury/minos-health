import re
from pathlib import Path

from scripts.build_mobile_web import site_files

ROOT = Path(__file__).resolve().parents[2]
PAGE = "apps/mobile/android/app/src/main/java/pl/minoshealth/app/ui/WebPage.kt"


def test_every_page_the_app_maps_is_packed_with_it() -> None:
    mapped = re.finditer(r'"/[a-z-]+" to "([a-z-]+\.html)"', (ROOT / PAGE).read_text())
    pages = {match[1] for match in mapped}
    assert len(pages) == 4
    assert pages <= site_files().keys()
