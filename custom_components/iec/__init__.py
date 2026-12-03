"""The IEC integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .coordinator import IecApiCoordinator
from .services import async_setup_services

type IecConfigEntry = ConfigEntry[IecApiCoordinator]

PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.BINARY_SENSOR]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the IEC integration."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: IecConfigEntry) -> bool:
    """Set up IEC from a config entry."""
    iec_coordinator = IecApiCoordinator(hass, entry)
    entry.runtime_data = iec_coordinator

    # Set up the platforms before any data is available; they add their entities
    # once the first refresh succeeds. The first refresh runs in the background so
    # slow IEC API responses don't delay Home Assistant startup.
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_create_background_task(
        hass,
        iec_coordinator.async_initial_refresh(),
        name="iec_initial_refresh",
    )

    return True


async def async_unload_entry(hass: HomeAssistant, entry: IecConfigEntry) -> bool:
    """Unload a config entry."""
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        coordinator = entry.runtime_data
        if coordinator:
            await coordinator.async_unload()
        entry.runtime_data = None  # type: ignore[assignment]

    return unload_ok
