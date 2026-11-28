"""The Agent's own browser: reads web pages for research (campaign scouting). Read-only by design.

Two ways to read a page:
  1. a plain download + text extraction (fast, works for most pages)
  2. the Agent's own browser tab ("agent:research", its own login profile, visible in the Browser window) for pages that
     only show their content after JavaScript runs, or after you logged in there (for example a Whop dashboard).
The Agent never applies to anything, accepts terms, or types personal or payment details. It reads, and tells you what to do."""
import re
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import requests

AGENT_TAB = "agent:research"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept-Language": "en-US,en;q=0.9"}

# the Agent never navigates to payment, checkout or sign-in pages
BLOCKED_HOSTS = ("paypal.com", "stripe.com", "checkout.", "pay.", "bank", "accounts.google.com", "login.live.com",
                 "appleid.apple.com", "facebook.com/login", "secure.")


def host_ok(url: str) -> bool:
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        return False
    full = (p.hostname + p.path).lower()
    return not any(b in full for b in BLOCKED_HOSTS)


class _Links(HTMLParser):
    def __init__(self, base):
        super().__init__()
        self.base, self.links, self._href, self._text = base, [], None, []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href, self._text = dict(attrs).get("href"), []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href:
            href = urljoin(self.base, self._href)
            if href.startswith("http"):
                self.links.append({"text": " ".join("".join(self._text).split())[:120], "href": href})
            self._href = None


def _links_from_html(html: str, base: str) -> list[dict]:
    p = _Links(base)
    try:
        p.feed(html)
    except Exception:
        pass
    seen, out = set(), []
    for l in p.links:
        if l["href"] not in seen:
            seen.add(l["href"])
            out.append(l)
    return out[:300]


def _static(url: str) -> dict:
    r = requests.get(url, headers=UA, timeout=25)
    r.raise_for_status()
    ctype = r.headers.get("content-type", "")
    if "html" not in ctype and "text" not in ctype:
        return {"url": r.url, "title": "", "text": "", "links": []}
    import trafilatura
    text = trafilatura.extract(r.text, include_links=False, include_tables=True) or ""
    m = re.search(r"<title[^>]*>(.*?)</title>", r.text, flags=re.S | re.I)
    return {"url": r.url, "title": " ".join((m.group(1) if m else "").split())[:200], "text": text, "links": _links_from_html(r.text, r.url)}


def _in_browser(url: str) -> dict:
    from . import browser_ctl
    with browser_ctl.Session(AGENT_TAB, headless=True) as s:
        page = s.page
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        try:
            page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass
        text = page.evaluate("() => document.body ? document.body.innerText : ''")
        links = page.evaluate("() => [...document.querySelectorAll('a[href]')].slice(0, 300).map(a => ({text: (a.innerText||'').trim().replace(/\\s+/g,' ').slice(0,120), href: a.href}))")
        return {"url": page.url, "title": page.title(), "text": text, "links": links}


def read_page(url: str, use_browser: bool | None = None) -> dict:
    """{url, title, text, links}. use_browser None = try the plain download first, then the Agent's browser if the
    page is empty (JavaScript-only)."""
    if not host_ok(url):
        raise ValueError("The Agent doesn't open payment, checkout or sign-in pages.")
    page = None
    if use_browser is not True:
        try:
            page = _static(url)
        except Exception:
            page = None
    if use_browser is True or page is None or len(page["text"]) < 500:
        try:
            b = _in_browser(url)
            if page is None or len(b["text"]) > len(page["text"]):
                page = b
        except Exception:
            if page is None:
                raise
    return page


def pick_links(page: dict, keywords: tuple[str, ...], same_host: bool = True, limit: int = 8) -> list[str]:
    """Links on a page whose text or address mentions one of the keywords (same site by default)."""
    host = urlparse(page["url"]).hostname or ""
    out = []
    for l in page.get("links", []):
        h = urlparse(l["href"])
        if same_host and h.hostname != host:
            continue
        if not host_ok(l["href"]) or l["href"].split("#")[0] == page["url"].split("#")[0]:
            continue
        hay = (l["text"] + " " + h.path).lower()
        if any(k in hay for k in keywords) and l["href"] not in out:
            out.append(l["href"].split("#")[0])
        if len(out) >= limit:
            break
    return out


def pause():
    time.sleep(1.2)  # be polite to the sites
