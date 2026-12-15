"""Tests for sensor.py value functions."""

from unittest.mock import MagicMock

from custom_components.iec.const import (
    ATTRIBUTES_DICT_NAME,
    FUTURE_CONSUMPTIONS_DICT_NAME,
    INVOICE_DICT_NAME,
    METER_ID_ATTR_NAME,
)
from custom_components.iec.sensor import SMART_ELEC_SENSORS

METER_ID = "12345678"


def _latest_meter_reading_description():
    return next(
        description
        for description in SMART_ELEC_SENSORS
        if description.key == "elec_latest_meter_reading"
    )


def _data(future_consumptions, invoice_reading=2492.0):
    invoice = MagicMock()
    invoice.meter_readings = [MagicMock(reading=invoice_reading)]
    return {
        FUTURE_CONSUMPTIONS_DICT_NAME: future_consumptions,
        ATTRIBUTES_DICT_NAME: {METER_ID_ATTR_NAME: METER_ID},
        INVOICE_DICT_NAME: invoice,
    }


class TestLatestMeterReading:
    def test_returns_total_import_when_available(self):
        description = _latest_meter_reading_description()
        data = _data({METER_ID: MagicMock(total_import=2990.927)})
        assert description.value_fn(data) == 2990.927

    def test_is_unknown_when_total_import_is_missing(self):
        # The previous invoice's reading must not be reported instead: it is lower
        # than the real total, so the sensor would go down and up again.
        description = _latest_meter_reading_description()
        data = _data({METER_ID: MagicMock(total_import=None)})
        assert description.value_fn(data) is None

    def test_is_unknown_when_no_future_consumption_for_the_meter(self):
        description = _latest_meter_reading_description()
        assert description.value_fn(_data({})) is None
        assert description.value_fn(_data(None)) is None
