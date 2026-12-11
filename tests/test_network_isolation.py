"""Keep accidental real HTTP calls out of the integration test suite."""

import aiohttp
import pytest


async def test_unmocked_http_is_blocked_before_any_network_access():
    async with aiohttp.ClientSession() as session:
        with pytest.raises(AssertionError, match="Tests must mock all HTTP requests"):
            await session.get("https://example.invalid")
