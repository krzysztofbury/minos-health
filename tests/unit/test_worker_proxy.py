from pathlib import Path

import pytest

from minos.ingest.watchers.worker_proxy import WorkerProxyError, load_worker_proxy

WORKER = "https://rsk.worker.test"
KEY = "k" * 43


def _key_file(tmp_path: Path, content: bytes, mode: int = 0o440) -> Path:
    path = tmp_path / "proxy-key"
    _ = path.write_bytes(content)
    path.chmod(mode)
    return path


def test_the_proxy_key_comes_from_a_private_file(tmp_path: Path) -> None:
    proxy = load_worker_proxy(
        "RSK", WORKER + "/", _key_file(tmp_path, KEY.encode() + b"\n")
    )
    assert (proxy.origin, proxy.key) == (WORKER, KEY)
    assert WORKER not in repr(proxy)
    assert KEY not in repr(proxy)


@pytest.mark.parametrize(
    "origin",
    [
        "http://rsk.worker.test",
        "https://rsk.worker.test/1.4",
        "https://rsk.worker.test/?a=1",
        "https://user:pass@rsk.worker.test",
        "https://rsk.worker.test#x",
        "rsk.worker.test",
    ],
)
def test_a_proxy_origin_is_a_bare_https_origin(tmp_path: Path, origin: str) -> None:
    with pytest.raises(WorkerProxyError) as raised:
        _ = load_worker_proxy("RSK", origin, _key_file(tmp_path, KEY.encode()))
    assert "worker.test" not in str(raised.value)


@pytest.mark.parametrize(
    ("content", "mode"),
    [
        (b"short", 0o440),
        (b"k" * 40 + b" ", 0o440),
        (b"k" * 40 + b"\n\n", 0o440),
        (b"k" * 600, 0o440),
        (KEY.encode(), 0o444),
        (b"", 0o440),
    ],
    ids=["short", "space", "two newlines", "oversize", "world readable", "empty"],
)
def test_an_unsafe_or_malformed_key_file_is_refused(
    tmp_path: Path, content: bytes, mode: int
) -> None:
    path = _key_file(tmp_path, content, mode)
    with pytest.raises(WorkerProxyError) as raised:
        _ = load_worker_proxy("RSK", WORKER, path)
    message = str(raised.value)
    assert str(tmp_path) not in message
    assert "worker.test" not in message


def test_a_missing_or_linked_key_file_is_refused(tmp_path: Path) -> None:
    target = _key_file(tmp_path, KEY.encode())
    link = tmp_path / "link"
    link.symlink_to(target)
    for path in (tmp_path / "missing", link):
        with pytest.raises(WorkerProxyError):
            _ = load_worker_proxy("RSK", WORKER, path)
