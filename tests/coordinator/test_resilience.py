"""Tests for preserving last-known-good data on transient IEC API failures."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from custom_components.iec.const import (
    BACKSTREAM_TOTALS_DICT_NAME,
    DAILY_READINGS_DICT_NAME,
    EST_BILL_DAYS_ATTR_NAME,
    EST_BILL_KWH_CONSUMPTION_ATTR_NAME,
    ESTIMATED_BILL_DICT_NAME,
    FUTURE_CONSUMPTIONS_DICT_NAME,
    TOTAL_EST_BILL_ATTR_NAME,
)
from custom_components.iec.coordinator import (
    IecApiCoordinator,
    _fallback_estimated_bill,
    _restore_previous_device_data,
    _restore_previous_future_consumption,
)


def _device(meter_kind: str = "Backstream") -> SimpleNamespace:
    return SimpleNamespace(device_number="23097900", meter_kind=meter_kind)


def _previous_contract() -> dict:
    return {
        DAILY_READINGS_DICT_NAME: {
            "23097900": ["previous-daily-reading"],
        },
        FUTURE_CONSUMPTIONS_DICT_NAME: {
            "23097900": "previous-future-consumption",
        },
        BACKSTREAM_TOTALS_DICT_NAME: {
            "23097900": {
                "total_back_stream_for_period": 1.0,
                "total_export": 2.0,
            }
        },
        ESTIMATED_BILL_DICT_NAME: {
            TOTAL_EST_BILL_ATTR_NAME: 1138.48,
            EST_BILL_DAYS_ATTR_NAME: 40,
            EST_BILL_KWH_CONSUMPTION_ATTR_NAME: 1652.479,
        },
    }


def test_restore_previous_device_data_keeps_last_known_good_values():
    """A failed reading must not replace good device data with empty defaults."""
    daily_readings = {}
    future_consumption = {}
    backstream_meters = {}
    backstream_totals = {}

    _restore_previous_device_data(
        _previous_contract(),
        _device(),
        daily_readings,
        future_consumption,
        backstream_meters,
        backstream_totals,
    )

    assert daily_readings == {"23097900": ["previous-daily-reading"]}
    assert future_consumption == {"23097900": "previous-future-consumption"}
    assert backstream_meters == {"23097900": True}
    assert backstream_totals == {
        "23097900": {
            "total_back_stream_for_period": 1.0,
            "total_export": 2.0,
        }
    }


def test_restore_previous_device_data_uses_safe_defaults_without_history():
    """On first-load failure, fall back to the original empty defaults."""
    daily_readings = {}
    future_consumption = {}
    backstream_meters = {}
    backstream_totals = {}

    _restore_previous_device_data(
        {},
        _device(meter_kind="Consumption"),
        daily_readings,
        future_consumption,
        backstream_meters,
        backstream_totals,
    )

    assert daily_readings == {"23097900": []}
    assert future_consumption == {}
    assert backstream_meters == {"23097900": False}
    assert backstream_totals == {
        "23097900": {
            "total_back_stream_for_period": None,
            "total_export": None,
        }
    }


def test_restore_previous_future_consumption_on_fallback_failure():
    """A failed fallback probe must restore previous future consumption and totals."""
    future_consumption = {"23097900": None}
    backstream_totals = {
        "23097900": {
            "total_back_stream_for_period": None,
            "total_export": None,
        }
    }

    _restore_previous_future_consumption(
        _previous_contract(),
        "23097900",
        future_consumption,
        backstream_totals,
    )

    assert future_consumption == {"23097900": "previous-future-consumption"}
    assert backstream_totals == {
        "23097900": {
            "total_back_stream_for_period": 1.0,
            "total_export": 2.0,
        }
    }


def test_restore_previous_future_consumption_keeps_fresh_zero_export():
    """Fresh data (including a valid zero total_export) must not be overwritten."""
    future_consumption = {"23097900": "fresh-future-consumption"}
    backstream_totals = {
        "23097900": {
            "total_back_stream_for_period": 0,
            "total_export": 0.0,
        }
    }

    _restore_previous_future_consumption(
        _previous_contract(),
        "23097900",
        future_consumption,
        backstream_totals,
    )

    assert future_consumption == {"23097900": "fresh-future-consumption"}
    assert backstream_totals == {
        "23097900": {
            "total_back_stream_for_period": 0,
            "total_export": 0.0,
        }
    }


def test_fallback_estimated_bill_prefers_previous_estimate():
    """Preserve the previous bill estimate instead of emitting a partial one."""
    previous_bill = _previous_contract()[ESTIMATED_BILL_DICT_NAME]

    assert _fallback_estimated_bill(_previous_contract()) == previous_bill


def test_fallback_estimated_bill_defaults_when_no_history():
    """Use zeroed defaults when no previous estimate exists."""
    result = _fallback_estimated_bill({})

    assert result[TOTAL_EST_BILL_ATTR_NAME] == 0
    assert result[EST_BILL_DAYS_ATTR_NAME] == 0
    assert result[EST_BILL_KWH_CONSUMPTION_ATTR_NAME] == 0


@pytest.mark.asyncio
async def test_resolve_estimated_bill_skips_calculation_without_future_data():
    """Without valid future consumption, reuse the previous estimate."""
    coordinator = object.__new__(IecApiCoordinator)
    coordinator._build_estimated_bill_dict = AsyncMock()
    previous_bill = _previous_contract()[ESTIMATED_BILL_DICT_NAME]

    result = await coordinator._resolve_estimated_bill_dict(
        _previous_contract(),
        341109763,
        "101084059",
        "23097900",
        False,
        {"23097900": None},
        0.63,
        10.0,
        None,
    )

    assert result == previous_bill
    coordinator._build_estimated_bill_dict.assert_not_awaited()


@pytest.mark.asyncio
async def test_resolve_estimated_bill_keeps_previous_when_estimate_fails():
    """A missing last-meter reading returns None and keeps the previous estimate."""
    coordinator = object.__new__(IecApiCoordinator)
    coordinator._build_estimated_bill_dict = AsyncMock(return_value=None)
    previous_bill = _previous_contract()[ESTIMATED_BILL_DICT_NAME]

    result = await coordinator._resolve_estimated_bill_dict(
        _previous_contract(),
        341109763,
        "101084059",
        "23097900",
        False,
        {"23097900": "fresh-future-consumption"},
        0.63,
        10.0,
        None,
    )

    assert result == previous_bill
    coordinator._build_estimated_bill_dict.assert_awaited_once()
