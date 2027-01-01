"""Write the table of codes that NFZ reports for the same patients (#597).

Download the file named in `SOURCE` and run from the repository root:

    uv run python -m scripts.build_coded_together --archive pairs.zip

The archive is checked against its pin and read as a stream: the unpacked file has
more than 6 GB and is never written. For a newer file change `SOURCE`, run this
again and put the printed digest in `src/minos/store/coded_together.py`. The same
archive always gives the same bytes.
"""

import argparse
import csv
import hashlib
import io
import json
import re
import zipfile
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import asdict
from pathlib import Path
from typing import final

from minos.store.coded_together import CODED_TOGETHER_FILE, CountsSource

SOURCE = CountsSource(
    publisher="Narodowy Fundusz Zdrowia",
    dataset_url="https://dane.gov.pl/pl/dataset/4896",
    licence="CC0 1.0",
    file_url="https://api.dane.gov.pl/media/resources/20261228/Zestawienie_2_l_pacj_ICD10_ICD9_2025kwIV_2026kwI_III.zip",
    file_size_bytes=355_206_641,
    file_sha256="0b30f2d0417639dddcfc1c5a999c75280bbe9a4f247043131a223a8bb9e3e47a",
    period_from="2025-10",
    period_to="2026-09",
)
OUTPUT = Path("src/minos/store") / CODED_TOGETHER_FILE
COLUMNS: tuple[str, ...] = (
    "OW",
    "KOD_SWIADCZENIODAWCY",
    "NAZWA_SWIADCZENIODAWCY",
    "ADRES_SWIADCZENIODAWCY",
    "ROZPOZNANIE_WG_ICD10",
    "KOD_PROCEDURY",
    "NAZWA_PROCEDURY",
    "LICZBA_PACJENTOW",
)
# Why: NFZ hides counts under five, so a sum says "at least".
HIDDEN = "<5"
# Why: later chapters are tests, images, consultations and anaesthesia, which lead every diagnosis.
LAST_CHAPTER = 86
# Why: at 20 times the average share cannulas and monitoring lose the first places, while the pairs that group conditions also name stay (decision record of #597).
TYPICAL_TIMES = 20
KEPT = 12
# Why: a line of the table is split at spaces, so a blank or spaced value would fail a question instead of the build.
DIAGNOSIS_CODE = re.compile(r"[A-Z][0-9]{2}(\.[0-9]{1,2})?")
# Why: beside ICD-9 numbers the file holds letter codes such as Q, AA, O35 and V101.
PROCEDURE_CODE = re.compile(r"[0-9]{2,3}(\.[0-9]{1,5})?|[A-Z]{1,2}[0-9]{0,3}")

type Pairs = Mapping[tuple[str, str], int]


def add_up(rows: Iterable[list[str]]) -> Pairs:
    """Patients of each diagnosis and procedure over all providers."""
    lines = iter(rows)
    if tuple(next(lines, ())) != COLUMNS:
        raise ValueError("the file has other columns")
    pairs: Counter[tuple[str, str]] = Counter()
    diagnoses: set[str] = set()
    procedures: set[str] = set()
    for line in lines:
        if len(line) != len(COLUMNS):
            raise ValueError("a row has another number of columns")
        diagnoses.add(line[4])
        procedures.add(line[5])
        patients = line[7]
        if patients == HIDDEN:
            continue
        if re.fullmatch(r"[0-9]+", patients) is None:
            raise ValueError("a row has no number of patients")
        pairs[line[4], line[5]] += int(patients)
    for codes, shape in ((diagnoses, DIAGNOSIS_CODE), (procedures, PROCEDURE_CODE)):
        for code in codes:
            if shape.fullmatch(code) is None:
                raise ValueError(f"not a code: {code!r}")
    return pairs


def _operation(code: str) -> bool:
    chapter = re.fullmatch(r"([0-9]{2})\.[0-9]+", code)
    return chapter is not None and int(chapter[1]) <= LAST_CHAPTER


def _first(found: Mapping[str, int]) -> str:
    """A category gives way to its subcodes, which are what a report carries."""
    categories = {code[:end] for code in found for end in range(1, len(code))}
    ranked = sorted(
        (code for code in found if code not in categories),
        key=lambda code: (-found[code], code),
    )
    return " ".join(f"{code} {found[code]}" for code in ranked[:KEPT])


def reduced(pairs: Pairs) -> dict[str, dict[str, str]]:
    """The first codes of each direction, a diagnosis with typical procedures only."""
    of_diagnosis: Counter[str] = Counter()
    of_procedure: Counter[str] = Counter()
    for (diagnosis, procedure), patients in pairs.items():
        of_diagnosis[diagnosis] += patients
        of_procedure[procedure] += patients
    everyone = of_diagnosis.total()
    diagnoses: defaultdict[str, dict[str, int]] = defaultdict(dict)
    procedures: defaultdict[str, dict[str, int]] = defaultdict(dict)
    for (diagnosis, procedure), patients in pairs.items():
        if not _operation(procedure):
            continue
        procedures[procedure][diagnosis] = patients
        average = of_diagnosis[diagnosis] * of_procedure[procedure]
        if patients * everyone >= TYPICAL_TIMES * average:
            diagnoses[diagnosis][procedure] = patients
    return {
        "diagnosis": {code: _first(diagnoses[code]) for code in sorted(diagnoses)},
        "procedure": {code: _first(procedures[code]) for code in sorted(procedures)},
    }


def archive_rows(archive: Path, source: CountsSource) -> Iterator[list[str]]:
    with archive.open("rb") as content:
        digest = hashlib.file_digest(content, "sha256").hexdigest()
        if (content.tell(), digest) != (source.file_size_bytes, source.file_sha256):
            raise ValueError("the archive is not the pinned one")
        with zipfile.ZipFile(content) as packed:
            (only,) = packed.infolist()
            with packed.open(only) as raw:
                text = io.TextIOWrapper(raw, encoding="utf-8-sig", newline="")
                yield from csv.reader(text, delimiter=";", strict=True)


def written(source: CountsSource, pairs: Pairs) -> bytes:
    table = {"source": asdict(source), **reduced(pairs)}
    return (json.dumps(table, ensure_ascii=False, indent=0) + "\n").encode()


@final
class Arguments(argparse.Namespace):
    archive: Path = Path()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("--archive", type=Path, required=True)
    arguments = parser.parse_args(namespace=Arguments())
    content = written(SOURCE, add_up(archive_rows(arguments.archive, SOURCE)))
    _ = OUTPUT.write_bytes(content)
    print(len(content), hashlib.sha256(content).hexdigest())


if __name__ == "__main__":
    main()
