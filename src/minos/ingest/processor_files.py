"""What every source class of the host processor shares: inputs, work files, hand-over."""

import json
import os
import shutil
import time
from collections.abc import Callable, Generator, Iterable
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol, cast

from pydantic import ValidationError

from minos.domain.reference import ReferenceError
from minos.ingest.archive_build import ArchiveObject, source_files
from minos.ingest.reference_manifest import DatasetManifest

MAX_STATE_BYTES = 64 * 1024

type Failure = Literal[
    "projection",
    "live_bundle",
    "live_schema",
    "policy",
    "fetch",
    "build",
    "state",
    "clock",
]


class ProcessorError(Exception):
    """A processor step failed; nothing is stored and the next run retries."""

    def __init__(self, failure: Failure) -> None:
        super().__init__(failure)
        self.failure: Failure = failure


class BlobReader(Protocol):
    def pin(self, sha256: str, *, max_bytes: int) -> ArchiveObject: ...

    def download(self, objects: list[ArchiveObject], archive: Path) -> None: ...

    def store(self, content: bytes) -> None: ...

    def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class ProcessorPaths:
    """``acceptance_directory`` holds the reviewed cases (criterion 4) and
    ``accepted`` receives an accepted bundle; without them nothing is handed over."""

    public_directory: Path
    live_bundle: Path
    policy_directory: Path
    work: Path
    state: Path
    acceptance_directory: Path | None = None
    accepted: Path | None = None


@contextmanager
def journaled_stage(system: str, name: str) -> Generator[None]:
    """Journal each finished stage of a judgment with its duration (#353).

    The runner kills a run at its cap; the stage after the last line is the one
    it was in. The line names the system and stage only, never a path or input.
    """
    started = time.monotonic()
    yield
    seconds = round(time.monotonic() - started, 1)
    line = {"version": 1, "system": system, "stage": name, "seconds": seconds}
    print(json.dumps(line), flush=True)


def fetch_inputs(
    blobs: Iterable[tuple[str, int]],
    live: DatasetManifest,
    archive: Path,
    reader_factory: Callable[[], BlobReader],
) -> None:
    """Download every live input and the new ``blobs`` (digest and byte bound)."""
    pinned = {blob.sha256: blob.size_bytes for blob in source_files(live)}
    try:
        reader = reader_factory()
        try:
            new = [
                reader.pin(digest, max_bytes=bound)
                for digest, bound in blobs
                if digest not in pinned
            ]
            objects = [
                ArchiveObject(sha256=digest, size_bytes=size)
                for digest, size in pinned.items()
            ]
            reader.download([*objects, *new], archive)
        finally:
            reader.close()
    except ReferenceError, ValidationError, OSError:
        raise ProcessorError("fetch") from None


def hand_over(
    accepted: Path, bundle: Path, database: str, request: dict[str, object]
) -> None:
    """Give the host runner one accepted bundle; a newer one replaces an older."""
    clear(accepted)
    os.rename(bundle, accepted / database)
    content = {"version": 1, **request, "database_sha256": database}
    write_private(accepted / "request.json", json.dumps(content).encode())


def accepted_database(accepted: Path) -> str | None:
    """The database the waiting request names; empty when it cannot be read."""
    try:
        content = read_bounded(accepted / "request.json", 16 * 1024)
        request = cast(object, json.loads(content))
    except FileNotFoundError:
        return None
    except ValueError, OSError:
        return ""
    match request:
        case {"database_sha256": str(database)}:
            return database
        case _:
            return ""


def write_private(path: Path, content: bytes) -> None:
    temporary = path.with_name(f".{path.name}.partial")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as target:
        _ = target.write(content)
        target.flush()
        os.fsync(target.fileno())
    os.replace(temporary, path)


def read_bounded(path: Path, limit: int) -> bytes:
    with path.open("rb") as source:
        content = source.read(limit + 1)
    if len(content) > limit:
        raise OSError("file exceeds its byte bound")
    return content


def clear(work: Path) -> None:
    """Empty the processor's own work directory, keeping the mount point."""
    try:
        for child in work.iterdir():
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()
    except OSError:
        raise ProcessorError("build") from None
