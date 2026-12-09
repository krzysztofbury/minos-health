from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "minos"

FORBIDDEN_INFRA_IN_DOMAIN: frozenset[str] = frozenset(
    {
        "apscheduler",
        "backoff",
        "boto3",
        "botocore",
        "defusedxml",
        "fastapi",
        "http",
        "httpx",
        "loguru",
        "mcp",
        "openpyxl",
        "os",
        "pathlib",
        "pydantic",
        "pydantic_settings",
        "rapidfuzz",
        "socket",
        "sqlite3",
        "starlette",
        "subprocess",
        "urllib",
    }
)

FORBIDDEN_TRANSPORT_AND_CLOUD: frozenset[str] = frozenset(
    {
        "apscheduler",
        "boto3",
        "botocore",
        "fastapi",
        "httpx",
        "mcp",
        "starlette",
    }
)

FORBIDDEN_MINOS_PACKAGES: dict[str, frozenset[str]] = {
    "domain": frozenset({"cli", "grouper", "http", "ingest", "store"}),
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


def _resolve_relative_module(
    current_module: str, level: int, module: str | None
) -> str:
    parts = current_module.split(".")
    if level > len(parts):
        return module or ""
    base = parts[:-level]
    if module:
        return ".".join([*base, module])
    return ".".join(base)


def _module_name_for_path(file_path: Path, src_root: Path) -> str:
    rel = file_path.relative_to(src_root).with_suffix("")
    parts = list(rel.parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(["minos", *parts])


def collect_imports(source: str, current_module: str) -> list[tuple[int, str]]:
    tree = ast.parse(source)
    imports: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append((node.lineno, alias.name))
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                base = _resolve_relative_module(current_module, node.level, node.module)
                if node.module:
                    imports.append((node.lineno, base))
                else:
                    for alias in node.names:
                        target = f"{base}.{alias.name}" if base else alias.name
                        imports.append((node.lineno, target))
            elif node.module:
                imports.append((node.lineno, node.module))
    return imports


def find_boundary_violations(
    source: str,
    *,
    package: str,
    current_module: str,
    source_label: str,
) -> list[BoundaryViolation]:
    forbidden_minos = FORBIDDEN_MINOS_PACKAGES.get(package, frozenset())
    forbidden_external = FORBIDDEN_EXTERNAL_MODULES.get(package, frozenset())
    violations: list[BoundaryViolation] = []
    for lineno, imported in collect_imports(source, current_module):
        top = imported.split(".", maxsplit=1)[0]
        if top == "minos":
            parts = imported.split(".")
            subpkg = parts[1] if len(parts) > 1 else ""
            if subpkg in forbidden_minos:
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
    package_dir = src_root / package
    assert package_dir.is_dir(), f"missing package directory: {package_dir}"
    violations: list[BoundaryViolation] = []
    for py_file in sorted(package_dir.rglob("*.py")):
        current_module = _module_name_for_path(py_file, src_root)
        source_label = str(py_file.relative_to(src_root.parent))
        violations.extend(
            find_boundary_violations(
                py_file.read_text(encoding="utf-8"),
                package=package,
                current_module=current_module,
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


def test_boundary_checker_catches_direct_nested_and_relative_violations() -> None:
    violating_domain = (
        "import sqlite3\n"
        "from fastapi import FastAPI\n"
        "from minos.store.reference import ReferenceStore\n"
        "def helper() -> None:\n"
        "    from ..http import app\n"
    )
    violations = find_boundary_violations(
        violating_domain,
        package="domain",
        current_module="minos.domain.sample",
        source_label="minos/domain/sample.py",
    )
    assert [(v.lineno, v.imported) for v in violations] == [
        (1, "sqlite3"),
        (2, "fastapi"),
        (3, "minos.store.reference"),
        (5, "minos.http"),
    ]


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
            current_module="minos.domain.sample",
            source_label="minos/domain/sample.py",
        )
        == []
    )
