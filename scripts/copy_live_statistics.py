"""Copy the monthly JGP reports of the live bundle into the repository (#365).

The processor may activate a report that the repository does not pin yet, and
`deploy_validation plan` refuses a bundle without it. Before the next reviewed
release, run from the repository root on the workstation:

    uv run python -m scripts.copy_live_statistics --archive-root data/archive

The live pins come from the read-only `inspect` of the host. A raw report the
local archive lacks is downloaded from its pinned dane.gov.pl address and
verified; its extract is made here again and must equal the live one. Then the
pins are set in `manifests/sources/jgp-statistics.json` and in the public
validation dataset. A pinned month that is newer than the live ones stays.
Nothing is written to the host or R2, and a rerun changes nothing.
"""

import argparse
import hashlib
import json
from pathlib import Path
from typing import final

import httpx
from pydantic import ValidationError

from minos.domain.reference import SourceError
from minos.ingest.archive_source import ArchivedBlob, archive_blob
from minos.ingest.jgp_statistics_manifest import (
    MAX_REPORTS,
    JgpStatistics,
    MonthlyReport,
    reports_release_id,
)
from scripts.deploy_validation import DeployError, Host, live_statistics
from scripts.extract_jgp_statistics import (
    STATISTICS,
    extract_report,
    write_manifests,
)


class CopyError(Exception):
    """The live reports cannot be copied; no manifest was changed."""


def merged_statistics(pinned: JgpStatistics, live: JgpStatistics) -> JgpStatistics:
    """The repository's statistics with every live report, at most 36 of them."""
    current = {pin.month: pin for pin in live.reports}
    newer = [
        pin.month
        for pin in pinned.reports
        if pin.month in current
        and pin.sha256 != current[pin.month].sha256
        and (pin.published_on, pin.fetched_at)
        > (current[pin.month].published_on, current[pin.month].fetched_at)
    ]
    if newer:
        raise CopyError(
            "the repository pins a later file than the live one for "
            + ", ".join(newer)
            + "; release it with --replace-month, or remove that pin. If the live "
            + "bundle also holds a month the repository lacks, remove that pin, "
            + "run this script, then pin the replacement again"
        )
    months = {pin.month: pin for pin in pinned.reports} | current
    reports = tuple(months[month] for month in sorted(months))[-MAX_REPORTS:]
    release_id = next(
        (known.release_id for known in (live, pinned) if known.reports == reports),
        reports_release_id(reports),
    )
    value = {
        **pinned.model_dump(mode="json"),
        "release_id": release_id,
        "reports": [report.model_dump(mode="json") for report in reports],
    }
    try:
        return JgpStatistics.model_validate_json(json.dumps(value))
    except ValidationError:
        raise CopyError(
            "the live and the pinned reports do not fit one manifest"
        ) from None


def require_raw_report(
    client: httpx.Client, archive_root: Path, pin: MonthlyReport
) -> None:
    """Archive the raw report from its pinned address unless it is there already."""
    try:
        _ = ArchivedBlob.at(archive_root, pin.sha256)
        return
    except SourceError:
        content = _download(client, pin)
    if hashlib.sha256(content).hexdigest() != pin.sha256:
        raise CopyError(f"dane.gov.pl now serves another file for {pin.month}")
    _ = archive_blob(archive_root, content)


def _download(client: httpx.Client, pin: MonthlyReport) -> bytes:
    content = bytearray()
    try:
        with client.stream("GET", pin.source_url, follow_redirects=False) as response:
            if response.status_code != 200:
                raise CopyError(
                    f"dane.gov.pl answered {response.status_code} for {pin.month}"
                )
            for chunk in response.iter_bytes(chunk_size=64 * 1024):
                content += chunk
                if len(content) > pin.size_bytes:
                    raise CopyError(
                        f"dane.gov.pl now serves another file for {pin.month}"
                    )
    except httpx.HTTPError:
        raise CopyError(f"the report for {pin.month} cannot be downloaded") from None
    return bytes(content)


def copy_live_statistics(
    live: JgpStatistics, archive_root: Path, client: httpx.Client
) -> dict[str, object]:
    """Archive every live report and its extract, then set the pins."""
    pinned = JgpStatistics.model_validate_json(STATISTICS.read_bytes())
    merged = merged_statistics(pinned, live)
    for pin in live.reports:
        require_raw_report(client, archive_root, pin)
        try:
            extract = extract_report(archive_root, pin)
        except SourceError as error:
            raise CopyError(f"the report for {pin.month} is refused: {error}") from None
        if extract != pin.extract:
            raise CopyError(f"the extract for {pin.month} differs from the live one")
    write_manifests(merged.model_dump(mode="json"))
    before = {pin.month: pin for pin in pinned.reports}
    after = {pin.month: pin for pin in merged.reports}
    return {
        "release_id": merged.release_id,
        "copied": [month for month, pin in after.items() if before.get(month) != pin],
        "dropped": sorted(before.keys() - after.keys()),
        "not_live": sorted(after.keys() - {pin.month for pin in live.reports}),
    }


@final
class Arguments(argparse.Namespace):
    archive_root: Path = Path("data/archive")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("--archive-root", type=Path, default=Path("data/archive"))
    arguments = Arguments()
    _ = parser.parse_args(namespace=arguments)
    try:
        live = live_statistics(Host().call("inspect", {}))
        if live is None:
            raise CopyError("the live bundle has no readable monthly JGP reports")
        with httpx.Client(timeout=60, trust_env=False) as client:
            result = copy_live_statistics(live, arguments.archive_root, client)
    except (CopyError, DeployError, SourceError, OSError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
