"""The Cookidoo integration."""

import logging
from pathlib import Path

from cookidoo_api import (
    CookidooAuthException,
    CookidooParseException,
    CookidooRequestException,
)

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.const import CONF_EMAIL, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError, ConfigEntryNotReady
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .coordinator import CookidooConfigEntry, CookidooDataUpdateCoordinator
from .helpers import cookidoo_from_config_entry
from .services import async_setup_services

PLATFORMS: list[Platform] = [
    Platform.BUTTON,
    Platform.CALENDAR,
    Platform.SENSOR,
    Platform.TODO,
]

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
VIEW_URL = "/cookidoo_static/recipe-view.js"
VERSION = "2026.12.2.4"


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the Cookidoo services."""
    async_setup_services(hass)
    view = Path(__file__).parent / "frontend" / "recipe-view.js"
    await hass.http.async_register_static_paths(
        [StaticPathConfig(VIEW_URL, str(view), False)]
    )
    add_extra_js_url(hass, f"{VIEW_URL}?v={VERSION}")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: CookidooConfigEntry) -> None:
    """Set up Cookidoo from a config entry."""

    coordinator = CookidooDataUpdateCoordinator(
        hass, await cookidoo_from_config_entry(hass, entry), entry
    )
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)


async def async_unload_entry(hass: HomeAssistant, entry: CookidooConfigEntry) -> None:
    """Unload a config entry."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)


def _migrate_identifiers(
    hass: HomeAssistant,
    config_entry: CookidooConfigEntry,
    old_prefix: str,
    new_unique_id: str,
) -> None:
    """Migrate device identifiers and entity unique_ids from old to new prefix."""
    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    device_entries = dr.async_entries_for_config_entry(
        device_registry, config_entry_id=config_entry.entry_id
    )
    entity_entries = er.async_entries_for_config_entry(
        entity_registry, config_entry_id=config_entry.entry_id
    )
    for dev in device_entries:
        new_identifiers = {
            (DOMAIN, new_unique_id) if domain == DOMAIN else (domain, identifier)
            for domain, identifier in dev.identifiers
        }
        device_registry.async_update_device(dev.id, new_identifiers=new_identifiers)
    for ent in entity_entries:
        if ent.unique_id and ent.unique_id.startswith(f"{old_prefix}_"):
            new_entity_unique_id = f"{new_unique_id}{ent.unique_id[len(old_prefix) :]}"
            if (
                existing_entity_id := entity_registry.async_get_entity_id(
                    ent.domain, ent.platform, new_entity_unique_id
                )
            ) and existing_entity_id != ent.entity_id:
                existing_ent = entity_registry.async_get(existing_entity_id)
                if (
                    existing_ent
                    and existing_ent.config_entry_id == config_entry.entry_id
                ):
                    entity_registry.async_remove(ent.entity_id)
                    continue

            entity_registry.async_update_entity(
                ent.entity_id,
                new_unique_id=new_entity_unique_id,
            )


async def async_migrate_entry(
    hass: HomeAssistant, config_entry: CookidooConfigEntry
) -> None:
    """Migrate config entry."""
    _LOGGER.debug("Migrating from version %s", config_entry.version)

    if config_entry.version == 1 and config_entry.minor_version == 1:
        # Add the unique uuid (first migration, entities used config_entry_id as prefix)
        cookidoo = await cookidoo_from_config_entry(hass, config_entry)

        try:
            await cookidoo.login()
            user_info = await cookidoo.get_user_info()
        except CookidooAuthException as e:
            raise ConfigEntryError(
                translation_domain=DOMAIN,
                translation_key="setup_authentication_exception",
                translation_placeholders={"email": config_entry.data[CONF_EMAIL]},
            ) from e
        except (CookidooParseException, CookidooRequestException) as e:
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN,
                translation_key="setup_request_exception",
            ) from e

        _migrate_identifiers(hass, config_entry, config_entry.entry_id, user_info.id)
        hass.config_entries.async_update_entry(
            config_entry, unique_id=user_info.id, minor_version=3
        )

    if config_entry.version == 1 and config_entry.minor_version == 2:
        # Migrate unique_id from old CIAM sub to community profile id
        cookidoo = await cookidoo_from_config_entry(hass, config_entry)

        try:
            await cookidoo.login()
            user_info = await cookidoo.get_user_info()
        except CookidooAuthException as e:
            raise ConfigEntryError(
                translation_domain=DOMAIN,
                translation_key="setup_authentication_exception",
                translation_placeholders={"email": config_entry.data[CONF_EMAIL]},
            ) from e
        except (CookidooParseException, CookidooRequestException) as e:
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN,
                translation_key="setup_request_exception",
            ) from e

        old_unique_id = config_entry.unique_id
        if old_unique_id and old_unique_id != user_info.id:
            _migrate_identifiers(hass, config_entry, old_unique_id, user_info.id)
        hass.config_entries.async_update_entry(
            config_entry, unique_id=user_info.id, minor_version=3
        )

    _LOGGER.debug(
        "Migration to version %s.%s successful",
        config_entry.version,
        config_entry.minor_version,
    )
