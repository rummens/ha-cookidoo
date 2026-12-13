"""Ingredient icons and notes from the public recipe page.

The API client drops them, and the public page needs no login.
"""

from html import unescape
import logging
import re

from aiohttp import ClientError, ClientTimeout

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

_LOGGER = logging.getLogger(__name__)

_BLOCK = re.compile(r"<recipe-ingredient>(.*?)</recipe-ingredient>", re.DOTALL)
_ICON = re.compile(r'class="recipe-ingredient__image"\s+src="(https://[^"]+)"')
_FIELD = r'<span class="recipe-ingredient__{}">(.*?)</span>'


def normalize(value: str) -> str:
    """Collapse markup entities and whitespace."""
    return " ".join(unescape(value).split())


def _field(block: str, field: str) -> str:
    match = re.search(_FIELD.format(field), block, re.DOTALL)
    return normalize(match.group(1)) if match else ""


def parse_ingredients(page: str) -> dict[str, list[dict[str, str]]]:
    """Return icon, note and alternative for each ingredient name, in page order."""
    found: dict[str, list[dict[str, str]]] = {}
    for block in _BLOCK.findall(page):
        if not (name := _field(block, "name")):
            continue
        icon = _ICON.search(block)
        found.setdefault(name, []).append(
            {
                "icon": icon.group(1) if icon else "",
                "note": _field(block, "description").strip(" ,"),
                "alternative": _field(block, "alternative"),
            }
        )
    return found


async def async_ingredient_extras(
    hass: HomeAssistant, url: str
) -> dict[str, list[dict[str, str]]]:
    """Load the extras. A failure only costs the icons, never the recipe."""
    try:
        async with async_get_clientsession(hass).get(
            url, timeout=ClientTimeout(total=8)
        ) as response:
            response.raise_for_status()
            return parse_ingredients(await response.text())
    except (ClientError, TimeoutError, UnicodeDecodeError) as err:
        _LOGGER.debug("No ingredient icons for %s: %s", url, err)
        return {}
