import pytest
from tenacity import wait_none

from search_ai import RateLimitedError, SearchAIError, async_search, search, searcher


def results_page(start: int, count: int) -> str:
    rows = ''.join(
        f'<tr><td><a class="result-link" href="https://example.com/{i}">Result {i}</a></td></tr>'
        f'<tr><td class="result-snippet">Snippet {i}</td></tr>'
        for i in range(start, start + count)
    )
    return f'<html><body><form action="/lite/"></form><table>{rows}</table></body></html>'


NO_RESULTS_PAGE = '<html><body><form action="/lite/"></form><table><tr><td>No results.</td></tr></table></body></html>'

# Trimmed-down copy of the bot-challenge page DuckDuckGo serves when it throttles an IP
CHALLENGE_PAGE = (
    '<html><body><div class="anomaly-modal__mask"><div class="anomaly-modal__modal">'
    '<form id="challenge-form" action="//duckduckgo.com/anomaly.js?sv=lite" method="POST"></form>'
    '</div></div></body></html>'
)


class FakeResponse:
    def __init__(self, status_code: int, text: str):
        self.status_code = status_code
        self.text = text

    def raise_for_status(self):
        if self.status_code >= 400:
            raise searcher.HTTPError(f'HTTP {self.status_code}', 0, self)


@pytest.fixture
def ddg(monkeypatch):
    """Replace DuckDuckGo with a queue of canned responses and record every request made."""
    state = {'responses': [], 'requests': []}

    def next_response(data):
        state['requests'].append(data)
        return state['responses'].pop(0) if len(state['responses']) > 1 else state['responses'][0]

    class FakeSession:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def post(self, url, data=None, headers=None):
            return next_response(data)

    class FakeAsyncSession(FakeSession):
        async def post(self, url, data=None, headers=None):
            return next_response(data)

    monkeypatch.setattr(searcher.curl, 'Session', FakeSession)
    monkeypatch.setattr(searcher.curl, 'AsyncSession', FakeAsyncSession)
    monkeypatch.setattr(searcher, 'SLEEP_TIME', 0)
    monkeypatch.setattr(searcher._request.retry, 'wait', wait_none())
    monkeypatch.setattr(searcher._async_request.retry, 'wait', wait_none())
    return state


def test_normal_results(ddg):
    ddg['responses'] = [FakeResponse(200, results_page(0, 5))]
    results = search('python', count=5)
    assert [r.title for r in results] == [f'Result {i}' for i in range(5)]


def test_genuinely_empty_results_are_not_an_error(ddg):
    ddg['responses'] = [FakeResponse(200, NO_RESULTS_PAGE)]
    assert len(search('qwertyuiopasdfgh', count=5)) == 0


@pytest.mark.parametrize(
    'response',
    [
        FakeResponse(202, CHALLENGE_PAGE),
        FakeResponse(200, CHALLENGE_PAGE),  # challenge page served with a 200
        FakeResponse(429, 'Too Many Requests'),
        FakeResponse(403, 'Forbidden'),
    ],
    ids=['202-challenge', '200-challenge', '429', '403'],
)
def test_rate_limit_raises(ddg, response):
    ddg['responses'] = [response]
    with pytest.raises(RateLimitedError) as exc:
        search('python')

    assert exc.value.status_code == response.status_code
    assert exc.value.results == []
    assert isinstance(exc.value, SearchAIError)
    assert 'rate limiting' in str(exc.value)


def test_rate_limit_is_retried_once(ddg):
    ddg['responses'] = [FakeResponse(202, CHALLENGE_PAGE), FakeResponse(200, results_page(0, 3))]
    assert len(search('python', count=3)) == 3
    assert len(ddg['requests']) == 2


def test_gives_up_after_the_retry(ddg):
    ddg['responses'] = [FakeResponse(202, CHALLENGE_PAGE)]
    with pytest.raises(RateLimitedError):
        search('python')
    assert len(ddg['requests']) == 2


def test_partial_results_are_kept_when_blocked_mid_pagination(ddg):
    ddg['responses'] = [
        FakeResponse(200, results_page(0, 10)),
        FakeResponse(202, CHALLENGE_PAGE),
        FakeResponse(202, CHALLENGE_PAGE),
    ]
    with pytest.raises(RateLimitedError) as exc:
        search('python', count=20)

    assert [r.title for r in exc.value.results] == [f'Result {i}' for i in range(10)]


def test_other_server_errors_still_raise_http_error(ddg):
    ddg['responses'] = [FakeResponse(500, 'Internal Server Error')]
    with pytest.raises(searcher.HTTPError):
        search('python')


@pytest.mark.asyncio
async def test_async_rate_limit_raises_with_partial_results(ddg):
    ddg['responses'] = [
        FakeResponse(200, results_page(0, 10)),
        FakeResponse(202, CHALLENGE_PAGE),
        FakeResponse(202, CHALLENGE_PAGE),
    ]
    with pytest.raises(RateLimitedError) as exc:
        await async_search('python', count=20)

    assert len(exc.value.results) == 10


@pytest.mark.asyncio
async def test_async_normal_results(ddg):
    ddg['responses'] = [FakeResponse(200, results_page(0, 5))]
    assert len(await async_search('python', count=5)) == 5
