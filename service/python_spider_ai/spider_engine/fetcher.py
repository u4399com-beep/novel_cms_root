"""
SmartFetcher with browser fingerprint rotation, proxy pool,
per-domain rate limiting, block detection, and exponential backoff retry.
"""

import asyncio
import hashlib
import ipaddress
import logging
import random
import socket
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# User-Agent pool
# ---------------------------------------------------------------------------

USER_AGENTS = [
    # Chrome on Windows
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    # Chrome on macOS
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    # Firefox on Windows
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:126.0) Gecko/20100101 Firefox/126.0",
    # Firefox on macOS
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14.5; rv:126.0) Gecko/20100101 Firefox/126.0",
    # Edge on Windows
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36 Edg/125.0.0.0",
    # Safari on macOS
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari/605.1.15",
    # Mobile Chrome on Android
    "Mozilla/5.0 (Linux; Android 14; Pixel 8 Pro) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.6422.34 Mobile Safari/537.36",
    # Mobile Safari on iPhone
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1",
]

ACCEPT_LANGUAGES = [
    "zh-CN,zh;q=0.9,en;q=0.8",
    "zh-TW,zh;q=0.9,en;q=0.8",
    "en-US,en;q=0.9,zh-CN;q=0.8",
]


@dataclass
class Fingerprint:
    """Browser fingerprint attributes."""
    user_agent: str
    accept_language: str
    accept: str = "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8"
    accept_encoding: str = "gzip, deflate, br"
    sec_ch_ua: str = '"Google Chrome";v="125", "Chromium";v="125", "Not?A_Brand";v="24"'
    sec_ch_ua_platform: str = '"Windows"'
    upgrade_insecure_requests: str = "1"
    dnt: str = "0"


class FingerprintRotator:
    """Rotates browser fingerprints on each request."""

    def get_random(self) -> Fingerprint:
        """Return a random browser fingerprint."""
        return Fingerprint(
            user_agent=random.choice(USER_AGENTS),
            accept_language=random.choice(ACCEPT_LANGUAGES),
            sec_ch_ua_platform=random.choice(['"Windows"', '"macOS"', '"Linux"']),
        )

    def get_headers(self) -> Dict[str, str]:
        """Return a random set of request headers."""
        fp = self.get_random()
        return {
            'User-Agent': fp.user_agent,
            'Accept': fp.accept,
            'Accept-Language': fp.accept_language,
            'Accept-Encoding': fp.accept_encoding,
            'Sec-CH-UA': fp.sec_ch_ua,
            'Sec-CH-UA-Platform': fp.sec_ch_ua_platform,
            'Upgrade-Insecure-Requests': fp.upgrade_insecure_requests,
            'DNT': fp.dnt,
            'Cache-Control': 'no-cache',
        }


# ---------------------------------------------------------------------------
# Proxy pool
# ---------------------------------------------------------------------------

@dataclass
class Proxy:
    """A proxy entry."""
    url: str
    protocol: str  # http, https, socks5
    username: Optional[str] = None
    password: Optional[str] = None
    failures: int = 0
    last_used: float = 0.0
    cooldown_until: float = 0.0


class ProxyPool:
    """Manages a pool of proxies with failure tracking."""

    def __init__(self, proxy_list: List[str], max_failures: int = 3, cooldown: int = 300):
        self._proxies: List[Proxy] = []
        self._max_failures = max_failures
        self._cooldown = cooldown
        self._lock = asyncio.Lock()

        for proxy_url in proxy_list:
            self._proxies.append(Proxy(url=proxy_url, protocol='http'))

    @property
    def has_proxies(self) -> bool:
        return len(self._proxies) > 0

    async def get_proxy(self) -> Optional[str]:
        """Get the next available proxy URL."""
        async with self._lock:
            now = time.monotonic()
            available = [
                p for p in self._proxies
                if p.failures < self._max_failures and now >= p.cooldown_until
            ]
            if not available:
                return None

            proxy = random.choice(available)
            proxy.last_used = now
            return proxy.url

    async def mark_failure(self, proxy_url: str):
        """Mark a proxy as failed."""
        async with self._lock:
            for p in self._proxies:
                if p.url == proxy_url:
                    p.failures += 1
                    if p.failures >= self._max_failures:
                        p.cooldown_until = time.monotonic() + self._cooldown
                        logger.warning("Proxy %s disabled for %ds after %d failures",
                                       proxy_url, self._cooldown, p.failures)
                    break

    async def mark_success(self, proxy_url: str):
        """Reset failure count on success."""
        async with self._lock:
            for p in self._proxies:
                if p.url == proxy_url:
                    p.failures = 0
                    break

    async def get_stats(self) -> Dict[str, Any]:
        """Return proxy pool statistics."""
        async with self._lock:
            active = sum(1 for p in self._proxies if p.failures < self._max_failures)
            return {
                'total': len(self._proxies),
                'active': active,
                'disabled': len(self._proxies) - active,
            }


