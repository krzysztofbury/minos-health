"""Replace the public source status projection atomically.

The projection is a derived read model: the watcher rebuilds it from its
control database after each terminal run and on startup, and readers either
see the previous file or the new one, never a partial write.
"""

import json
import os
import stat
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import final
from uuid import uuid4

from minos.domain.source_status import StatusObject, build_status_projection
from minos.ingest.watchers.publication.safety import PublicPublicationError

STATUS_DIRECTORY = "status"
STATUS_FILE = "sources.json"
MAX_STATUS_PROJECTION_BYTES = 64 * 1024
_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

type StatusInputReader = Callable[[], tuple[StatusObject, StatusObject]]


@final
class StatusProjectionWriter:
    def __init__(self, root: Path) -> None:
        self._root = root

    def write(self, content: bytes) -> None:
        if not 1 <= len(content) <= MAX_STATUS_PROJECTION_BYTES:
            raise PublicPublicationError("status projection size is outside bounds")
        try:
            root = os.open(self._root, _DIRECTORY_FLAGS)
            try:
                _require_owned_directory(root)
                directory = _open_or_create_directory(root, STATUS_DIRECTORY)
                try:
                    _replace_file(directory, STATUS_FILE, content)
                finally:
                    os.close(directory)
            finally:
                os.close(root)
        except PublicPublicationError:
            raise
        except OSError:
            raise PublicPublicationError("status projection is unavailable") from None


@final
class StatusProjectionPublisher:
    def __init__(
        self,
        read_input: StatusInputReader,
        writer: StatusProjectionWriter,
        *,
        now_ms: Callable[[], int],
    ) -> None:
        self._read_input = read_input
        self._writer = writer
        self._now_ms = now_ms

    def refresh(self) -> None:
        snapshot, facts = self._read_input()
        projection = build_status_projection(
            snapshot,
            facts,
            generated_at=_timestamp(self._now_ms()),
        )
        self._writer.write(
            json.dumps(
                projection,
                ensure_ascii=True,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("ascii")
        )


def _timestamp(value_ms: int) -> str:
    return (
        (_EPOCH + timedelta(milliseconds=value_ms))
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _require_owned_directory(descriptor: int) -> None:
    status = os.fstat(descriptor)
    if (
        not stat.S_ISDIR(status.st_mode)
        or status.st_uid != os.geteuid()
        or stat.S_IMODE(status.st_mode) & 0o022
    ):
        raise PublicPublicationError("status directory ownership or mode is unsafe")


def _open_or_create_directory(parent: int, name: str) -> int:
    try:
        os.mkdir(name, 0o755, dir_fd=parent)
    except FileExistsError:
        pass
    descriptor = os.open(name, _DIRECTORY_FLAGS, dir_fd=parent)
    try:
        _require_owned_directory(descriptor)
        os.fchmod(descriptor, 0o755)  # nosec B103
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def _replace_file(directory: int, name: str, content: bytes) -> None:
    temporary = f".{name}-{uuid4().hex}"
    descriptor = os.open(
        temporary,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
        0o600,
        dir_fd=directory,
    )
    try:
        try:
            offset = 0
            while offset < len(content):
                written = os.write(descriptor, content[offset:])
                if written < 1:
                    raise PublicPublicationError(
                        "status projection write is incomplete"
                    )
                offset += written
            os.fchmod(descriptor, 0o444)
            os.fsync(descriptor)
            status = os.fstat(descriptor)
            if (
                not stat.S_ISREG(status.st_mode)
                or status.st_uid != os.geteuid()
                or status.st_nlink != 1
                or status.st_size != len(content)
            ):
                raise PublicPublicationError("status projection file is unsafe")
        finally:
            os.close(descriptor)
        os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
    except BaseException:
        try:
            os.unlink(temporary, dir_fd=directory)
        except FileNotFoundError:
            pass
        raise
    os.fsync(directory)
