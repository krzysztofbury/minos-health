"""NFZ monthly figures and the WHO ICD-11 map as schema 14 keeps them (#497).

A figure names its report, hospital level and section by number, and a map row
names its two codes with their titles by number, so no text is stored again.
"""

import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from typing import cast

from minos.domain.reference import ArtifactError
from minos.store.record_staging import run_statements, staged
from minos.store.reference_build import reference_sql

_STATISTICS = ("jgp_statistics_report", "jgp_group_statistic", "jgp_section_statistic")
_MAPS = ("icd11_map_row",)


@contextmanager
def sharing_statistics(connection: sqlite3.Connection) -> Generator[None]:
    with staged(connection, _STATISTICS, "the monthly reports"):
        yield
        run_statements(connection, "queries/share_statistics.sql")


@contextmanager
def sharing_maps(connection: sqlite3.Connection) -> Generator[None]:
    with staged(connection, _MAPS, "the ICD-11 map"):
        yield
        run_statements(connection, "queries/share_maps.sql")


def validate_figure_records(connection: sqlite3.Connection) -> None:
    """No stored row of the figures or the map is left unnamed or stored twice."""
    fault = cast(
        tuple[str] | None,
        connection.execute(
            reference_sql("queries/figure_record_faults.sql").rstrip().rstrip(";")
        ).fetchone(),
    )
    if fault is not None:
        raise ArtifactError(f"shared records are inconsistent: {fault[0]}")
