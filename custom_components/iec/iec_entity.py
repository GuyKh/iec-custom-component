"""Support for IEC base entities."""

from collections.abc import Callable, Iterable

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .commons import get_device_info, IecEntityType
from .coordinator import IecApiCoordinator


class IecEntity(CoordinatorEntity[IecApiCoordinator]):
    """Class describing IEC base-class entities."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: IecApiCoordinator,
        contract_id: str,
        meter_id: str | None,
        iec_entity_type: IecEntityType,
        is_shared: bool = False,
        is_commercial: bool = False,
    ):
        """Set up a IEC entity."""
        super().__init__(coordinator)
        self.contract_id = contract_id
        self.meter_id = meter_id
        self.iec_entity_type = iec_entity_type
        self.is_shared = is_shared
        self.is_commercial = is_commercial
        self._attr_device_info = get_device_info(
            self.contract_id if iec_entity_type != IecEntityType.GENERIC else "Generic",
            self.meter_id,
            self.iec_entity_type,
            self.is_shared,
            self.is_commercial,
        )


@callback
def async_add_entities_when_ready(
    entry: ConfigEntry,
    coordinator: IecApiCoordinator,
    async_add_entities: AddEntitiesCallback,
    build_entities: Callable[[IecApiCoordinator], Iterable[Entity]],
) -> None:
    """Add entities now if data is available, otherwise after the first refresh.

    The entities depend on the fetched data (contracts, smart meter, etc.), and
    the first refresh runs in the background, so platform setup can't wait for it.
    """
    if coordinator.data is not None:
        async_add_entities(build_entities(coordinator))
        return

    remove_listener: Callable[[], None] | None = None

    @callback
    def _async_on_coordinator_update() -> None:
        nonlocal remove_listener
        if coordinator.data is None or remove_listener is None:
            return
        remove_listener()
        remove_listener = None
        async_add_entities(build_entities(coordinator))

    remove_listener = coordinator.async_add_listener(_async_on_coordinator_update)

    @callback
    def _async_remove_listener() -> None:
        nonlocal remove_listener
        if remove_listener is not None:
            remove_listener()
            remove_listener = None

    entry.async_on_unload(_async_remove_listener)
