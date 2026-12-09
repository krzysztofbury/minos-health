from __future__ import annotations

import ast
import importlib.util
from dataclasses import dataclass
from pathlib import Path

import pytest

SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "minos"

FORBIDDEN_TRANSPORT_AND_CLOUD: frozenset[str] = frozenset(
    {
        "apscheduler",
        "boto3",
        "botocore",
        "fastapi",
        "http",
        "httpx",
        "httpx2",
        "mcp",
        "socket",
        "ssl",
        "starlette",
        "urllib",
        "uvicorn",
    }
)

FORBIDDEN_INFRA_IN_DOMAIN: frozenset[str] = FORBIDDEN_TRANSPORT_AND_CLOUD | frozenset(
    {
        "backoff",
        "csv",
        "defusedxml",
        "io",
        "json",
        "loguru",
        "openpyxl",
        "os",
        "pathlib",
        "pickle",
        "pydantic",
        "pydantic_settings",
        "rapidfuzz",
        "shutil",
        "sqlite3",
        "subprocess",
        "tempfile",
        "xml",
        "yaml",
    }
)

FORBIDDEN_MINOS_PACKAGES: dict[str, frozenset[str]] = {
    "store": frozenset({"cli", "grouper", "http"}),
    "grouper": frozenset({"cli", "http"}),
}

FORBIDDEN_EXTERNAL_MODULES: dict[str, frozenset[str]] = {
    "domain": FORBIDDEN_INFRA_IN_DOMAIN,
    "store": FORBIDDEN_TRANSPORT_AND_CLOUD,
    "grouper": FORBIDDEN_TRANSPORT_AND_CLOUD,
}


@dataclass(frozen=True)
class BoundaryViolation:
    source: str
    lineno: int
    imported: str
    reason: str


def _containing_package(file_path: Path, src_root: Path) -> str:
    parts = list(file_path.relative_to(src_root).parent.parts)
    return ".".join(["minos", *parts])


def _resolve_relative(containing_package: str, level: int, module: str | None) -> str:
    dots = "." * level
    target = f"{dots}{module}" if module else dots
    try:
        return importlib.util.resolve_name(target, containing_package)
    except ImportError, ValueError:
        return module or ""


def collect_imports(source: str, containing_package: str) -> list[tuple[int, str]]:
    tree = ast.parse(source)
    imports: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append((node.lineno, alias.name))
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                base = _resolve_relative(containing_package, node.level, node.module)
                if node.module:
                    imports.append((node.lineno, base))
                else:
                    for alias in node.names:
                        if alias.name == "*":
                            continue
                        target = f"{base}.{alias.name}" if base else alias.name
                        imports.append((node.lineno, target))
            elif node.module == "minos":
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    imports.append((node.lineno, f"minos.{alias.name}"))
            elif node.module:
                imports.append((node.lineno, node.module))
    return imports


def _is_forbidden_minos_subpkg(package: str, subpkg: str) -> bool:
    if not subpkg:
        return False
    if package == "domain":
        return subpkg != "domain"
    return subpkg in FORBIDDEN_MINOS_PACKAGES[package]


def find_boundary_violations(
    source: str,
    *,
    package: str,
    containing_package: str,
    source_label: str,
) -> list[BoundaryViolation]:
    if package not in FORBIDDEN_EXTERNAL_MODULES:
        raise ValueError(f"unknown architecture boundary package: {package}")
    forbidden_external = FORBIDDEN_EXTERNAL_MODULES[package]
    violations: list[BoundaryViolation] = []
    for lineno, imported in collect_imports(source, containing_package):
        top = imported.split(".", maxsplit=1)[0]
        if top == "minos":
            parts = imported.split(".")
            subpkg = parts[1] if len(parts) > 1 else ""
            if _is_forbidden_minos_subpkg(package, subpkg):
                violations.append(
                    BoundaryViolation(
                        source=source_label,
                        lineno=lineno,
                        imported=imported,
                        reason=f"minos.{package} must not import minos.{subpkg}",
                    )
                )
        elif top in forbidden_external:
            violations.append(
                BoundaryViolation(
                    source=source_label,
                    lineno=lineno,
                    imported=imported,
                    reason=f"minos.{package} must not import {top}",
                )
            )
    return violations


def scan_package(package: str, src_root: Path = SRC_ROOT) -> list[BoundaryViolation]:
    if package not in FORBIDDEN_EXTERNAL_MODULES:
        raise ValueError(f"unknown architecture boundary package: {package}")
    package_dir = src_root / package
    assert package_dir.is_dir(), f"missing package directory: {package_dir}"
    violations: list[BoundaryViolation] = []
    for py_file in sorted(package_dir.rglob("*.py")):
        containing_package = _containing_package(py_file, src_root)
        source_label = str(py_file.relative_to(src_root.parent))
        violations.extend(
            find_boundary_violations(
                py_file.read_text(encoding="utf-8"),
                package=package,
                containing_package=containing_package,
                source_label=source_label,
            )
        )
    return violations


