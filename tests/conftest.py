"""Isolate tests from external networks and bridge the test library's aiohttp API."""

import inspect
from types import SimpleNamespace

import aiohttp
import aioresponses.core
import pytest


@pytest.fixture(autouse=True)
def compatible_mock_response(monkeypatch):
    # aioresponses #289: aiohttp 3.14 added this required constructor argument.
    # Keep current HA dependencies; this adapter affects synthetic responses only.
    original = aiohttp.ClientResponse
    if "stream_writer" in inspect.signature(original).parameters:

        def response(*args, **kwargs):
            kwargs.setdefault("stream_writer", SimpleNamespace(output_size=0))
            return original(*args, **kwargs)

        monkeypatch.setattr(aioresponses.core, "ClientResponse", response)


@pytest.fixture(autouse=True)
def block_unmocked_network(monkeypatch):
    async def blocked(*args, **kwargs):
        raise AssertionError("Tests must mock all HTTP requests; real gate access is forbidden")

    monkeypatch.setattr(aiohttp.ClientSession, "_request", blocked)
