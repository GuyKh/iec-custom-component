"""IEC common functions."""

from collections.abc import Mapping
from datetime import date, datetime
from enum import Enum
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.helpers.device_registry import DeviceInfo
from iec_api.models.remote_reading import PeriodConsumption

from .const import COMMERCIAL_ACCOUNT_TYPE, COMMERCIAL_BP_TYPE, DOMAIN

TIMEZONE = ZoneInfo("Asia/Jerusalem")


def localize_datetime(dt: datetime) -> datetime:
    """Attach the IEC timezone to a naive datetime that is *already* in Asia/Jerusalem.

    This is NOT a general-purpose localisation helper.  Use it only for datetimes
    constructed from IEC API dates (e.g. ``datetime.combine(meter_start_date, ...)``)
    where the calendar date is inherently Jerusalem-local.  For ``datetime.now()``
    or ``datetime.fromtimestamp()`` use ``datetime.now(TIMEZONE)`` /
    ``datetime.fromtimestamp(ts, tz=TIMEZONE)`` instead.

    Args:
        dt: A naive datetime whose wall-clock value is already Asia/Jerusalem.

    Returns:
        A timezone-aware datetime in Asia/Jerusalem timezone.

    """
    if dt.tzinfo is not None:
        return dt
    return dt.replace(tzinfo=TIMEZONE)


def find_reading_by_date(daily_reading: PeriodConsumption, desired_date: date) -> bool:
    """Search for a daily reading matching a specific date.

    Args:
        daily_reading (PeriodConsumption): An object representing a daily reading.
            It is assumed to have a `interval` attribute of type `datetime`.
        desired_date (datetime): The date to search for.

    Returns:
        bool: True if a daily reading with the matching date is found, False otherwise.

    Raises:
        AttributeError: If the `daily_reading` object is missing a required attribute (e.g., `date`).
        TypeError: If the `daily_reading.date` attribute is not of type `datetime`.

    """
    return daily_reading.interval.date() == desired_date  # Checks if the dates match


class IecEntityType(Enum):
    """Entity type."""

    GENERIC = 1
    CONTRACT = 2
    METER = 3


def _account_value(account: Any, field: str) -> Any:
    """Return a field from a customer account model or mapping."""
    if isinstance(account, Mapping):
        return account.get(field)
    return getattr(account, field, None)


def _to_int(value: Any) -> int | None:
    """Convert an API enum-like value to int if possible."""
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def is_commercial_account(account: Any) -> bool:
    """Return whether an IEC customer account represents a commercial account.

    IEC currently exposes accountType=3 for company accounts and bpType=5 for
    corporate business partners. Either marker identifies the account's BP
    number as commercial.
    """
    if account is None or _account_value(account, "is_active_account") is False:
        return False
    return _to_int(_account_value(account, "account_type")) == COMMERCIAL_ACCOUNT_TYPE or (
        _to_int(_account_value(account, "bp_type")) == COMMERCIAL_BP_TYPE
    )


def get_device_info(
    contract_id: str,
    meter_id: str | None,
    iec_entity_type: IecEntityType = IecEntityType.GENERIC,
    is_shared: bool = False,
    is_commercial: bool = False,
) -> DeviceInfo:
    """Get device information based on contract ID and optional meter ID.

    Args:
        contract_id (str): The contract ID.
        meter_id (str, optional): The meter ID, if available.
        iec_entity_type (IecEntityType): The Entity Type
        is_shared (bool): Whether the contract belongs to a shared account.
        is_commercial (bool): Whether the contract belongs to a commercial account.

    Returns:
        DeviceInfo: An object containing device information.

    """

    name = "IEC"
    suffix_labels = []
    if is_shared:
        suffix_labels.append("Shared")
    if is_commercial:
        suffix_labels.append("Commercial")
    suffix = f" ({' '.join(suffix_labels)})" if suffix_labels else ""
    model = None
    serial_number = None
    match iec_entity_type:
        case IecEntityType.CONTRACT:
            contract_id = str(int(contract_id))
            name = f"IEC Contract [{contract_id}]{suffix}"
            model = "Contract: " + contract_id
        case IecEntityType.METER:
            name = f"IEC Meter [{meter_id}]{suffix}"
            model = "Contract: " + contract_id
            serial_number = ("Meter ID: " + meter_id) if meter_id else ""

    identifier: str = contract_id + (
        ("_" + meter_id)
        if (iec_entity_type == IecEntityType.METER and meter_id)
        else ""
    )
    return DeviceInfo(
        identifiers={
            # Serial numbers are unique identifiers within a specific domain
            (DOMAIN, identifier)
        },
        name=name,
        manufacturer="Israel Electric Company",
        model=model,
        serial_number=serial_number,
    )
