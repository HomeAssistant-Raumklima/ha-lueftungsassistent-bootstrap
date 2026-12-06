"""Masked token, channel, download preview, confirmation and restart as in Klima."""
from functools import partial
from pathlib import Path

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectSelector, SelectSelectorConfig, SelectSelectorMode,
    TextSelector, TextSelectorConfig, TextSelectorType,
)

from .bootstrap import review, activate, mark_installed, product_installed_this_process
from .const import (
    CONF_CHANNEL, CONF_OWNER, CONF_REPO, CONF_TOKEN, DATA_HANDOVER_COMPLETE,
    DATA_INSTALLED_AT, DATA_INSTALLED_VERSION, DATA_RESTART_REQUIRED,
    DEFAULT_OWNER, DEFAULT_REPO, DOMAIN, NAME, PRODUCT_DOMAIN, REQUIRED_TOKEN_PERMISSION,
)
from .installer_core import InstallError, RestoreNeeded
from .release_contract import InvalidRelease
from .release_feed import FeedError, GitHubFeed

_TOKEN_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
_CHANNEL_SELECTOR = SelectSelector(
    SelectSelectorConfig(options=["stable", "beta"], mode=SelectSelectorMode.DROPDOWN,
                         translation_key="channel")
)


class BootstrapConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1
    MINOR_VERSION = 1

    async def async_step_user(self, user_input=None):
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        error = {}
        if user_input is not None:
            credential = user_input[CONF_TOKEN].strip()
            channel = user_input[CONF_CHANNEL]
            config = Path(self.hass.config.config_dir)
            try:
                baseline = await self.hass.async_add_executor_job(partial(
                    review, config, existing_entry=bool(self.hass.config_entries.async_entries(PRODUCT_DOMAIN))))
                feed = GitHubFeed(async_get_clientsession(self.hass), credential)
                await feed.check_access()
                target = await feed.available(baseline.prior_tag[1:] if baseline.prior_tag else "0.0.0", channel)
                if target is None:
                    error["base"] = "release_not_found"
                else:
                    self._prepared = credential, channel, baseline, target
                    return await self.async_step_confirm()
            except FeedError as err:
                error["base"] = err.key
            except (InstallError, OSError, ValueError):
                error["base"] = "unsupported_installation"
        return self.async_show_form(step_id="user", data_schema=vol.Schema({
            vol.Required(CONF_TOKEN): _TOKEN_SELECTOR,
            vol.Required(CONF_CHANNEL, default="stable"): _CHANNEL_SELECTOR,
        }), errors=error, description_placeholders={
            "repository": f"{DEFAULT_OWNER}/{DEFAULT_REPO}", "permission": REQUIRED_TOKEN_PERMISSION,
        })

    async def async_step_confirm(self, user_input=None):
        credential, channel, baseline, target = self._prepared
        errors = {}
        if user_input is not None:
            try:
                feed = GitHubFeed(async_get_clientsession(self.hass), credential)
                fresh = await feed.exact(target.version)
                if fresh != target:
                    raise InvalidRelease("Release geändert.")
                archive, manifest = await feed.package(fresh)
                await self.hass.async_add_executor_job(
                    activate, Path(self.hass.config.config_dir), baseline, target.version,
                    channel, archive, manifest,
                )
            except RestoreNeeded:
                return self.async_abort(reason="restore_needed")
            except FeedError as err:
                errors["base"] = err.key
            except (InvalidRelease, InstallError, OSError):
                errors["base"] = "integrity_error"
            else:
                mark_installed(self.hass, target.version)
                self._prepared = None
                return self.async_create_entry(title=NAME, data={
                    CONF_TOKEN: credential, CONF_CHANNEL: channel,
                    CONF_OWNER: DEFAULT_OWNER, CONF_REPO: DEFAULT_REPO,
                    DATA_INSTALLED_VERSION: target.version, DATA_INSTALLED_AT: target.tag,
                    DATA_RESTART_REQUIRED: True, DATA_HANDOVER_COMPLETE: False,
                })
        return self.async_show_form(step_id="confirm", data_schema=vol.Schema({}), errors=errors,
                                   description_placeholders={"old": baseline.prior_tag or "–", "new": target.tag})

    async def async_step_reconfigure(self, user_input=None):
        """Rotate an expiring read-only token or change the channel without reinstalling."""
        entry = self._get_reconfigure_entry()
        errors = {}
        if user_input is not None:
            credential = user_input[CONF_TOKEN].strip()
            channel = user_input[CONF_CHANNEL]
            feed = GitHubFeed(async_get_clientsession(self.hass), credential)
            try:
                await feed.check_access()
            except FeedError as err:
                errors["base"] = err.key
            else:
                self.hass.config_entries.async_update_entry(entry, data={
                    **entry.data,
                    CONF_TOKEN: credential,
                    CONF_CHANNEL: channel,
                    DATA_HANDOVER_COMPLETE: False,
                })
                products = self.hass.config_entries.async_entries(PRODUCT_DOMAIN)
                if products and not product_installed_this_process(self.hass):
                    self.hass.config_entries.async_schedule_reload(products[0].entry_id)
                return self.async_abort(reason="reconfigure_successful")
        return self.async_show_form(step_id="reconfigure", data_schema=vol.Schema({
            vol.Required(CONF_TOKEN): _TOKEN_SELECTOR,
            vol.Required(CONF_CHANNEL, default=entry.data.get(CONF_CHANNEL, "stable")): _CHANNEL_SELECTOR,
        }), errors=errors, description_placeholders={"repository": f"{DEFAULT_OWNER}/{DEFAULT_REPO}"})
