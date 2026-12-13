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
from .recipe_url import is_custom, recipe_url

SERVICE_GET_RECIPE = "get_recipe_details"
SERVICE_GET_MEAL_PLAN = "get_meal_plan"
CACHE_SECONDS = 3600
CACHE_SIZE = 30

_ID_IN_URL = re.compile(r"/(?:recipes/recipe|created-recipes)/[^/]+/([^/?#]+)")
_VALID_ID = re.compile(r"[A-Za-z0-9_-]+")
_BREAKS = re.compile(r"<\s*(?:br\s*/?|/p|/li|/div)\s*>", re.IGNORECASE)
_TAGS = re.compile(r"<[^>]+>")


def _text(html: str) -> str:
    """Turn the step markup into plain text."""
    plain = unescape(_TAGS.sub("", _BREAKS.sub("\n", html)))
    lines = (" ".join(line.split()) for line in plain.split("\n"))
    return "\n".join(line for line in lines if line)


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
    if is_custom(recipe_id):
        custom = await _call(coordinator, lambda: api.get_custom_recipe(recipe_id))
        ingredients = [{"name": item, "amount": ""} for item in custom.ingredients]
        steps = [
            {
                "title": "",
                "steps": [{"title": "", "text": _text(s)} for s in custom.instructions],
            }
        ]
        utensils, difficulty, notes = list(custom.tools), None, []
        recipe: Any = custom
    else:
        recipe = await _call(coordinator, lambda: api.get_recipe_details(recipe_id))
        ingredients = [
            {"name": i.name, "amount": i.description.strip()} for i in recipe.ingredients
        ]
        steps = [
            {
                "title": group.title,
                "steps": [
                    {"title": s.title, "text": _text(s.formatted_text)}
                    for s in group.recipe_steps
                ],
            }
            for group in recipe.step_groups
        ]
        utensils, difficulty = list(recipe.utensils), recipe.difficulty
        notes = [_text(note) for note in recipe.notes]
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
                        "total_time": r.total_time,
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
