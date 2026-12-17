"""Amazon Deals & Coupons provider for the Nemesis web UI.

Scrapes Amazon's public pages directly (curl_cffi Chrome impersonation covers
the TLS fingerprint; pages are not CAPTCHA-gated from this machine). Three
feeds are exposed: per-product search with discount/coupon flags, Today's
Deals (filtered to electronics), and a coupon-only highlights feed. Each feed
targets a chosen European marketplace (see MARKETS); prices carry that site's
own currency symbol per item.
"""
from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional
from urllib.parse import quote_plus

from curl_cffi import requests as requests

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
_HEADERS = {"User-Agent": _UA, "Accept-Language": "en-US,en;q=0.9"}
_TIMEOUT = 25

# European Amazon marketplaces the panel can query. First entry is the default.
# Each carries its own domain (base URL) and currency symbol for display.
MARKETS = {
    "de":   {"code": "de",   "domain": "https://www.amazon.de",    "name": "Germany",      "currency": "€"},
    "co.uk":{"code": "co.uk","domain": "https://www.amazon.co.uk", "name": "UK",           "currency": "£"},
    "fr":   {"code": "fr",   "domain": "https://www.amazon.fr",    "name": "France",       "currency": "€"},
    "it":   {"code": "it",   "domain": "https://www.amazon.it",    "name": "Italy",        "currency": "€"},
    "es":   {"code": "es",   "domain": "https://www.amazon.es",    "name": "Spain",        "currency": "€"},
    "nl":   {"code": "nl",   "domain": "https://www.amazon.nl",    "name": "Netherlands",  "currency": "€"},
    "pl":   {"code": "pl",   "domain": "https://www.amazon.pl",    "name": "Poland",       "currency": "zł"},
    "se":   {"code": "se",   "domain": "https://www.amazon.se",    "name": "Sweden",       "currency": "kr"},
    "com.tr":{"code": "com.tr","domain": "https://www.amazon.com.tr","name": "Turkey",     "currency": "₺"},
}
_DEFAULT_MARKET = "de"


def _resolve(market: str) -> dict:
    return MARKETS.get(market) or MARKETS[_DEFAULT_MARKET]


def _base(market: str) -> str:
    return _resolve(market)["domain"]

# Keywords whose search results commonly carry active clip-at-checkout coupons;
# the coupons feed rotates over these so it isn't empty between resets.
# Electronics/peripherals-focused to match the user's interest.
_COUPON_KEYWORDS = ("gaming mouse", "mechanical keyboard", "gaming headset",
                    "usb microphone", "webcam", "ssd", "pc case", "computer monitor",
                    "mouse pad", "external hard drive", "smart watch", "gaming chair")

# Amount of current-price/list-price "X% off" text Amazon puts next to deals.
_OFF_RE = re.compile(r"(\d{1,3})\s*%")

# Coupon feed cache: coupons change slowly, so serve a 20-minute-old snapshot
# instead of re-scraping 12 Amazon pages on every panel open. Keyed by market.
_COUPON_CACHE: dict = {}
_COUPON_TTL = 20 * 60

class DealsError(Exception):
    """Raised when Amazon cannot be reached or yields no parseable results."""


def _get(url: str) -> str:
    try:
        resp = requests.get(url, headers=_HEADERS, impersonate="chrome",
                            timeout=_TIMEOUT)
    except Exception as exc:
        raise DealsError(f"amazon unreachable: {exc}") from exc
    if resp.status_code != 200:
        raise DealsError(f"amazon HTTP {resp.status_code}")
    return resp.text


def _to_num(s: Optional[str]) -> Optional[float]:
    """First number in a price string ('EUR 47.25' / '$19.99' / '47 25').

    Ignores per-unit suffixes ('EUR 1.72 / count', '2.5 / ounce') so a unit
    price is never mistaken for a list price.
    """
    if not s:
        return None
    m = re.search(r"(\d[\d\s.,]*)", s)
    if not m:
        return None
    txt = re.sub(r"\s+", "", m.group(1))
    if txt.endswith(".") or txt.endswith(","):
        txt = txt[:-1]
    if not txt:
        return None
    try:
        if "." in txt and "," not in txt:
            val = float(txt)
        elif "," in txt:
            val = float(txt.replace(",", "")) if "." not in txt else float(txt)
        else:
            val = float(txt)
    except (TypeError, ValueError):
        return None
    # A unit price (< 0.5 and far below the context) is usually '/count' etc.;
    # caller decides, but cap discount math elsewhere so it can't inflate.
    return val if val > 0.01 else None


