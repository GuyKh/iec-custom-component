"""Support for IEC buttons."""

from __future__ import annotations

import logging

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from iec_api.models.exceptions import IECError

from .commons import IecEntityType
from .const import (
    ATTRIBUTES_DICT_NAME,
    IS_SHARED_ATTR_NAME,
    JWT_DICT_NAME,
    METER_ID_ATTR_NAME,
    STATICS_DICT_NAME,
)
from .coordinator import IecApiCoordinator
from .iec_entity import IecEntity

_LOGGER = logging.getLogger(__name__)

SEND_CONSUMPTION_REPORT = ButtonEntityDescription(
    key="send_consumption_report",
    translation_key="send_consumption_report",
    icon="mdi:email-arrow-right-outline",
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up IEC buttons based on a config entry."""
    coordinator: IecApiCoordinator = entry.runtime_data
    if coordinator.data is None:
        _LOGGER.error(
            "Coordinator has no data - skipping button setup. Reauth may be needed."
        )
        return

    async_add_entities(_build_buttons(coordinator))


def _build_buttons(coordinator: IecApiCoordinator) -> list[ButtonEntity]:
    """Build one 'send consumption report' button per contract."""
    contract_keys = [
        key for key in coordinator.data if key not in (STATICS_DICT_NAME, JWT_DICT_NAME)
    ]
    is_multi_contract = len(contract_keys) > 1

    return [
        IecSendConsumptionReportButton(
            coordinator,
            contract_key,
            is_multi_contract,
            coordinator.data[contract_key].get(ATTRIBUTES_DICT_NAME),
        )
        for contract_key in contract_keys
    ]


class IecSendConsumptionReportButton(IecEntity, ButtonEntity):
    """Button that asks IEC to email the consumption report of a contract."""

    entity_description = SEND_CONSUMPTION_REPORT

    def __init__(
        self,
        coordinator: IecApiCoordinator,
        contract_id: str,
        is_multi_contract: bool,
        attributes: dict | None,
    ):
        """Initialize the button."""
        super().__init__(
            coordinator,
            str(int(contract_id)),
            attributes.get(METER_ID_ATTR_NAME) if attributes else None,
            IecEntityType.CONTRACT,
            bool(attributes and attributes.get(IS_SHARED_ATTR_NAME)),
        )
        self._attr_unique_id = f"{contract_id}_{SEND_CONSUMPTION_REPORT.key}"
        self._attr_translation_placeholders = {
            "multi_contract": f" of {contract_id}" if is_multi_contract else ""
        }

    async def async_press(self) -> None:
        """Send the consumption report to the email registered with IEC."""
        api = self.coordinator.api
        try:
            customer = await api.get_customer()
            if not customer or not customer.email:
                raise HomeAssistantError(
                    "No email address is registered for this IEC account"
                )

            devices = [
                d
                for d in await api.get_devices(self.contract_id) or []
                if d.device_number and d.device_code
            ]
            # Prefer this entity's meter, fall back to the contract's first meter
            device = next(
                (d for d in devices if d.device_number == self.meter_id),
                devices[0] if devices else None,
            )
            if device is None:
                raise HomeAssistantError(
                    f"No meter found for contract {self.contract_id}"
                )

            sent = await api.send_consumption_report_to_mail(
                email=customer.email,
                contract_id=self.contract_id,
                device_id=device.device_number,
                device_code=device.device_code,
            )
        except IECError as err:
            raise HomeAssistantError(
                f"Failed sending consumption report: {err}"
            ) from err

        if not sent:
            raise HomeAssistantError(
                "IEC did not accept the consumption report request"
            )

        _LOGGER.info(
            "Consumption report for contract %s was sent to the email registered with IEC",
            self.contract_id,
        )
