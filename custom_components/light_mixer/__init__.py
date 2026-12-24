from __future__ import annotations

import hashlib
import logging
import shutil
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .coordinator import LightMixerCoordinator

PLATFORMS = ["binary_sensor", "button", "light", "number", "select", "sensor"]

_LOGGER = logging.getLogger(__name__)

_CARD_FILENAME = "light-mixer-card.js"
_CARD_URL = f"/local/{_CARD_FILENAME}"


def _copy_card(config_dir: str) -> str:
    """Copy the card to /config/www if it changed; return a short hash of its content."""
    source = Path(__file__).parent / "www" / _CARD_FILENAME
    dest_dir = Path(config_dir) / "www"
    dest = dest_dir / _CARD_FILENAME

    dest_dir.mkdir(exist_ok=True)

    content = source.read_bytes()
    if not dest.exists() or dest.read_bytes() != content:
        shutil.copy2(source, dest)
    return hashlib.sha1(content).hexdigest()[:8]


async def _async_copy_card(hass: HomeAssistant) -> None:
    version = await hass.async_add_executor_job(_copy_card, hass.config.config_dir)
    # Version derived from the card content: the URL changes whenever the card does,
    # so browsers drop their cached copy without the user touching anything
    await _async_register_card_resource(hass, f"{_CARD_URL}?v={version}")


def _get_lovelace_resources(hass: HomeAssistant):
    """Return the Lovelace resource collection, or None if unavailable."""
    lovelace = hass.data.get("lovelace")
    if lovelace is None:
        return None
    # LovelaceData object on recent HA, plain dict on older versions
    return getattr(lovelace, "resources", None) or (
        lovelace.get("resources") if isinstance(lovelace, dict) else None
    )


async def _async_register_card_resource(hass: HomeAssistant, url: str) -> None:
    """Create or update the card's Lovelace resource so its URL carries the current version."""
    resources = _get_lovelace_resources(hass)
    # YAML-mode resources are read-only: the user manages them in configuration.yaml
    if resources is None or not hasattr(resources, "async_create_item"):
        return
    try:
        if not resources.loaded:
            await resources.async_load()
            resources.loaded = True

        existing = [r for r in resources.async_items() if r["url"].split("?")[0] == _CARD_URL]
        if not existing:
            await resources.async_create_item({"res_type": "module", "url": url})
            return
        for item in existing:
            if item["url"] != url:
                await resources.async_update_item(item["id"], {"res_type": "module", "url": url})
    except Exception:  # noqa: BLE001 — never block the integration over the card
        _LOGGER.warning("Could not register the Light Mixer card as a Lovelace resource", exc_info=True)


async def _async_unregister_card_resource(hass: HomeAssistant) -> None:
    resources = _get_lovelace_resources(hass)
    if resources is None or not hasattr(resources, "async_delete_item"):
        return
    try:
        if not resources.loaded:
            await resources.async_load()
            resources.loaded = True
        for item in list(resources.async_items()):
            if item["url"].split("?")[0] == _CARD_URL:
                await resources.async_delete_item(item["id"])
    except Exception:  # noqa: BLE001
        _LOGGER.warning("Could not remove the Light Mixer card Lovelace resource", exc_info=True)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    await _async_copy_card(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    await _async_copy_card(hass)
    # One coordinator per entry, stored in hass.data and shared across all platforms
    coordinator = LightMixerCoordinator(hass, entry)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        hass.data[DOMAIN].pop(entry.entry_id)
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    if not hass.config_entries.async_entries(DOMAIN):
        dest = Path(hass.config.config_dir) / "www" / _CARD_FILENAME
        await hass.async_add_executor_job(dest.unlink, True)
        await _async_unregister_card_resource(hass)
