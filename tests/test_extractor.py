import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from search_ai import extractor


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'url',
    [
        'http://127.0.0.1/',
        'http://localhost:8000/',
        'http://app.localhost/',
        'http://169.254.169.254/latest/meta-data/',
        'http://10.0.0.5/',
        'http://192.168.1.1/',
        'http://[::1]/',
        'http://0.0.0.0/',
        'http://[::ffff:127.0.0.1]/',
        'http://[64:ff9b::a9fe:a9fe]/',
        'http://[2002:7f00:1::]/',
    ],
)
async def test_internal_urls_are_blocked(url):
    assert not await extractor._is_public_url(url, resolve_dns=True)
    assert not await extractor._is_public_url(url, resolve_dns=False)


@pytest.mark.asyncio
@pytest.mark.parametrize('url', ['https://8.8.8.8/', 'https://[2606:4700:4700::1111]/', 'https://[64:ff9b::808:808]/'])
async def test_public_ip_is_allowed(url):
    assert await extractor._is_public_url(url, resolve_dns=True)


@pytest.mark.asyncio
async def test_hostname_not_resolved_with_proxy():
    assert await extractor._is_public_url('https://does-not-exist.invalid/', resolve_dns=False)


@pytest.fixture
def internal_server():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == '/redirect':
                self.send_response(302)
                self.send_header('Location', f'http://localhost:{self.server.server_port}/secret')
                self.end_headers()
            else:
                self.send_response(200)
                self.send_header('Content-Type', 'text/html')
                self.end_headers()
                self.wfile.write(b'<html><body>internal secret</body></html>')

    server = HTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_port
    server.shutdown()


@pytest.mark.asyncio
async def test_direct_internal_page_is_not_fetched(internal_server):
    page = await extractor.get_page(f'http://127.0.0.1:{internal_server}/secret', None)
    assert 'internal secret' not in page


@pytest.mark.asyncio
async def test_redirect_to_internal_page_is_not_returned(internal_server, monkeypatch):
    is_public_url = extractor._is_public_url

    # Pretend the redirecting page is a public site that points at an internal one
    async def redirect_is_public(url, resolve_dns):
        return url.endswith('/redirect') or await is_public_url(url, resolve_dns)

    monkeypatch.setattr(extractor, '_is_public_url', redirect_is_public)

    page = await extractor.get_page(f'http://127.0.0.1:{internal_server}/redirect', None)
    assert 'internal secret' not in page
