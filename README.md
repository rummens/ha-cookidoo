# Cookidoo (extended)

A custom override of the Home Assistant core `cookidoo` integration (2026.12.2, Apache 2.0, modified).

Added:
- `cookidoo.get_recipe_details`: ingredients, steps, times, servings, utensils
- `cookidoo.get_meal_plan`: planned recipes with image and time
- Recipe URL in calendar events, shopping-list recipes on the to-do entity
- Correct URLs for your own recipes
- A full-screen recipe view (`window.kuecheOpenRecipe(hass, idOrUrl, element)`), loaded with the integration

## Install
Home Assistant > Settings > Marketplace > custom repositories > add this repository as *Integration*, download, restart.

## Updates
This override replaces the built-in integration and gets no core fixes. After a Home Assistant upgrade, compare with the new core version. Remove it once core has these features.

`dashboard/resource-edits.json` holds the matching changes for the author's kitchen dashboard cards.
`tests/test_services.py` runs inside a Home Assistant core checkout.
