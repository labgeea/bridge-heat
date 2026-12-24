"""Read only explicitly authorized environmental sensor histories."""
import json
import logging
import math
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from .const import AQ, HUMIDITY, PRESSURE, TEMP, SAMPLE_INTERVAL
from .models import valid_sensor_selection

_LOGGER = logging.getLogger(__name__)
_TEMP_UNITS = {"°c", "°f", "c", "f", "k"}
_PRESSURE_UNITS = {"psi", "pa", "kpa", "hpa", "mmhg", "inhg", "bar", "mbar"}
# Secondary safety check; the explicit allowlist is the primary authorization.
_EXCLUDED = re.compile(
    r"(?:^|[._-])(?:battery|cpu|processor|memory|disk|swap|storage|ram|gpu|"
    r"voltage|current|power|signal|rssi|linkquality|illuminance|energy|consumption|"
    r"uptime|ping|latency|brightness|speed|volume|valve|co2|voc|backup|attempt|"
    r"timestamp|load|laptop|freezer|refrigerator)(?:$|[._-]|temperature|temp)",
    re.IGNORECASE,
)
_CLASS_UNITS = {
    "temperature": (TEMP, _TEMP_UNITS),
    "humidity": (HUMIDITY, {"%"}),
    "pressure": (PRESSURE, _PRESSURE_UNITS),
    # HA's AQI sensor can be dimensionless; require an explicit class for blank units.
    "aqi": (AQ, {"", "aqi"}),
}


def sensor_category(entity_id: str, attributes: dict) -> str | None:
    """Classify using compatible device class AND measurement units."""
    name = entity_id.lower()
    if not name.startswith("sensor.") or _EXCLUDED.search(name):
        return None
    dc = str(attributes.get("device_class") or "").strip().lower()
    unit = str(attributes.get("unit_of_measurement") or "").strip().lower()
    if dc in _CLASS_UNITS:
        category, units = _CLASS_UNITS[dc]
        return category if unit in units else None
    if dc:
        return None
    if unit in _TEMP_UNITS and any(x in name for x in ("_temp", ".temp", "temperature")):
        return TEMP
    if unit == "%" and any(x in name for x in ("_hum", ".hum", "humidity")):
        return HUMIDITY
    if unit in _PRESSURE_UNITS and any(x in name for x in ("_press", ".press", "pressure", "barometer")):
        return PRESSURE
    if unit == "aqi" and ("aqi" in name or "air_quality" in name):
        return AQ
    return None


def registry_disallows(entry) -> bool:
    """Exclude disabled and diagnostic/config entities even if selected."""
    if entry is None:
        return False
    category = getattr(entry, "entity_category", None)
    category = getattr(category, "value", category)
    return bool(getattr(entry, "disabled_by", None) or category is not None)


def _chunks(values, size=500):
    values = list(values)
    for i in range(0, len(values), size):
        yield values[i:i + size]


