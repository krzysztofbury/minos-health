import re
import threading
from collections.abc import Generator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import cast, final, get_args, override

import pytest

from minos.http.mcp import SearchSystem
from minos.http.mcp_docs import ENDPOINT
from scripts.build_site import SITEMAP_PATHS, render_site
from scripts.check_llms_txt import (
    MAX_FILE_BYTES,
    SITE,
    Fetch,
    check,
    format_problems,
    links,
)

ROOT = Path(__file__).resolve().parents[2]
RAW = "https://raw.githubusercontent.com/krzysztofbury/minos-health/main/"
VALID = f"""# Name

> Summary

Details with [an example]({SITE}/jgp/A01).

## Pages

Optional section summary.

- [Home]({SITE}/): notes
- [Docs](https://example.org/docs.md)

## More

- [Terms](https://minoshealth.pl/regulamin)
"""


def served() -> str:
    return render_site("validation")["llms.txt"].decode()


def test_served_file_follows_the_llms_txt_format() -> None:
    assert format_problems(served()) == []


def test_served_file_links_every_public_section_and_the_mcp_endpoint() -> None:
    text = served()
    expected = {SITE + path for path in (*SITEMAP_PATHS, "/jgp", "/gruper")}
    assert expected - set(links(text)) == set()
    assert f"`{ENDPOINT}`" in text


def test_an_agent_without_mcp_learns_every_search_system() -> None:
    api = (ROOT / "docs/api.md").read_text()
    search = api.split("## Search and existing reference routes")[1].split("\n## ")[0]
    systems = cast(tuple[str, ...], get_args(cast(object, SearchSystem.__value__)))
    for text in (served(), search):
        assert [name for name in systems if f'"{name}"' not in text] == []
    assert systems


def test_repository_documents_linked_from_the_file_exist() -> None:
    documents = [
        link.removeprefix(RAW)
        for link in links(served())
        if not link.startswith(SITE + "/")
    ]
    assert documents
    assert [name for name in documents if not (ROOT / name).is_file()] == []


def test_an_address_outside_a_link_is_a_template_or_the_mcp_endpoint() -> None:
    # Why: the check follows links only, so a page named in plain text would rot unseen.
    prose = re.sub(r"\]\([^)]*\)", "]", served())
    addresses: list[str] = re.findall(r"https?://[^\s`]+", prose)
    assert [a for a in addresses if a != ENDPOINT and "{" not in a] == []


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("", "the first line is not an H1"),
        (VALID.replace("# Name\n", "", 1), "the first line is not an H1"),
        (VALID.replace("> Summary", "Summary"), "no summary blockquote after the H1"),
        (VALID + "\n# Second\n", "more than one H1"),
        (VALID.split("## Pages")[0], "no H2 section with links"),
        (VALID + "\n## Empty\n", "section 'Empty' lists no links"),
        (VALID + "- Page: `/x/{code}`\n", "section 'More' has a line that is not"),
        (VALID + "  wrapped note\n", "section 'More' has a line that is not"),
    ],
)
def test_format_deviations_are_named(text: str, problem: str) -> None:
    assert any(found.startswith(problem) for found in format_problems(text))


def test_a_valid_file_with_optional_parts_passes() -> None:
    assert format_problems("\ufeff" + VALID) == []


def _site(
    text: str, broken: dict[str, int], seen: list[str], media: str = "text/markdown"
) -> Fetch:
    def read(url: str) -> tuple[int, str, bytes]:
        seen.append(url)
        if url in broken:
            return broken[url], "", b""
        return 200, media, text.encode()

    return read


def test_public_check_reads_every_link_once_and_names_the_broken_ones() -> None:
    seen: list[str] = []
    broken = {f"{SITE}/jgp/A01": 301, "https://example.org/docs.md": 404}
    problems = check(SITE, _site(VALID + f"- [Again]({SITE}/)\n", broken, seen))
    assert problems == [
        f"{SITE}/jgp/A01 answers 301",
        "https://example.org/docs.md answers 404",
    ]
    assert seen == [
        f"{SITE}/llms.txt",
        f"{SITE}/jgp/A01",
        f"{SITE}/",
        "https://example.org/docs.md",
        f"{SITE}/regulamin",
    ]


