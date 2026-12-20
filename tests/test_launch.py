"""The desktop launcher's address and liveness checks agree with how the server really serves (http or https)."""
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from omega import config as config_mod
from omega import launch


def _cfg(tmp_path, host="100.64.0.1", cert="", key="", first_run=False):
    return SimpleNamespace(host=host, tls_cert=cert, tls_key=key, first_run=first_run)


@pytest.fixture
def cert_files(tmp_path):
    if not shutil.which("openssl"):
        pytest.skip("openssl not installed")
    crt, key = tmp_path / "c.crt", tmp_path / "c.key"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=node.example.ts.net",
                    "-addext", "subjectAltName=DNS:node.example.ts.net", "-keyout", str(key), "-out", str(crt)],
                   check=True, capture_output=True)
    return str(crt), str(key)


def test_cert_set_but_missing_files_means_http(tmp_path):
    # The server falls back to plain http then, so the launcher must not open (or ping) https.
    cfg = _cfg(tmp_path, cert=str(tmp_path / "none.crt"), key=str(tmp_path / "none.key"))
    assert config_mod.tls_files(cfg) is None
    assert launch.app_url(cfg, 8765) == "http://100.64.0.1:8765/"
    assert all(u.startswith("http://") for u in launch.ping_urls(cfg, 8765, launch.app_url(cfg, 8765)))


def test_with_cert_files_the_address_is_https_at_the_certificate_name(tmp_path, cert_files):
    cfg = _cfg(tmp_path, cert=cert_files[0], key=cert_files[1])
    assert config_mod.cert_name(cert_files[0]) == "node.example.ts.net"
    url = launch.app_url(cfg, 8765)
    assert url == "https://node.example.ts.net:8765/"  # not the IP: the browser would reject the certificate there
    assert launch.ping_urls(cfg, 8765, url) == ["https://100.64.0.1:8765/api/ping", "https://node.example.ts.net:8765/api/ping"]


def test_unreadable_cert_name_falls_back_to_the_host(tmp_path):
    crt, key = tmp_path / "c.crt", tmp_path / "c.key"
    crt.write_text("not a certificate"), key.write_text("x")
    cfg = _cfg(tmp_path, cert=str(crt), key=str(key))
    assert launch.app_url(cfg, 8765) == "https://100.64.0.1:8765/"


def test_local_and_first_run_addresses(tmp_path):
    assert launch.app_url(_cfg(tmp_path, host="0.0.0.0"), 8765) == "http://127.0.0.1:8765/"
    assert launch.app_url(_cfg(tmp_path, host="127.0.0.1"), 8765) == "http://127.0.0.1:8765/"
    assert launch.app_url(_cfg(tmp_path, first_run=True), 8765) == "http://127.0.0.1:8765/"


def test_liveness_check_accepts_a_server_whose_certificate_names_something_else(tmp_path, cert_files):
    # OMEGA's certificate names the tailnet name; the check reaches it by IP. It must still see it running,
    # or a second click starts a second copy on the same port.
    import ssl
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200), self.end_headers(), self.wfile.write(b"{}")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(*cert_files)
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert launch.answers(f"https://127.0.0.1:{srv.server_port}/api/ping")
    finally:
        srv.shutdown()
