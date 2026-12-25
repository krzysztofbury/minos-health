"""Synthetic JGP groups, rules, ranks and modifiers for the mobile parity bundle."""

import hashlib
import json
import random
from collections.abc import Callable, Sequence
from dataclasses import asdict
from datetime import date
from io import BytesIO
from pathlib import Path
from typing import cast

from minos.domain.jgp_modifiers import (
    LegalMapping,
    LegalOverlay,
    LegalProvision,
    mappings,
)
from minos.ingest.jgp_modifier_binding_manifest import LegalOverlayInput
from minos.ingest.jgp_modifiers import parse_modifiers
from minos.store.artifact import canonical_json
from tests.fixtures import jgp_acts, komunikat
from tests.fixtures.jgp_catalog import Row, catalog_workbook, stage_catalog

CATALOG = "jgp-catalog-synthetic"
DOCUMENT = 44042
MODIFIER_GENERATION = 100
SPECIALTIES = {
    "SZP": (
        ("0010", "4", "WSZYSTKIE"),
        ("4401", "WSZYSTKIE", "WSZYSTKIE"),
        ("1000", "WSZYSTKIE", "A00-B99"),
    ),
    "AOS": komunikat.SPECIALTY_ROWS["AOS"],
    "REH": komunikat.SPECIALTY_ROWS["REH"],
}
# Why: each clause is one the site's reader interprets, or refuses, in its own way.
CLAUSES = (
    "procedury z listy procedur {0}",
    "procedury z listy procedur {0} oraz rozpoznania zasadniczego z listy rozpoznań {0}",
    "rozpoznania zasadniczego z listy rozpoznań {0}",
    "rozpoznania zasadniczego z listy rozpoznań {0} oraz wiek < 18 r.ż.",
    "procedury z listy procedur {0}, wiek >= 18 r.ż.",
    "co najmniej dwóch różnych procedur z listy procedur {0}",
    "dwukrotnie procedury z listy procedur {0}",
    "procedury z listy procedur {0} lub rozpoznania zasadniczego z listy rozpoznań {0}",
    "rozpoznania zasadniczego z listy rozpoznań {0} oraz czas pobytu > 3 dni",
    "procedury z listy procedur {0} oraz rozpoznania współistniejącego z listy rozpoznań {0}",
    "rozpoznania zasadniczego z listy rozpoznań {0} oraz tryb wypisu 9 - zgon pacjenta",
    "procedury z listy procedur {0} oraz czas pobytu < 2 dni",
    "procedury z listy procedur {0} oraz procedury z listy procedur {1}",
    "procedury z listy procedur {0} oraz co najmniej dwóch różnych procedur z listy procedur {1}",
    "rozpoznania zasadniczego z Listy Ogólnej",
    "rozpoznania zasadniczego z listy rozpoznań {0} oraz rozpoznania współistniejącego z listy rozpoznań {1}",
    "procedury z listy procedur {0} oraz procedury z listy procedur {0}",
    "procedury z listy procedur {1}; procedury z listy procedur {0} lub rozpoznania zasadniczego z listy rozpoznań {0}",
    "procedury z listy procedur {0} oraz wiek > 2 r.ż. i < 9 r.ż.",
    "procedury z listy procedur {0} oraz czas pobytu > 1 dnia i < 6 dni",
    "procedury z listy procedur {0} oraz zgody konsultanta krajowego",
    "wszystkich procedur z listy procedur {0}",
    "rozpoznania zasadniczego z listy rozpoznań {0} oraz wiek < 6 tyg. ż.",
)  # fmt: skip
# Why: positions 15, 25, 50 and 60 are surgery, internal medicine, neurosurgery and paediatrics.
SCOPES: tuple[dict[int, object], ...] = (
    {15: 1, 50: 3}, {25: 1}, {15: 1, 25: 1}, {60: 1}, {}, {50: 2},
)  # fmt: skip
type Members = Callable[[int], Sequence[str]]


def codes() -> list[str]:
    """The statistics fixture counts stays of A groups, so some of these have them."""
    return [f"{letter}{number:02}" for letter in "ADEFHLPZ" for number in range(1, 26)]


