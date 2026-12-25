"""Successive synthetic acts, each changing some groups, lists and catalog rows."""

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Literal, NamedTuple, cast

from minos.grouper.szp_2026 import ALGORITHM_SHA256
from minos.ingest.jgp_condition_phrases import interpret_sheet
from minos.ingest.jgp_conditions import (
    _extract,  # pyright: ignore[reportPrivateUsage]
    condition_counts,
)
from minos.ingest.reference_artifact import build_reference_artifact
from minos.ingest.reference_manifest import DatasetManifest
from minos.store.jgp_conditions_build import source_codes
from tests.fixtures.grouping_interface import (
    stage_product_catalogs,
    trust_constructed_notice,
)
from tests.fixtures.jgp_catalog import Row, catalog_workbook, stage_catalog
from tests.fixtures.jgp_conditions import manifest as conditions
from tests.fixtures.jgp_conditions import workbook
from tests.integration.test_jgp_statistics_reference import (
    _dataset,  # pyright: ignore[reportPrivateUsage]
)

type Lines = tuple[tuple[str, str, str], ...]


class Act(NamedTuple):
    name: str
    published_on: str
    valid_from: str
    groups: Lines
    ward_groups: Lines = ()
    points: int = 100


DICTIONARY = {
    "icd9-pl": {"00.00001"},
    "icd10-pl": {"E11", "E11.0", "E11.2", "M00", "U99.9"},
}


def group(code: str, *, text: str = "", **lists: Sequence[str]) -> Lines:
    """A group that asks for a procedure and a principal diagnosis of its lists."""
    wanted = {
        "icd9": f"procedury z listy procedur {code}",
        "icd10": f"rozpoznania zasadniczego z listy rozpoznań {code}",
    }
    clause = "wymagane wskazanie " + " oraz ".join(wanted[name] for name in lists)
    lines = [(code[0], code, f"{code} Synthetic group"), (code[0], code, clause)]
    if text:
        lines.append((code[0], code, text))
    for name, codes in lists.items():
        lines.append((code[0], code, name.upper().replace("ICD", "ICD-")))
        lines += [(code[0], code, f"{member} Synthetic") for member in codes]
    return tuple(lines)


# Why: this clause names codes that no list holds, so only selectors cite them.
EXEMPT: Lines = (
    ("D", "D52", "D52 Synthetic group with exempt codes"),
    (
        "D",
        "D52",
        "wymagane wskazanie rozpoznania współistniejącego z listy rozpoznań D52 (przy czym rozpoznanie zasadnicze J80, J95 z rozwinięciami oraz R09.2 nie wymagają podawania rozpoznania współistniejącego z listy D52)",
    ),
    ("D", "D52", "ICD-10"),
    ("D", "D52", "E11.0 Synthetic"),
)
A01 = group("A01", icd9=("00.00001", "100.01"), icd10=("G60.4", "G60.4", "E11.0"))
GENERAL: Lines = (
    ("", "Lista Ogólna", "Lista Ogólna"),
    ("", "Lista Ogólna", "ICD-10"),
    ("", "Lista Ogólna", "E11.0 Synthetic general list member"),
)
WARD: Lines = (
    ("A", "AU01", "AU01 Synthetic AE group"),
    ("A", "AU01", "wymagane wskazanie rozpoznania zasadniczego z Listy Ogólnej"),
    ("", "Lista Ogólna", "Lista Ogólna"),
    ("", "Lista Ogólna", "ICD-10"),
    ("", "Lista Ogólna", "G60.4 AE-only general list member"),
)
# Why: the first two acts have the dates of the plan's example, code A37.0 in DL01.
ACTS = (
    Act(
        "act-46",
        "2026-04-30",
        "2026-05-01",
        (
            *A01,
            *EXEMPT,
            *group("DL01", icd9=("100.01",), icd10=("E11.2", "M00*")),
            *group("N09", icd10=("U99.9",)),
            *GENERAL,
        ),
    ),
    Act(
        "act-74",
        "2026-07-23",
        "2026-07-01",
        (
            *A01,
            *group("B02", icd9=("00.00001", "00.36"), icd10=("E11.0",)),
            *EXEMPT,
            *group("DL01", icd9=("100.01",), icd10=("A37.0", "M00*")),
            *GENERAL,
        ),
        WARD,
        points=200,
    ),
    Act(
        "act-102",
        "2026-09-23",
        "2026-07-01",
        (
            *group(
                "A01",
                text="Unreviewed allocation requirement",
                icd9=("00.00001", "100.01"),
                icd10=("G60.4", "G60.4", "E11.0"),
            ),
            *group("B02", icd9=("00.00001", "00.36"), icd10=("E11.0",)),
            *EXEMPT,
            *group("DL01", icd9=("100.01",), icd10=("A37.0", "E11.2", "M00**")),
            *GENERAL,
        ),
        (*WARD, ("", "Lista Ogólna", "E11.2 Later member")),
        points=300,
    ),
)


