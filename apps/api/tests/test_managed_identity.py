"""On an Azure VM there is no key: access comes from the managed identity. Azurite cannot test this, so a small server
plays both the identity service and the storage, and writes down how it is asked.
"""

import contextlib
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from deltalake import DeltaTable

from litebricks.config import Settings
from litebricks.storage import Storage


@pytest.fixture
def azure():
    asked = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append((self.path, self.headers.get("Authorization")))
            token = {"access_token": "TOKEN", "expires_on": "4000000000", "expires_in": "9999", "token_type": "Bearer"}
            body = json.dumps({**token, "resource": "x"}).encode() if self.path.startswith("/msi") else b""
            self.send_response(200 if body else 404)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", asked
    server.shutdown()


def test_empty_settings_do_not_hide_the_managed_identity(azure, tmp_path, monkeypatch):
    url, asked = azure
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    # as the compose files pass them when only the account name is set
    for name in ("CONNECTION_STRING", "ACCOUNT_KEY", "SAS_TOKEN"):
        monkeypatch.setenv(f"AZURE_STORAGE_{name}", "")
    monkeypatch.setenv("AZURE_CLIENT_ID", "")
    monkeypatch.setenv("AZURE_STORAGE_ACCOUNT_NAME", "lake")
    options = Storage(Settings(home=tmp_path, storage_uri="az://litebricks")).options
    assert options == {"azure_storage_account_name": "lake"}
    assert "AZURE_CLIENT_ID" not in os.environ
    fake = {"azure_msi_endpoint": f"{url}/msi", "azure_storage_endpoint": url, "azure_allow_http": "true"}
    with contextlib.suppress(OSError):  # there is no table
        DeltaTable("az://litebricks/t", storage_options={**options, **fake, "max_retries": "0"})
    assert asked[0][0].startswith("/msi?") and "client_id" not in asked[0][0]
    assert len(asked) > 1 and {token for _, token in asked[1:]} == {"Bearer TOKEN"}
