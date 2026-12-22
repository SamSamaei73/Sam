"""Readable text from untrusted HTML (stdlib only, no scripts ever run).

Keeps the title, a publication date when the page declares one, and the
visible text of the main content; drops scripts, styles, navigation,
headers, footers, forms and asides. Output is plain text, bounded.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urlsplit

MAX_TEXT = 60_000
_SKIP = {"script", "style", "noscript", "nav", "header", "footer", "form", "aside",
         "svg", "iframe", "button", "select", "template", "figure"}  # fmt: skip
_BLOCK = {"p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "br", "tr",
          "section", "article", "main", "blockquote", "pre", "dd", "dt"}  # fmt: skip
_DATE_META = ("article:published_time", "og:published_time", "datePublished",
              "date", "pubdate", "publish-date", "article:modified_time",
              "og:updated_time", "dateModified")  # fmt: skip


@dataclass(frozen=True)
class Extracted:
    title: str
    text: str
    published: str | None


class _Reader(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.in_title = False
        self.title: list[str] = []
        self.main: list[str] = []
        self.all: list[str] = []
        self.in_main = 0
        self.meta: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "meta":
            a = {k.lower(): (v or "") for k, v in attrs}
            key = a.get("property") or a.get("name") or a.get("itemprop") or ""
            if key and a.get("content"):
                self.meta.setdefault(key, a["content"])
            return
        if tag == "time" and not self.meta.get("time"):
            for k, v in attrs:
                if k == "datetime" and v:
                    self.meta["time"] = v
        if tag in _SKIP:
            self.skip += 1
        elif tag == "title":
            self.in_title = True
        elif tag in ("article", "main"):
            self.in_main += 1
        if tag in _BLOCK:
            self._add("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP and self.skip:
            self.skip -= 1
        elif tag == "title":
            self.in_title = False
        elif tag in ("article", "main") and self.in_main:
            self.in_main -= 1
        if tag in _BLOCK:
            self._add("\n")

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title.append(data)
        elif not self.skip:
            self._add(data)

    def _add(self, text: str) -> None:
        self.all.append(text)
        if self.in_main:
            self.main.append(text)


def _clean(parts: list[str]) -> str:
    text = "".join(parts)
    lines = [re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in text.splitlines()]
    out = "\n".join(line for line in lines if line)
    return out[:MAX_TEXT]


def extract(markup: str) -> Extracted:
    reader = _Reader()
    try:
        reader.feed(markup[: MAX_TEXT * 20])
        reader.close()
    except Exception:  # malformed HTML: keep what was read
        pass
    main = _clean(reader.main)
    body = main if len(main) >= 400 else _clean(reader.all)
    published = next(
        (reader.meta[k] for k in (*_DATE_META, "time") if reader.meta.get(k)), None
    )
    title = html.unescape(" ".join("".join(reader.title).split()))[:200]
    return Extracted(title=title, text=body, published=(published or "")[:40] or None)


def _strip(markup: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", markup)).strip()


def duckduckgo_results(markup: str, limit: int = 10) -> list[tuple[str, str, str]]:
    """(title, url, snippet) from DuckDuckGo's HTML results page."""

    out: list[tuple[str, str, str]] = []
    pattern = re.compile(
        r'<a[^>]+class="result__a"[^>]+href="(?P<href>[^"]+)"[^>]*>(?P<title>.*?)</a>'
        r'(?P<rest>.*?)(?=<a[^>]+class="result__a"|\Z)',
        re.S,
    )
    for match in pattern.finditer(markup):
        href = html.unescape(match.group("href"))
        if href.startswith("//"):
            href = "https:" + href
        parts = urlsplit(href)
        if parts.netloc.endswith("duckduckgo.com"):
            target = parse_qs(parts.query).get("uddg", [""])[0]
            href = unquote(target)
            if "duckduckgo.com/y.js" in href or not href:
                continue  # ads
        if not href.startswith(("http://", "https://")):
            continue
        snippet = re.search(
            r'class="result__snippet"[^>]*>(.*?)</a>', match.group("rest"), re.S
        )
        out.append(
            (
                _strip(match.group("title"))[:200],
                href,
                _strip(snippet.group(1))[:400] if snippet else "",
            )
        )
        if len(out) >= limit:
            break
    return out


__all__ = ["Extracted", "duckduckgo_results", "extract"]
