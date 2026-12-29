"""Rules for every test: no real network, no real API key."""

import socket

import pytest

LOCAL = ("127.0.0.1", "::1", "localhost")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """Block every connection and DNS lookup that is not to this machine."""
    real_connect, real_lookup = socket.socket.connect, socket.getaddrinfo

    def connect(self, address):
        if isinstance(address, tuple) and address[0] not in LOCAL:
            raise OSError("Tests must not use the network.")
        return real_connect(self, address)

    def lookup(host, *args, **kwargs):
        if host not in LOCAL:
            raise OSError("Tests must not use the network.")
        return real_lookup(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-tests")
    monkeypatch.setenv("GEMINI_MODEL", "fake-model")
    monkeypatch.delenv("GEMINI_EMBED_MODEL", raising=False)
