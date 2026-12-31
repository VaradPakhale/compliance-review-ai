"""The review page is served safely. How it behaves is checked by hand in a browser."""

import re
from html.parser import HTMLParser
from typing import get_args

import pytest
from fastapi.testclient import TestClient

from app.absence.disclosures import DocumentType
from app.api.app import WEB, create_app
from app.llm.fake_backend import FakeBackend

FILES = {path.name: path.read_text(encoding="utf-8") for path in WEB.iterdir()}
SCRIPTS = [name for name in FILES if name.endswith(".js")]


@pytest.fixture
def http(tmp_path):
    return TestClient(create_app(FakeBackend(), tmp_path), base_url="http://127.0.0.1")


class Tags(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags: list[tuple[str, dict]] = []
        self.feed(FILES["index.html"])

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


@pytest.mark.parametrize(
    "url, kind, text",
    [
        ("/", "text/html", "<title>Compliance Review</title>"),
        ("/app.js", "text/javascript", "textContent"),
        ("/api.js", "text/javascript", "fetch("),
        ("/style.css", "text/css", "mark"),
    ],
)
def test_the_page_and_its_files_are_served(http, url, kind, text):
    response = http.get(url)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith(kind)
    assert text in response.text


@pytest.mark.parametrize("url", ["/", "/app.js", "/api/documents", "/api/documents/x", "/nothing"])
def test_security_headers(http, url):
    headers = http.get(url).headers
    policy = dict(part.split(" ", 1) for part in headers["content-security-policy"].split("; "))
    assert policy["default-src"] == "'none'"  # so anything not listed is blocked
    assert {policy[k] for k in ("script-src", "style-src", "connect-src")} == {"'self'"}
    assert {policy[k] for k in ("base-uri", "form-action", "frame-ancestors")} == {"'none'"}
    assert "unsafe" not in headers["content-security-policy"]
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "no-referrer"
    assert headers["cache-control"] == "no-store"


@pytest.mark.parametrize("url", ["/../api/app.py", "/%2e%2e/api/app.py", "/..%2fapi%2fapp.py"])
def test_only_the_web_folder_is_served(http, url):
    assert http.get(url).status_code == 404


@pytest.mark.parametrize("name", SCRIPTS)
@pytest.mark.parametrize(
    "word",
    ["innerHTML", "outerHTML", "insertAdjacentHTML", "createContextualFragment", "setHTML",
     "DOMParser", "srcdoc", "document.write", "eval(", "Function(",
     "localStorage", "sessionStorage", "indexedDB", "cookie", "caches"],
)
def test_scripts_never_build_html_or_store_data(name, word):
    assert word.lower() not in FILES[name].lower()


@pytest.mark.parametrize("name", FILES)
def test_nothing_comes_from_outside(name):
    assert not re.search(r"https?:|url\(|@import|[\"'(]//", FILES[name])


def test_the_html_has_no_inline_code():
    """The policy would block it, and the page would break without a clear reason."""
    for tag, attrs in Tags().tags:
        assert tag != "style" and "style" not in attrs
        assert tag != "script" or attrs.get("src") in FILES
        assert not [a for a in attrs if a.startswith("on")]


def test_every_field_has_a_label_and_is_not_remembered():
    tags = Tags().tags
    labels = {attrs.get("for") for tag, attrs in tags if tag == "label"}
    for tag, attrs in tags:
        if tag in ("input", "textarea", "select"):
            assert attrs["id"] in labels
            if attrs.get("type", "text") == "text":
                assert attrs["autocomplete"] == "off"


def test_the_page_offers_every_document_type():
    values = [attrs["value"] for tag, attrs in Tags().tags if tag == "option"]
    assert values == ["", *get_args(DocumentType)]  # empty first, so the officer must choose
    names = FILES["app.js"].split("TYPE_NAMES = {")[1].split("}")[0]
    assert re.findall(r"(\w+):", names) == values[1:]


def test_missing_disclosures_have_their_own_yellow_cards():
    ids = {attrs.get("id") for _, attrs in Tags().tags}
    assert {"flags", "cards", "missing", "missing-cards", "found-list"} <= ids
    assert re.search(r"\.card\.missing \{ background: #fff3c4", FILES["style.css"])
    card = FILES["app.js"].split("function makeMissingCard")[1].split("\n}")[0]
    for field in ("severity", "title", "message", "closest_text", "distance"):
        assert f"flag.{field}" in card
    # The score is explained, with its trap.
    text = " ".join(FILES["index.html"].split())
    assert "0 means the same meaning" in text and "says the opposite can also be close" in text


def test_every_id_used_by_the_script_exists():
    ids = {attrs["id"] for _, attrs in Tags().tags if "id" in attrs}
    used = set(re.findall(r'(?:\$|setText)\(\s*"([\w-]+)"', FILES["app.js"]))
    assert len(used) > 30 and used <= ids


def test_past_decisions_are_below_the_disclosures_and_closed():
    tags = Tags().tags
    order = [a["id"] for _, a in tags if a.get("id") in ("flags", "disclosures", "precedents", "decision-title")]
    assert order == ["flags", "disclosures", "precedents", "decision-title"]
    [details] = [attrs for _, attrs in tags if attrs.get("id") == "precedents-details"]
    assert "open" not in details  # so nothing is looked up until the officer asks
    text = " ".join(FILES["index.html"].split())
    assert "For context only. These decisions may be wrong" in text
    assert "They did not affect the AI's flags" in text


def test_the_past_decision_card():
    script = FILES["app.js"]
    card = script.split("function makePastCard")[1].split("\n}")[0]
    for field in ("document_type", "decision", "officer", "decided_at", "note", "rules",
                  "rules_message", "missing_disclosures",
                  "disclosures_message", "similarity", "match", "document_id"):  # fmt: skip
        assert f"past.{field}" in card
    assert "filename" not in card
    assert '"_blank"' in card  # the officer's own note is not lost
    # The limit has one home. The page only shows the words that the API sends.
    assert not [name for name in FILES if "0.97" in FILES[name]]


def test_loading_past_decisions_does_not_touch_the_decision():
    load = FILES["app.js"].split("async function loadPrecedents")[1].split("\n}")[0]
    for word in ("updateControls", "deciding", "approve", "reject", "review ="):
        assert word not in load
