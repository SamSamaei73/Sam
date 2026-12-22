"""Sam-owned, bounded web access (the ONLY way research touches the network).

No model, tool or page ever gets a socket. Every fetch:

* is ``http``/``https`` only, to a hostname (no credentials in the URL),
* resolves the host first and refuses private, loopback, link-local,
  multicast and reserved addresses (SSRF: a page can't send Sam to the
  router, localhost services or cloud metadata endpoints),
* follows at most ``MAX_REDIRECTS`` redirects, re-checking each hop,
* sends no cookies and no owner identifiers (a generic User-Agent),
* stops after ``MAX_BYTES`` and ``TIMEOUT`` seconds, text/HTML only.
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx

MAX_BYTES = 1_500_000
TIMEOUT = 8.0
MAX_REDIRECTS = 4
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.0 Safari/605.1.15"
)
_TEXT_TYPES = ("text/html", "application/xhtml+xml", "text/plain")


class WebError(Exception):
    """A refused or failed fetch. ``reason`` is a short machine code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Page:
    url: str
    status: int
    content_type: str
    text: str


Resolver = Callable[[str], list[str]]


def _resolve(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    return sorted({str(info[4][0]) for info in infos})


def public_address(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    return ip.is_global and not (ip.is_multicast or ip.is_reserved)


def check_url(url: str, resolve: Resolver = _resolve) -> str:
    """The URL if Sam may fetch it, else ``WebError``."""

    if len(url) > 2048:
        raise WebError("url_too_long")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise WebError("scheme_not_allowed")
    if parts.username or parts.password:
        raise WebError("credentials_in_url")
    host = (parts.hostname or "").rstrip(".").lower()
    if (
        not host
        or host == "localhost"
        or host.endswith((".local", ".localhost", ".internal"))
    ):
        raise WebError("host_not_allowed")
    try:
        addresses = [host] if _is_ip(host) else resolve(host)
    except OSError as error:
        raise WebError("dns_failed") from error
    if not addresses or not all(public_address(a) for a in addresses):
        raise WebError("private_address")
    return url


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True


class WebClient:
    """Fetches one public page at a time within the limits above."""

    def __init__(
        self,
        *,
        resolve: Resolver = _resolve,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._resolve = resolve
        self._client = httpx.Client(
            timeout=TIMEOUT,
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT, "Accept-Language": "en,fa;q=0.8"},
            transport=transport,
        )

    def get(self, url: str) -> Page:
        return self._request("GET", url, None)

    def post_form(self, url: str, data: dict[str, str]) -> Page:
        return self._request("POST", url, data)

    def _request(self, method: str, url: str, data: dict[str, str] | None) -> Page:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            check_url(current, self._resolve)
            try:
                with self._client.stream(method, current, data=data) as response:
                    if response.is_redirect:
                        location = response.headers.get("location")
                        if not location:
                            raise WebError("bad_redirect")
                        current = urljoin(current, location)
                        method, data = "GET", None
                        continue
                    kind = (
                        response.headers.get("content-type", "").split(";")[0].strip()
                    )
                    if kind and kind.lower() not in _TEXT_TYPES:
                        raise WebError("not_text")
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        body.extend(chunk)
                        if len(body) > MAX_BYTES:
                            break
                    encoding = response.encoding or "utf-8"
                    return Page(
                        url=str(response.url),
                        status=response.status_code,
                        content_type=kind,
                        text=bytes(body[:MAX_BYTES]).decode(encoding, errors="replace"),
                    )
            except httpx.HTTPError as error:
                raise WebError("fetch_failed") from error
        raise WebError("too_many_redirects")

    def close(self) -> None:
        self._client.close()


__all__ = ["MAX_BYTES", "Page", "WebClient", "WebError", "check_url", "public_address"]