class RecorderCollector:
    """Read authorized sensor IDs only; category and unit validation is per row."""

    def __init__(self, hass, permissions: dict[str, bool], allowed_entities=(), *, share_friendly_names=False):
        self.hass = hass
        self.permissions = dict(permissions)
        self.share_friendly_names = share_friendly_names is True
        self.allowed_entities = frozenset(allowed_entities) if valid_sensor_selection(allowed_entities) else frozenset()

    def authorization_snapshot(self) -> dict[str, tuple]:
        """Capture current eligible registry identities and measurement types."""
        if not self.allowed_entities or not any(self.permissions.values()):
            return {}
        # A registry entry supplies diagnostic/disabled metadata not stored in Recorder.
        # Resolve active state and registry on HA's event loop.
        from homeassistant.helpers import entity_registry
        registry = entity_registry.async_get(self.hass)
        selected = {}
        for entity_id in sorted(self.allowed_entities):
            state = self.hass.states.get(entity_id)
            entry = registry.async_get(entity_id)
            # Without a registry identity, a reused entity ID cannot be distinguished.
            if (
                state is None or entry is None or registry_disallows(entry)
                or not getattr(entry, "platform", None) or not getattr(entry, "unique_id", None)
            ):
                continue
            if self.permissions.get(sensor_category(entity_id, state.attributes), False):
                selected[entity_id] = (
                    entry.platform, entry.unique_id,
                    getattr(entry, "id", None),
                    getattr(entry, "device_id", None),
                    getattr(entry, "config_entry_id", None),
                    str(state.attributes.get("device_class") or "").strip().lower(),
                    str(state.attributes.get("unit_of_measurement") or "").strip().lower(),
                    self._friendly_name(state.attributes) if self.share_friendly_names else None,
                )
        return selected

    @staticmethod
    def _friendly_name(attrs):
        # Use the current label, never arbitrary historical manufacturer metadata.
        name = attrs.get("friendly_name")
        if isinstance(name, str) and 0 < len(name.strip()) <= 255 and len(name) <= 255:
            return name if not any(ord(c) < 32 or ord(c) == 127 for c in name) else None
        return None

    def eligible_entity_ids(self) -> list[str]:
        """Resolve only current, selected, registered and eligible sensors."""
        return list(self.authorization_snapshot())

    def authorization_current(self, snapshot: dict[str, tuple]) -> bool:
        """All original identities must still be eligible; new ones are not added."""
        current = self.authorization_snapshot()
        return bool(snapshot) and all(
            current.get(entity_id) == identity for entity_id, identity in snapshot.items()
        )

    async def collect(self, location: str | None, snapshot: dict[str, tuple]) -> list[dict]:
        if not self.authorization_current(snapshot):
            return []
        db_path = self.hass.config.path("home-assistant_v2.db")
        return await self.hass.async_add_executor_job(
            self.read_samples, db_path, list(snapshot), location, None,
            {entity: identity[-1] for entity, identity in snapshot.items()} if self.share_friendly_names else None
        )

    def read_samples(self, db_path, matched_entity_ids, location, now_ts=None, friendly_names=None):
        """Read 24 hours from previously authorized and currently eligible IDs only."""
        selected = sorted(self.allowed_entities.intersection(matched_entity_ids))
        if not selected or not any(self.permissions.values()):
            return []
        uri = Path(db_path).resolve().as_uri() + "?mode=ro"
        results = []
        with closing(sqlite3.connect(uri, uri=True, timeout=10)) as conn:
            conn.row_factory = sqlite3.Row
            if now_ts is None:
                now_ts = time.time()
            since = now_ts - SAMPLE_INTERVAL
            metadata = {}
            for chunk in _chunks(selected):
                placeholders = ",".join("?" for _ in chunk)
                for row in conn.execute(
                    f"SELECT metadata_id, entity_id FROM states_meta WHERE entity_id IN ({placeholders})", chunk
                ):
                    metadata[row["metadata_id"]] = row["entity_id"]
            # No discovery based on broad database names: only selected IDs are queried.
            for ids in _chunks(sorted(metadata)):
                placeholders = ",".join("?" for _ in ids)
                query = f"""
                    SELECT s.state, s.metadata_id, a.shared_attrs, s.last_updated_ts
                    FROM states s LEFT JOIN state_attributes a
                        ON s.attributes_id = a.attributes_id
                    WHERE s.metadata_id IN ({placeholders})
                      AND s.last_updated_ts >= ? AND s.last_updated_ts <= ?
                      AND s.state NOT IN ('unknown','unavailable','')
                    ORDER BY s.metadata_id, s.last_updated_ts
                """
                for row in conn.execute(query, [*ids, since, now_ts]):
                    try:
                        attrs = json.loads(row["shared_attrs"] or "{}")
                        if not isinstance(attrs, dict) or not math.isfinite(float(row["state"])):
                            continue
                        # The API explicitly supports epoch seconds; floor to its documented second precision.
                        stamp = math.floor(row["last_updated_ts"])
                    except (ValueError, TypeError, OverflowError, OSError):
                        continue
                    entity = metadata[row["metadata_id"]]
                    category = sensor_category(entity, attrs)
                    if not self.permissions.get(category, False):
                        continue
                    safe_attrs = {
                        key: attrs[key] for key in ("device_class", "unit_of_measurement")
                        if isinstance(attrs.get(key), str)
                    }
                    if self.share_friendly_names and friendly_names:
                        name = self._friendly_name({"friendly_name": friendly_names.get(entity)})
                        if name is not None:
                            safe_attrs["friendly_name"] = name
                    sample = {"entity": entity, "attributes": safe_attrs,
                              "state": str(row["state"]), "time": stamp}
                    if location is not None:
                        sample["location"] = location
                    results.append(sample)
        _LOGGER.info("Collected %d eligible Recorder samples", len(results))
        return results
