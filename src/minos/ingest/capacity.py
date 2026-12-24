"""How close the live bundle is to a limit that would stop its updates (#497).

The bundle keeps every release, so it only grows. The owner hears of a limit
while there is still room to act, not when a candidate no longer builds.
"""

from collections.abc import Sized
from typing import ClassVar, Literal, cast, override

from pydantic import BaseModel, ConfigDict

from minos.ingest.reference_manifest import DatasetManifest
from minos.store.artifact import MAX_DATABASE_BYTES, ArtifactManifest

type Resource = Literal["size", "sources", "catalogs"]

SIZE_WARNING_PERCENT = 70
_MIB = 1024 * 1024
# Why: an ICD-9 update adds the CZS release and its workbook, a JGP act one catalog.
_NEXT_UPDATE: tuple[tuple[Literal["sources", "catalogs"], int], ...] = (
    ("sources", 2),
    ("catalogs", 1),
)


class CapacityWarning(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)
    resource: Resource
    used: int
    limit: int

    @override
    def __str__(self) -> str:
        unit = " MiB" if self.resource == "size" else ""
        return f"{self.resource} {self.used} of {self.limit}{unit}"


def capacity_warnings(bundle: ArtifactManifest) -> tuple[CapacityWarning, ...]:
    """The size from 70% of its limit, and each count the next update exceeds."""
    warnings: list[CapacityWarning] = []
    if bundle.database_size_bytes * 100 >= MAX_DATABASE_BYTES * SIZE_WARNING_PERCENT:
        # Why: rounded up, so the shown size never reads as below the threshold.
        used = -(-bundle.database_size_bytes // _MIB)
        warnings.append(
            CapacityWarning(
                resource="size", used=used, limit=MAX_DATABASE_BYTES // _MIB
            )
        )
    for resource, added in _NEXT_UPDATE:
        held = cast(Sized, getattr(bundle.dataset, resource))
        used, limit = len(held), _bound(resource)
        if used + added > limit:
            warnings.append(CapacityWarning(resource=resource, used=used, limit=limit))
    return tuple(warnings)


def _bound(field: str) -> int:
    """The manifest model's own limit, so the warning cannot drift from it."""
    metadata = cast(list[object], DatasetManifest.model_fields[field].metadata)
    [bound] = [
        cast(int, getattr(item, "max_length"))  # noqa: B009
        for item in metadata
        if hasattr(item, "max_length")
    ]
    return bound