def test_local_check_reads_site_links_from_that_origin_only() -> None:
    seen: list[str] = []
    local = "http://127.0.0.1:8080"
    assert check(local + "/", _site(VALID, {local + "/jgp/A01": 404}, seen)) == [
        f"{SITE}/jgp/A01 answers 404"
    ]
    assert seen == [
        local + "/llms.txt",
        local + "/jgp/A01",
        local + "/",
        local + "/regulamin",
    ]


def test_a_missing_file_a_wrong_media_type_and_a_relative_link_fail() -> None:
    missing = _site(VALID, {f"{SITE}/llms.txt": 404}, [])
    assert check(SITE, missing) == ["/llms.txt answers 404"]
    assert check(SITE, _site(VALID, {}, [], "text/html")) == [
        "/llms.txt is served as text/html"
    ]
    relative = VALID + "- [Relative](/jgp)\n"
    assert check(SITE, _site(relative, {}, [])) == [
        "'/jgp' is not an absolute https link"
    ]


def test_an_unreachable_link_is_reported_and_the_rest_still_checked() -> None:
    def read(url: str) -> tuple[int, str, bytes]:
        if url == f"{SITE}/jgp/A01":
            raise TimeoutError
        return (404 if url == f"{SITE}/" else 200), "text/markdown", VALID.encode()

    assert check(SITE, read) == [
        f"{SITE}/jgp/A01: TimeoutError",
        f"{SITE}/ answers 404",
    ]


def test_autolinks_and_addresses_with_parentheses_are_links_too() -> None:
    wiki = "https://pl.wikipedia.org/wiki/ICD_(klasyfikacja)"
    text = f"See <{SITE}/jgp> and [wiki]({wiki}) (also [home]({SITE}/))."
    assert links(text) == [f"{SITE}/jgp", wiki, f"{SITE}/"]
    assert format_problems(VALID + f"- [Wiki]({wiki}): notes\n") == []


@pytest.fixture
def edge() -> Generator[tuple[str, dict[str, bytes]]]:
    """A loopback edge: listed paths answer 200, /moved redirects to one that does."""
    files = {"/there": b"ok"}

    @final
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.headers["Host"] != "minoshealth.pl":
                self.send_error(421)
            elif self.path == "/moved":
                self.send_response(301)
                self.send_header("Location", "/there")
                self.end_headers()
            elif self.path in files:
                self.send_response(200)
                self.send_header("Content-Type", "text/markdown; charset=utf-8")
                self.end_headers()
                _ = self.wfile.write(files[self.path])
            else:
                self.send_error(404)

        @override
        def log_message(self, format: str, *args: object) -> None:
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", files
        finally:
            server.shutdown()
            thread.join()


def test_a_redirecting_link_fails_over_real_http(
    edge: tuple[str, dict[str, bytes]],
) -> None:
    origin, files = edge
    files["/llms.txt"] = f"# N\n\n> S\n\n## L\n\n- [Moved]({SITE}/moved)\n".encode()
    assert check(origin) == [f"{SITE}/moved answers 301"]


def test_a_file_over_the_size_limit_fails_over_real_http(
    edge: tuple[str, dict[str, bytes]],
) -> None:
    origin, files = edge
    text = f"# N\n\n> S\n\n## L\n\n- [There]({SITE}/there): ".encode()
    files["/llms.txt"] = text.ljust(MAX_FILE_BYTES, b"x")
    assert check(origin) == []
    files["/llms.txt"] += b"x"
    assert check(origin) == [f"/llms.txt is larger than {MAX_FILE_BYTES} bytes"]