def groups(
    chance: random.Random, procedures: Members, diagnoses: Members
) -> jgp_acts.Lines:
    lines: list[tuple[str, str, str]] = []
    names = codes()
    for place, code in enumerate(names):
        clause = CLAUSES[place % len(CLAUSES)]
        other = names[(place + 1) % len(names)]
        texts = [clause.format(code, other)]
        if place % 17 == 3:
            texts += ["lub", CLAUSES[2].format(code)]
        elif place % 17 == 9:
            texts.append(CLAUSES[0].format(code))
        lines.append((code[0], code, f"{code} Synthetic group"))
        lines += [
            (code[0], code, text if text == "lub" else "wymagane wskazanie " + text)
            for text in texts
        ]
        # Why: twelve random members overlap other groups, as real lists do.
        own = [
            *procedures(place),
            *(procedures(chance.randrange(290))[:2]),
            "45.231",
            "45.232",
        ]
        lines.append((code[0], code, "ICD-9"))
        lines += [(code[0], code, f"{item} Synthetic") for item in dict.fromkeys(own)]
        known = [*diagnoses(place), *(diagnoses(chance.randrange(290))[:3])]
        lines.append((code[0], code, "ICD-10"))
        lines += [
            (code[0], code, f"{item} Synthetic")
            for item in dict.fromkeys(known)
            if item != code
        ]
    return (*lines, *jgp_acts.GENERAL)


def catalog_rows(chance: random.Random, titles: Sequence[str]) -> tuple[Row, ...]:
    rows: list[Row] = []
    for place, code in enumerate(codes(), 1):
        full = chance.randrange(800, 24_000)
        values: dict[str, object] = {"E": full, "H": chance.randrange(3, 30), "L": 641}
        for column, share in (
            ("F", 0.95),
            ("G", 0.8),
            ("I", 0.3),
            ("J", 0.5),
            ("K", 0.7),
        ):
            if chance.random() < 0.6:
                values[column] = round(full * share, 2)
        name = titles[place % len(titles)] + ("" if place % 5 == 0 else " *")
        rows.append(
            Row(
                place,
                code,
                f"5.51.01.{place:07d}",
                name,
                values,
                SCOPES[place % len(SCOPES)],
            )
        )
    return tuple(rows)


def modifiers(root: Path) -> dict[str, object]:
    named = codes()
    used = {
        "M1": ("Synthetic quality section 17(3)", "1.20", named[::2]),
        "M5": ("Synthetic level section 17(5)", "1.075", named[::3]),
        "M6a": ("Synthetic level section 17(5)", "1.1", named[::3]),
        "17.1": ("Synthetic section 17(1)", "1.35", named[1::3]),
        "17.10": ("Synthetic section 17(10)", "1.5", named[1::4]),
        "17.11": ("Synthetic section 17(11)", "1.2", named[1::4]),
    }
    periods = "".join(
        f'<modyfikatory symbol="{symbol}" opis="{text}" status="A">'
        + f'<okres mies_od="7" mies_do="12" wart_wsp="{value}">'
        + "".join(f'<grupy_jgp kod_jgp="{code}"/>' for code in listed)
        + "</okres></modyfikatory>"
        for symbol, (text, value, listed) in used.items()
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?><komunikat typ="CZS-PUB" wersja="1.1" '
        + 'kod_slow="MODTAR" rok="2026" nr-gen="100" data_pub="2026-08-20T08:00:30" '
        + f'data_gen="2026-08-20T08:37:01"><gruper typ_grupera="SZP">{periods}'
        + '<modyfikatory symbol="INACTIVE" opis="Synthetic" status="N"/></gruper></komunikat>'
    ).encode()
    release = parse_modifiers(BytesIO(xml), year=2026, generation=MODIFIER_GENERATION)
    rows = mappings(release)
    overlay = LegalOverlay(
        2026, MODIFIER_GENERATION, "SZP", (CATALOG,), date(2026, 10, 3), ("Synthetic review",),
        tuple(
            LegalMapping(
                row, date(2026, 10 if row[0] == "M6a" else 7, 1), date(2026, 12, 31), "Synthetic"
            )
            for row in rows
        ),
        (
            LegalProvision(
                "manual-17-6a", "Synthetic section 17(6a)", "1.4", (named[0], named[1]),
                date(2026, 10, 1), date(2026, 12, 31), "Synthetic", "Synthetic",
            ),
        ),
    )  # fmt: skip
    content = canonical_json(
        LegalOverlayInput.model_validate_json(json.dumps(asdict(overlay), default=str))
    )
    pin = {
        "release_id": "modtar-synthetic-100",
        "year": 2026,
        "generation": MODIFIER_GENERATION,
        "grouper_type": "SZP",
        "xml": {
            "source_url": "https://slowniki.nfz.gov.pl/WersjeSlownikow/PobierzXml?kodSlownika=MODTAR&nrGen=100",
            "sha256": _archive(root, xml),
            "size_bytes": len(xml),
            "fetched_at": "2026-10-03T10:00:00Z",
        },
        "expected_modifiers": len(used) + 1,
        "expected_periods": len(used),
        "expected_group_mappings": len(rows) - 1,
        "expected_inactive_empty": 1,
        "publisher": "Synthetic source",
        "license": "Synthetic fixture",
        "notices": ["Source mapping, never an approved legal binding"],
    }
    binding = {
        "catalog_release_id": CATALOG,
        "modifier_release_id": "modtar-synthetic-100",
        "overlay": {"sha256": _archive(root, content), "size_bytes": len(content)},
        "reviewed_on": "2026-10-03",
        "knowledge_from": "2026-08-20",
        "reviewer": "Synthetic fixture reviewer",
        "evidence": "Synthetic legal review, not NFZ approval.",
    }
    return {"modifiers": [pin], "modifier_bindings": [binding]}


