import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

ADMIN_USERNAME = "admin"
ADMIN_PASSWORD = "password"


@pytest.fixture
def login():
    """Log a TestClient in as the default admin; returns the login response."""

    def _login(client, username=ADMIN_USERNAME, password=ADMIN_PASSWORD):
        response = client.post(
            "/login",
            data={"username": username, "password": password},
            follow_redirects=False,
        )
        assert response.status_code == 303
        return response

    return _login


class _OkHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - http.server API
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, format: str, *args: object) -> None:
        return


@pytest.fixture
def live_base_url():
    """A reachable local HTTP server for MCP save/export reachability checks."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _OkHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
