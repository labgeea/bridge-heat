"""BridgeHeat configuration constants (no embedded credentials)."""
DOMAIN = "bridge_heat"
PLATFORMS = ["sensor"]
SAMPLE_INTERVAL = 24 * 60 * 60
MIN_UPLOAD_INTERVAL = 60 * 60
MAX_UPLOAD_INTERVAL = 6 * 60 * 60
POLL_INTERVAL = 60
CHUNK_SIZE = 1500

CONF_API_BASE_URL = "api_base_url"
CONF_API_KEY = "api_key"
CONF_UPLOAD_ENABLED = "upload_enabled"
CONF_AUTOMATIC_ENABLED = "automatic_enabled"
CONF_ALLOWED_ENTITIES = "allowed_entities"
CONF_SHARE_LOCATION = "share_location"
CONF_SHARE_FRIENDLY_NAMES = "share_friendly_names"
MAX_REQUEST_RESULTS = 1024
TEMP = "Temperature"
HUMIDITY = "Humidity"
PRESSURE = "Pressure"
AQ = "Air Quality"
PERMISSION_DEFAULTS = {TEMP: False, HUMIDITY: False, PRESSURE: False, AQ: False}
PERMS_TITLE = "Bridge Heat"
