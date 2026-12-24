"""Home Assistant lifecycle adapter for BridgeHeat."""
import logging
import math
import uuid

from homeassistant.helpers import instance_id
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.service import async_register_admin_service

from .collector import RecorderCollector
from .const import DOMAIN, PLATFORMS
from .coordinator import BridgeHeatCoordinator
from .models import Settings
from .uploader import BridgeHeatApi

_LOGGER = logging.getLogger(__name__)


async def get_device_id(hass, entry) -> str:
    """Preserve the previous device ID scheme for registered physical devices."""
    try:
        mac = await hass.async_add_executor_job(uuid.getnode)
        # uuid.getnode can generate a random multicast MAC if none is available.
        if mac and not (mac & (1 << 40)):
            return f"ha-{mac:012x}"
    except Exception:
        _LOGGER.warning("Hardware ID unavailable; using instance ID")
    try:
        ha_uuid = await instance_id.async_get(hass)
        if ha_uuid:
            return str(ha_uuid)
    except Exception:
        pass
    return str(entry.entry_id)


async def async_setup(hass, config):
    """Register the integration-wide manual service once, including before entry load."""
    hass.data.setdefault(DOMAIN, {})

    async def handle_upload(call):
        coordinators = list(hass.data[DOMAIN].values())
        if not coordinators:
            raise HomeAssistantError("No BridgeHeat integration entry is loaded")
        failures = []
        for coordinator in coordinators:
            result = await coordinator.upload()
            if not result.success:
                failures.append(result.message)
        if failures:
            raise HomeAssistantError("; ".join(failures))

    async_register_admin_service(hass, DOMAIN, "upload_data", handle_upload)
    return True


async def _reload_entry(hass, entry):
    # Revoke the OLD configuration before awaiting reload; do not leave a
    # stale client permitted to send under superseded consent or credentials.
    coordinator = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if coordinator is not None:
        coordinator.revoke()
    await hass.config_entries.async_reload(entry.entry_id)


async def async_setup_entry(hass, entry):
    settings = Settings.from_options(entry.options)
    api = None
    if settings.ready:
        api = BridgeHeatApi(
            async_get_clientsession(hass), settings.api_base_url, settings.api_key
        )
    elif settings.upload_enabled:
        _LOGGER.warning("Uploads disabled: approved HTTPS URL, API key, selected sensors and permissions required")
    device_id = await get_device_id(hass, entry)
    location = None
    if settings.share_location:
        lat, lon = hass.config.latitude, hass.config.longitude
        if (isinstance(lat, (int, float)) and not isinstance(lat, bool)
                and isinstance(lon, (int, float)) and not isinstance(lon, bool)
                and math.isfinite(lat) and math.isfinite(lon)
                and -90 <= lat <= 90 and -180 <= lon <= 180):
            location = f"{lat}, {lon}"
        else:
            _LOGGER.warning("Location sharing enabled but configured coordinates are invalid; omitting location")
    coordinator = BridgeHeatCoordinator(
        hass, RecorderCollector(hass, settings.permissions, settings.allowed_entities,
                                share_friendly_names=settings.share_friendly_names),
        api, device_id, location, automatic_enabled=settings.automatic_enabled
    )
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except Exception:
        hass.data[DOMAIN].pop(entry.entry_id, None)
        raise
    entry.async_on_unload(entry.add_update_listener(_reload_entry))
    coordinator.start()
    return True


async def async_unload_entry(hass, entry):
    """Fail closed even if platform unload fails."""
    coordinator = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if coordinator is not None:
        coordinator.revoke()
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    coordinator = hass.data[DOMAIN].pop(entry.entry_id, None)
    if coordinator is not None:
        await coordinator.stop()
    return True
