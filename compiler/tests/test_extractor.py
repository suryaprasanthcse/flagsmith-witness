import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from cli.extract import main
from compiler.extractor import ExtractionError, decode_document, extract_cli, extract_http


DOCUMENT = {
    "api_key": "fixture-environment",
    "project": {"segments": [{"name": "first"}, {"name": "second"}]},
    "feature_states": [{"value": 1}, {"value": 1.0}, {"value": True}, {"value": None}],
}


@pytest.fixture
def endpoint():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers["X-Environment-Key"] == "ser.fixture-only"))
            if self.path == "/api/v1/environment-document/":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(DOCUMENT).encode())
            else:
                self.send_response(302)
                self.send_header("Location", "/api/v1/environment-document/")
                self.end_headers()

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", seen
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize("suffix", ["", "/api/v1/"])
def test_http_round_trip(endpoint, suffix):
    url, seen = endpoint
    document = extract_http(url + suffix, "ser.fixture-only")
    assert json.dumps(document) == json.dumps(DOCUMENT)
    assert seen == [("/api/v1/environment-document/", True)]


def test_redirect_is_rejected_without_resending_the_key(endpoint):
    url, seen = endpoint
    with pytest.raises(ExtractionError, match="HTTP 302"):
        extract_http(url + "/redirect", "ser.fixture-only")
    assert seen == [("/redirect/api/v1/environment-document/", True)]


def test_client_key_is_rejected_before_request(endpoint):
    url, seen = endpoint
    with pytest.raises(ExtractionError, match="A server-side"):
        extract_http(url, "fixture-public-key")
    assert seen == []


def test_official_cli_round_trip(monkeypatch):
    def run(argv, **kwargs):
        assert argv == ["flagsmith", "environment", "document", "--json", "--no-input", "--", "Demo"]
        assert kwargs["capture_output"]
        return SimpleNamespace(stdout=json.dumps(DOCUMENT).encode(), returncode=0)

    monkeypatch.setattr("compiler.extractor.subprocess.run", run)
    assert json.dumps(extract_cli(environment="Demo")) == json.dumps(DOCUMENT)


def test_cli_failure_withholds_child_output(monkeypatch):
    result = SimpleNamespace(stdout=b"fixture secret", stderr=b"fixture secret", returncode=42)
    monkeypatch.setattr("compiler.extractor.subprocess.run", lambda *args, **kwargs: result)
    with pytest.raises(ExtractionError, match=r"^Flagsmith CLI returned exit code 42$"):
        extract_cli()


@pytest.mark.parametrize("raw", [b"broken", b"[]", b"{}"])
def test_invalid_document_is_rejected(raw):
    with pytest.raises(ExtractionError):
        decode_document(raw)


def test_witness_cli_writes_typed_document_without_stdout(endpoint, monkeypatch, tmp_path, capsys):
    url, _ = endpoint
    output = tmp_path / "document.json"
    monkeypatch.setenv("FLAGSMITH_SERVER_KEY", "ser.fixture-only")
    argv = ["--output", str(output), "http", url]
    assert main(argv) == 0
    assert json.dumps(decode_document(output.read_bytes())) == json.dumps(DOCUMENT)
    assert capsys.readouterr().out == ""
    with pytest.raises(SystemExit) as error:
        main(argv)
    assert error.value.code == 1
    assert json.dumps(decode_document(output.read_bytes())) == json.dumps(DOCUMENT)
