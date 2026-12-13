"""Services to read recipes and the meal plan."""

from collections.abc import Awaitable, Callable
from datetime import timedelta
from html import unescape
import re
import time
from typing import Any

from cookidoo_api import (
    CookidooAuthException,
    CookidooException,
    CookidooParseException,
)
import probatio

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import CookidooDataUpdateCoordinator
from .public_page import async_ingredient_extras, normalize
from .recipe_url import is_custom, recipe_url

SERVICE_GET_RECIPE = "get_recipe_details"
SERVICE_ADD_TO_MEAL_PLAN = "add_to_meal_plan"
SERVICE_GET_MEAL_PLAN = "get_meal_plan"
CACHE_SECONDS = 3600
CACHE_SIZE = 30

_ID_IN_URL = re.compile(r"/(?:recipes/recipe|created-recipes)/[^/]+/([^/?#]+)")
_VALID_ID = re.compile(r"[A-Za-z0-9_-]+")
_BREAKS = re.compile(r"<\s*(?:br\s*/?|/p|/li|/div)\s*>", re.IGNORECASE)
_TAGS = re.compile(r"<[^>]+>")
# Cookidoo marks what it shows in bold, mostly the Thermomix settings, with <nobr>
_BOLD = re.compile(r"<nobr[^>]*>(.*?)</nobr>", re.IGNORECASE | re.DOTALL)
_MARKS = re.compile("([\x01\x02])")


# Thermomix symbols are private-use glyphs of the Cookidoo font.
_SYMBOLS = {
    "de": {"\ue002": "Sanftrührstufe", "\ue003": "↺ Linkslauf"},
    "en": {"\ue002": "gentle stir", "\ue003": "↺ reverse"},
}


def _text(html: str, language: str) -> str:
    """Turn the step markup into plain text."""
    plain = unescape(_TAGS.sub("", _BREAKS.sub("\n", html)))
    for glyph, word in _SYMBOLS.get(language[:2], _SYMBOLS["en"]).items():
        plain = plain.replace(glyph, word)
    lines = (" ".join(line.split()) for line in plain.split("\n"))
    return "\n".join(line for line in lines if line)


def _step(title: str, html: str, language: str) -> dict[str, Any]:
    """Return a step as plain text and as parts that keep the bold marks."""
    marked = _text(_BOLD.sub("\x01\\1\x02", html), language)
    parts: list[dict[str, Any]] = []
    bold = False
    for piece in _MARKS.split(marked):
        if piece in ("\x01", "\x02"):
            bold = piece == "\x01"
        elif piece:
            parts.append({"text": piece, "bold": bold})
    return {"title": title, "text": "".join(p["text"] for p in parts), "parts": parts}


def _ingredients(
    items: list[Any], extras: dict[str, list[dict[str, str]]]
) -> list[dict[str, str]]:
    """Add icon and note from the public page, matched by name."""
    result = []
    for item in items:
        queue = extras.get(normalize(item.name))
        extra = queue.pop(0) if queue else {}
        result.append(
            {
                "name": item.name,
                "amount": item.description.strip(),
                "icon": extra.get("icon", ""),
                "note": extra.get("note", ""),
                "alternative": extra.get("alternative", ""),
            }
        )
    return result


def _coordinator(hass: HomeAssistant) -> CookidooDataUpdateCoordinator:
    entries = [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
    ]
    if not entries:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="not_loaded"
        )
    return entries[0].runtime_data


async def _call[_T](
    coordinator: CookidooDataUpdateCoordinator, func: Callable[[], Awaitable[_T]]
) -> _T:
    """Run a request, logging in again once if the token expired."""
    try:
        try:
            return await func()
        except CookidooAuthException:
            await coordinator.cookidoo.login()
            return await func()
    except CookidooParseException as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="recipe_unreadable"
        ) from err
    except CookidooException as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="fetch_failed"
        ) from err


