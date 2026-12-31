"""Capture the real bytes the Gemini backend sends, using a local server."""

import json
import logging
import re
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from pydantic import BaseModel

from app.absence.disclosures import load_disclosures
from app.absence.engine import AbsenceEngine
from app.llm.client import LLMError, MaskedLLMClient, Payload, all_strings
from app.llm.gemini_backend import GeminiBackend
from app.masking.store import MappingStore

DATA = Path(__file__).resolve().parents[1] / "data"
EXPECTED = json.loads((DATA / "expected.json").read_text(encoding="utf-8"))
ERROR_TEXT = "Server repeats: Nadia Voss 912-44-7086"


class Answer(BaseModel):
    answer: str


class LocalGemini:
    """Pretends to be Gemini and keeps every request: path, headers and body."""

    def __init__(self):
        self.requests: list[tuple[str, str, bytes]] = []
        self.status = 200
        self.headers: dict[str, str] = {}
        self.error_details: list = []
        self.hang_up = False
        self.drop_embeddings = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                outer.requests.append((self.path, str(self.headers), body))
                if outer.hang_up:
                    self.close_connection = True
                    return
                if outer.status != 200:
                    error = {"code": outer.status, "message": ERROR_TEXT}
                    reply = {"error": {**error, "details": outer.error_details}}
                elif "mbed" in self.path:
                    count = len(json.loads(body)["requests"]) - outer.drop_embeddings
                    reply = {"embeddings": [{"values": [0.5, 0.25]}] * count}
                else:
                    part = {"text": "[CLIENT_1] ok"}
                    reply = {"candidates": [{"content": {"role": "model", "parts": [part]}}]}
                data = json.dumps(reply).encode()
                self.send_response(outer.status)
                self.send_header("Content-Type", "application/json")
                for name, value in outer.headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass  # keep test output quiet

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        # A short poll, so each test stops its server at once instead of after 0.5 s.
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()


@pytest.fixture
def server():
    local = LocalGemini()
    yield local
    local.server.shutdown()
    local.server.server_close()


@pytest.fixture
def gateway(server, tmp_path):
    return MaskedLLMClient(GeminiBackend(server.url), MappingStore(tmp_path / "masking.db"))


def pii_in(name: str) -> list[str]:
    # The title may stay, so "Mr. Hayes" is checked as "Hayes".
    return [re.sub(r"^(Mr|Mrs|Ms|Dr)\. ", "", p["text"]) for p in EXPECTED[name]["pii"]]


def leaks(requests, values: list[str]) -> list[str]:
    """Return the values found in any request, as raw bytes or after decoding JSON."""
    found = []
    for path, headers, body in requests:
        raw = path + headers + body.decode("utf-8")
        decoded = "\n".join(all_strings(json.loads(body)))
        found += [v for v in values if v in raw or v in decoded]
    return found


@pytest.mark.parametrize("name", EXPECTED)
def test_no_pii_in_any_request(gateway, server, caplog, name):
    text = (DATA / "documents" / name).read_text(encoding="utf-8")
    with caplog.at_level(logging.DEBUG):
        # The file name can contain a client's name, so it must not be sent either.
        assert gateway.complete(name, "Check this.", text, Answer) == "[CLIENT_1] ok"
        assert gateway.embed(name, [text]) == [[0.5, 0.25]]
        paragraphs = text.split("\n\n")  # raw sections too
        for paragraph in paragraphs:
            gateway.complete(name, "Check this.", paragraph)
        assert len(gateway.embed(name, paragraphs)) == len(paragraphs)

    assert len(server.requests) == 3 + len(paragraphs)
    assert leaks(server.requests, [*pii_in(name), name]) == []
    assert [v for v in pii_in(name) if v in caplog.text] == []


@pytest.mark.parametrize("name", [n for n in EXPECTED if EXPECTED[n]["document_type"] != "OTHER"])
def test_no_pii_in_the_disclosure_requests(gateway, server, tmp_path, caplog, name):
    text = (DATA / "documents" / name).read_text(encoding="utf-8")
    engine = AbsenceEngine(gateway, MappingStore(tmp_path / "masking.db"), load_disclosures())
    with caplog.at_level(logging.DEBUG):
        gateway.mask_document(name, text)
        engine.check(name, EXPECTED[name]["document_type"])
    # One embedding request, then one question that is repeated once for an unreadable reply.
    kinds = [path.rsplit(":", 1)[1] for path, _, _ in server.requests]
    assert kinds == ["batchEmbedContents", "generateContent", "generateContent"]
    assert leaks(server.requests, [*pii_in(name), name]) == []
    assert [v for v in pii_in(name) if v in caplog.text] == []


