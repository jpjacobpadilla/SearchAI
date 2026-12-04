import asyncio
import ipaddress
import socket
import subprocess
from typing import overload
from urllib.parse import urlparse

from .proxy import Proxy
from .utils import valid_type

from playwright.async_api import async_playwright, Browser as AsyncBrowser, Error as PlaywrightError


PLAYWRIGHT_CONFIG = {
    'user_agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
    'viewport': {'width': 1280, 'height': 720},
    'locale': 'en-US',
}


@overload
def get_page_sync(url: str, proxy: Proxy | None) -> str: ...
@overload
def get_page_sync(url: list[str], proxy: Proxy | None) -> list[str]: ...
@overload
async def get_page(url: str, proxy: Proxy | None) -> str: ...
@overload
async def get_page(url: list[str], proxy: Proxy | None) -> list[str]: ...


def get_page_sync(url: str | list[str], proxy: Proxy | None) -> str | list[str]:
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            import nest_asyncio

            nest_asyncio.apply()
            return asyncio.run(get_page(url, proxy))
        else:
            return loop.run_until_complete(get_page(url, proxy))
    except RuntimeError:
        return asyncio.run(get_page(url, proxy))


async def get_page(url: str | list[str], proxy: Proxy | None) -> str | list[str]:
    semaphore = asyncio.Semaphore(8)
    url_list = url if isinstance(url, list) else [url]

    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(
                headless=True, proxy=proxy.to_playwright_proxy() if proxy else None
            )

            # With a proxy, DNS is resolved remotely, so only literal IPs and localhost can be checked here.
            tasks = [_get_page_source(url, semaphore, browser, resolve_dns=proxy is None) for url in url_list]
            results = await asyncio.gather(*tasks)
            await browser.close()

            return results[0] if isinstance(url, str) else results

    except PlaywrightError:
        print("Playwright browser not found. Running 'playwright install'...")
        subprocess.run(['playwright', 'install', 'chromium'], check=True)
        return await get_page(url, proxy)


NAT64_PREFIX = ipaddress.ip_network('64:ff9b::/96')


def _is_global(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    # IPv6 forms that embed an IPv4 address (::ffff:a.b.c.d, NAT64, 6to4) reach that IPv4 host, so judge it instead
    if isinstance(address, ipaddress.IPv6Address):
        embedded = address.ipv4_mapped or address.sixtofour
        if embedded is None and address in NAT64_PREFIX:
            embedded = ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
        if embedded is not None:
            return embedded.is_global
    return address.is_global


async def _is_public_url(url: str, resolve_dns: bool) -> bool:
    """
    Search results (and anything they redirect to) are untrusted, so don't let them reach
    localhost, private networks, or cloud metadata endpoints like 169.254.169.254.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https', 'ws', 'wss'):
        return True

    host = parsed.hostname
    if not host:
        return False

    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        if host == 'localhost' or host.endswith('.localhost'):
            return False
        if not resolve_dns:
            return True

        try:
            infos = await asyncio.get_running_loop().getaddrinfo(host, None)
        except socket.gaierror:
            return False
        addresses = [ipaddress.ip_address(info[4][0]) for info in infos]

    return all(_is_global(address) for address in addresses)


async def _get_page_source(url: str, semaphore: asyncio.Semaphore, browser: AsyncBrowser, resolve_dns: bool) -> str:
    if not valid_type(url):
        return ''

    async def block_internal_requests(route):
        if await _is_public_url(route.request.url, resolve_dns):
            await route.continue_()
        else:
            await route.abort('blockedbyclient')

    async with semaphore:
        context = await browser.new_context(**PLAYWRIGHT_CONFIG)
        await context.route('**/*', block_internal_requests)
        page = await context.new_page()

        try:
            await page.goto(url, wait_until='domcontentloaded', timeout=6000)
            await page.wait_for_timeout(2000)  # Wait an extra 2s for JS to populate content
        except Exception:
            page_source = ''
        else:
            # Routes don't see redirects, so also check where the page ended up
            page_source = await page.content() if await _is_public_url(page.url, resolve_dns) else ''

        await page.close()
        await context.close()
        return page_source
