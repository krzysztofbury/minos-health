"""Check that a site's /llms.txt is well formed and every link in it answers 200.

    uv run python -m scripts.check_llms_txt
    uv run python -m scripts.check_llms_txt --origin http://127.0.0.1:8080

Links to minoshealth.pl are read from the origin under test. Links to other
hosts are read only when the origin is the public site, so a local or CI run
needs no internet. Read-only, one request at a time.
"""

import argparse
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from email.message import Message
from http.client import HTTPException, HTTPResponse
from typing import IO, cast, final, override

SITE = "https://minoshealth.pl"
MAX_FILE_BYTES = 64 * 1024
# Why: an address may hold one level of parentheses, as Wikipedia's do.
URL_PART = r"(?:[^()\s]|\([^()\s]*\))"
LINK = re.compile(rf"\[[^\]]+\]\(({URL_PART}*)\)|<(https?://[^<>\s]+)>")
ENTRY = re.compile(rf"- \[[^\]]+\]\({URL_PART}+\)(: \S.*)?")
type Fetch = Callable[[str], tuple[int, str, bytes]]


def format_problems(text: str) -> list[str]:
    """Deviations from https://llmstxt.org: H1, summary, details, link sections."""
    lines = [line for line in text.removeprefix("\ufeff").splitlines() if line.strip()]
    problems: list[str] = []
    if not lines or not re.match(r"# \S", lines[0]):
        problems.append("the first line is not an H1")
    if len(lines) < 2 or not re.match(r"> \S", lines[1]):
        problems.append("no summary blockquote after the H1")
    if any(line.startswith("# ") for line in lines[1:]):
        problems.append("more than one H1")
    _, *sections = re.split(r"^## ", "\n".join(lines), flags=re.MULTILINE)
    if not sections:
        problems.append("no H2 section with links")
    for section in sections:
        title, *body = section.strip().split("\n")
        start = next(
            (index for index, line in enumerate(body) if line.startswith("-")),
            len(body),
        )
        if start == len(body):
            problems.append(f"section {title!r} lists no links")
        problems += [
            f"section {title!r} has a line that is not a link entry: {line[:60]!r}"
            for line in body[start:]
            if not ENTRY.fullmatch(line)
        ]
    return problems


def links(text: str) -> list[str]:
    """Addresses of Markdown links and <autolinks>, in order."""
    return [match.group(match.lastindex or 0) for match in LINK.finditer(text)]


@final
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    @override
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: Message,
        newurl: str,
    ) -> None:
        return None


def fetch(url: str, host: str | None = None) -> tuple[int, str, bytes]:
    """Status, media type and the first bytes; a redirect is its own answer."""
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "minos-llms-check", **({"Host": host} if host else {})},
    )
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with cast(HTTPResponse, opener.open(request, timeout=10)) as response:
            return (
                response.status,
                response.headers.get_content_type(),
                response.read(MAX_FILE_BYTES + 1),
            )
    except urllib.error.HTTPError as error:
        error.close()
        return error.code, "", b""


def check(origin: str, read: Fetch | None = None) -> list[str]:
    """Every problem found; an empty list means the file and its links are good."""
    origin = origin.rstrip("/")

    def get(url: str) -> tuple[int, str, bytes]:
        if read is not None:
            return read(url)
        # Why: the edge serves the site only under its public host name.
        return fetch(url, "minoshealth.pl" if url.startswith(origin + "/") else None)

    try:
        status, media, body = get(origin + "/llms.txt")
    except (OSError, HTTPException) as error:
        return [f"/llms.txt: {type(error).__name__}"]
    if status != 200:
        return [f"/llms.txt answers {status}"]
    if len(body) > MAX_FILE_BYTES:
        return [f"/llms.txt is larger than {MAX_FILE_BYTES} bytes"]
    text = body.decode("utf-8", errors="replace")
    problems = format_problems(text)
    if media != "text/markdown":
        problems.append(f"/llms.txt is served as {media}")
    for link in dict.fromkeys(links(text)):
        if link.startswith(SITE + "/"):
            target = origin + link.removeprefix(SITE)
        elif not link.startswith("https://"):
            problems.append(f"{link!r} is not an absolute https link")
            continue
        elif origin == SITE:
            target = link
        else:
            continue
        try:
            status, _, _ = get(target)
        except (OSError, HTTPException) as error:
            problems.append(f"{link}: {type(error).__name__}")
            continue
        if status != 200:
            problems.append(f"{link} answers {status}")
    return problems


@final
class _Arguments(argparse.Namespace):
    origin: str = SITE


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("--origin", default=SITE)
    arguments = _Arguments()
    _ = parser.parse_args(namespace=arguments)
    problems = check(arguments.origin)
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        raise SystemExit(1)
    print(f"{arguments.origin}/llms.txt: format and links are good")


if __name__ == "__main__":
    main()