def test_domain_has_no_infrastructure_or_sibling_imports() -> None:
    assert scan_package("domain") == []


def test_store_does_not_import_entrypoints_grouper_or_transport() -> None:
    assert scan_package("store") == []


def test_grouper_does_not_import_entrypoints_or_transport() -> None:
    assert scan_package("grouper") == []


def test_boundary_checker_catches_direct_aliased_type_checking_and_relative_imports() -> (
    None
):
    violating_domain = (
        "from typing import TYPE_CHECKING\n"
        "import sqlite3\n"
        "import json\n"
        "from fastapi import FastAPI\n"
        "import minos.store as s\n"
        "from minos import store, future_pkg\n"
        "from minos import http as h\n"
        "if TYPE_CHECKING:\n"
        "    from minos.ingest import acceptance\n"
        "def helper() -> None:\n"
        "    from ..http import app\n"
        "    from .. import cli\n"
    )
    violations = find_boundary_violations(
        violating_domain,
        package="domain",
        containing_package="minos.domain",
        source_label="minos/domain/sample.py",
    )
    assert [(v.lineno, v.imported) for v in violations] == [
        (2, "sqlite3"),
        (3, "json"),
        (4, "fastapi"),
        (5, "minos.store"),
        (6, "minos.store"),
        (6, "minos.future_pkg"),
        (7, "minos.http"),
        (9, "minos.ingest"),
        (11, "minos.http"),
        (12, "minos.cli"),
    ]


def test_boundary_checker_enforces_store_and_grouper_rules() -> None:
    store_violations = find_boundary_violations(
        "import urllib.request\nimport uvicorn\nfrom minos.grouper import pipeline\n",
        package="store",
        containing_package="minos.store",
        source_label="minos/store/sample.py",
    )
    assert [(v.lineno, v.imported) for v in store_violations] == [
        (1, "urllib.request"),
        (2, "uvicorn"),
        (3, "minos.grouper"),
    ]

    grouper_violations = find_boundary_violations(
        "import httpx\nimport socket\nfrom minos import cli\n",
        package="grouper",
        containing_package="minos.grouper",
        source_label="minos/grouper/sample.py",
    )
    assert [(v.lineno, v.imported) for v in grouper_violations] == [
        (1, "httpx"),
        (2, "socket"),
        (3, "minos.cli"),
    ]


def test_scan_package_handles_init_and_nested_relative_imports(
    tmp_path: Path,
) -> None:
    src_root = tmp_path / "src" / "minos"
    (src_root / "domain" / "sub").mkdir(parents=True)
    (src_root / "store").mkdir(parents=True)

    _ = (src_root / "domain" / "__init__.py").write_text(
        "from . import store\nfrom ..store import reference\nfrom .. import http\n",
        encoding="utf-8",
    )
    _ = (src_root / "domain" / "sub" / "mod.py").write_text(
        "from .. import reference\nfrom ...http import app\n",
        encoding="utf-8",
    )
    _ = (src_root / "store" / "__init__.py").write_text(
        "from ..http import app\nfrom . import reference\n",
        encoding="utf-8",
    )

    domain_violations = scan_package("domain", src_root=src_root)
    assert [(v.source, v.lineno, v.imported) for v in domain_violations] == [
        ("minos/domain/__init__.py", 2, "minos.store"),
        ("minos/domain/__init__.py", 3, "minos.http"),
        ("minos/domain/sub/mod.py", 2, "minos.http"),
    ]

    store_violations = scan_package("store", src_root=src_root)
    assert [(v.source, v.lineno, v.imported) for v in store_violations] == [
        ("minos/store/__init__.py", 1, "minos.http"),
    ]


def test_boundary_checker_fails_closed_on_unknown_package() -> None:
    with pytest.raises(ValueError, match="unknown architecture boundary package"):
        _ = find_boundary_violations(
            "import os\n",
            package="domian",
            containing_package="minos.domian",
            source_label="minos/domian/sample.py",
        )


def test_boundary_checker_allows_pure_stdlib_and_same_package_imports() -> None:
    clean_domain = (
        "from __future__ import annotations\n"
        "from dataclasses import dataclass\n"
        "from .reference import Concept\n"
    )
    assert (
        find_boundary_violations(
            clean_domain,
            package="domain",
            containing_package="minos.domain",
            source_label="minos/domain/sample.py",
        )
        == []
    )