# ---------------------------------------------------------------------------
# Per-domain rate limiter
# ---------------------------------------------------------------------------

@dataclass
class DomainState:
    """Rate-limiting state for a single domain."""
    last_request: float = 0.0
    request_count: int = 0
    window_start: float = 0.0


class DomainRateLimiter:
    """Per-domain rate limiting with sliding window."""

    def __init__(self, default_delay: float = 0.2, max_per_minute: int = 30):
        self._default_delay = default_delay
        self._max_per_minute = max_per_minute
        self._domains: Dict[str, DomainState] = {}
        self._lock = asyncio.Lock()

    async def wait(self, domain: str, custom_delay: Optional[float] = None):
        """Wait if necessary to respect rate limits for a domain."""
        # Compute required wait time under lock, then sleep outside
        async with self._lock:
            now = time.monotonic()
            state = self._domains.get(domain)

            if state is None:
                state = DomainState(last_request=0.0, request_count=0, window_start=now)
                self._domains[domain] = state

            delay = custom_delay if custom_delay is not None else self._default_delay

            # Enforce per-minute limit
            if now - state.window_start >= 60.0:
                state.request_count = 0
                state.window_start = now

            rate_limit_wait = 0.0
            if state.request_count >= self._max_per_minute:
                rate_limit_wait = 60.0 - (now - state.window_start) + 0.1

            # Enforce per-request delay
            elapsed = now - state.last_request
            delay_wait = delay - elapsed if elapsed < delay else 0.0

        # Sleep outside the lock to avoid blocking other waiters
        total_wait = max(rate_limit_wait, delay_wait)
        if total_wait > 0:
            logger.debug("Domain %s: waiting %.1fs (rate_limit=%.1f, delay=%.1f)",
                         domain, total_wait, rate_limit_wait, delay_wait)
            await asyncio.sleep(total_wait)

        # Re-acquire lock for state mutation
        async with self._lock:
            state = self._domains[domain]
            state.last_request = time.monotonic()
            state.request_count += 1


# ---------------------------------------------------------------------------
# Block detection patterns
# ---------------------------------------------------------------------------

BLOCK_PATTERNS = [
    "访问太过频繁",
    "请求过于频繁",
    "请稍后再试",
    "IP已被封锁",
    "访问被拒绝",
    "Access Denied",
    "Too Many Requests",
    "Request blocked",
    "captcha",
    "验证码",
    "安全验证",
    "请输入验证码",
    "您的访问已被限制",
    "检测到异常访问",
]


class BlockDetector:
    """Detects anti-spider blocks in response content."""

    @staticmethod
    def is_blocked(content: str, status_code: int) -> bool:
        """
        Check if the response indicates an anti-spider block.

        Args:
            content: Response body text.
            status_code: HTTP status code.

        Returns:
            True if the response appears to be blocked.
        """
        if status_code in (403, 429, 503):
            return True

        content_lower = content.lower()
        for pattern in BLOCK_PATTERNS:
            if pattern.lower() in content_lower:
                return True

        # Check for unusually small response (possible block page)
        if len(content) < 200 and status_code == 200:
            if any(kw in content_lower for kw in ['block', 'denied', 'forbidden', '禁止']):
                return True

        return False


# ---------------------------------------------------------------------------
# SmartFetcher
# ---------------------------------------------------------------------------

