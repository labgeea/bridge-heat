"""Small data models shared between the collector, client and coordinator."""
from dataclasses import dataclass, field
import re
from urllib.parse import urlsplit

from .const import (
    CONF_API_BASE_URL, CONF_API_KEY, CONF_UPLOAD_ENABLED, PERMISSION_DEFAULTS,
    CONF_ALLOWED_ENTITIES, CONF_AUTOMATIC_ENABLED, CONF_SHARE_LOCATION, CONF_SHARE_FRIENDLY_NAMES,
)


def valid_api_base_url(value: str) -> bool:
    """Accept an unambiguous HTTPS host, optional port and simple base path."""
    if not isinstance(value, str) or any(
        c.isspace() or ord(c) < 32 or ord(c) == 127 or c in "?#\\"
        for c in value
    ):
        return False
    try:
        parsed = urlsplit(value)
        port = parsed.port
        if (
            parsed.scheme != "https" or not parsed.hostname
            or not re.fullmatch(r"(?:\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+)(?::[0-9]+)?", parsed.netloc)
            or (port is not None and not 1 <= port <= 65535)
        ):
            return False
        if not parsed.netloc.startswith("[") and not all(
            re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
            for label in parsed.hostname.split(".")
        ):
            return False
        # No encoded separators, ambiguous dot segments or internal empty segments.
        return bool(
            re.fullmatch(r"(?:/[A-Za-z0-9._~-]+)*/?", parsed.path)
            and not any(part in (".", "..") for part in parsed.path.split("/"))
        )
    except ValueError:
        return False


def valid_sensor_selection(value) -> bool:
    """Do not reinterpret malformed or non-sensor selections as consent."""
    return isinstance(value, (list, tuple)) and all(
        isinstance(entity_id, str) and re.fullmatch(r"sensor\.[a-z0-9_]+", entity_id)
        for entity_id in value
    )


@dataclass(frozen=True)
class Settings:
    """Resolved options; disabled unless explicitly opted in."""
    api_base_url: str
    api_key: str = field(repr=False)
    upload_enabled: bool
    permissions: dict[str, bool]
    allowed_entities: tuple[str, ...]
    automatic_enabled: bool
    share_location: bool = False
    share_friendly_names: bool = False

    @classmethod
    def from_options(cls, options: dict):
        selected = options.get(CONF_ALLOWED_ENTITIES, [])
        return cls(
            str(options.get(CONF_API_BASE_URL) or "").strip(" ").rstrip("/"),
            str(options.get(CONF_API_KEY) or "").strip(),
            options.get(CONF_UPLOAD_ENABLED) is True,
            {key: options.get(key, default) is True
             for key, default in PERMISSION_DEFAULTS.items()},
            tuple(dict.fromkeys(selected)) if valid_sensor_selection(selected) else (),
            options.get(CONF_AUTOMATIC_ENABLED) is True,
            options.get(CONF_SHARE_LOCATION) is True,
            options.get(CONF_SHARE_FRIENDLY_NAMES) is True,
        )

    @property
    def ready(self) -> bool:
        return bool(
            self.upload_enabled and self.api_key
            and valid_api_base_url(self.api_base_url)
            and self.allowed_entities and any(self.permissions.values())
        )


def resolve_config_input(user_input: dict, previous: dict) -> tuple[dict, dict]:
    """Validate form input and prevent reuse of a credential at a changed endpoint."""
    data = dict(user_input)
    incoming = Settings.from_options(data)
    saved = Settings.from_options(previous)
    endpoint_changed = incoming.api_base_url != saved.api_base_url

    # A blank input keeps a saved key ONLY for the unchanged normalized endpoint.
    # When changing endpoints while disabled, discard the old credential.
    if endpoint_changed:
        key = incoming.api_key
    else:
        key = incoming.api_key or saved.api_key

    errors = {}
    if incoming.api_base_url and not valid_api_base_url(incoming.api_base_url):
        errors[CONF_API_BASE_URL] = "invalid_url"
    if (incoming.upload_enabled or key) and not incoming.api_base_url:
        errors[CONF_API_BASE_URL] = "invalid_url"

    # Also reject manually re-entering the old credential at a different endpoint.
    if endpoint_changed and saved.api_key and key == saved.api_key:
        errors[CONF_API_KEY] = "new_key_required"
        key = ""
    elif incoming.upload_enabled and not key:
        errors[CONF_API_KEY] = (
            "new_key_required" if endpoint_changed and saved.api_key else "required_key"
        )

    raw_selection = data.get(CONF_ALLOWED_ENTITIES, [])
    if not valid_sensor_selection(raw_selection):
        errors[CONF_ALLOWED_ENTITIES] = "invalid_sensor_selection"
    elif incoming.upload_enabled and not incoming.allowed_entities:
        errors[CONF_ALLOWED_ENTITIES] = "sensors_required"
    if incoming.upload_enabled and not any(incoming.permissions.values()):
        errors["base"] = "permissions_required"
    data[CONF_ALLOWED_ENTITIES] = list(incoming.allowed_entities)
    data[CONF_API_BASE_URL] = incoming.api_base_url
    data[CONF_API_KEY] = key
    data[CONF_SHARE_LOCATION] = incoming.share_location
    data[CONF_SHARE_FRIENDLY_NAMES] = incoming.share_friendly_names
    return data, errors


@dataclass(frozen=True)
class UploadResult:
    success: bool
    count: int
    message: str
    skipped: int = 0
    acceptance_uncertain: bool = False
    # count is the sum of stored counts in verified server responses, not samples sent.
