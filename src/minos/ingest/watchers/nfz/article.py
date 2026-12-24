"""The published content of one NFZ page, apart from the template around it."""

import hashlib
import json
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import final, override
from urllib.parse import urljoin

from minos.ingest.watchers.control import JsonValue
from minos.ingest.watchers.nfz.discovery import NfzListingError

_MAX_PAGE_BYTES = 256 * 1024
_MAX_PAGE_CONTENT_BYTES = 64 * 1024
_MAX_RUN_CONTENT_BYTES = 768 * 1024
_ARTICLE_CLASS = "news-module"
_HIDDEN_TAGS = frozenset({"script", "style"})
_MEDIA_TAGS = frozenset({"iframe", "img", "video"})
_INLINE_TAGS = frozenset(
    {
        "a",
        "abbr",
        "b",
        "bdi",
        "bdo",
        "cite",
        "code",
        "em",
        "font",
        "i",
        "mark",
        "q",
        "s",
        "small",
        "span",
        "strong",
        "sub",
        "sup",
        "u",
        "wbr",
    }
)
_SENTENCE_BREAK = re.compile(r"(?<=[.;!?]) (?=[A-ZĄĆĘŁŃÓŚŹŻ])")


@dataclass(frozen=True, slots=True)
class NfzArticle:
    title: str
    published: str
    paragraphs: tuple[str, ...]
    files: tuple[tuple[str, str], ...]
    links: tuple[tuple[str, str], ...]

    @property
    def text(self) -> str:
        return " ".join(self.paragraphs)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(
            json.dumps(
                [
                    self.title,
                    self.published,
                    self.text,
                    sorted(self.files),
                    sorted(self.links),
                ],
                ensure_ascii=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()

    def lines(self) -> tuple[str, ...]:
        """The whole content as one line per fact, ready to compare by a reader."""
        return (
            f"title: {self.title}",
            f"date: {self.published}",
            *(f"file: {name} <{url}>" for name, url in sorted(self.files)),
            *(f"link: {name} <{url}>" for name, url in sorted(self.links)),
            *(
                f"text: {sentence}"
                for paragraph in self.paragraphs
                for sentence in _SENTENCE_BREAK.split(paragraph)
            ),
        )


@final
class ContentBudget:
    """Bounds the page text one run stores, so its snapshot stays publishable."""

    def __init__(self, remaining_bytes: int = _MAX_RUN_CONTENT_BYTES) -> None:
        self._remaining_bytes = remaining_bytes

    def record(self, page: str, article: NfzArticle) -> dict[str, JsonValue]:
        room = min(self._remaining_bytes, _MAX_PAGE_CONTENT_BYTES)
        kept: list[JsonValue] = []
        lines = article.lines()
        for line in lines:
            size_bytes = len(json.dumps(line, ensure_ascii=True)) + 1
            if size_bytes > room:
                break
            room -= size_bytes
            self._remaining_bytes -= size_bytes
            kept.append(line)
        return {
            "page": page,
            "sha256": article.sha256,
            "lines": kept,
            "truncated": len(kept) < len(lines),
        }


def _collapse(parts: list[str]) -> str:
    return " ".join("".join(parts).split())


@final
class _ArticleParser(HTMLParser):
    def __init__(self, url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.url = url
        self.depth = 0
        self.regions = 0
        self.hidden: str | None = None
        self.title: list[str] | None = None
        self.published: list[str] | None = None
        self.text: list[str] = []
        self.files: list[tuple[str, str]] = []
        self.links: list[tuple[str, str]] = []
        self.field: list[str] | None = None
        self.field_end: tuple[str, int] | None = None
        self.anchor: tuple[str, bool, list[str]] | None = None
        self.outside_files = 0
        self.broken_field = False
        self.media = 0

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # Why: a browser keeps the first of two equal attributes.
        attributes = dict(reversed(attrs))
        classes = (attributes.get("class") or "").split()
        if self.depth == 0:
            if tag == "div" and _ARTICLE_CLASS in classes:
                self.depth = 1
                self.regions += 1
            elif tag == "a" and "files-link" in classes:
                self.outside_files += 1
            return
        if tag in _HIDDEN_TAGS:
            self.hidden = tag
            return
        if tag == "div":
            self.depth += 1
        if tag not in _INLINE_TAGS:
            self._add("\n")
        if self.field is None:
            self._open_field(tag, classes)
        if tag in _MEDIA_TAGS:
            self.media += 1
        elif tag == "a":
            self._close_anchor()
            href = attributes.get("href")
            if href is not None:
                self.anchor = (self._absolute(href), "files-link" in classes, [])

    def _open_field(self, tag: str, classes: list[str]) -> None:
        if tag == "h3" and "title" in classes and self.title is None:
            self.field = self.title = []
            self.field_end = ("h3", self.depth)
        elif tag == "div" and "date" in classes and self.published is None:
            self.field = self.published = []
            self.field_end = ("div", self.depth)
        elif tag == "h3" and "files-title" in classes:
            self.field = []
            self.field_end = ("h3", self.depth)

    @override
    def handle_data(self, data: str) -> None:
        if self.depth and self.hidden is None:
            self._add(data.replace("\n", " "))

    @override
    def handle_endtag(self, tag: str) -> None:
        if self.depth == 0:
            return
        if self.hidden is not None:
            if tag == self.hidden:
                self.hidden = None
            return
        if tag == "a":
            self._close_anchor()
        if tag not in _INLINE_TAGS:
            self._add("\n")
        if self.field_end == (tag, self.depth):
            self.field = None
            self.field_end = None
        if tag == "div":
            self.depth -= 1
            if self.depth == 0:
                self._close_anchor()
                self.broken_field = self.field is not None

    def _add(self, data: str) -> None:
        if self.anchor is not None:
            self.anchor[2].append(data)
            if self.anchor[1]:
                return
        (self.text if self.field is None else self.field).append(data)

    def _close_anchor(self) -> None:
        if self.anchor is None:
            return
        url, attached, name = self.anchor
        (self.files if attached else self.links).append((_collapse(name), url))
        self.anchor = None

    def _absolute(self, href: str) -> str:
        reference = href.strip()
        try:
            return urljoin(self.url, reference)
        except ValueError:
            return reference


def parse_article(body: bytes, url: str) -> NfzArticle:
    """Read the one article of a page, or refuse a page that does not show it.

    A page without a complete article must stop the run: read as empty, it would
    look like a page whose content never changes.
    """
    if not 1 <= len(body) <= _MAX_PAGE_BYTES:
        raise NfzListingError("NFZ article page byte count is invalid")
    try:
        html = body.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise NfzListingError("NFZ article page encoding is invalid") from None
    parser = _ArticleParser(url)
    parser.feed(html)
    parser.close()
    if parser.regions != 1 or parser.depth != 0 or parser.broken_field:
        raise NfzListingError("NFZ page has no single complete article")
    if parser.outside_files:
        raise NfzListingError("NFZ page lists files outside its article")
    title = _collapse(parser.title or [])
    published = _collapse(parser.published or [])
    if not title or not published:
        raise NfzListingError("NFZ article has no title or date")
    paragraphs = tuple(
        paragraph
        for block in "".join(parser.text).split("\n")
        if (paragraph := _collapse([block]))
    )
    if not (paragraphs or parser.files or parser.links or parser.media):
        raise NfzListingError("NFZ article is empty")
    return NfzArticle(
        title, published, paragraphs, tuple(parser.files), tuple(parser.links)
    )
