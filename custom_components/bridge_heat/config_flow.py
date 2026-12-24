"""Configure consent, endpoint and API credential without hardcoding secrets."""
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    EntitySelector, EntitySelectorConfig, TextSelector, TextSelectorConfig, TextSelectorType,
)

from .const import (
    DOMAIN, PERMS_TITLE, CONF_API_BASE_URL, CONF_API_KEY, CONF_UPLOAD_ENABLED,
    PERMISSION_DEFAULTS, CONF_ALLOWED_ENTITIES, CONF_AUTOMATIC_ENABLED,
    CONF_SHARE_LOCATION, CONF_SHARE_FRIENDLY_NAMES,
)
from .models import resolve_config_input


def _schema(options):
    fields = {
        vol.Optional(CONF_API_BASE_URL, default=options.get(CONF_API_BASE_URL, "")): str,
        vol.Optional(CONF_API_KEY, default=""): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
        vol.Optional(CONF_UPLOAD_ENABLED, default=options.get(CONF_UPLOAD_ENABLED, False)): bool,
        vol.Optional(CONF_AUTOMATIC_ENABLED, default=options.get(CONF_AUTOMATIC_ENABLED, False)): bool,
        vol.Optional(CONF_SHARE_LOCATION, default=options.get(CONF_SHARE_LOCATION) is True): bool,
        vol.Optional(CONF_SHARE_FRIENDLY_NAMES, default=options.get(CONF_SHARE_FRIENDLY_NAMES) is True): bool,
        vol.Optional(CONF_ALLOWED_ENTITIES, default=options.get(CONF_ALLOWED_ENTITIES, [])):
            EntitySelector(EntitySelectorConfig(domain="sensor", multiple=True)),
    }
    fields.update({
        vol.Optional(key, default=options.get(key, default)): bool
        for key, default in PERMISSION_DEFAULTS.items()
    })
    return vol.Schema(fields)



class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="already_configured")
        errors = {}
        previous = {}
        if user_input is not None:
            data, errors = resolve_config_input(user_input, previous)
            if not errors:
                return self.async_create_entry(title=PERMS_TITLE, data={}, options=data)
            previous = {key: value for key, value in user_input.items() if key != CONF_API_KEY}
        return self.async_show_form(step_id="user", data_schema=_schema(previous), errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return OptionsFlowHandler()


class OptionsFlowHandler(config_entries.OptionsFlow):
    async def async_step_init(self, user_input=None):
        previous = self.config_entry.options
        errors = {}
        defaults = previous
        if user_input is not None:
            data, errors = resolve_config_input(user_input, previous)
            if not errors:
                return self.async_create_entry(title="", data=data)
            defaults = {**previous, **{k: v for k, v in user_input.items() if k != CONF_API_KEY}}
        return self.async_show_form(step_id="init", data_schema=_schema(defaults), errors=errors)