def _counts(
    lines: Lines, catalog: Literal["1a", "1ae"], *, original: bool
) -> dict[str, object]:
    """What a reviewer would have counted in the sheet."""
    name = "Charakterystyka" if original else f"Charakterystyka {catalog}"
    first = 3 if original else 4
    empty: list[tuple[str | None, ...]] = [(None, None, None)] * (first - 1)
    rows = [*empty, *((section or None, *rest) for section, *rest in lines)]
    sheet = interpret_sheet(_extract(rows, first, catalog, name))
    unmatched = [
        code for system, code in source_codes(sheet) if code not in DICTIONARY[system]
    ]
    return {**condition_counts(sheet), "unmatched_codes": len(unmatched)}


def conditions_of(
    root: Path,
    act: Act,
    *,
    catalog: str,
    document: int,
    supersedes: str | None = None,
) -> dict[str, object]:
    original = not act.ward_groups
    content = workbook(original=original, rows=(act.groups, act.ward_groups))
    pinned = conditions(content, original=original).model_dump(mode="json")
    _ = (root / "blobs/sha256" / hashlib.sha256(content).hexdigest()).write_bytes(
        content
    )
    sheets = {"1a": _counts(act.groups, "1a", original=original)}
    if not original:
        sheets["1ae"] = _counts(act.ward_groups, "1ae", original=False)
    return {
        **pinned,
        "release_id": act.name,
        "baw_document_id": document,
        "catalog_release_id": catalog,
        "act_number": f"{act.name.removeprefix('act-')}/2026/DSOZ",
        "valid_from": act.valid_from,
        "valid_to": None,
        "published_on": act.published_on,
        "supersedes": supersedes,
        "sheets": sheets,
    }


def _catalog(
    root: Path, act: Act, number: int, supersedes: str | None
) -> dict[str, object]:
    rows = tuple(
        Row(
            place,
            code,
            f"5.51.01.{place:07d}",
            f"{code} catalog name {act.points if code == 'A01' else ''}",
            {"E": act.points + place, "H": 21} if place % 2 else {"G": 40},
            {15: 1, 50: 3} if place % 3 else {9: 2},
        )
        for place, code in enumerate(
            dict.fromkeys(
                context
                for _, context, text in act.groups
                if text.startswith(context + " Synthetic")
            ),
            1,
        )
    )
    ward = Row(1, "AU01", "5.51.02.0001001", "Ward group", {"E": act.points}, {25: 1})
    sheets = {"nfz-1a-74-2026": rows, "nfz-1ae-74-2026": (ward,)}
    if not act.ward_groups:
        sheets = {"nfz-1a-46-2026": rows}
    return stage_catalog(
        root,
        catalog_workbook(sheets),
        sheets=sheets,
        release={
            "release_id": f"catalog-{act.name}",
            "act_number": f"{act.name.removeprefix('act-')}/2026/DSOZ",
            "baw_document_id": 44000 + number,
            "document_url": f"https://baw.nfz.gov.pl/NFZ/document/{44000 + number}/Synthetic",
            "act_date": act.published_on,
            "entry_into_force": act.published_on,
            "published_on": act.published_on,
            "service_from": act.valid_from,
            "supersedes": supersedes and f"catalog-{supersedes}",
        },
    ).model_dump(mode="json")


def acts_dataset(root: Path, acts: Sequence[Act] = ACTS) -> dict[str, object]:
    """The full synthetic dataset with these acts, each superseding the last."""
    value = cast(dict[str, object], json.loads(_dataset(root)))
    names = [None, *(act.name for act in acts)]
    numbered = list(zip(acts, names, strict=False))
    return value | {
        "characteristics": [
            conditions_of(
                root,
                act,
                catalog=f"catalog-{act.name}",
                document=44000 + number,
                supersedes=previous,
            )
            for number, (act, previous) in enumerate(numbered, 1)
        ],
        "characteristics_knowledge_as_of": "2026-12-20",
        "catalogs": [
            _catalog(root, act, number, previous)
            for number, (act, previous) in enumerate(numbered, 1)
        ],
        "catalog_knowledge_as_of": "2026-12-20",
        "product_catalogs": [
            {
                **product,
                "release_id": f"products-{act.name}",
                "catalog_release_id": f"catalog-{act.name}",
            }
            for number, act in enumerate(acts, 1)
            for product in stage_product_catalogs(root, 44000 + number)
        ],
    }


def only_act(dataset: dict[str, object], name: str) -> dict[str, object]:
    """The same dataset with one of its acts, which then supersedes nothing."""
    acts: dict[str, object] = {}
    for kind, field in {
        "characteristics": "release_id",
        "catalogs": "release_id",
        "product_catalogs": "catalog_release_id",
    }.items():
        wanted = name if kind == "characteristics" else f"catalog-{name}"
        [entry] = [
            item
            for item in cast(list[dict[str, object]], dataset[kind])
            if item[field] == wanted
        ]
        acts[kind] = [{**entry, "supersedes": None} if "supersedes" in entry else entry]
    return dataset | acts


def build_acts(root: Path, dataset: dict[str, object], name: str = "acts") -> Path:
    bundle = root / name
    manifest = DatasetManifest.model_validate_json(json.dumps(dataset))
    _ = build_reference_artifact(manifest, root, bundle)
    trust_constructed_notice(bundle, ALGORITHM_SHA256)
    return bundle
