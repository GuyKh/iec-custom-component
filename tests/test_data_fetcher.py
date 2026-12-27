"""Tests for data_fetcher.py error handling and sentinel protection."""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from custom_components.iec.const import CONF_BP_NUMBER
from custom_components.iec.data_fetcher import IecDataFetcher, _MISSING
from iec_api.models.exceptions import IECError
from iec_api.models.remote_reading import ReadingResolution


def _make_fetcher(api=None) -> IecDataFetcher:
    """Build a fetcher without running __init__ (avoids touching HA aiohttp_client)."""
    fetcher = object.__new__(IecDataFetcher)
    fetcher.api = api or MagicMock()
    fetcher._config_entry = MagicMock(data={CONF_BP_NUMBER: "101084059"})
    fetcher._readings = {}
    fetcher._today_readings = {}
    fetcher._devices_by_contract_id = {}
    fetcher._contracts_by_bp_number = {}
    fetcher._meter_kind_by_contract = {}
    fetcher._last_invoice_date = None
    fetcher._api_call = AsyncMock()
    return fetcher


@pytest.mark.asyncio
async def test_get_readings_iec_error_returns_none():
    """Verify that an IECError during _get_readings returns None and does not leak _MISSING."""
    fetcher = _make_fetcher()
    fetcher._api_call = AsyncMock(side_effect=IECError(-1, "Simulated IEC API Error"))

    result = await fetcher._get_readings(
        contract_id=123,
        device_id="456",
        device_code="512",
        reading_date=datetime(2026, 10, 2),
        resolution=ReadingResolution.DAILY,
        meter_kind="Consumption",
    )
    assert result is None
    assert result is not _MISSING


@pytest.mark.asyncio
async def test_get_readings_empty_response_returns_none():
    """Verify that an empty response during _get_readings returns None and does not leak _MISSING."""
    fetcher = _make_fetcher()
    fetcher._api_call = AsyncMock(return_value=None)

    result = await fetcher._get_readings(
        contract_id=123,
        device_id="456",
        device_code="512",
        reading_date=datetime(2026, 10, 2),
        resolution=ReadingResolution.DAILY,
        meter_kind="Consumption",
    )
    assert result is None
    assert result is not _MISSING


@pytest.mark.asyncio
async def test_meter_kind_contract_failure_is_not_cached():
    """A transient contract-fetch failure must not poison the per-cycle cache."""
    fetcher = _make_fetcher()
    contract = SimpleNamespace(contract_id="341109763", producer_type=1)
    fetcher._api_call = AsyncMock(
        side_effect=[IECError(-1, "invalid response"), [contract]]
    )

    assert await fetcher._get_meter_kind_for_contract(341109763) == "Consumption"
    assert fetcher._contracts_by_bp_number == {}

    assert await fetcher._get_meter_kind_for_contract(341109763) == "Backstream"
    assert fetcher._api_call.await_count == 2


@pytest.mark.asyncio
async def test_meter_kind_survives_transient_contract_failure_across_cycles():
    """Remember the last known meter kind when contracts fetching fails."""
    fetcher = _make_fetcher()
    contract = SimpleNamespace(contract_id="341109763", producer_type=1)
    fetcher._api_call = AsyncMock(
        side_effect=[[contract], IECError(-1, "invalid response")]
    )

    assert await fetcher._get_meter_kind_for_contract(341109763) == "Backstream"

    fetcher.clear_per_cycle_caches()

    assert await fetcher._get_meter_kind_for_contract(341109763) == "Backstream"
    assert fetcher._contracts_by_bp_number == {}
