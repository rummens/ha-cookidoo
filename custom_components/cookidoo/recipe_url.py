"""Recipe URL helpers."""

import re

_CATALOGUE_ID = re.compile(r"r\d+")


def is_custom(recipe_id: str) -> bool:
    """Return if the ID belongs to a user-created recipe."""
    return _CATALOGUE_ID.fullmatch(recipe_id) is None


def recipe_url(recipe_id: str, url: str) -> str:
    """Fix the library URL, which points custom recipes to the catalogue path."""
    if is_custom(recipe_id):
        return url.replace("/recipes/recipe/", "/created-recipes/")
    return url
