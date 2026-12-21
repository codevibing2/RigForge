"""Core scraper abstractions: StoreListing dataclass, rate limiting, retries & HTTP base class."""

from __future__ import annotations

import asyncio
import gzip
import json
import random
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

try:
    import httpx  # type: ignore[import-not-found]

    HAS_HTTPX = True
except ImportError:
    httpx = None  # type: ignore[assignment]
    HAS_HTTPX = False

try:
    from bs4 import BeautifulSoup  # type: ignore[import-not-found]

    HAS_BS4 = True
except ImportError:
    BeautifulSoup = None  # type: ignore[assignment]
    HAS_BS4 = False


BROWSER_USER_AGENTS: Tuple[str, ...] = (
    (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
    ),
    (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
    ),
    (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36"
    ),
    (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:134.0) "
        "Gecko/20100101 Firefox/134.0"
    ),
)

DEFAULT_HEADERS: Dict[str, str] = {
    "User-Agent": BROWSER_USER_AGENTS[0],
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.8,*/*;q=0.7",
    "Accept-Language": "en-IN,en-US;q=0.9,en;q=0.8",
    "Accept-Encoding": "gzip, deflate",
    "Cache-Control": "no-cache",
    "DNT": "1",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
}


def clean_price(val: Any) -> float:
    """Parse numeric or formatted currency strings (e.g., '₹1,24,999.00') into a float."""
    if val is None or isinstance(val, bool):
        return 0.0
    if isinstance(val, (int, float)):
        return float(val) if val == val else 0.0  # guard NaN
    cleaned = str(val).replace(",", "").strip()
    match = re.search(r"(\d+(?:\.\d{1,2})?)", cleaned)
    return float(match.group(1)) if match else 0.0


def extract_jsonld_products(html_text: str) -> List[Dict[str, Any]]:
    """Extract schema.org Product nodes from JSON-LD <script> tags without heavy dependencies."""
    results: List[Dict[str, Any]] = []
    if not html_text:
        return results
    scripts = re.findall(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        html_text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    for raw in scripts:
        raw = raw.strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue

        stack: List[Any] = [data]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, dict):
                node_type = node.get("@type", "")
                if isinstance(node_type, list):
                    type_str = " ".join(str(x) for x in node_type).lower()
                else:
                    type_str = str(node_type).lower()
                if "product" in type_str:
                    results.append(node)
                if "@graph" in node and isinstance(node["@graph"], list):
                    stack.extend(node["@graph"])
                if "itemlistelement" in {k.lower() for k in node}:
                    for el in node.get("itemListElement", []):
                        if isinstance(el, dict):
                            item = el.get("item", el)
                            if isinstance(item, dict):
                                stack.append(item)
    return results


@dataclass
class StoreListing:
    """Normalized product listing emitted by any RigForge store scraper plugin."""

    retailer: str
    title: str
    price_inr: float
    in_stock: bool
    url: str
    sku: str = ""
    category: str = ""
    raw_specs: Dict[str, Any] = field(default_factory=dict)

    # Optional enriched metadata for multi-region/fuller store data
    mrp_inr: float = 0.0
    stock_text: str = ""
    shipping_inr: float = 0.0
    image_url: str = ""
    vendor: str = ""
    mpn: str = ""
    currency: str = "INR"
    region: str = "IN"

    def __post_init__(self) -> None:
        self.retailer = str(self.retailer or "").strip()
        self.title = str(self.title or "").strip()
        self.price_inr = round(clean_price(self.price_inr), 2)
        self.in_stock = bool(self.in_stock)
        self.url = str(self.url or "").strip()
        self.sku = str(self.sku or "").strip()
        self.category = str(self.category or "").strip().lower()
        if not isinstance(self.raw_specs, dict):
            self.raw_specs = {}
        self.mrp_inr = round(clean_price(self.mrp_inr), 2)
        self.shipping_inr = round(clean_price(self.shipping_inr), 2)
        self.image_url = str(self.image_url or "").strip()
        self.vendor = str(self.vendor or "").strip()
        self.mpn = str(self.mpn or "").strip()
        self.currency = str(self.currency or "INR").strip().upper()
        self.region = str(self.region or "IN").strip().upper()
        if not self.stock_text:
            self.stock_text = "In Stock" if self.in_stock else "Out of Stock"

    def is_valid(self) -> bool:
        return bool(self.retailer and self.title and self.price_inr > 0)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "retailer": self.retailer,
            "title": self.title,
            "price_inr": self.price_inr,
            "in_stock": self.in_stock,
            "url": self.url,
            "sku": self.sku,
            "category": self.category,
            "raw_specs": dict(self.raw_specs),
            "mrp_inr": self.mrp_inr,
            "stock_text": self.stock_text,
            "shipping_inr": self.shipping_inr,
            "image_url": self.image_url,
            "vendor": self.vendor,
            "mpn": self.mpn,
            "currency": self.currency,
            "region": self.region,
        }


class RateLimiter:
    """Thread-safe and async-safe request pace controller with optional jitter."""

    def __init__(self, requests_per_second: float = 1.0, jitter: float = 0.0) -> None:
        self.requests_per_second = max(0.0, float(requests_per_second))
        self.min_interval = (1.0 / self.requests_per_second) if self.requests_per_second > 0 else 0.0
        self.jitter = max(0.0, float(jitter))
        self._lock = threading.Lock()
        self._next_allowed = 0.0

    def _reserve_delay(self) -> float:
        if self.min_interval <= 0.0:
            return 0.0
        with self._lock:
            now = time.monotonic()
            wait = max(0.0, self._next_allowed - now)
            extra = random.uniform(0.0, self.jitter) if self.jitter > 0 else 0.0
            scheduled = max(now, self._next_allowed)
            self._next_allowed = scheduled + self.min_interval + extra
            return wait

    def acquire(self) -> None:
        delay = self._reserve_delay()
        if delay > 0:
            time.sleep(delay)

    async def aacquire(self) -> None:
        delay = self._reserve_delay()
        if delay > 0:
            await asyncio.sleep(delay)


class HTTPStatusError(RuntimeError):
    """Lightweight transport-agnostic HTTP error with status code and Retry-After metadata."""

    def __init__(self, status_code: int, url: str, message: str = "", retry_after: Optional[str] = None) -> None:
        self.status_code = int(status_code)
        self.url = url
        self.retry_after = retry_after
        super().__init__(message or f"HTTP {status_code} for {url}")


class BaseScraper(ABC):
    """Abstract base class for independent RigForge store scraper plugins.

    Subclasses placed in ``backend/scrapers/`` are auto-discovered by
    ``backend.scrapers.registry`` as long as ``store_id`` is defined and
    ``is_template`` is ``False``.
    """

    # Plugin identity & catalog metadata
    store_id: str = ""
    retailer_name: str = ""
    base_url: str = ""
    region: str = "IN"
    currency: str = "INR"
    enabled: bool = True
    is_template: bool = False
    supported_categories: Tuple[str, ...] = ()

    # Networking & politeness defaults
    rate_limit_rps: float = 1.0
    rate_limit_jitter: float = 0.1
    timeout: float = 15.0
    max_retries: int = 3
    backoff_base: float = 1.0
    backoff_max: float = 30.0
    retry_statuses: Tuple[int, ...] = (429, 500, 502, 503, 504)
    use_httpx: bool = True

    def __init__(
        self,
        config: Optional[Dict[str, Any]] = None,
        *,
        rate_limit_rps: Optional[float] = None,
        timeout: Optional[float] = None,
        max_retries: Optional[int] = None,
        backoff_base: Optional[float] = None,
        headers: Optional[Dict[str, str]] = None,
        sync_fetcher: Optional[Callable[[str, Dict[str, str], float], str]] = None,
        async_fetcher: Optional[Callable[[str, Dict[str, str], float], Any]] = None,
        use_httpx: Optional[bool] = None,
    ) -> None:
        self.config: Dict[str, Any] = dict(config or {})
        rps = (
            rate_limit_rps
            if rate_limit_rps is not None
            else float(self.config.get("rate_limit_rps", self.rate_limit_rps))
        )
        jitter = float(self.config.get("rate_limit_jitter", self.rate_limit_jitter))
        self.timeout = float(timeout if timeout is not None else self.config.get("timeout", self.timeout))
        self.max_retries = int(
            max_retries if max_retries is not None else self.config.get("max_retries", self.max_retries)
        )
        self.backoff_base = float(
            backoff_base if backoff_base is not None else self.config.get("backoff_base", self.backoff_base)
        )
        self.use_httpx = self.use_httpx if use_httpx is None else bool(use_httpx)
        self.custom_headers: Dict[str, str] = dict(self.config.get("headers") or {})
        if headers:
            self.custom_headers.update(headers)

        self.rate_limiter = RateLimiter(requests_per_second=rps, jitter=jitter)
        self._sync_fetcher = sync_fetcher
        self._async_fetcher = async_fetcher
        self._ua_index = 0
        self._client_lock = threading.Lock()
        self._httpx_client: Any = None
        self._httpx_async_client: Any = None

    def __enter__(self) -> "BaseScraper":
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        self.close()

    def close(self) -> None:
        """Close any open synchronous HTTP session cleanly."""
        with self._client_lock:
            if self._httpx_client is not None:
                try:
                    self._httpx_client.close()
                except Exception:
                    pass
                self._httpx_client = None

    async def aclose(self) -> None:
        """Close any open asynchronous HTTP session cleanly."""
        if self._httpx_async_client is not None:
            try:
                await self._httpx_async_client.aclose()
            except Exception:
                pass
            self._httpx_async_client = None
        self.close()

    # ------------------------------------------------------------------
    # Headers, URL building & backoff
    # ------------------------------------------------------------------

    def build_headers(
        self,
        extra_headers: Optional[Dict[str, str]] = None,
        *,
        accept: Optional[str] = None,
        rotate_ua: bool = True,
    ) -> Dict[str, str]:
        headers = dict(DEFAULT_HEADERS)
        if rotate_ua and BROWSER_USER_AGENTS:
            headers["User-Agent"] = BROWSER_USER_AGENTS[self._ua_index % len(BROWSER_USER_AGENTS)]
            self._ua_index += 1
        if self.base_url:
            headers.setdefault("Referer", self.base_url.rstrip("/") + "/")
        if accept:
            headers["Accept"] = accept
        if self.custom_headers:
            headers.update(self.custom_headers)
        if extra_headers:
            headers.update(extra_headers)
        return headers

    @staticmethod
    def _append_params(url: str, params: Optional[Dict[str, Any]]) -> str:
        if not params:
            return url
        parsed = urllib.parse.urlsplit(url)
        existing = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        for k, v in params.items():
            if v is not None:
                existing.append((str(k), str(v)))
        query = urllib.parse.urlencode(existing)
        return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query, parsed.fragment))

    def _compute_backoff(self, attempt: int, retry_after: Optional[str] = None) -> float:
        if retry_after:
            try:
                parsed = float(retry_after.strip())
                if parsed >= 0:
                    return min(parsed, self.backoff_max)
            except ValueError:
                pass
        base = self.backoff_base * (2 ** attempt)
        jitter = random.uniform(0.0, min(0.5, base * 0.25)) if base > 0 else 0.0
        return min(self.backoff_max, base + jitter)

    def _is_retryable(self, exc: Exception) -> Tuple[bool, Optional[str]]:
        if isinstance(exc, HTTPStatusError):
            return exc.status_code in self.retry_statuses, exc.retry_after
        if isinstance(exc, urllib.error.HTTPError):
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            return exc.code in self.retry_statuses, retry_after
        if isinstance(exc, (urllib.error.URLError, TimeoutError, ConnectionError, OSError)):
            return True, None
        if HAS_HTTPX and httpx is not None:
            if isinstance(exc, httpx.HTTPStatusError):
                code = exc.response.status_code
                retry_after = exc.response.headers.get("Retry-After")
                return code in self.retry_statuses, retry_after
            if isinstance(exc, (httpx.TimeoutException, httpx.TransportError)):
                return True, None
        return False, None

    # ------------------------------------------------------------------
    # Low-level transport (httpx when available, stdlib urllib fallback)
    # ------------------------------------------------------------------

    def _get_httpx_client(self) -> Any:
        with self._client_lock:
            if self._httpx_client is None:
                self._httpx_client = httpx.Client(
                    follow_redirects=True,
                    timeout=self.timeout,
                )
            return self._httpx_client

    def _get_httpx_async_client(self) -> Any:
        if self._httpx_async_client is None:
            self._httpx_async_client = httpx.AsyncClient(
                follow_redirects=True,
                timeout=self.timeout,
            )
        return self._httpx_async_client

    @staticmethod
    def _decode_urllib_body(raw: bytes, headers: Any) -> str:
        encoding = (headers.get("Content-Encoding") or "").lower().strip()
        if "gzip" in encoding:
            try:
                raw = gzip.decompress(raw)
            except OSError:
                pass
        elif "deflate" in encoding:
            try:
                raw = zlib.decompress(raw)
            except zlib.error:
                try:
                    raw = zlib.decompress(raw, -zlib.MAX_WBITS)
                except zlib.error:
                    pass
        charset = headers.get_content_charset() or "utf-8"
        return raw.decode(charset, errors="replace")

    def _raw_sync_get(self, url: str, headers: Dict[str, str], timeout: float) -> str:
        if self._sync_fetcher is not None:
            return self._sync_fetcher(url, headers, timeout)

        if self.use_httpx and HAS_HTTPX and httpx is not None:
            client = self._get_httpx_client()
            resp = client.get(url, headers=headers, timeout=timeout)
            if resp.status_code >= 400:
                raise HTTPStatusError(
                    resp.status_code,
                    url,
                    f"HTTP {resp.status_code} for {url}",
                    retry_after=resp.headers.get("Retry-After"),
                )
            return resp.text

        req = urllib.request.Request(url, headers=headers)
        ctx = ssl.create_default_context()
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                raw = resp.read()
                return self._decode_urllib_body(raw, resp.headers)
        except urllib.error.HTTPError as exc:
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            raise HTTPStatusError(exc.code, url, f"HTTP {exc.code} for {url}", retry_after=retry_after) from exc

    async def _raw_async_get(self, url: str, headers: Dict[str, str], timeout: float) -> str:
        if self._async_fetcher is not None:
            result = self._async_fetcher(url, headers, timeout)
            if asyncio.iscoroutine(result):
                return await result
            return str(result)

        if self._sync_fetcher is not None:
            loop = asyncio.get_running_loop()
            return await loop.run_in_executor(None, self._sync_fetcher, url, headers, timeout)

        if self.use_httpx and HAS_HTTPX and httpx is not None:
            client = self._get_httpx_async_client()
            resp = await client.get(url, headers=headers, timeout=timeout)
            if resp.status_code >= 400:
                raise HTTPStatusError(
                    resp.status_code,
                    url,
                    f"HTTP {resp.status_code} for {url}",
                    retry_after=resp.headers.get("Retry-After"),
                )
            return resp.text

        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self._raw_sync_get, url, headers, timeout)

    # ------------------------------------------------------------------
    # Public sync / async HTTP + HTML parsing helpers
    # ------------------------------------------------------------------

    def fetch_text(
        self,
        url: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None,
        accept: Optional[str] = None,
    ) -> str:
        """Synchronously fetch a URL with rate limiting, browser headers, and retry backoff."""
        full_url = self._append_params(url, params)
        req_timeout = float(timeout if timeout is not None else self.timeout)
        attempts = max(1, self.max_retries + 1)
        last_exc: Optional[Exception] = None

        for attempt in range(attempts):
            self.rate_limiter.acquire()
            req_headers = self.build_headers(headers, accept=accept)
            try:
                return self._raw_sync_get(full_url, req_headers, req_timeout)
            except Exception as exc:
                last_exc = exc
                retryable, retry_after = self._is_retryable(exc)
                if not retryable or attempt + 1 >= attempts:
                    raise
                delay = self._compute_backoff(attempt, retry_after)
                if delay > 0:
                    time.sleep(delay)

        assert last_exc is not None
        raise last_exc

    def fetch_json(
        self,
        url: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> Any:
        text = self.fetch_text(
            url,
            params=params,
            headers=headers,
            timeout=timeout,
            accept="application/json,text/plain,*/*;q=0.8",
        )
        return json.loads(text)

    def parse_html(self, html_text: str, parser: str = "html.parser") -> Any:
        """Parse HTML using BeautifulSoup (stdlib html.parser by default so no C extensions are required)."""
        if not HAS_BS4 or BeautifulSoup is None:
            raise RuntimeError(
                "BeautifulSoup (beautifulsoup4) is not installed in this Python environment. "
                "Install beautifulsoup4 or parse HTML with extract_jsonld_products()/regex."
            )
        return BeautifulSoup(html_text, parser)

    def fetch_soup(
        self,
        url: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None,
        parser: str = "html.parser",
    ) -> Any:
        html_text = self.fetch_text(url, params=params, headers=headers, timeout=timeout)
        return self.parse_html(html_text, parser=parser)

    async def afetch_text(
        self,
        url: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None,
        accept: Optional[str] = None,
    ) -> str:
        """Asynchronously fetch a URL with rate limiting, browser headers, and retry backoff."""
        full_url = self._append_params(url, params)
        req_timeout = float(timeout if timeout is not None else self.timeout)
        attempts = max(1, self.max_retries + 1)
        last_exc: Optional[Exception] = None

        for attempt in range(attempts):
            await self.rate_limiter.aacquire()
            req_headers = self.build_headers(headers, accept=accept)
            try:
                return await self._raw_async_get(full_url, req_headers, req_timeout)
            except Exception as exc:
                last_exc = exc
                retryable, retry_after = self._is_retryable(exc)
                if not retryable or attempt + 1 >= attempts:
                    raise
                delay = self._compute_backoff(attempt, retry_after)
                if delay > 0:
                    await asyncio.sleep(delay)

        assert last_exc is not None
        raise last_exc

    async def afetch_json(
        self,
        url: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> Any:
        text = await self.afetch_text(
            url,
            params=params,
            headers=headers,
            timeout=timeout,
            accept="application/json,text/plain,*/*;q=0.8",
        )
        return json.loads(text)

    async def afetch_soup(
        self,
        url: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None,
        parser: str = "html.parser",
    ) -> Any:
        html_text = await self.afetch_text(url, params=params, headers=headers, timeout=timeout)
        return self.parse_html(html_text, parser=parser)

    # ------------------------------------------------------------------
    # Store & listing helpers
    # ------------------------------------------------------------------

    def shipping_for_price(self, price_native: float) -> float:
        fee = float(self.config.get("shipping_fee", 0) or 0)
        free_above = float(self.config.get("free_shipping_above", 0) or 0)
        if free_above > 0 and price_native >= free_above:
            return 0.0
        return fee

    def make_listing(
        self,
        *,
        title: str,
        price_inr: Any,
        in_stock: bool,
        url: str,
        sku: str = "",
        category: str = "",
        raw_specs: Optional[Dict[str, Any]] = None,
        mrp_inr: Any = 0.0,
        stock_text: str = "",
        shipping_inr: Optional[float] = None,
        image_url: str = "",
        vendor: str = "",
        mpn: str = "",
    ) -> StoreListing:
        price_val = clean_price(price_inr)
        ship = self.shipping_for_price(price_val) if shipping_inr is None else float(shipping_inr)
        return StoreListing(
            retailer=self.store_id or self.retailer_name,
            title=title,
            price_inr=price_val,
            in_stock=in_stock,
            url=url or self.base_url,
            sku=sku,
            category=category,
            raw_specs=dict(raw_specs or {}),
            mrp_inr=clean_price(mrp_inr),
            stock_text=stock_text,
            shipping_inr=ship,
            image_url=image_url,
            vendor=vendor,
            mpn=mpn,
            currency=self.currency,
            region=self.region,
        )

    @classmethod
    def metadata(cls) -> Dict[str, Any]:
        return {
            "store_id": cls.store_id,
            "retailer_name": cls.retailer_name or cls.store_id,
            "base_url": cls.base_url,
            "region": cls.region,
            "currency": cls.currency,
            "enabled": bool(cls.enabled),
            "is_template": bool(cls.is_template),
            "supported_categories": list(cls.supported_categories),
            "rate_limit_rps": cls.rate_limit_rps,
            "class_name": cls.__name__,
            "module": cls.__module__,
        }

    def store_record(self) -> Dict[str, Any]:
        """Return a dict compatible with ``Database.upsert_store``."""
        return {
            "id": self.store_id,
            "name": self.retailer_name or self.store_id,
            "region": self.region,
            "currency": self.currency,
            "platform": "plugin",
            "base_url": self.base_url,
            "config": dict(self.config),
            "enabled": bool(self.enabled),
        }

    # ------------------------------------------------------------------
    # Abstract scraping interface
    # ------------------------------------------------------------------

    @abstractmethod
    def scrape(self, categories: Optional[Sequence[str]] = None) -> List[StoreListing]:
        """Scrape store listings synchronously and return normalized ``StoreListing`` objects."""

    async def ascrape(self, categories: Optional[Sequence[str]] = None) -> List[StoreListing]:
        """Async scrape entry point (override in async-native plugins)."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self.scrape, categories)