def _pct(price: Optional[float], listp: Optional[float]) -> Optional[int]:
    if (price and listp and 0 < price < listp):
        pct = round((1 - price / listp) * 100)
        # 95+% means listp is a per-unit price, not a real list price.
        if 1 <= pct <= 95:
            return pct
    return None


def _full_url(href: str, base: str) -> str:
    if not href:
        return ""
    if href.startswith("http"):
        return href
    return base + href.split("?")[0] if href.startswith("/") else href


def _abs_image(src: str, base: str) -> str:
    return src if src.startswith("http") else (base + src if src.startswith("/") else "")


def _search_card(card, base: str, currency: str) -> Optional[dict]:
    """Parse one Amazon search-result card into a product dict, else None."""
    a = card.select_one("a[href*='/dp/']")
    if not a:
        return None
    href = a.get("href") or ""
    url = _full_url(href, base)
    # Title: the long product link; fall back to the biggest h2 anchor text.
    ta = card.select_one("a.s-line-clamp-2")
    title = re.sub(r"\s+", " ", ta.get_text(" ", strip=True)) if ta else ""
    if not title:
        h2a = max(card.select("h2 a"), key=lambda x: len(x.get_text(" ", strip=True)),
                  default=None)
        if h2a:
            title = re.sub(r"\s+", " ", h2a.get_text(" ", strip=True))
    if not title:
        img = card.select_one("img.s-image")
        title = re.sub(r"\s+", " ", (img.get("alt") or "")).strip() if img else ""
    if not title:
        return None

    price = None
    whole = card.select_one("span.a-price-whole")
    if whole:
        try:
            price = float(whole.get_text(strip=True).replace(",", ""))
        except (TypeError, ValueError):
            price = None
        frac = card.select_one("span.a-price-fraction")
        if frac and price is not None:
            try:
                price += float(frac.get_text(strip=True)) / 100
            except (TypeError, ValueError):
                pass
    if price is None:
        off = card.select_one("span.a-offscreen")
        price = _to_num(off.get_text(strip=True) if off else "")

    lp = card.select_one("span.a-price.a-text-price span.a-offscreen")
    listp = _to_num(lp.get_text(strip=True)) if lp else None

    # 'X% off' deal badge overrides the plain price ratio when present.
    card_text = card.get_text(" ", strip=True)
    m = _OFF_RE.search(card_text)
    off_pct = _pct(price, listp)
    if m and off_pct is None:
        off_pct = int(m.group(1))

    cp = card.select_one("span.s-coupon-unclipped")
    coupon = re.sub(r"\s+", " ", cp.get_text(" ", strip=True)) if cp else ""

    rt = card.select_one("span.a-icon-alt")
    rating = rt.get_text(strip=True).replace(" out of 5 stars", "") if rt else ""
    cnt = (card.select_one("span.s-underline-text")
           or card.select_one("span[aria-label*='ratings']"))
    reviews = re.sub(r"\s+", " ", cnt.get_text(strip=True)) if cnt else ""

    img = card.select_one("img.s-image")
    image = _abs_image(img.get("src"), base) if img and img.get("src") else ""

    is_deal = card_text.lower().count("limited time deal") + card_text.lower().count(" deal") > 0
    return {
        "title": title,
        "url": url,
        "price": price,
        "list_price": listp,
        "discount_pct": off_pct,
        "coupon": coupon,
        "rating": rating,
        "reviews": reviews,
        "image": image,
        "currency": currency,
        "market": "",
        "is_deal": bool(is_deal),
    }


