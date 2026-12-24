"""The footer line naming the data a page was answered from, linked to /zrodla.

The layout holds DATA_VERSIONS, which names no version and so can never be stale. The
API fills it on every page it answers; /site.js fills it on the static pages.
"""

from typing import Final, cast

from fastapi import FastAPI

from minos.domain.jgp_ruleset import TimeZoneUnavailable, today_in_poland
from minos.http.jgp_condition_pages import NBSP
from minos.http.pages import (
    DATA_VERSIONS,
    _e,  # pyright: ignore[reportPrivateUsage]
    display_date,
)
from minos.http.reference import ReferencePool
from minos.ingest.reference_manifest import DatasetManifest

SYSTEMS: Final = (("icd10-pl", "ICD-10"), ("icd9-pl", "ICD-9"), ("icd11-pl", "ICD-11"))


def data_versions(dataset: DatasetManifest) -> str | None:
    """Markup naming the versions in force, or None when the Polish day is unknown."""
    try:
        today = today_in_poland()
    except TimeZoneUnavailable:
        return None
    parts = [
        f"{name}{NBSP}{_e(release.source_version)}"
        for system, name in SYSTEMS
        if (release := dataset.release_in_force(system, today)) is not None
    ]
    known = dataset.characteristics_knowledge_as_of
    if known is not None:
        parts.append(f"JGP według zarządzeń NFZ sprawdzonych do {display_date(known)}")
    return ", ".join(parts) or None


def with_data_versions(app: FastAPI, page: str) -> str:
    pool = cast(ReferencePool | None, getattr(app.state, "pool", None))
    line = data_versions(pool.manifest.dataset) if pool is not None else None
    if line is None:
        return page
    return page.replace(
        DATA_VERSIONS,
        f'<a id="data-versions" href="/zrodla">Wersje danych: {line}</a>',
    )
