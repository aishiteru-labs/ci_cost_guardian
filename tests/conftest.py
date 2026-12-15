"""Proteção de rede para toda a suíte, inclusive regressões do modo padrão."""

import socket

import pytest


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def reject(*args, **kwargs):
        pytest.fail("A suíte não pode usar rede")

    monkeypatch.setattr(socket, "getaddrinfo", reject)
    monkeypatch.setattr(socket.socket, "connect", reject)
