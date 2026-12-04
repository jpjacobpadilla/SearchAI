import time
import random
import asyncio
from functools import partial

import curl_cffi as curl
from curl_cffi.requests.exceptions import HTTPError
from tenacity import retry, stop_after_attempt, wait_fixed, retry_if_exception_type

from .proxy import Proxy
from .filters import Filters
from .exceptions import RateLimitedError
from .parse import parse_search
from .search_result import SearchResult, SearchResults, AsyncSearchResult, AsyncSearchResults


BASE_URL = 'https://lite.duckduckgo.com/lite/'
SLEEP_TIME = 0.25

HEADERS = {'origin': 'https://lite.duckduckgo.com', 'referer': 'https://lite.duckduckgo.com/'}

# DuckDuckGo throttles with a 202 bot-challenge page rather than an error status
RATE_LIMIT_STATUS_CODES = {202, 403, 429}
CHALLENGE_MARKERS = ('id="challenge-form"', 'anomaly-modal')

retry_curl = partial(
    retry,
    stop=stop_after_attempt(2),
    wait=wait_fixed(2),
    retry=retry_if_exception_type((HTTPError, RateLimitedError)),
    reraise=True,
)


def _check_response(resp) -> str:
    if resp.status_code in RATE_LIMIT_STATUS_CODES or any(marker in resp.text for marker in CHALLENGE_MARKERS):
        raise RateLimitedError(resp.status_code)

    resp.raise_for_status()
    return resp.text


def search(
    query: str = '',
    filters: Filters | None = None,
    count: int = 10,
    offset: int = 0,
    proxy: Proxy | None = None,
) -> SearchResults:
    results = SearchResults(results=[], _proxy=proxy)

    compiled_filters = filters.compile_filters() if filters else ''
    compiled_query = query + (f' {compiled_filters}' if compiled_filters else '')

    while len(results) < count:
        try:
            response = _request(compiled_query, filters, offset, proxy)
        except RateLimitedError as e:
            e.results = results
            raise
        new_results = parse_search(response)

        if not new_results:
            return results

        for new_result in new_results:
            results.append(SearchResult(**new_result, _proxy=proxy))
            if len(results) == count:
                return results

        offset += len(new_results)

        twenty_percent = SLEEP_TIME * 0.10
        time.sleep(random.uniform(SLEEP_TIME - twenty_percent, SLEEP_TIME + twenty_percent))

    return results


async def async_search(
    query: str = '',
    filters: Filters | None = None,
    count: int = 10,
    offset: int = 0,
    proxy: Proxy | None = None,
) -> AsyncSearchResults:
    results = AsyncSearchResults(results=[], _proxy=proxy)

    compiled_filters = filters.compile_filters() if filters else ''
    compiled_query = query + (f' {compiled_filters}' if compiled_filters else '')

    while len(results) < count:
        try:
            response = await _async_request(compiled_query, filters, offset, proxy)
        except RateLimitedError as e:
            e.results = results
            raise
        new_results = parse_search(response)

        if not new_results:
            return results

        for new_result in new_results:
            results.append(AsyncSearchResult(**new_result, _proxy=proxy))
            if len(results) == count:
                return results

        offset += len(new_results)

        twenty_percent = SLEEP_TIME * 0.10
        await asyncio.sleep(random.uniform(SLEEP_TIME - twenty_percent, SLEEP_TIME + twenty_percent))

    return results


@retry_curl()
def _request(
    compiled_query: str,
    filters: Filters | None,
    offset: int,
    proxy: Proxy | None,
) -> str:
    data = {'q': compiled_query}

    if offset:
        data['s'] = offset - 1
        data['dc'] = offset

    if filters:
        if filters.time_span:
            data['df'] = filters.time_span.value
        if filters.region:
            data['kl'] = filters.region.value

    with curl.Session(proxy=proxy.to_httpx_proxy_url() if proxy else None) as session:
        resp = session.post(BASE_URL, data=data, headers=HEADERS)
        return _check_response(resp)


@retry_curl()
async def _async_request(
    compiled_query: str,
    filters: Filters | None,
    offset: int,
    proxy: Proxy | None,
) -> str:
    data = {'q': compiled_query}

    if offset:
        data['s'] = offset - 1
        data['dc'] = offset

    if filters:
        if filters.time_span:
            data['df'] = filters.time_span.value
        if filters.region:
            data['kl'] = filters.region.value

    async with curl.AsyncSession(proxy=proxy.to_httpx_proxy_url() if proxy else None) as session:
        resp = await session.post(BASE_URL, data=data, headers=HEADERS)
        return _check_response(resp)