class SmartFetcher:
    """
    Smart HTTP fetcher with:
    - Browser fingerprint rotation
    - Proxy pool support
    - Per-domain rate limiting
    - Block detection
    - Exponential backoff retry
    """

    def __init__(
        self,
        proxy_pool: Optional[ProxyPool] = None,
        default_delay: float = 0.2,
        max_retries: int = 3,
        request_timeout: float = 30.0,
    ):
        self._proxy_pool = proxy_pool
        self._rate_limiter = DomainRateLimiter(default_delay=default_delay)
        self._fingerprinter = FingerprintRotator()
        self._max_retries = max_retries
        self._request_timeout = request_timeout
        self._block_detector = BlockDetector()

        self._client: Optional[httpx.AsyncClient] = None

    async def start(self):
        """Initialize the HTTP client."""
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(
                connect=10.0, read=self._request_timeout, write=10.0, pool=10.0
            ),
            limits=httpx.Limits(
                max_keepalive_connections=30,
                max_connections=100,
                keepalive_expiry=60.0,
            ),
            follow_redirects=True,
            max_redirects=5,
        )

    async def close(self):
        """Close the HTTP client."""
        if self._client:
            await self._client.aclose()
            self._client = None

    @staticmethod
    def _is_safe_url(url: str) -> bool:
        """SSRF protection: validate URL targets only public internet hosts."""
        if not url or not url.startswith(("http://", "https://")):
            return False
        try:
            parsed = urlparse(url)
            hostname = parsed.hostname
            if not hostname:
                return False
            # Block known-dangerous hostnames
            blocked = {"localhost", "127.0.0.1", "::1", "0.0.0.0",
                       "169.254.169.254", "metadata.google.internal"}
            if hostname.lower() in blocked:
                return False
            # Resolve and validate all addresses
            for res in socket.getaddrinfo(hostname, None):
                addr = ipaddress.ip_address(res[4][0])
                if addr.is_loopback or addr.is_link_local or addr.is_multicast:
                    return False
                if addr.is_private:
                    return False
            return True
        except (ValueError, socket.gaierror, OSError):
            return False

    async def fetch(
        self,
        url: str,
        method: str = "GET",
        headers: Optional[Dict[str, str]] = None,
        params: Optional[Dict[str, str]] = None,
        data: Optional[Dict[str, Any]] = None,
        encoding: Optional[str] = None,
        custom_delay: Optional[float] = None,
    ) -> httpx.Response:
        """
        Fetch a URL with retry logic, fingerprint rotation, and proxy support.
        Includes SSRF protection — blocks private/internal IP ranges.

        Raises:
            RuntimeError: If all retries are exhausted.
            ValueError: If URL targets internal/private network.
        """
        if not self._is_safe_url(url):
            raise ValueError(f"SSRF blocked: URL targets internal network: {url[:120]}")
        if not self._client:
            raise RuntimeError("Fetcher not started. Call start() first.")

        domain = urlparse(url).netloc

        last_exception: Optional[Exception] = None

        for attempt in range(1, self._max_retries + 1):
            # Rate limit
            await self._rate_limiter.wait(domain, custom_delay)

            # Build headers
            req_headers = self._fingerprinter.get_headers()
            if headers:
                req_headers.update(headers)

            # Add Referer for non-first attempts
            if attempt > 1:
                req_headers['Referer'] = f"{urlparse(url).scheme}://{domain}/"

            # Get proxy if available
            proxy_url = None
            if self._proxy_pool and self._proxy_pool.has_proxies:
                proxy_url = await self._proxy_pool.get_proxy()

            try:
                resp = await self._client.request(
                    method=method,
                    url=url,
                    headers=req_headers,
                    params=params,
                    data=data,
                    proxy=proxy_url,
                )

                # Read body for block detection
                if encoding:
                    resp.encoding = encoding
                content_text = resp.text

                # Block detection
                if self._block_detector.is_blocked(content_text, resp.status_code):
                    logger.warning(
                        "Block detected on %s (status=%d, attempt=%d/%d)",
                        url, resp.status_code, attempt, self._max_retries,
                    )
                    if proxy_url:
                        await self._proxy_pool.mark_failure(proxy_url)

                    # Exponential backoff
                    backoff = min(2 ** attempt, 60) + random.uniform(0, 2)
                    await asyncio.sleep(backoff)
                    continue

                if proxy_url:
                    await self._proxy_pool.mark_success(proxy_url)

                if resp.status_code >= 500:
                    logger.warning(
                        "Server error %d on %s (attempt %d/%d)",
                        resp.status_code, url, attempt, self._max_retries,
                    )
                    backoff = min(2 ** attempt, 30) + random.uniform(0, 1)
                    await asyncio.sleep(backoff)
                    continue

                return resp

            except (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError) as e:
                last_exception = e
                logger.warning(
                    "Request error on %s (attempt %d/%d): %s",
                    url, attempt, self._max_retries, e,
                )
                if proxy_url:
                    await self._proxy_pool.mark_failure(proxy_url)
                backoff = min(2 ** attempt, 30) + random.uniform(0, 1)
                await asyncio.sleep(backoff)

            except Exception as e:
                last_exception = e
                logger.error("Unexpected error on %s: %s", url, e)
                if proxy_url:
                    await self._proxy_pool.mark_failure(proxy_url)
                await asyncio.sleep(2 ** attempt)

        raise RuntimeError(
            f"Failed to fetch {url} after {self._max_retries} attempts: {last_exception}"
        )

    async def fetch_text(
        self,
        url: str,
        encoding: Optional[str] = None,
        **kwargs,
    ) -> str:
        """Fetch a URL and return the response text."""
        resp = await self.fetch(url, encoding=encoding, **kwargs)
        return resp.text

    async def fetch_html(
        self,
        url: str,
        **kwargs,
    ) -> str:
        """Fetch a URL and return as HTML text."""
        resp = await self.fetch(url, **kwargs)
        # Try to detect encoding from meta tags
        content = resp.text
        if not resp.encoding or resp.encoding.lower() == 'utf-8':
            # Look for charset in meta
            import re
            match = re.search(
                r'<meta[^>]+charset=["\']?([^"\'\s;>]+)', content[:1024], re.IGNORECASE
            )
            if match:
                try:
                    content = resp.content.decode(match.group(1))
                except (LookupError, UnicodeDecodeError):
                    pass
        return content

    async def get_stats(self) -> Dict[str, Any]:
        """Return fetcher statistics."""
        stats: Dict[str, Any] = {
            'max_retries': self._max_retries,
            'request_timeout': self._request_timeout,
        }
        if self._proxy_pool:
            stats['proxy'] = await self._proxy_pool.get_stats()
        return stats
