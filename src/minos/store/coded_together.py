"""Codes that NFZ reports for the same patients, counted per pair (#597).

A diagnosis and a procedure go together as often as providers report them, which
says nothing about what is right. The table is built by
`scripts/build_coded_together.py` and checked here against its pinned digest.
"""

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from typing import Literal

from pydantic import TypeAdapter

from minos.domain.reference import ArtifactError

CODED_TOGETHER_FILE = "coded-together-v1.json"
CODED_TOGETHER_SHA256 = (
    "0f3dd03d4aacf77666a8118b601c975158420587c21f0e6cf01a595f28dc6c9f"
)

type Known = Literal["diagnosis", "procedure"]


@dataclass(frozen=True)
class CountsSource:
    """Where the counts come from; months are `YYYY-MM`, the last one included."""

    publisher: str
    dataset_url: str
    licence: str
    file_url: str
    file_size_bytes: int
    file_sha256: str
    period_from: str
    period_to: str


@dataclass(frozen=True)
class CodedTogether:
    """Each code maps to `code patients code patients ...`, most patients first."""

    source: CountsSource
    diagnosis: Mapping[str, str]
    procedure: Mapping[str, str]

    def beside(self, kind: Known, code: str) -> tuple[tuple[str, int], ...]:
        """Codes of the other kind reported with a known code of `kind`."""
        listed = self.diagnosis if kind == "diagnosis" else self.procedure
        parts = listed.get(code, "").split()
        return tuple(
            (other, int(patients))
            for other, patients in zip(parts[::2], parts[1::2], strict=True)
        )


def decoded(content: bytes) -> CodedTogether:
    return TypeAdapter(CodedTogether).validate_json(content)


@cache
def coded_together() -> CodedTogether:
    content = files("minos.store").joinpath(CODED_TOGETHER_FILE).read_bytes()
    if hashlib.sha256(content).hexdigest() != CODED_TOGETHER_SHA256:
        raise ArtifactError(
            "the table of codes reported together is not the pinned one"
        )
    return decoded(content)
