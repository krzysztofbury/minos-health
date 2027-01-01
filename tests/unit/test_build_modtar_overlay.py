"""The section 17(6a) supplement gives way to the dictionary's own rule (#537)."""

from datetime import date
from io import BytesIO

import pytest

from minos.domain.jgp_modifiers import Mapping, mappings
from minos.domain.reference import SourceError
from minos.ingest.jgp_modifiers import parse_modifiers
from scripts.build_modtar_overlay import SECTION_17_6A, missing_provisions

OTHER = '<modyfikatory symbol="M5" opis="§ 17 ust 7" status="A"><okres mies_od="1" mies_do="12" wart_wsp="1.1"><grupy_jgp kod_jgp="F72"/></okres></modyfikatory>'


def published(
    group: str,
    *,
    first: int = 10,
    last: int = 12,
    value: str = "1.4",
    status: str = "A",
) -> str:
    return (
        f'<modyfikatory symbol="M17" opis="§ 17 ust 6a" status="{status}">'
        f'<okres mies_od="{first}" mies_do="{last}" wart_wsp="{value}">'
        f'<grupy_jgp kod_jgp="{group}"/></okres></modyfikatory>'
    )


def dictionary(*records: str, year: int = 2026) -> tuple[Mapping, ...]:
    xml = (
        f'<komunikat typ="CZS-PUB" wersja="1.1" kod_slow="MODTAR" rok="{year}" nr-gen="104"'
        ' data_pub="2026-11-02T12:00:07" data_gen="2026-11-02T12:35:12">'
        f'<gruper typ_grupera="SZP">{"".join(records)}</gruper></komunikat>'
    )
    return mappings(parse_modifiers(BytesIO(xml.encode()), year=year, generation=104))


def test_the_supplement_stands_only_while_the_dictionary_lacks_the_rule() -> None:
    assert missing_provisions(dictionary(OTHER), 2026) == (SECTION_17_6A,)
    both = dictionary(OTHER, published("F72"), published("F73"))
    assert missing_provisions(both, 2026) == ()


def test_from_2027_the_rule_holds_for_the_whole_year() -> None:
    (supplement,) = missing_provisions(dictionary(OTHER, year=2027), 2027)
    assert (supplement.service_from, supplement.service_to) == (
        date(2027, 1, 1),
        date(2027, 12, 31),
    )
    assert supplement.groups == SECTION_17_6A.groups
    whole = (published("F72", first=1), published("F73", first=1))
    assert missing_provisions(dictionary(*whole, year=2027), 2027) == ()
    autumn = dictionary(published("F72"), published("F73"), year=2027)
    with pytest.raises(SourceError, match=r"17\(6a\)"):
        _ = missing_provisions(autumn, 2027)


@pytest.mark.parametrize(
    "records",
    [
        (published("F72"),),
        (published("F72"), published("F73"), published("F74")),
        (published("F72"), published("F73", first=9)),
        (published("F72"), published("F73", last=11)),
        (published("F72"), published("F73", value="1.3")),
        (published("F72", status="N"), published("F73", status="N")),
    ],
)
def test_a_published_rule_that_differs_from_the_supplement_stops_the_overlay(
    records: tuple[str, ...],
) -> None:
    with pytest.raises(SourceError, match=r"17\(6a\)"):
        _ = missing_provisions(dictionary(*records), 2026)
