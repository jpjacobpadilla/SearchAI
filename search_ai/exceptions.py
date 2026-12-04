class SearchAIError(Exception):
    """Base class for errors raised by SearchAI."""


class RateLimitedError(SearchAIError):
    """
    DuckDuckGo refused the search because too many requests came from this IP. It usually lifts
    after a few minutes. `results` holds anything collected before the block (e.g. earlier pages).
    """

    def __init__(self, status_code: int, results=None):
        self.status_code = status_code
        self.results = results if results is not None else []
        super().__init__(
            f'DuckDuckGo is rate limiting this IP (HTTP {status_code}). Wait a few minutes, '
            'slow down your requests, or use a proxy.'
        )
