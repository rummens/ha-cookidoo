"""Tests for the added services."""

from unittest.mock import AsyncMock, patch

from cookidoo_api import CookidooAuthException, CookidooParseException
from cookidoo_api.types import (
    CookidooCalendarDay, CookidooCalendarDayRecipe, CookidooCustomRecipe,
    CookidooIngredient, CookidooRecipeStep, CookidooRecipeStepGroup,
    CookidooShoppingRecipe, CookidooShoppingRecipeDetails,
)
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.components.cookidoo.const import DOMAIN
from homeassistant.components.cookidoo.public_page import parse_ingredients
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

BASE = "https://cookidoo.ch/recipes/recipe/de-CH/"

DETAILS = CookidooShoppingRecipeDetails(
    id="r1", name="Test", url=BASE + "r1", thumbnail="t", image="i",
    ingredients=[CookidooIngredient(id="1", name="Mehl", description="200 g")],
    difficulty="easy", notes=["<p>Hinweis</p>"], categories=[], collections=[],
    utensils=["Spatel"], serving_size=4, active_time=600, total_time=1800,
    nutrition_groups=[],
    step_groups=[CookidooRecipeStepGroup(title="Teig", recipe_steps=[
        CookidooRecipeStep(title="1", formatted_text="Mehl <NOBR>10 Sek.</nobr>&nbsp;mischen \ue003 \ue002.<br/>Fertig.")])],
)


PAGE = """<li><recipe-ingredient><img class="recipe-ingredient__image"   src="https://x/1" />
<span class="recipe-ingredient__name">
  Mehl </span><span class="recipe-ingredient__description">, gesiebt </span></recipe-ingredient></li>"""


@pytest.fixture(autouse=True)
def mock_public_page():
    """Do not load the real recipe page."""
    with patch(
        "homeassistant.components.cookidoo.services.async_ingredient_extras",
        side_effect=lambda hass, url: parse_ingredients(PAGE),
    ) as mocked:
        yield mocked


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    hass.config.language = "en"  # recipes must follow the account, not this
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _get(hass, value):
    return await hass.services.async_call(
        DOMAIN, "get_recipe_details", {"recipe_id": value}, blocking=True, return_response=True)


async def test_recipe_and_cache(hass, mock_cookidoo_client: AsyncMock, cookidoo_config_entry) -> None:
    mock_cookidoo_client.get_shopping_list_recipes.return_value = []
    mock_cookidoo_client.get_recipe_details.return_value = DETAILS
    mock_cookidoo_client.localization.language = "de-DE"
    await _setup(hass, cookidoo_config_entry)
    result = await _get(hass, BASE + "r1")
    assert result["step_groups"][0]["steps"][0]["text"] == "Mehl 10 Sek. mischen ↺ Linkslauf Sanftrührstufe.\nFertig."
    assert result["ingredients"] == [
        {"name": "Mehl", "amount": "200 g", "icon": "https://x/1", "note": "gesiebt", "alternative": ""}
    ]
    assert result["step_groups"][0]["steps"][0]["parts"][1] == {"text": "10 Sek.", "bold": True}
    assert result["servings"] == 4 and result["custom"] is False
    await _get(hass, "r1")
    mock_cookidoo_client.get_recipe_details.assert_called_once_with("r1")


async def test_custom_recipe(hass, mock_cookidoo_client, cookidoo_config_entry) -> None:
    mock_cookidoo_client.get_shopping_list_recipes.return_value = []
    mock_cookidoo_client.get_custom_recipe.return_value = CookidooCustomRecipe(
        id="01ABC", name="Eigenes", ingredients=["1 Ei"], instructions=["Rühren"], tools=[],
        serving_size=2, active_time=0, total_time=0, thumbnail=None, image=None, url=BASE + "01ABC")
    mock_cookidoo_client.localization.language = "de-DE"
    await _setup(hass, cookidoo_config_entry)
    result = await _get(hass, "https://cookidoo.ch/created-recipes/de-CH/01ABC")
    assert result["custom"] is True
    assert result["url"] == "https://cookidoo.ch/created-recipes/de-CH/01ABC"
    assert result["step_groups"][0]["steps"][0]["text"] == "Rühren"


async def test_relogin_errors_and_validation(hass, mock_cookidoo_client, cookidoo_config_entry) -> None:
    mock_cookidoo_client.get_shopping_list_recipes.return_value = []
    mock_cookidoo_client.localization.language = "de-DE"
    await _setup(hass, cookidoo_config_entry)
    mock_cookidoo_client.get_recipe_details.side_effect = [CookidooAuthException, DETAILS]
    assert (await _get(hass, "r1"))["name"] == "Test"
    mock_cookidoo_client.get_recipe_details.side_effect = CookidooParseException
    with pytest.raises(HomeAssistantError):
        await _get(hass, "r2")
    with pytest.raises(ServiceValidationError):
        await _get(hass, "../x")


async def test_meal_plan_and_attributes(hass, mock_cookidoo_client, cookidoo_config_entry, freezer) -> None:
    freezer.move_to("2026-01-01 12:00:00")
    mock_cookidoo_client.get_shopping_list_recipes.return_value = [
        CookidooShoppingRecipe(id="01ABC", name="Eigenes", ingredients=[], thumbnail=None, image=None, url=BASE + "01ABC")]
    mock_cookidoo_client.get_recipes_in_calendar_week.return_value = [CookidooCalendarDay(
        id="2026-01-02", title="Fr", recipes=[CookidooCalendarDayRecipe(
            id="r1", name="Test", total_time="60.0", thumbnail="t", image="i", url=BASE + "r1")])]
    mock_cookidoo_client.localization.language = "de-DE"
    await _setup(hass, cookidoo_config_entry)
    result = await hass.services.async_call(DOMAIN, "get_meal_plan", {}, blocking=True, return_response=True)
    assert [d["date"] for d in result["days"]] == [
        "2025-12-29", "2025-12-30", "2025-12-31", "2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04"]
    assert result["days"][4]["recipes"][0]["thumbnail"] == "t"
    assert result["days"][4]["recipes"][0]["total_time"] == 60
    state = next(s for s in hass.states.async_all("todo") if "recipes" in s.attributes)
    assert state.attributes["recipes"][0]["url"] == "https://cookidoo.ch/created-recipes/de-CH/01ABC"


@pytest.mark.parametrize(
    ("value", "recipe_id", "method"),
    [
        (BASE + "r1", "r1", "add_recipes_to_calendar"),
        ("01K2CYSTMDC2VZ0VMWK4QJRNFW", "01K2CYSTMDC2VZ0VMWK4QJRNFW", "add_custom_recipes_to_calendar"),
    ],
)
async def test_add_to_meal_plan(
    hass, mock_cookidoo_client, cookidoo_config_entry, value, recipe_id, method
) -> None:
    mock_cookidoo_client.get_shopping_list_recipes.return_value = []
    await _setup(hass, cookidoo_config_entry)
    await hass.services.async_call(
        DOMAIN, "add_to_meal_plan", {"recipe_id": value}, blocking=True
    )
    getattr(mock_cookidoo_client, method).assert_awaited_once_with(
        dt_util.now().date(), [recipe_id]
    )
