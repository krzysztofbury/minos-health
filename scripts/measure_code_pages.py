"""Measure how alike and how reachable the undated dictionary code pages are.

Renders every page of a bundle, so it needs no server and sends nothing. Two
pages are compared by the share of five-word runs they have in common.

    uv run python -m scripts.measure_code_pages --bundle data/bundles/<name>
"""

import argparse
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from html.parser import HTMLParser
from multiprocessing import Pool
from pathlib import Path
from typing import Final, cast, override

from minos.http.app import Tree, load_trees, render_code, tree_in_force
from minos.http.pages import DICTIONARIES
from minos.http.reference import ReferencePool

RUN_WORDS: Final = 5
NEARBY: Final = 10
NEAR_COPY: Final = 0.9
CODE_LINK: Final = re.compile(r"/slowniki/icd-(?:10|9|11)/[^/#]+")

type Worker = tuple[ReferencePool, dict[str, Tree]]
_WORKER: list[Worker] = []


@dataclass
class Page:
    path: str
    runs: set[int] = field(default_factory=set[int])
    links: set[str] = field(default_factory=set[str])


class MainText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.inside: bool = False
        self.words: list[str] = []
        self.links: set[str] = set()

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "main":
            self.inside = True
        elif tag == "a" and self.inside:
            href = dict(attrs).get("href") or ""
            if CODE_LINK.fullmatch(href):
                self.links.add(href)

    @override
    def handle_endtag(self, tag: str) -> None:
        if tag == "main":
            self.inside = False

    @override
    def handle_data(self, data: str) -> None:
        if self.inside:
            self.words += cast(list[str], re.findall(r"\w+", data.lower()))


def read_page(path: str, markup: str) -> Page:
    parser = MainText()
    parser.feed(markup)
    words = parser.words
    runs = {
        hash(tuple(words[start : start + RUN_WORDS]))
        for start in range(max(1, len(words) - RUN_WORDS + 1))
    }
    return Page(path, runs, parser.links - {path})


def reachable(starts: set[str], pages: dict[str, Page]) -> set[str]:
    """Pages a crawler finds from the hub without leaving the dictionary."""
    seen = starts & pages.keys()
    frontier = seen
    while frontier:
        found = {link for path in frontier for link in pages[path].links}
        frontier = (found & pages.keys()) - seen
        seen = seen | frontier
    return seen


def near_copies(pages: list[Page]) -> int:
    """Pages at least NEAR_COPY alike one of the NEARBY pages on either side."""
    copies = 0
    for index, page in enumerate(pages):
        others = pages[max(0, index - NEARBY) : index + NEARBY + 1]
        copies += any(
            len(page.runs & other.runs) >= NEAR_COPY * len(page.runs | other.runs)
            for other in others
            if other is not page
        )
    return copies


def _start(bundle: Path) -> None:
    pool = ReferencePool(bundle, capacity=1)
    _WORKER.append((pool, load_trees(pool)))


def _render(target: tuple[str, str]) -> Page:
    pool, trees = _WORKER[0]
    slug, code = target
    status, markup = render_code(pool, trees, slug, code)
    if status != 200:
        raise RuntimeError(f"/slowniki/{slug}/{code} answered {status}")
    return read_page(f"/slowniki/{slug}/{code}", markup)


def _targets(bundle: Path) -> tuple[list[tuple[str, str]], dict[str, set[str]]]:
    """Every page of the sitemaps in force today, and the links of each hub."""
    pool = ReferencePool(bundle, capacity=1)
    try:
        trees = load_trees(pool)
        targets: list[tuple[str, str]] = []
        hubs: dict[str, set[str]] = {}
        for slug, dictionary in DICTIONARIES.items():
            tree = tree_in_force(pool, trees, dictionary.system, None)
            if tree is None:
                continue
            codes = cast(
                list[str], re.findall(r"/([^/<]+)</loc>", tree.sitemap.decode())
            )
            targets += [(slug, code) for code in codes]
            hubs[slug] = set(re.findall(r'href="([^"#]+)"', tree.hub.decode()))
        return targets, hubs
    finally:
        pool.close()


def measure(bundle: Path, workers: int) -> dict[str, dict[str, float]]:
    targets, hubs = _targets(bundle)
    with Pool(workers, _start, (bundle,)) as pool:
        rendered = pool.map(_render, targets, chunksize=50)
    every = {page.path for page in rendered}
    inbound = Counter(link for page in rendered for link in page.links)
    report: dict[str, dict[str, float]] = {}
    for slug, starts in hubs.items():
        own = [page for page in rendered if page.path.startswith(f"/slowniki/{slug}/")]
        found = reachable(starts, {page.path: page for page in own})
        report[slug] = {
            "pages": len(own),
            "near_copies": near_copies(own),
            "unreachable_from_hub": len(own) - len(found),
            "at_most_one_inbound_link": sum(inbound[page.path] <= 1 for page in own),
            "links_to_missing_pages": sum(len(page.links - every) for page in own),
        }
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("--bundle", type=Path, required=True)
    _ = parser.add_argument("--workers", type=int, default=4)
    arguments = parser.parse_args()
    report = measure(cast(Path, arguments.bundle), cast(int, arguments.workers))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