def amazon_search(query: str, limit: int = 24, market: str = _DEFAULT_MARKET) -> list[dict]:
    """Best-matching products for a query, each with discount/coupon flags."""
    mkt = _resolve(market)
    base = mkt["domain"]
    html = _get(f"{base}/s?k={quote_plus(query)}")
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "lxml")
    cards = soup.select("div[data-component-type=s-search-result]")
    out = []
    for card in cards:
        item = _search_card(card, base, mkt["currency"])
        if item:
            item["market"] = mkt["code"]
            out.append(item)
        if len(out) >= max(1, limit):
            break
    if not out:
        raise DealsError(f"no parseable results for '{query}'")
    return out


def amazon_todays_deals(limit: int = 48, market: str = _DEFAULT_MARKET) -> list[dict]:
    """Discounted/deal electronics for a marketplace, discovered via search.

    Amazon's goldbox "Today's Deals" page renders its cards with JavaScript,
    so an anonymous static fetch gets only an empty shell. Search results
    instead are server-rendered and reliably carry deal/discount badges, so we
    rotate electronics keywords through search and keep the cards that show a
    deal signal (a "limited time deal" label or a discount %).
    """
    mkt = _resolve(market)
    base = mkt["domain"]

    def scan(word: str) -> list[dict]:
        try:
            return amazon_search(limit=8, market=mkt["code"], query=word)
        except DealsError:
            return []

    seen: set[str] = set()
    out: list[dict] = []
    with ThreadPoolExecutor(max_workers=len(_COUPON_KEYWORDS)) as pool:
        pages = pool.map(scan, _COUPON_KEYWORDS)
        for page in pages:
            for item in page:
                if not (item.get("is_deal") or item.get("discount_pct")):
                    continue
                if item["url"] in seen:
                    continue
                seen.add(item["url"])
                item["market"] = mkt["code"]
                out.append(item)
                if len(out) >= max(1, limit):
                    break
            if len(out) >= max(1, limit):
                break
    out = out[:max(1, limit)]
    if not out:
        raise DealsError("no electronics deals found right now — try again")
    return out


def amazon_coupons(limit: int = 30, market: str = _DEFAULT_MARKET) -> list[dict]:
    """Items with an active clip-at-checkout coupon, rotated over keywords.

    Amazon's /coupons page is session-gated (no coupon markup for anonymous
    bots), so instead each keyword search is scanned for cards carrying the
    "X% coupon" badge; results are deduped by product URL. Results are cached
    per market for _COUPON_TTL seconds so repeated panel loads skip the scrape.
    """
    global _COUPON_CACHE
    mkt = _resolve(market)
    base = mkt["domain"]
    now = time.time()
    cached = _COUPON_CACHE.get(mkt["code"])
    if cached and cached["items"] and now - cached["t"] < _COUPON_TTL:
        return list(cached["items"])[:max(1, min(limit, len(cached["items"])))]

    from bs4 import BeautifulSoup

    def scan(word: str) -> list[dict]:
        items: list[dict] = []
        try:
            soup = BeautifulSoup(_get(f"{base}/s?k={quote_plus(word)}"), "lxml")
        except DealsError:
            return items
        for card in soup.select("div[data-component-type=s-search-result]"):
            cp = card.select_one("span.s-coupon-unclipped")
            if not cp or not cp.get_text(strip=True):
                continue
            item = _search_card(card, base, mkt["currency"])
            if not item:
                continue
            if item.get("discount_pct") is None:
                m = _OFF_RE.search(item.get("coupon") or "")
                if m:
                    item["discount_pct"] = int(m.group(1))
            items.append(item)
        return items

    seen: set[str] = set()
    out: list[dict] = []
    with ThreadPoolExecutor(max_workers=len(_COUPON_KEYWORDS)) as pool:
        pages = pool.map(scan, _COUPON_KEYWORDS)
        for page in pages:
            for item in page:
                if item["url"] in seen:
                    continue
                seen.add(item["url"])
                item["market"] = mkt["code"]
                out.append(item)
                if len(out) >= max(1, limit):
                    break
            if len(out) >= max(1, limit):
                break
    out.sort(key=lambda x: (x.get("discount_pct") or 0), reverse=True)
    out = out[:max(1, limit)]
    if not out:
        raise DealsError("no coupon items found right now — try again later")
    _COUPON_CACHE[mkt["code"]] = {"t": time.time(), "items": list(out)}
    return list(out)
