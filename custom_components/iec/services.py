"""IEC integration actions."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.json import json_dumps
from homeassistant.util.json import json_loads
from iec_api.models.exceptions import IECError
from iec_api.models.remote_reading import ReadingResolution

from .commons import TIMEZONE
from .const import (
    ATTRIBUTES_DICT_NAME,
    DOMAIN,
    JWT_DICT_NAME,
    METER_ID_ATTR_NAME,
    STATICS_DICT_NAME,
)
from .coordinator import IecApiCoordinator
from .diagnostics import TO_REDACT

_LOGGER = logging.getLogger(__name__)

SERVICE_SEND_CONSUMPTION_REPORT = "send_consumption_report"
SERVICE_DEBUG_GET_COORDINATOR_DATA = "debug_get_coordinator_data"
DEBUG_EVENT = "custom_component_debug_event"
ATTR_EMAIL = "email"
ATTR_CONTRACT_ID = "contract_id"

SEND_CONSUMPTION_REPORT_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_EMAIL): cv.string,
        vol.Optional(ATTR_CONTRACT_ID): cv.string,
    }
)

# Attempts per IEC request, and the delay between them: IEC's API fails
# intermittently (HTTP 500/504, invalid responses) and succeeds on a retry
_ATTEMPTS = 3
_RETRY_DELAY = 5  # seconds


def async_setup_services(hass: HomeAssistant) -> None:
    """Register the IEC actions."""

    async def _async_send_consumption_report(call: ServiceCall) -> None:
        contract_id = call.data.get(ATTR_CONTRACT_ID)
        if contract_id is not None:
            contract_id = str(int(contract_id))
        coordinator, contract_id = _find_contract(hass, contract_id)
        await _async_send_report(coordinator, contract_id, call.data.get(ATTR_EMAIL))

    hass.services.async_register(
        DOMAIN,
        SERVICE_SEND_CONSUMPTION_REPORT,
        _async_send_consumption_report,
        schema=SEND_CONSUMPTION_REPORT_SCHEMA,
    )

    async def _async_debug_get_coordinator_data(call: ServiceCall) -> ServiceResponse:
        """Return the coordinator data of every IEC entry, with secrets redacted.

        Same as the removed debug action (log it and fire an event), but redacted
        like the diagnostics download, and also returned as the action response.
        """
        data = {
            entry.title: async_redact_data(entry.runtime_data.data, TO_REDACT)
            if entry.runtime_data and entry.runtime_data.data
            else None
            for entry in hass.config_entries.async_entries(DOMAIN)
            if entry.state is ConfigEntryState.LOADED
        }
        # Convert dataclasses/datetimes to plain JSON values
        response = json_loads(json_dumps(data))
        _LOGGER.info("Coordinator data: %s", response)
        hass.bus.async_fire(DEBUG_EVENT, {"data": response})
        return response  # type: ignore[return-value]

    hass.services.async_register(
        DOMAIN,
        SERVICE_DEBUG_GET_COORDINATOR_DATA,
        _async_debug_get_coordinator_data,
        supports_response=SupportsResponse.OPTIONAL,
    )


def _contract_ids(coordinator: IecApiCoordinator) -> list[str]:
    return [
        str(int(key))
        for key in coordinator.data
        if key not in (STATICS_DICT_NAME, JWT_DICT_NAME)
    ]


def _find_contract(
    hass: HomeAssistant, contract_id: str | None
) -> tuple[IecApiCoordinator, str]:
    """Find the loaded IEC entry for a contract (or the first contract if not given)."""
    coordinators: list[IecApiCoordinator] = [
        entry.runtime_data
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
        and entry.runtime_data
        and entry.runtime_data.data
    ]
    if not coordinators:
        raise ServiceValidationError("The IEC integration has no data loaded yet")

    if contract_id is None:
        if len(coordinators) > 1:
            raise ServiceValidationError(
                "Several IEC accounts are configured; please specify contract_id"
            )
        contract_ids = _contract_ids(coordinators[0])
        if not contract_ids:
            raise ServiceValidationError("No IEC contract found")
        return coordinators[0], contract_ids[0]

    for coordinator in coordinators:
        if contract_id in _contract_ids(coordinator):
            return coordinator, contract_id
    raise ServiceValidationError(f"IEC contract {contract_id} was not found")


def _report_period_start() -> datetime:
    """First day of the current month (the previous month on the 1st)."""
    today = datetime.now(TIMEZONE)
    if today.day == 1:
        today -= timedelta(days=1)
    return today.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


async def _async_with_retries[T](
    description: str,
    request: Callable[[], Awaitable[T]],
    accept: Callable[[T], bool] = lambda _: True,
) -> T:
    """Run an IEC API request, retrying it on IECError or an unaccepted result."""
    for attempt in range(1, _ATTEMPTS + 1):
        try:
            result = await request()
        except IECError as err:
            if attempt == _ATTEMPTS:
                raise
            _LOGGER.debug("%s failed (%s), retrying", description, err)
        else:
            if accept(result) or attempt == _ATTEMPTS:
                return result
            _LOGGER.debug("%s was not accepted, retrying", description)
        await asyncio.sleep(_RETRY_DELAY)
    raise AssertionError("unreachable")


async def _async_send_report(
    coordinator: IecApiCoordinator, contract_id: str, email: str | None
) -> None:
    """Ask IEC to email the consumption report of a contract.

    Like the IEC website: fetch this month's readings, then send them back.
    """
    api = coordinator.api
    contract_data: dict[str, Any] = next(
        (
            value
            for key, value in coordinator.data.items()
            if key not in (STATICS_DICT_NAME, JWT_DICT_NAME)
            and str(int(key)) == contract_id
        ),
        {},
    )
    attributes = contract_data.get(ATTRIBUTES_DICT_NAME) or {}
    meter_id = attributes.get(METER_ID_ATTR_NAME)

    try:
        if not email:
            customer = await api.get_customer()
            email = customer.email if customer else None
            if not email:
                raise ServiceValidationError(
                    "No email address is registered for this IEC account; "
                    "pass an email to the action"
                )

        devices = [
            d
            for d in await api.get_devices(contract_id) or []
            if d.device_number and d.device_code
        ]
        if not devices:
            raise HomeAssistantError(f"No meter found for contract {contract_id}")
        # Prefer the contract's main meter, fall back to its first meter
        device = next((d for d in devices if d.device_number == meter_id), devices[0])

        from_date = _report_period_start()
        reading = await _async_with_retries(
            "Fetching consumption data",
            lambda: api.get_remote_reading(
                meter_kind="Consumption",
                meter_serial_number=device.device_number,
                meter_code=device.device_code,
                last_invoice_date=from_date,
                from_date=from_date,
                resolution=ReadingResolution.MONTHLY,
                contract_id=contract_id,
            ),
        )
        if not reading or not reading.meter_list:
            raise HomeAssistantError(
                f"IEC returned no consumption data for contract {contract_id}"
            )

        sent = await _async_with_retries(
            "Sending the consumption report",
            lambda: api.send_consumption_report_to_mail(
                email=email,
                smart_meter_list=reading.meter_list,
                contract_id=contract_id,
            ),
            accept=bool,
        )
    except IECError as err:
        raise HomeAssistantError(f"Failed sending consumption report: {err}") from err

    if not sent:
        raise HomeAssistantError("IEC did not accept the consumption report request")

    _LOGGER.info("Consumption report for contract %s was sent by email", contract_id)