def test_each_text_gets_its_own_embedding_in_one_request(gateway, server):
    """A plain list of strings would give one embedding for all texts together."""
    assert len(gateway.embed("d", ["One.", "Two."], ["Three."], "task: x | query: ")) == 3
    [(path, _, body)] = server.requests
    assert path.endswith("/models/gemini-embedding-2:batchEmbedContents")
    parts = [r["content"]["parts"] for r in json.loads(body)["requests"]]
    assert parts == [[{"text": f"task: x | query: {t}"}] for t in ("One.", "Two.", "Three.")]


def test_a_missing_embedding_is_noticed(gateway, server):
    server.drop_embeddings = 1
    with pytest.raises(LLMError, match="does not match"):
        gateway.embed("d", ["One.", "Two."])


def test_request_has_the_masked_text_instructions_schema_and_models(gateway, server):
    gateway.complete("d", "Check this.", "Nadia Voss signed.", Answer)
    gateway.embed("d", ["Nadia Voss signed."])
    (path, _, body), (embed_path, _, embed_body) = server.requests
    sent = json.loads(body)
    assert path.endswith("/models/fake-model:generateContent")
    assert sent["contents"][0]["parts"][0]["text"] == "[CLIENT_1] signed."
    assert sent["systemInstruction"]["parts"][0]["text"] == "Check this."
    assert "answer" in json.dumps(sent["generationConfig"])
    assert "/models/gemini-embedding-2:" in embed_path
    assert "[CLIENT_1] signed." in all_strings(json.loads(embed_body))


def test_the_leak_check_catches_a_deliberate_leak(server):
    """Skip the gateway on purpose, to prove the check above can fail."""
    GeminiBackend(server.url).complete(Payload("José Voss, SSN 912-44-7086"))
    # JSON turns "é" into \u00e9, so only the decoded check can see this name.
    assert "José".encode() not in server.requests[0][2]
    assert leaks(server.requests, ["José Voss", "912-44-7086", "Omar"]) == [
        "José Voss",
        "912-44-7086",
    ]


@pytest.mark.parametrize("status", [400, 429, 503])
def test_errors_and_logs_hide_what_the_server_said(gateway, server, caplog, status):
    server.status = status
    # In a variable, because tracebacks print the source line of each call.
    text = "Nadia Voss, SSN: 912-44-7086"
    calls = [lambda: gateway.complete("d", "", text), lambda: gateway.embed("d", [text])]
    with caplog.at_level(logging.DEBUG):
        for call in calls:
            with pytest.raises(LLMError) as error:
                call()
            logging.getLogger("app").error("failed", exc_info=error.value)
            assert str(error.value) == f"Gemini call failed (status {status})."
            assert error.value.status == status
            assert error.value.__context__ is None and error.value.__cause__ is None
    assert "failed" in caplog.text
    assert "Voss" not in caplog.text and "912-44-7086" not in caplog.text
    assert len(server.requests) == 2  # one attempt each, so Google's library never retries


@pytest.mark.parametrize(
    "details, headers, wait",
    [
        ([{"@type": "x"}, {"retryDelay": "34.5s"}], {"Retry-After": "12"}, 34.5),
        ([], {"Retry-After": "12"}, 12),
        ([], {"Retry-After": "Fri, 01 Jan 2027 00:00:00 GMT"}, None),
        (["odd"], {}, None),
    ],
)
def test_the_suggested_wait_is_read(gateway, server, details, headers, wait):
    server.status, server.error_details, server.headers = 429, details, headers
    with pytest.raises(LLMError) as error:
        gateway.complete("d", "", "Hello.")
    assert error.value.retry_after == wait
    assert not error.value.no_answer


def test_a_dropped_connection_is_marked_and_tried_once(gateway, server):
    server.hang_up = True
    with pytest.raises(LLMError) as error:
        gateway.complete("d", "", "Hello.")
    assert error.value.no_answer and error.value.status is None
    assert len(server.requests) == 1


def test_a_timeout_is_marked_and_tried_once(server, monkeypatch):
    monkeypatch.setattr("app.llm.gemini_backend.TIMEOUT_MS", 200)
    # The server accepts the connection but answers nothing until the lock is free.
    lock = threading.Event()
    original = server.server.finish_request
    calls = []
    server.server.finish_request = lambda *a: (calls.append(1), lock.wait(2), original(*a))
    try:
        with pytest.raises(LLMError) as error:
            GeminiBackend(server.url).complete(Payload("Hello."))
    finally:
        lock.set()
    assert error.value.no_answer
    assert len(calls) == 1


@pytest.mark.parametrize("name", ["GEMINI_API_KEY", "GEMINI_MODEL"])
def test_missing_settings_give_a_clear_error(monkeypatch, name):
    monkeypatch.delenv(name)
    with pytest.raises(LLMError, match=f"{name} is not set"):
        GeminiBackend()


def test_tests_cannot_reach_the_real_gemini(tmp_path):
    with pytest.raises(OSError, match="must not use the network"):
        socket.create_connection(("generativelanguage.googleapis.com", 443))
    # No base_url, so this backend points at Google. The block above stops it.
    with pytest.raises(LLMError):
        GeminiBackend().complete(Payload("hello"))