async def _load_recipe(
    coordinator: CookidooDataUpdateCoordinator, recipe_id: str
) -> dict[str, Any]:
    api = coordinator.cookidoo
    # the recipe language, which can differ from the Home Assistant language
    language = coordinator.cookidoo.localization.language
    if is_custom(recipe_id):
        custom = await _call(coordinator, lambda: api.get_custom_recipe(recipe_id))
        ingredients = [
            {"name": item, "amount": "", "icon": "", "note": "", "alternative": ""}
            for item in custom.ingredients
        ]
        steps = [
            {
                "title": "",
                "steps": [_step("", s, language) for s in custom.instructions],
            }
        ]
        utensils, difficulty, notes = list(custom.tools), None, []
        recipe: Any = custom
    else:
        recipe = await _call(coordinator, lambda: api.get_recipe_details(recipe_id))
        extras = await async_ingredient_extras(coordinator.hass, recipe.url)
        ingredients = _ingredients(recipe.ingredients, extras)
        steps = [
            {
                "title": group.title,
                "steps": [
                    _step(s.title, s.formatted_text, language)
                    for s in group.recipe_steps
                ],
            }
            for group in recipe.step_groups
        ]
        utensils, difficulty = list(recipe.utensils), recipe.difficulty
        notes = [_text(note, language) for note in recipe.notes]
    return {
        "id": recipe.id,
        "name": recipe.name,
        "url": recipe_url(recipe.id, recipe.url),
        "custom": is_custom(recipe.id),
        "image": recipe.image,
        "thumbnail": recipe.thumbnail,
        "servings": recipe.serving_size,
        "active_time": recipe.active_time,
        "total_time": recipe.total_time,
        "difficulty": difficulty,
        "ingredients": ingredients,
        "step_groups": steps,
        "utensils": utensils,
        "notes": notes,
    }


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the services."""
    cache: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}

    async def get_recipe(call: ServiceCall) -> ServiceResponse:
        value = call.data["recipe_id"].strip()
        if match := _ID_IN_URL.search(value):
            value = match.group(1)
        if not _VALID_ID.fullmatch(value):
            raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="invalid_recipe_id", translation_placeholders={"value": value}
        )
        coordinator = _coordinator(hass)
        key = (coordinator.config_entry.entry_id, value)
        if (hit := cache.get(key)) and time.monotonic() - hit[0] < CACHE_SECONDS:
            return hit[1]
        result = await _load_recipe(coordinator, value)
        cache.pop(key, None)
        while len(cache) >= CACHE_SIZE:
            del cache[next(iter(cache))]
        cache[key] = (time.monotonic(), result)
        return result

    async def get_meal_plan(call: ServiceCall) -> ServiceResponse:
        coordinator = _coordinator(hass)
        today = dt_util.now().date()
        start = today - timedelta(days=call.data["days_before"])
        end = today + timedelta(days=call.data["days_after"])
        found: dict[str, list[dict[str, Any]]] = {}
        day = start
        while True:
            week = await _call(
                coordinator,
                lambda day=day: coordinator.cookidoo.get_recipes_in_calendar_week(day),
            )
            for item in week:
                found[item.id] = [
                    {
                        "id": r.id,
                        "name": r.name,
                        "url": recipe_url(r.id, r.url),
                        "thumbnail": r.thumbnail,
                        # The library hands the calendar time through as a string
                        "total_time": int(float(r.total_time or 0)),
                    }
                    for r in item.recipes
                ]
            if day >= end:
                break
            day = min(day + timedelta(days=7), end)
        dates = (start + timedelta(days=n) for n in range((end - start).days + 1))
        return {
            "days": [
                {"date": d.isoformat(), "recipes": found.get(d.isoformat(), [])}
                for d in dates
            ]
        }

    async def add_to_meal_plan(call: ServiceCall) -> None:
        value = call.data["recipe_id"].strip()
        if match := _ID_IN_URL.search(value):
            value = match.group(1)
        if not _VALID_ID.fullmatch(value):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_recipe_id",
                translation_placeholders={"value": value},
            )
        coordinator = _coordinator(hass)
        api = coordinator.cookidoo
        add = (
            api.add_custom_recipes_to_calendar
            if is_custom(value)
            else api.add_recipes_to_calendar
        )
        day = call.data.get("date") or dt_util.now().date()
        await _call(coordinator, lambda: add(day, [value]))
        await coordinator.async_request_refresh()

    hass.services.async_register(
        DOMAIN,
        SERVICE_ADD_TO_MEAL_PLAN,
        add_to_meal_plan,
        schema=probatio.Schema(
            {
                probatio.Required("recipe_id"): cv.string,
                probatio.Optional("date"): cv.date,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_RECIPE,
        get_recipe,
        schema=probatio.Schema({probatio.Required("recipe_id"): cv.string}),
        supports_response=SupportsResponse.ONLY,
    )
    days = probatio.All(probatio.Coerce(int), probatio.Range(min=0, max=21))
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_MEAL_PLAN,
        get_meal_plan,
        schema=probatio.Schema(
            {
                probatio.Optional("days_before", default=3): days,
                probatio.Optional("days_after", default=3): days,
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
