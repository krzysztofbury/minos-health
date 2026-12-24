"""The two calls the Android app makes into Python."""

from pathlib import Path

from minos_mobile.engine import Engine


def open_engine(bundle: str) -> Engine:
    return Engine(Path(bundle))
