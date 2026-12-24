"""The origin and shared key of a Cloudflare Worker that reads a source for us.

Some Polish publishers refuse foreign addresses, so the production watcher
reads them through a Worker (#349, #510). No message or `repr` here names the
key, its file or the Worker hostname.
"""

import os
import re
import stat
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import override

from pydantic import AnyHttpUrl, ValidationError

from minos.ingest.watchers.control import JsonValue

PROXY_KEY_HEADER = "x-minos-proxy-key"
_KEY = re.compile(r"[A-Za-z0-9_-]{32,256}")
_KEY_FILE_MAX_BYTES = 512


class WorkerProxyError(ValueError):
    """The proxy configuration is unusable."""


@dataclass(frozen=True, slots=True)
class WorkerProxy:
    origin: str
    key: str

    @override
    def __repr__(self) -> str:
        return "WorkerProxy(<redacted>)"


def _proxy_origin(source: str, value: str) -> str:
    """Accept only a bare HTTPS origin, written in its canonical form."""
    try:
        url = AnyHttpUrl(value)
    except ValidationError:
        raise WorkerProxyError(f"{source} proxy origin is invalid") from None
    origin = f"https://{url.host}" + ("" if url.port == 443 else f":{url.port}")
    if url.scheme != "https" or value not in (origin, origin + "/"):
        raise WorkerProxyError(f"{source} proxy origin is invalid")
    return origin


def load_worker_proxy(source: str, origin: str, key_file: Path) -> WorkerProxy:
    """Validate the Worker origin and read its key from a host secret file."""
    checked = _proxy_origin(source, origin)
    try:
        descriptor = os.open(key_file, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        raise WorkerProxyError(f"{source} proxy key is unreadable") from None
    try:
        status = os.fstat(descriptor)
        if (
            not stat.S_ISREG(status.st_mode)
            or status.st_size > _KEY_FILE_MAX_BYTES
            or status.st_mode & 0o007
        ):
            raise WorkerProxyError(f"{source} proxy key file is unsafe")
        content = os.read(descriptor, _KEY_FILE_MAX_BYTES + 1)
    except OSError:
        raise WorkerProxyError(f"{source} proxy key is unreadable") from None
    finally:
        os.close(descriptor)
    key = content.removesuffix(b"\n")
    if _KEY.fullmatch(key.decode("ascii", errors="replace")) is None:
        raise WorkerProxyError(f"{source} proxy key is invalid")
    return WorkerProxy(checked, key.decode("ascii"))


def worker_evidence(placements: Iterable[str]) -> dict[str, JsonValue]:
    """Say that a Worker fetched the bytes and where it ran, never its host."""
    return {"proxy": "cloudflare_worker", "placements": [*sorted(set(placements))]}
