"""Local status entity: updates immediately when coordinator state changes."""
from homeassistant.components.sensor import SensorEntity

from .const import DOMAIN


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([BridgeHeatSensor(hass.data[DOMAIN][entry.entry_id])])


class BridgeHeatSensor(SensorEntity):
    _attr_name = "Bridge Heat"
    # Preserve existing registry identity (one integration entry per HA instance).
    _attr_unique_id = "bridge_heat"
    _attr_should_poll = False

    def __init__(self, coordinator):
        self.coordinator = coordinator

    @property
    def native_value(self):
        return self.coordinator.status

    @property
    def extra_state_attributes(self):
        return {
            "samples": self.coordinator.last_sample_count,
            "server_confirmed_stored": self.coordinator.last_stored_count,
            "server_reported_skipped": self.coordinator.last_skipped_count,
            "server_acceptance_uncertain": self.coordinator.last_acceptance_uncertain,
            "last_upload": self.coordinator.last_upload,
            "last_error": self.coordinator.last_error,
            "last_poll_error": self.coordinator.last_poll_error,
            "next_upload": self.coordinator.next_upload,
        }

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self.coordinator.add_listener(self.async_write_ha_state))
