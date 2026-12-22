"""Fixed-size verified connection pool for concurrent, read-only HTTP lookup."""

import json
import logging
import sqlite3
import time
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from threading import Condition
from typing import NamedTuple, final

from minos.domain.morphology import PolishMorphology
from minos.domain.reference import ArtifactError
from minos.store.artifact import DATABASE_NAME, ArtifactManifest
from minos.store.bundle_cache import BundleCache
from minos.store.comparison_snapshot import build_comparison_cache
from minos.store.jgp_comparison import catalog_versions
from minos.store.jgp_search import GroupIndex, build_group_index
from minos.store.name_search import offered_wards, prepare
from minos.store.query_budget import DEFAULT_SECONDS, query_budget
from minos.store.reference import conditions_check, open_reference_bundle

LOGGER = logging.getLogger("minos.http.comparison")
# With the four leases this equals the 24 requests the API admits. /readyz, MCP
# tree lookups and start-up warm-up use the pool outside that count, so a
# saturated pool can still refuse. Measured in docs/validation/api-load.md.
MAX_WAITERS = 20
# Why: a request may take its read deadline plus this wait, 2.9 s of the 3 s the edge allows.
LEASE_WAIT_SECONDS = 0.5
# Why: agents open a dozen pages at once, and a lease that frees after 0.6 s still answers in time (#467).
MAX_LEASE_WAIT_SECONDS = 1.5
_NO_OPERATION_LIMIT = 1_000_000_000_000


class CapacityError(Exception):
    """The fixed HTTP worker budget is already in use."""


class Lease(NamedTuple):
    connection: sqlite3.Connection
    analyzer: PolishMorphology
    # Shared by every lease of this pool, which owns exactly one bundle.
    cache: BundleCache


@final
class ReferencePool:
    def __init__(self, bundle: Path, *, capacity: int = 4) -> None:
        if not 1 <= capacity <= 4:
            raise ValueError("invalid reference worker capacity")
        self._stack = ExitStack()
        self._lock = Condition()
        self._waiting = 0
        self._closed = False
        self._database = bundle / DATABASE_NAME
        self._leases: list[Lease] = []
        self.manifest: ArtifactManifest
        cache = BundleCache()
        try:
            for _ in range(capacity):
                connection, manifest = self._stack.enter_context(
                    open_reference_bundle(bundle, check_same_thread=False)
                )
                # Load each verified native dictionary before readiness. Cold
                # loading exceeded the host's request budget; one analyzer per
                # exclusive lease keeps concurrent requests independent.
                self._leases.append(Lease(connection, PolishMorphology(), cache))
                self.manifest = manifest
            self.conditions_check = conditions_check(self.manifest)
            self.group_index: GroupIndex = {}
            if self.manifest.dataset.catalogs:
                self.group_index = build_group_index(
                    self._leases[0].connection, self._leases[0].analyzer
                )
            # Why: name indexes take seconds to build; a request must never pay that.
            began = time.monotonic()
            prepare(self._leases[0].connection, cache, self._leases[0].analyzer)
            self.offered_wards = offered_wards(
                self._leases[0].connection, cache, self._leases[0].analyzer
            )
            LOGGER.info(
                json.dumps(
                    {
                        "event": "name_index_preload",
                        "status": "completed",
                        "duration_ms": round((time.monotonic() - began) * 1000),
                    }
                )
            )
            # The cache is complete before readiness. It belongs to this verified
            # pool, never a module-global release-key cache shared across bundles.
            began = time.monotonic()
            versions = (
                catalog_versions(self._leases[0].connection)
                if self.manifest.dataset.catalogs
                else ()
            )
            self.comparisons = build_comparison_cache(
                self._leases[0].connection, tuple(item.release for item in versions)
            )
            LOGGER.info(
                json.dumps(
                    {
                        "event": "comparison_preload",
                        "status": "completed",
                        "releases": len(self.comparisons.releases),
                        "charged_bytes": self.comparisons.charged_bytes,
                        "duration_ms": round((time.monotonic() - began) * 1000),
                    }
                )
            )
            self._identity = self._file_identity()
        except BaseException:
            self._stack.close()
            raise

    def _file_identity(self) -> tuple[int, int, int, int]:
        value = self._database.stat(follow_symlinks=False)
        return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns

    @contextmanager
    def borrow(self, *, seconds: float | None = DEFAULT_SECONDS) -> Generator[Lease]:
        """One lease under one deadline for the whole request.

        A page runs about twenty budgeted stages, so without this a stalled disk
        holds a lease long after the edge gave up. Only the deadline applies here:
        the stages keep their operation limits. Warm-up and the Gruper keep their
        own longer budgets and pass None.

        A deadline also buys a longer wait for a lease: what the wait takes beyond
        LEASE_WAIT_SECONDS comes off the deadline, so the total stays the same.
        """
        # Checksums are verified at startup. Runtime artifacts must be mounted
        # read-only; identity changes still fail closed before each lookup.
        if self._file_identity() != self._identity:
            raise ArtifactError("reference artifact changed after startup")
        began = time.monotonic()
        patience = LEASE_WAIT_SECONDS if seconds is None else MAX_LEASE_WAIT_SECONDS
        with self._lock:
            if not self._leases:
                if self._waiting >= MAX_WAITERS:
                    raise CapacityError
                self._waiting += 1
                try:
                    if not self._lock.wait_for(
                        lambda: bool(self._leases) or self._closed,
                        timeout=patience,
                    ):
                        raise CapacityError
                finally:
                    self._waiting -= 1
            if self._closed:
                raise CapacityError
            lease = self._leases.pop()
        try:
            if seconds is None:
                yield lease
            else:
                overdue = max(0.0, time.monotonic() - began - LEASE_WAIT_SECONDS)
                with query_budget(
                    lease.connection,
                    seconds=seconds - overdue,
                    operations=_NO_OPERATION_LIMIT,
                ):
                    yield lease
        finally:
            with self._lock:
                self._leases.append(lease)
                self._lock.notify()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._lock.notify_all()
        self._stack.close()