def _archive(root: Path, content: bytes) -> str:
    digest = hashlib.sha256(content).hexdigest()
    _ = (root / "blobs/sha256" / digest).write_bytes(content)
    return digest


def notice(
    root: Path,
    original: dict[str, object],
    chance: random.Random,
    ranked: Sequence[str],
) -> dict[str, object]:
    """The algorithm notice with a rank for almost every procedure."""
    # Why: the fixture bundle rewrites the first row to its own procedure 100.01.
    rows = [("A01", "Synthetic", 4)] + [
        (code, "Synthetic", chance.choice((0, 1, 2, 2, 3, 3, 3, 4, 4)))
        for code in ranked
        if code != "100.01" and chance.random() < 0.97
    ]
    result = dict(original)
    for name, content in (
        ("ranks", komunikat.companion_bytes(
            ranks=True, rows={"SZP": tuple(rows), "AOS": komunikat.RANK_ROWS["AOS"]})),
        ("specialties", komunikat.companion_bytes(ranks=False, rows=SPECIALTIES)),
    ):  # fmt: skip
        pin = cast(dict[str, object], original[name])
        result[name] = {
            **pin,
            "sha256": _archive(root, content),
            "size_bytes": len(content),
        }
    return result | {
        "expected_ranks": {"SZP": len(rows), "AOS": 1},
        "expected_specialties": {"SZP": len(SPECIALTIES["SZP"]), "AOS": 1, "REH": 1},
    }


def synonyms() -> list[dict[str, object]]:
    """Terms people type, each standing for a wording the bundle's names have."""
    found = (
        ("icd10-pl", "zator tętnicy płucnej", "zatorowość płucna", False),
        ("icd10-pl", "chłoniak typu 1", "zapalenie trzustki typu 1", False),
        ("icd10-pl", "chłoniak typu 2", "zapalenie trzustki typu 2", False),
        ("icd10-pl", "słabe nerki", "niewydolność nerek", True),
        ("icd9-pl", "wycięcie woreczka", "usunięcie pęcherzyka żółciowego", False),
        ("jgp-szp", "tętniak mózgu", "operacja przepukliny", True),
    )
    entries: list[dict[str, object]] = []
    for number, (system, term, wording, whole) in enumerate(found):
        entry: dict[str, object] = {
            "id": f"synthetic-{number}",
            "version": 1,
            "system": system,
            "term": term,
            "source_wording": wording,
            "source_url": "https://example.invalid/synonym",
            "evidence": "Synthetic review",
            "status": "reviewed",
            "reviewer": "Synthetic reviewer",
            "reviewed_on": "2026-10-04",
        }
        if whole:
            entry["whole_query_only"] = True
        if system == "jgp-szp":
            entry["relation"] = "related_procedure"
        entries.append(entry)
    return entries


def act(
    root: Path,
    chance: random.Random,
    titles: Sequence[str],
    procedures: Members,
    diagnoses: Members,
) -> dict[str, object]:
    """One catalog with 200 groups, its attachment 9 and its reviewed modifiers."""
    lines = groups(chance, procedures, diagnoses)
    jgp_acts.DICTIONARY["icd9-pl"].update(c for n in range(300) for c in procedures(n))
    jgp_acts.DICTIONARY["icd10-pl"].update(c for n in range(300) for c in diagnoses(n))
    sheets = {"nfz-1a-74-2026": catalog_rows(chance, titles)}
    sheets["nfz-1ae-74-2026"] = (
        Row(1, "AU01", "5.51.02.0001001", "Choroby na oddziale -AE",
            {"E": 3526, "H": 3526, "I": 19, "J": 559}, {25: 1}),
    )  # fmt: skip
    catalog = stage_catalog(
        root,
        catalog_workbook(sheets),
        sheets=sheets,
        release={
            "baw_document_id": DOCUMENT,
            "document_url": f"https://baw.nfz.gov.pl/NFZ/document/{DOCUMENT}/Synthetic",
        },
    )
    conditions = jgp_acts.conditions_of(
        root,
        jgp_acts.Act(
            "conditions-current", "2026-09-23", "2026-07-01", lines, jgp_acts.WARD
        ),
        catalog=CATALOG,
        document=DOCUMENT,
    )
    return {
        "catalogs": [catalog.model_dump(mode="json")],
        "characteristics": [conditions | {"act_number": "102/2026/DSOZ"}],
        **modifiers(root),
    }
