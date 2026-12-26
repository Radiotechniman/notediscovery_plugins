"""
Mealie Intelligent Sync Plugin for NoteDiscovery
================================================

Version: 1.0.1
Author: Radiotechniman
Contributor: Gemini

Periodically fetches recipes, meal plans, shopping lists, and cookbooks from
a self-hosted Mealie instance and organizes them into an intelligently linked
Markdown knowledge base in NoteDiscovery.

Key Features
------------
- **Smart Recipe Notes**: YAML frontmatter with derived tags (`quick`,
  `favorite`, `high-protein`, `light`, `untried`), interactive ingredient
  checkboxes grouped by section, step-by-step instructions, nutrition table,
  and optional locally cached cover images.
- **Automatic Knowledge Graph Linking (Graph View)**: Computes recipe
  similarity based on shared core ingredients, categories, and tags, adding
  `[[wikilinks]]` to related recipes.
- **Personal Note Preservation**: Anything written inside
  `<!-- mealie:user-notes:start -->` in a recipe note is preserved across every
  periodic sync (even across recipe renames).
- **Dynamic Dashboard & Indexes**: Generates `00 - Mealie Dashboard.md`
  (including a Mermaid category chart, today's menu, quick meals, favorites,
  and "not made recently" inspiration), plus Categories, Reverse Ingredients
  ("what can I cook with what I have?"), and Cookbooks indexes.
- **Meal Plans & Shopping Lists**: Syncs upcoming meal plans
  (`Today & This Week.md` + weekly notes) with `[[wikilinks]]`, and shopping
  lists grouped by supermarket label with recipe backlinks.
- **Incremental Sync & Safe Archiving**: Only re-fetches modified recipes,
  migrates renamed recipes while preserving user notes, and optionally moves
  deleted recipes to `Archive/`.
- **API Endpoints**: Mounted under `/api/plugins/mealie_sync/`:
  - `GET  /status` — sync status, stats, and configuration summary
  - `POST /sync`   — trigger a manual sync (`?force=true` for full rebuild)
  - `GET  /health` — Mealie connectivity check

Installation
------------
1. Copy this file (`mealie_sync.py`) into NoteDiscovery's `plugins/` directory
   (e.g. `./plugins/mealie_sync.py` or `/app/plugins/mealie_sync.py` in Docker).
2. Configure at least `MEALIE_URL` and `MEALIE_API_TOKEN` via environment
   variables or `config.yaml` under `plugins.mealie_sync`.
3. Restart NoteDiscovery. Zero extra Python dependencies required!

Configuration (Environment variables or `config.yaml` under `plugins.mealie_sync`)
----------------------------------------------------------------------------------
- `MEALIE_URL`                  (required) Mealie base URL, e.g. `http://mealie:9000`
- `MEALIE_API_TOKEN`            (required) Mealie API token (User Profile -> API Tokens)
- `MEALIE_SYNC_INTERVAL_MINUTES`(default: `30`) Sync interval in minutes (`0` = manual only)
- `MEALIE_SYNC_ON_STARTUP`      (default: `true`) Run an initial sync after startup
- `MEALIE_STARTUP_DELAY_SECONDS`(default: `5`) Delay on startup in seconds
- `MEALIE_TARGET_FOLDER`        (default: `Mealie`) Target folder in your NoteDiscovery vault
- `MEALIE_SYNC_RECIPES`         (default: `true`) Sync recipes
- `MEALIE_SYNC_MEALPLANS`       (default: `true`) Sync meal plans
- `MEALIE_SYNC_SHOPPING_LISTS`  (default: `true`) Sync shopping lists
- `MEALIE_SYNC_COOKBOOKS`       (default: `true`) Sync cookbooks
- `MEALIE_DOWNLOAD_IMAGES`      (default: `true`) Cache recipe cover images locally
- `MEALIE_MEALPLAN_DAYS_PAST`   (default: `7`) Past days to include in meal plans
- `MEALIE_MEALPLAN_DAYS_AHEAD`  (default: `14`) Upcoming days to include in meal plans
- `MEALIE_ARCHIVE_DELETED`      (default: `true`) Archive deleted recipes instead of deleting
- `MEALIE_TAG_PREFIX`           (default: `mealie`) Prefix for frontmatter tags
- `MEALIE_QUICK_RECIPE_MINUTES` (default: `30`) Threshold in minutes for the `quick` tag
- `MEALIE_RELATED_RECIPES_COUNT`(default: `4`) Number of related recipes linked per note
- `MEALIE_LANGUAGE`             (default: `en`) Language for generated headings (`en` or `nl`)
- `MEALIE_VERIFY_SSL`           (default: `true`) Verify SSL certificates (`false` for self-signed)
- `MEALIE_REQUEST_TIMEOUT`      (default: `15`) HTTP request timeout in seconds
"""

import atexit
import hashlib
import json
import logging
import math
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

try:
    from fastapi import APIRouter, HTTPException, Query
except ImportError:  # pragma: no cover - fallback outside FastAPI runtime
    APIRouter = None  # type: ignore
    HTTPException = None  # type: ignore
    Query = None  # type: ignore


__version__ = "1.0.1"
__author__ = "Radiotechniman"
__contributors__ = ["Gemini"]

USER_NOTES_START = "<!-- mealie:user-notes:start -->"
USER_NOTES_END = "<!-- mealie:user-notes:end -->"
STATE_FILENAME = ".mealie_sync_state.json"

# Common pantry staples ignored when computing recipe similarity so salt,
# pepper, oil, and water do not artificially link unrelated recipes.
PANTRY_STOPWORDS: Set[str] = {
    # English
    "salt", "sea salt", "kosher salt", "pepper", "black pepper", "white pepper",
    "oil", "olive oil", "extra virgin olive oil", "vegetable oil", "canola oil",
    "butter", "unsalted butter", "sugar", "flour", "all-purpose flour",
    "milk", "egg", "eggs", "vinegar", "to taste", "pinch", "cooking spray",
    # Dutch
    "water", "zout", "zeezout", "peper", "zwarte peper", "witte peper",
    "olie", "olijfolie", "zonnebloemolie", "plantaardige olie", "boter",
    "roomboter", "suiker", "bloem", "tarwebloem", "melk", "ei", "eieren",
    "azijn", "snufje", "snuf", "scheutje", "naar smaak",
}

TEXTS: Dict[str, Dict[str, Any]] = {
    "nl": {
        "folders": {
            "recipes": "Recepten",
            "mealplans": "Weekmenu",
            "shopping": "Boodschappen",
            "indexes": "Overzichten",
            "archive": "Archief",
            "images": "images",
        },
        "files": {
            "dashboard": "00 - Mealie Dashboard.md",
            "current_week": "Vandaag & Deze Week.md",
            "categories": "Categorieën.md",
            "ingredients": "Ingrediënten Index.md",
            "cookbooks": "Kookboeken.md",
            "week_prefix": "Weekmenu",
        },
        "days": [
            "Maandag", "Dinsdag", "Woensdag", "Donderdag",
            "Vrijdag", "Zaterdag", "Zondag",
        ],
        "entry_types": {
            "breakfast": "Ontbijt",
            "lunch": "Lunch",
            "dinner": "Diner",
            "side": "Bijgerecht",
            "snack": "Tussendoor",
            "drink": "Drankje",
            "dessert": "Dessert",
        },
        "smart_tags": {
            "recipe": "recept",
            "mealplan": "weekmenu",
            "shopping": "boodschappen",
            "dashboard": "dashboard",
            "index": "overzicht",
            "quick": "snel",
            "elaborate": "uitgebreid",
            "favorite": "favoriet",
            "high_protein": "hoog-eiwit",
            "light": "licht",
            "untried": "nieuw",
            "archived": "archief",
        },
        "labels": {
            "prep_time": "Voorbereiding",
            "cook_time": "Bereiding",
            "total_time": "Totaal",
            "servings": "Porties",
            "rating": "Beoordeling",
            "last_made": "Laatst gemaakt",
            "categories": "Categorieën",
            "tags": "Tags",
            "tools": "Keukengerei",
            "source": "Bron",
            "open_in_mealie": "Open in Mealie",
            "ingredients": "Ingrediënten",
            "instructions": "Bereidingswijze",
            "nutrition": "Voedingswaarden",
            "recipe_notes": "Notities uit Mealie",
            "related_recipes": "Gerelateerde recepten",
            "shared": "gedeeld",
            "user_notes_heading": "Eigen notities",
            "user_notes_hint": "Voeg hier je eigen kooknotities, variaties of serveertips toe. Alles binnen deze sectie blijft behouden bij elke sync.",
            "calories": "Calorieën",
            "protein": "Eiwitten",
            "carbs": "Koolhydraten",
            "fat": "Vetten",
            "fiber": "Vezels",
            "sugar": "Suikers",
            "sodium": "Natrium",
            "dashboard_title": "Mealie Kennisbank Dashboard",
            "last_sync": "Laatst gesynchroniseerd",
            "stats_recipes": "Recepten",
            "stats_categories": "Categorieën",
            "stats_upcoming": "Geplande maaltijden (komende 7 dagen)",
            "stats_shopping_open": "Open boodschappen",
            "today_menu": "Vandaag op het menu",
            "no_meals_today": "Geen maaltijden gepland voor vandaag.",
            "upcoming_week": "Komende 7 dagen",
            "no_upcoming_meals": "Geen maaltijden gepland voor de komende 7 dagen.",
            "quick_recipes": "Snel op tafel",
            "top_favorites": "Favorieten",
            "inspiration": "Lang niet gemaakt / Inspiratie",
            "never_made": "nog niet gemaakt",
            "recipes_per_category": "Verdeling per categorie",
            "navigation": "Snelle navigatie",
            "open_items": "Nog te halen",
            "checked_items": "Afgevinkt",
            "other_category": "Overig",
            "from_recipes": "voor",
            "no_items": "Geen items op deze lijst.",
            "total_prep_day": "Geschatte kooktijd",
            "week_summary": "Weekoverzicht",
            "unique_recipes": "Unieke recepten",
            "total_week_time": "Totale bereidingstijd",
            "categories_intro": "Overzicht van alle receptcategorieën met aantal recepten en gemiddelde bereidingstijd.",
            "ingredients_intro": "Omgekeerde ingrediënten-index — handig om te zien wat je kunt maken met wat je al in huis hebt.",
            "cookbooks_intro": "Overzicht van alle Mealie-kookboeken en de bijbehorende recepten.",
            "uncategorized": "Zonder categorie",
            "avg_time": "gem.",
            "recipes_count": "recepten",
            "recipe_count_one": "recept",
            "no_cookbooks": "Geen kookboeken gevonden in Mealie.",
            "empty_cookbook": "Geen gekoppelde recepten gevonden.",
            "archived_notice": "Dit recept is niet meer aanwezig in Mealie en is automatisch gearchiveerd om je notities te bewaren.",
            "planned_meal": "Geplande maaltijd",
            "shopping_list_default": "Boodschappenlijst",
            "cookbook_default": "Kookboek",
        },
    },
    "en": {
        "folders": {
            "recipes": "Recipes",
            "mealplans": "Mealplans",
            "shopping": "Shopping Lists",
            "indexes": "Indexes",
            "archive": "Archive",
            "images": "images",
        },
        "files": {
            "dashboard": "00 - Mealie Dashboard.md",
            "current_week": "Today & This Week.md",
            "categories": "Categories.md",
            "ingredients": "Ingredients Index.md",
            "cookbooks": "Cookbooks.md",
            "week_prefix": "Mealplan",
        },
        "days": [
            "Monday", "Tuesday", "Wednesday", "Thursday",
            "Friday", "Saturday", "Sunday",
        ],
        "entry_types": {
            "breakfast": "Breakfast",
            "lunch": "Lunch",
            "dinner": "Dinner",
            "side": "Side",
            "snack": "Snack",
            "drink": "Drink",
            "dessert": "Dessert",
        },
        "smart_tags": {
            "recipe": "recipe",
            "mealplan": "mealplan",
            "shopping": "shopping",
            "dashboard": "dashboard",
            "index": "index",
            "quick": "quick",
            "elaborate": "elaborate",
            "favorite": "favorite",
            "high_protein": "high-protein",
            "light": "light",
            "untried": "untried",
            "archived": "archived",
        },
        "labels": {
            "prep_time": "Prep time",
            "cook_time": "Cook time",
            "total_time": "Total time",
            "servings": "Servings",
            "rating": "Rating",
            "last_made": "Last made",
            "categories": "Categories",
            "tags": "Tags",
            "tools": "Tools",
            "source": "Source",
            "open_in_mealie": "Open in Mealie",
            "ingredients": "Ingredients",
            "instructions": "Instructions",
            "nutrition": "Nutrition",
            "recipe_notes": "Mealie Notes",
            "related_recipes": "Related Recipes",
            "shared": "shared",
            "user_notes_heading": "Personal Notes",
            "user_notes_hint": "Add your own cooking notes, tweaks, or serving tips here. Everything inside this section is preserved across syncs.",
            "calories": "Calories",
            "protein": "Protein",
            "carbs": "Carbs",
            "fat": "Fat",
            "fiber": "Fiber",
            "sugar": "Sugar",
            "sodium": "Sodium",
            "dashboard_title": "Mealie Knowledge Dashboard",
            "last_sync": "Last synced",
            "stats_recipes": "Recipes",
            "stats_categories": "Categories",
            "stats_upcoming": "Planned meals (next 7 days)",
            "stats_shopping_open": "Open shopping items",
            "today_menu": "On the Menu Today",
            "no_meals_today": "No meals planned for today.",
            "upcoming_week": "Next 7 Days",
            "no_upcoming_meals": "No meals planned for the next 7 days.",
            "quick_recipes": "Quick Meals",
            "top_favorites": "Favorites",
            "inspiration": "Not Made Recently / Inspiration",
            "never_made": "never made",
            "recipes_per_category": "Recipes by Category",
            "navigation": "Quick Navigation",
            "open_items": "To Buy",
            "checked_items": "Checked Off",
            "other_category": "Other",
            "from_recipes": "for",
            "no_items": "No items on this list.",
            "total_prep_day": "Estimated cook time",
            "week_summary": "Week Summary",
            "unique_recipes": "Unique recipes",
            "total_week_time": "Total cooking time",
            "categories_intro": "Overview of all recipe categories with counts and average cook time.",
            "ingredients_intro": "Reverse ingredient index — discover what you can cook with what you already have.",
            "cookbooks_intro": "Overview of all Mealie cookbooks and their matching recipes.",
            "uncategorized": "Uncategorized",
            "avg_time": "avg",
            "recipes_count": "recipes",
            "recipe_count_one": "recipe",
            "no_cookbooks": "No cookbooks found in Mealie.",
            "empty_cookbook": "No matching recipes found.",
            "archived_notice": "This recipe was removed from Mealie and automatically archived to preserve your notes.",
            "planned_meal": "Planned meal",
            "shopping_list_default": "Shopping List",
            "cookbook_default": "Cookbook",
        },
    },
}


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def _parse_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "y", "on", "ja"}:
        return True
    if text in {"0", "false", "no", "n", "off", "nee"}:
        return False
    return default


def _parse_int(value: Any, default: int, minimum: int = 0) -> int:
    if value is None or value == "":
        return default
    try:
        parsed = int(value)
        return max(minimum, parsed)
    except (TypeError, ValueError):
        return default


def _extract_plugin_config(raw_config: Any) -> Dict[str, Any]:
    """Extract mealie_sync config dictionary from NoteDiscovery's ctx.config."""
    if not raw_config:
        return {}
    if isinstance(raw_config, dict):
        cfg_dict = raw_config
    elif hasattr(raw_config, "model_dump"):
        cfg_dict = raw_config.model_dump()
    elif hasattr(raw_config, "dict"):
        cfg_dict = raw_config.dict()
    elif hasattr(raw_config, "__dict__"):
        cfg_dict = dict(raw_config.__dict__)
    else:
        return {}

    for path in (
        ("plugins", "mealie_sync"),
        ("plugin_config", "mealie_sync"),
        ("mealie_sync",),
        ("mealie",),
    ):
        node: Any = cfg_dict
        for key in path:
            if isinstance(node, dict) and key in node:
                node = node[key]
            else:
                node = None
                break
        if isinstance(node, dict):
            return node
    return {}


class MealieSyncConfig:
    def __init__(
        self,
        url: str = "",
        api_token: str = "",
        sync_interval_minutes: int = 30,
        sync_on_startup: bool = True,
        startup_delay_seconds: int = 5,
        target_folder: str = "Mealie",
        sync_recipes: bool = True,
        sync_mealplans: bool = True,
        sync_shopping_lists: bool = True,
        sync_cookbooks: bool = True,
        download_images: bool = True,
        mealplan_days_past: int = 7,
        mealplan_days_ahead: int = 14,
        archive_deleted: bool = True,
        tag_prefix: str = "mealie",
        quick_recipe_minutes: int = 30,
        related_recipes_count: int = 4,
        language: str = "en",
        verify_ssl: bool = True,
        request_timeout: int = 15,
    ):
        self.url = url
        self.api_token = api_token
        self.sync_interval_minutes = sync_interval_minutes
        self.sync_on_startup = sync_on_startup
        self.startup_delay_seconds = startup_delay_seconds
        self.target_folder = target_folder
        self.sync_recipes = sync_recipes
        self.sync_mealplans = sync_mealplans
        self.sync_shopping_lists = sync_shopping_lists
        self.sync_cookbooks = sync_cookbooks
        self.download_images = download_images
        self.mealplan_days_past = mealplan_days_past
        self.mealplan_days_ahead = mealplan_days_ahead
        self.archive_deleted = archive_deleted
        self.tag_prefix = tag_prefix
        self.quick_recipe_minutes = quick_recipe_minutes
        self.related_recipes_count = related_recipes_count
        self.language = language
        self.verify_ssl = verify_ssl
        self.request_timeout = request_timeout

    @classmethod
    def load(cls, ctx_config: Any = None) -> "MealieSyncConfig":
        file_cfg = _extract_plugin_config(ctx_config)

        def pick(env_key: str, cfg_key: str, default: Any) -> Any:
            env_val = os.environ.get(env_key)
            if env_val is not None and env_val != "":
                return env_val
            if cfg_key in file_cfg and file_cfg[cfg_key] is not None:
                return file_cfg[cfg_key]
            return default

        url = str(pick("MEALIE_URL", "url", "")).strip().rstrip("/")
        token = str(pick("MEALIE_API_TOKEN", "api_token", "")).strip()
        lang = str(pick("MEALIE_LANGUAGE", "language", "en")).strip().lower()
        if lang not in TEXTS:
            lang = "en"

        target_folder = str(pick("MEALIE_TARGET_FOLDER", "target_folder", "Mealie")).strip().strip("/\\")
        if not target_folder:
            target_folder = "Mealie"

        tag_prefix = str(pick("MEALIE_TAG_PREFIX", "tag_prefix", "mealie")).strip().strip("/")

        return cls(
            url=url,
            api_token=token,
            sync_interval_minutes=_parse_int(
                pick("MEALIE_SYNC_INTERVAL_MINUTES", "sync_interval_minutes", 30), 30, minimum=0
            ),
            sync_on_startup=_parse_bool(pick("MEALIE_SYNC_ON_STARTUP", "sync_on_startup", True), True),
            startup_delay_seconds=_parse_int(
                pick("MEALIE_STARTUP_DELAY_SECONDS", "startup_delay_seconds", 5), 5, minimum=0
            ),
            target_folder=target_folder,
            sync_recipes=_parse_bool(pick("MEALIE_SYNC_RECIPES", "sync_recipes", True), True),
            sync_mealplans=_parse_bool(pick("MEALIE_SYNC_MEALPLANS", "sync_mealplans", True), True),
            sync_shopping_lists=_parse_bool(
                pick("MEALIE_SYNC_SHOPPING_LISTS", "sync_shopping_lists", True), True
            ),
            sync_cookbooks=_parse_bool(pick("MEALIE_SYNC_COOKBOOKS", "sync_cookbooks", True), True),
            download_images=_parse_bool(pick("MEALIE_DOWNLOAD_IMAGES", "download_images", True), True),
            mealplan_days_past=_parse_int(
                pick("MEALIE_MEALPLAN_DAYS_PAST", "mealplan_days_past", 7), 7, minimum=0
            ),
            mealplan_days_ahead=_parse_int(
                pick("MEALIE_MEALPLAN_DAYS_AHEAD", "mealplan_days_ahead", 14), 14, minimum=1
            ),
            archive_deleted=_parse_bool(pick("MEALIE_ARCHIVE_DELETED", "archive_deleted", True), True),
            tag_prefix=tag_prefix,
            quick_recipe_minutes=_parse_int(
                pick("MEALIE_QUICK_RECIPE_MINUTES", "quick_recipe_minutes", 30), 30, minimum=1
            ),
            related_recipes_count=_parse_int(
                pick("MEALIE_RELATED_RECIPES_COUNT", "related_recipes_count", 4), 4, minimum=0
            ),
            language=lang,
            verify_ssl=_parse_bool(pick("MEALIE_VERIFY_SSL", "verify_ssl", True), True),
            request_timeout=_parse_int(
                pick("MEALIE_REQUEST_TIMEOUT", "request_timeout", 15), 15, minimum=1
            ),
        )

    @property
    def is_configured(self) -> bool:
        return bool(self.url and self.api_token)

    def safe_dict(self) -> Dict[str, Any]:
        return {
            "url": self.url,
            "api_token_configured": bool(self.api_token),
            "sync_interval_minutes": self.sync_interval_minutes,
            "sync_on_startup": self.sync_on_startup,
            "target_folder": self.target_folder,
            "sync_recipes": self.sync_recipes,
            "sync_mealplans": self.sync_mealplans,
            "sync_shopping_lists": self.sync_shopping_lists,
            "sync_cookbooks": self.sync_cookbooks,
            "download_images": self.download_images,
            "archive_deleted": self.archive_deleted,
            "language": self.language,
        }


# ---------------------------------------------------------------------------
# Pure Intelligence / Parsing Helpers
# ---------------------------------------------------------------------------

def sanitize_filename(name: str, fallback: str = "Untitled") -> str:
    """Create a clean, cross-platform note filename (without .md extension)."""
    if not name:
        return fallback
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", str(name))
    cleaned = re.sub(r"\s+", " ", cleaned).strip().strip(".")
    if not cleaned:
        return fallback
    return cleaned[:120].rstrip(" .")


def slugify_tag(value: str) -> str:
    """Normalize arbitrary strings into clean NoteDiscovery YAML tags."""
    if not value:
        return ""
    text = str(value).strip().lower()
    replacements = {
        "ë": "e", "é": "e", "è": "e", "ê": "e",
        "ï": "i", "í": "i", "ì": "i", "î": "i",
        "ö": "o", "ó": "o", "ò": "o", "ô": "o",
        "ü": "u", "ú": "u", "ù": "u", "û": "u",
        "ä": "a", "á": "a", "à": "a", "â": "a",
        "ç": "c", "ñ": "n", "&": "en",
    }
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    text = re.sub(r"[^a-z0-9/_-]+", "-", text)
    text = re.sub(r"-{2,}", "-", text).strip("-/")
    return text


def yaml_escape(value: Any) -> str:
    """Format a scalar value safely for YAML frontmatter without PyYAML dependency."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            return "null"
        return str(value)
    text = str(value).replace("\r\n", " ").replace("\n", " ").strip()
    if text == "":
        return '""'
    needs_quotes = (
        text.lower() in {"true", "false", "null", "yes", "no", "on", "off", "~"}
        or text[0] in {"-", "?", ":", "[", "]", "{", "}", "#", "&", "*", "!", "|", ">", "'", '"', "%", "@", "`"}
        or any(ch in text for ch in (": ", " #", "\t", '"', "'"))
        or re.fullmatch(r"[-+]?\d+(\.\d+)?", text) is not None
    )
    if needs_quotes:
        escaped = text.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return text


def render_frontmatter(data: Dict[str, Any]) -> str:
    """Render clean YAML frontmatter compatible with NoteDiscovery."""
    lines = ["---"]
    for key, value in data.items():
        if value is None or value == "" or value == []:
            continue
        if isinstance(value, list):
            lines.append(f"{key}:")
            for item in value:
                if item is not None and item != "":
                    lines.append(f"  - {yaml_escape(item)}")
        else:
            lines.append(f"{key}: {yaml_escape(value)}")
    lines.append("---")
    return "\n".join(lines)


def parse_duration_minutes(raw: Any) -> Optional[int]:
    """Parse ISO-8601 (`PT1H30M`) or NL/EN freeform duration strings into minutes."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return int(round(raw)) if raw > 0 else None
    text = str(raw).strip()
    if not text:
        return None

    # ISO-8601 duration: P1DT2H30M
    iso = re.fullmatch(
        r"P(?:(?P<days>\d+)D)?(?:T(?:(?P<hours>\d+(?:\.\d+)?)H)?(?:(?P<mins>\d+(?:\.\d+)?)M)?(?:(?P<secs>\d+(?:\.\d+)?)S)?)?",
        text.upper(),
    )
    if iso and any(iso.groupdict().values()):
        total = 0.0
        if iso.group("days"):
            total += float(iso.group("days")) * 1440
        if iso.group("hours"):
            total += float(iso.group("hours")) * 60
        if iso.group("mins"):
            total += float(iso.group("mins"))
        if iso.group("secs"):
            total += float(iso.group("secs")) / 60.0
        return int(round(total)) if total > 0 else None

    low = text.lower().replace(",", ".")
    # Pure number (assume minutes)
    if re.fullmatch(r"\d+(?:\.\d+)?", low):
        val = int(round(float(low)))
        return val if val > 0 else None

    total_mins = 0.0
    matched = False
    for num_str, unit in re.findall(
        r"(\d+(?:\.\d+)?)\s*(dagen|dag|days?|d|uren|uur|hours?|hrs?|hr|h|u|minuten|minuut|minutes?|mins?|min|m)\b",
        low,
    ):
        matched = True
        num = float(num_str)
        if unit in {"dagen", "dag", "day", "days", "d"}:
            total_mins += num * 1440
        elif unit in {"uren", "uur", "hour", "hours", "hr", "hrs", "h", "u"}:
            total_mins += num * 60
        else:
            total_mins += num

    if matched and total_mins > 0:
        return int(round(total_mins))
    return None


def format_minutes(minutes: Optional[int], lang: str = "nl") -> str:
    if not minutes or minutes <= 0:
        return ""
    hours, mins = divmod(int(minutes), 60)
    if hours and mins:
        unit_h = "u" if lang == "nl" else "h"
        return f"{hours}{unit_h} {mins} min"
    if hours:
        unit_h = "uur" if lang == "nl" else ("hr" if hours == 1 else "hrs")
        return f"{hours} {unit_h}"
    return f"{mins} min"


def parse_numeric_value(raw: Any) -> Optional[float]:
    """Extract first numeric value from strings like '350 kcal' or '28,5 g'."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    match = re.search(r"(\d+(?:[.,]\d+)?)", str(raw))
    if not match:
        return None
    try:
        return float(match.group(1).replace(",", "."))
    except ValueError:
        return None


def normalize_ingredient_token(ingredient: Dict[str, Any]) -> Optional[str]:
    """Extract a clean, canonical food name for similarity & ingredient indexing."""
    food = ingredient.get("food")
    candidate = ""
    if isinstance(food, dict) and food.get("name"):
        candidate = str(food["name"])
    elif isinstance(food, str) and food.strip():
        candidate = food
    else:
        raw = str(ingredient.get("note") or ingredient.get("display") or ingredient.get("originalText") or "")
        # Strip leading quantities, fractions, parentheticals, and common units
        raw = re.sub(r"\([^)]*\)", " ", raw)
        raw = re.sub(
            r"^\s*[\d¼½¾⅓⅔⅛/.,-]+\s*(?:kg|g|gr|gram|ml|cl|dl|l|liter|el|tl|eetlepels?|theelepels?|stuks?|stuk|snuf(?:je)?|takjes?|teentjes?|tenen|blik(?:je)?|zak(?:je)?|bak(?:je)?|cups?|tbsp|tsp|oz|lbs?|pounds?|cloves?|cans?|slices?|pieces?)?\b\.?\s*",
            "",
            raw,
            flags=re.IGNORECASE,
        )
        candidate = raw.split(",")[0].split(";")[0]

    token = re.sub(r"\s+", " ", candidate).strip().lower()
    token = token.strip(".,;:-•* ")
    if len(token) < 2 or token in PANTRY_STOPWORDS:
        return None
    return token


def format_ingredient_line(ing: Dict[str, Any]) -> str:
    """Format a Mealie ingredient dict into a clean readable line."""
    display = str(ing.get("display") or "").strip()
    if display:
        return display

    parts: List[str] = []
    qty = ing.get("quantity")
    if qty not in (None, 0, 0.0, "") and not ing.get("disableAmount"):
        if isinstance(qty, float) and qty.is_integer():
            parts.append(str(int(qty)))
        else:
            parts.append(str(qty))

    unit = ing.get("unit")
    if isinstance(unit, dict):
        unit_name = unit.get("abbreviation") or unit.get("name") or ""
        if unit_name:
            parts.append(str(unit_name).strip())
    elif isinstance(unit, str) and unit.strip():
        parts.append(unit.strip())

    food = ing.get("food")
    if isinstance(food, dict) and food.get("name"):
        parts.append(str(food["name"]).strip())
    elif isinstance(food, str) and food.strip():
        parts.append(food.strip())

    note = str(ing.get("note") or "").strip()
    if note:
        if parts:
            # Avoid duplicating if note already contains the same text
            joined_low = " ".join(parts).lower()
            if note.lower() not in joined_low:
                parts.append(f"({note})" if len(parts) >= 2 else note)
        else:
            parts.append(note)

    if parts:
        return " ".join(parts)
    return str(ing.get("originalText") or "").strip()


def compute_related_recipes(
    recipe_id: str,
    summaries: Dict[str, Dict[str, Any]],
    limit: int = 4,
    min_score: float = 0.12,
) -> List[Tuple[str, float, List[str]]]:
    """Compute culinary similarity between recipes using weighted Jaccard overlap."""
    if limit <= 0 or recipe_id not in summaries:
        return []

    target = summaries[recipe_id]
    t_ing = set(target.get("ingredients_norm") or [])
    t_cat = set(target.get("categories") or [])
    t_tag = set(target.get("tags") or [])

    if not (t_ing or t_cat or t_tag):
        return []

    def jaccard(a: Set[str], b: Set[str]) -> float:
        if not a or not b:
            return 0.0
        inter = len(a & b)
        if inter == 0:
            return 0.0
        return inter / len(a | b)

    scored: List[Tuple[float, str, List[str]]] = []
    for other_id, other in summaries.items():
        if other_id == recipe_id:
            continue
        o_ing = set(other.get("ingredients_norm") or [])
        o_cat = set(other.get("categories") or [])
        o_tag = set(other.get("tags") or [])

        s_ing = jaccard(t_ing, o_ing)
        s_cat = jaccard(t_cat, o_cat)
        s_tag = jaccard(t_tag, o_tag)

        score = 0.55 * s_ing + 0.25 * s_cat + 0.20 * s_tag
        if score >= min_score:
            reasons: List[str] = []
            shared_ing = sorted(t_ing & o_ing)[:3]
            shared_cat = sorted(t_cat & o_cat)[:2]
            shared_tag = sorted(t_tag & o_tag)[:2]
            reasons.extend(shared_ing)
            for item in shared_cat + shared_tag:
                if item.lower() not in {r.lower() for r in reasons}:
                    reasons.append(item)
            scored.append((score, other_id, reasons[:4]))

    scored.sort(key=lambda item: (-item[0], summaries[item[1]].get("name", "").lower()))
    return [(rid, score, reasons) for score, rid, reasons in scored[:limit]]


def extract_user_notes_block(existing_markdown: Optional[str]) -> Optional[str]:
    """Preserve user-written personal notes from an existing recipe file."""
    if not existing_markdown:
        return None
    start_idx = existing_markdown.find(USER_NOTES_START)
    if start_idx == -1:
        return None
    end_idx = existing_markdown.find(USER_NOTES_END, start_idx)
    if end_idx != -1:
        return existing_markdown[start_idx : end_idx + len(USER_NOTES_END)].strip()
    return existing_markdown[start_idx:].strip()


def format_iso_date(raw: Any) -> str:
    if not raw:
        return ""
    text = str(raw).strip()
    if len(text) >= 10 and re.match(r"^\d{4}-\d{2}-\d{2}", text):
        return text[:10]
    return text


def render_stars(rating: Any) -> str:
    val = parse_numeric_value(rating)
    if val is None or val <= 0:
        return ""
    filled = max(0, min(5, int(round(val))))
    return "★" * filled + "☆" * (5 - filled) + f" ({val:g}/5)"


# ---------------------------------------------------------------------------
# Mealie API Client (Zero External Dependencies — Stdlib Only)
# ---------------------------------------------------------------------------

class MealieAPIError(RuntimeError):
    """Raised when Mealie API returns an error or cannot be reached."""


class MealieClient:
    """Lightweight stdlib HTTP client for the Mealie v1/v2/v3 REST API."""

    def __init__(self, config: MealieSyncConfig, logger: logging.Logger):
        self.base_url = config.url.rstrip("/")
        self.token = config.api_token
        self.timeout = config.request_timeout
        self.logger = logger
        self._ssl_ctx: Optional[ssl.SSLContext] = None
        if not config.verify_ssl:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            self._ssl_ctx = ctx

    def _headers(self, accept: str = "application/json") -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "Accept": accept,
            "User-Agent": f"NoteDiscovery-MealieSync/{__version__}",
        }

    def _request_bytes(self, path: str, params: Optional[Dict[str, Any]] = None, accept: str = "application/json") -> bytes:
        url = f"{self.base_url}{path}"
        if params:
            filtered = {k: v for k, v in params.items() if v is not None and v != ""}
            if filtered:
                url = f"{url}?{urllib.parse.urlencode(filtered)}"

        req = urllib.request.Request(url, headers=self._headers(accept=accept), method="GET")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self._ssl_ctx) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", errors="replace")[:200]
            except Exception:
                pass
            raise MealieAPIError(f"HTTP {exc.code} on {path}: {body or exc.reason}") from exc
        except urllib.error.URLError as exc:
            raise MealieAPIError(f"Connection error talking to Mealie ({path}): {exc.reason}") from exc
        except TimeoutError as exc:
            raise MealieAPIError(f"Timeout while fetching {path}") from exc

    def get_json(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        raw = self._request_bytes(path, params=params, accept="application/json")
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise MealieAPIError(f"Invalid JSON from {path}: {exc}") from exc

    def _paginate(self, path: str, extra_params: Optional[Dict[str, Any]] = None, per_page: int = 100) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        page = 1
        while True:
            params: Dict[str, Any] = {"page": page, "perPage": per_page}
            if extra_params:
                params.update(extra_params)
            data = self.get_json(path, params=params)
            if isinstance(data, list):
                items.extend(x for x in data if isinstance(x, dict))
                break
            if not isinstance(data, dict):
                break
            batch = data.get("items") or []
            if isinstance(batch, list):
                items.extend(x for x in batch if isinstance(x, dict))
            total_pages = int(data.get("total_pages") or 1)
            if page >= total_pages or not batch:
                break
            page += 1
        return items

    def check_health(self) -> Dict[str, Any]:
        about = self.get_json("/api/app/about")
        return about if isinstance(about, dict) else {"status": "ok"}

    def list_recipes(self) -> List[Dict[str, Any]]:
        return self._paginate("/api/recipes")

    def get_recipe(self, slug: str) -> Dict[str, Any]:
        encoded = urllib.parse.quote(slug, safe="")
        data = self.get_json(f"/api/recipes/{encoded}")
        if not isinstance(data, dict):
            raise MealieAPIError(f"Unexpected response for recipe '{slug}'")
        return data

    def list_mealplans(self, start_date: date, end_date: date) -> List[Dict[str, Any]]:
        return self._paginate(
            "/api/households/mealplans",
            extra_params={
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
                "orderBy": "date",
                "orderDirection": "asc",
            },
        )

    def list_shopping_lists(self) -> List[Dict[str, Any]]:
        return self._paginate("/api/households/shopping/lists")

    def get_shopping_list(self, list_id: str) -> Dict[str, Any]:
        encoded = urllib.parse.quote(str(list_id), safe="")
        data = self.get_json(f"/api/households/shopping/lists/{encoded}")
        return data if isinstance(data, dict) else {}

    def list_cookbooks(self) -> List[Dict[str, Any]]:
        return self._paginate("/api/households/cookbooks")

    def download_recipe_image(self, recipe_id: str) -> Optional[Tuple[bytes, str]]:
        """Download optimized WebP cover image for a recipe (tries min-original then original)."""
        encoded_id = urllib.parse.quote(str(recipe_id), safe="")
        for variant in ("min-original.webp", "original.webp"):
            try:
                content = self._request_bytes(
                    f"/api/media/recipes/{encoded_id}/images/{variant}",
                    accept="image/*",
                )
                if content:
                    return content, ".webp"
            except MealieAPIError:
                continue
        return None


# ---------------------------------------------------------------------------
# Vault Storage Adapter (Works with ctx.write_note/read_note AND direct Path)
# ---------------------------------------------------------------------------

class VaultAdapter:
    """Safely reads and writes notes inside NoteDiscovery's vault."""

    def __init__(self, ctx: Any, notes_dir: Path, logger: logging.Logger):
        self.ctx = ctx
        self.notes_dir = Path(notes_dir).resolve()
        self.logger = logger

    def _resolve(self, rel_path: str) -> Path:
        clean = rel_path.lstrip("/\\")
        full = (self.notes_dir / clean).resolve()
        # Security guard against path traversal outside notes_dir
        try:
            full.relative_to(self.notes_dir)
        except ValueError as exc:
            raise ValueError(f"Path escapes notes_dir: {rel_path}") from exc
        return full

    def read_text(self, rel_path: str) -> Optional[str]:
        if hasattr(self.ctx, "read_note") and callable(self.ctx.read_note):
            try:
                result = self.ctx.read_note(rel_path)
                if isinstance(result, str):
                    return result
            except Exception:
                pass
        full = self._resolve(rel_path)
        if not full.exists():
            return None
        try:
            return full.read_text(encoding="utf-8")
        except OSError as exc:
            self.logger.warning("Could not read note %s: %s", rel_path, exc)
            return None

    def write_text(self, rel_path: str, content: str) -> bool:
        """Write note only if content changed. Returns True when written."""
        existing = self.read_text(rel_path)
        if existing == content:
            return False

        full = self._resolve(rel_path)
        full.parent.mkdir(parents=True, exist_ok=True)

        if hasattr(self.ctx, "write_note") and callable(self.ctx.write_note):
            try:
                self.ctx.write_note(rel_path, content)
                return True
            except Exception as exc:
                self.logger.debug("ctx.write_note fallback for %s: %s", rel_path, exc)

        tmp = full.with_suffix(full.suffix + ".tmp")
        tmp.write_text(content, encoding="utf-8")
        tmp.replace(full)
        return True

    def write_bytes(self, rel_path: str, data: bytes) -> bool:
        full = self._resolve(rel_path)
        full.parent.mkdir(parents=True, exist_ok=True)
        if full.exists():
            try:
                if full.read_bytes() == data:
                    return False
            except OSError:
                pass
        tmp = full.with_suffix(full.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(full)
        return True

    def exists(self, rel_path: str) -> bool:
        return self._resolve(rel_path).exists()

    def delete_file(self, rel_path: str) -> bool:
        full = self._resolve(rel_path)
        if not full.exists():
            return False
        try:
            full.unlink()
            return True
        except OSError as exc:
            self.logger.warning("Could not delete file %s: %s", rel_path, exc)
            return False


# ---------------------------------------------------------------------------
# Sync Engine & Intelligent Markdown Generators
# ---------------------------------------------------------------------------

class SyncStats:
    def __init__(
        self,
        started_at: str = "",
        finished_at: str = "",
        duration_seconds: float = 0.0,
        recipes_total: int = 0,
        recipes_fetched: int = 0,
        recipes_written: int = 0,
        recipes_archived: int = 0,
        images_downloaded: int = 0,
        mealplans_synced: int = 0,
        shopping_lists_synced: int = 0,
        cookbooks_synced: int = 0,
        indexes_written: int = 0,
        errors: Optional[List[str]] = None,
    ):
        self.started_at = started_at
        self.finished_at = finished_at
        self.duration_seconds = duration_seconds
        self.recipes_total = recipes_total
        self.recipes_fetched = recipes_fetched
        self.recipes_written = recipes_written
        self.recipes_archived = recipes_archived
        self.images_downloaded = images_downloaded
        self.mealplans_synced = mealplans_synced
        self.shopping_lists_synced = shopping_lists_synced
        self.cookbooks_synced = cookbooks_synced
        self.indexes_written = indexes_written
        self.errors: List[str] = list(errors) if errors is not None else []

    def to_dict(self) -> Dict[str, Any]:
        return {
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_seconds": round(self.duration_seconds, 2),
            "recipes_total": self.recipes_total,
            "recipes_fetched": self.recipes_fetched,
            "recipes_written": self.recipes_written,
            "recipes_archived": self.recipes_archived,
            "images_downloaded": self.images_downloaded,
            "mealplans_synced": self.mealplans_synced,
            "shopping_lists_synced": self.shopping_lists_synced,
            "cookbooks_synced": self.cookbooks_synced,
            "indexes_written": self.indexes_written,
            "errors": list(self.errors),
        }


class MealieSyncEngine:
    """Orchestrates incremental Mealie fetching and intelligent Markdown generation."""

    def __init__(self, config: MealieSyncConfig, client: MealieClient, vault: VaultAdapter, logger: logging.Logger):
        self.cfg = config
        self.client = client
        self.vault = vault
        self.log = logger
        self.t = TEXTS[config.language]
        self.folders = self.t["folders"]
        self.files = self.t["files"]
        self.labels = self.t["labels"]
        self.stags = self.t["smart_tags"]

    # -- Paths ---------------------------------------------------------------

    def _p(self, *parts: str) -> str:
        return "/".join([self.cfg.target_folder, *parts])

    @property
    def _state_path(self) -> str:
        return self._p(STATE_FILENAME)

    def _tag(self, leaf: str) -> str:
        slug = slugify_tag(leaf)
        if not slug:
            return ""
        if self.cfg.tag_prefix:
            return f"{self.cfg.tag_prefix}/{slug}"
        return slug

    def _recipe_wikilink(self, summary: Dict[str, Any]) -> str:
        stem = summary.get("note_stem") or sanitize_filename(summary.get("name", ""))
        name = summary.get("name") or stem
        if stem == name:
            return f"[[{stem}]]"
        return f"[[{stem}|{name}]]"

    # -- State persistence ---------------------------------------------------

    def _load_state(self) -> Dict[str, Any]:
        raw = self.vault.read_text(self._state_path)
        if not raw:
            return {"version": 1, "recipes": {}, "shopping_files": {}}
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                data.setdefault("recipes", {})
                data.setdefault("shopping_files", {})
                return data
        except json.JSONDecodeError:
            self.log.warning("Sync state file is corrupted; rebuilding from scratch.")
        return {"version": 1, "recipes": {}, "shopping_files": {}}

    def _save_state(self, state: Dict[str, Any]) -> None:
        state["version"] = 1
        state["last_sync"] = datetime.now(timezone.utc).isoformat()
        payload = json.dumps(state, indent=2, ensure_ascii=False, sort_keys=True)
        self.vault.write_text(self._state_path, payload)

    # -- Recipe intelligence extraction --------------------------------------

    def _build_recipe_summary(self, detail: Dict[str, Any], note_stem: str, image_rel: str) -> Dict[str, Any]:
        prep_min = parse_duration_minutes(detail.get("prepTime"))
        cook_min = parse_duration_minutes(detail.get("cookTime") or detail.get("performTime"))
        total_min = parse_duration_minutes(detail.get("totalTime"))
        if total_min is None and (prep_min or cook_min):
            total_min = (prep_min or 0) + (cook_min or 0)

        categories = self._extract_named_list(detail.get("recipeCategory"))
        tags = self._extract_named_list(detail.get("tags"))
        tools = self._extract_named_list(detail.get("tools"))

        ingredients_norm: List[str] = []
        seen_ing: Set[str] = set()
        for ing in detail.get("recipeIngredient") or []:
            if not isinstance(ing, dict):
                continue
            tok = normalize_ingredient_token(ing)
            if tok and tok not in seen_ing:
                seen_ing.add(tok)
                ingredients_norm.append(tok)

        nutrition = detail.get("nutrition") if isinstance(detail.get("nutrition"), dict) else {}
        calories_val = parse_numeric_value(nutrition.get("calories"))
        protein_val = parse_numeric_value(nutrition.get("proteinContent"))
        rating_val = parse_numeric_value(detail.get("rating"))

        return {
            "id": str(detail.get("id") or detail.get("slug")),
            "slug": str(detail.get("slug") or ""),
            "name": str(detail.get("name") or detail.get("slug") or "Untitled").strip(),
            "note_stem": note_stem,
            "rel_path": self._p(self.folders["recipes"], f"{note_stem}.md"),
            "image_rel": image_rel,
            "updated_at": str(detail.get("dateUpdated") or detail.get("updatedAt") or ""),
            "last_made": format_iso_date(detail.get("lastMade")),
            "rating": rating_val,
            "prep_minutes": prep_min,
            "cook_minutes": cook_min,
            "total_minutes": total_min,
            "calories": calories_val,
            "protein": protein_val,
            "categories": categories,
            "tags": tags,
            "tools": tools,
            "ingredients_norm": ingredients_norm,
            "description": str(detail.get("description") or "").strip(),
        }

    @staticmethod
    def _extract_named_list(raw: Any) -> List[str]:
        result: List[str] = []
        if not isinstance(raw, list):
            return result
        for item in raw:
            if isinstance(item, dict) and item.get("name"):
                val = str(item["name"]).strip()
            elif isinstance(item, str):
                val = item.strip()
            else:
                val = ""
            if val and val not in result:
                result.append(val)
        return result

    def _compute_smart_tags(self, summary: Dict[str, Any]) -> List[str]:
        tags: List[str] = []
        if self.cfg.tag_prefix:
            tags.append(self.cfg.tag_prefix)
        tags.append(self._tag(self.stags["recipe"]))

        total_min = summary.get("total_minutes")
        if isinstance(total_min, int) and 0 < total_min <= self.cfg.quick_recipe_minutes:
            tags.append(self._tag(self.stags["quick"]))
        elif isinstance(total_min, int) and total_min >= 90:
            tags.append(self._tag(self.stags["elaborate"]))

        rating = summary.get("rating")
        if isinstance(rating, (int, float)) and rating >= 4:
            tags.append(self._tag(self.stags["favorite"]))

        protein = summary.get("protein")
        if isinstance(protein, (int, float)) and protein >= 25:
            tags.append(self._tag(self.stags["high_protein"]))

        calories = summary.get("calories")
        if isinstance(calories, (int, float)) and 0 < calories <= 450:
            tags.append(self._tag(self.stags["light"]))

        if not summary.get("last_made"):
            tags.append(self._tag(self.stags["untried"]))

        for cat in summary.get("categories") or []:
            t = self._tag(cat)
            if t:
                tags.append(t)
        for tag in summary.get("tags") or []:
            t = self._tag(tag)
            if t:
                tags.append(t)

        # Deduplicate while preserving order
        seen: Set[str] = set()
        unique: List[str] = []
        for t in tags:
            if t and t not in seen:
                seen.add(t)
                unique.append(t)
        return unique

    # -- Markdown Renderers --------------------------------------------------

    def _render_recipe_note(
        self,
        detail: Dict[str, Any],
        summary: Dict[str, Any],
        related: List[Tuple[str, float, List[str]]],
        all_summaries: Dict[str, Dict[str, Any]],
        preserved_user_notes: Optional[str],
    ) -> str:
        L = self.labels
        slug = summary["slug"]
        mealie_recipe_url = f"{self.cfg.url}/g/home/r/{slug}" if slug else self.cfg.url
        nutrition = detail.get("nutrition") if isinstance(detail.get("nutrition"), dict) else {}

        servings = detail.get("recipeYield") or detail.get("recipeServings") or ""
        if isinstance(servings, float) and servings.is_integer():
            servings = int(servings)

        fm = {
            "title": summary["name"],
            "mealie_id": summary["id"],
            "mealie_slug": slug,
            "mealie_url": mealie_recipe_url,
            "source_url": str(detail.get("orgURL") or "").strip(),
            "tags": self._compute_smart_tags(summary),
            "categories": summary.get("categories") or [],
            "rating": summary.get("rating"),
            "servings": servings,
            "prep_time": str(detail.get("prepTime") or "").strip(),
            "cook_time": str(detail.get("cookTime") or detail.get("performTime") or "").strip(),
            "total_time": str(detail.get("totalTime") or format_minutes(summary.get("total_minutes"), self.cfg.language)).strip(),
            "total_time_minutes": summary.get("total_minutes"),
            "calories": summary.get("calories"),
            "protein_g": summary.get("protein"),
            "tools": summary.get("tools") or [],
            "last_made": summary.get("last_made"),
            "mealie_updated_at": summary.get("updated_at"),
        }

        lines: List[str] = [render_frontmatter(fm), "", f"# {summary['name']}", ""]

        if summary.get("image_rel"):
            img_name = Path(summary["image_rel"]).name
            lines.append(f"![{summary['name']}]({self.folders['images']}/{img_name})")
            lines.append("")

        if summary.get("description"):
            for desc_line in summary["description"].splitlines():
                lines.append(f"> {desc_line}" if desc_line.strip() else ">")
            lines.append("")

        # Quick metadata summary table
        meta_rows: List[Tuple[str, str]] = []
        if summary.get("prep_minutes"):
            meta_rows.append((L["prep_time"], format_minutes(summary["prep_minutes"], self.cfg.language)))
        elif detail.get("prepTime"):
            meta_rows.append((L["prep_time"], str(detail["prepTime"]).strip()))
        if summary.get("cook_minutes"):
            meta_rows.append((L["cook_time"], format_minutes(summary["cook_minutes"], self.cfg.language)))
        elif detail.get("cookTime") or detail.get("performTime"):
            meta_rows.append((L["cook_time"], str(detail.get("cookTime") or detail.get("performTime")).strip()))
        if summary.get("total_minutes"):
            meta_rows.append((L["total_time"], format_minutes(summary["total_minutes"], self.cfg.language)))
        if servings not in ("", 0, None):
            meta_rows.append((L["servings"], str(servings)))
        if summary.get("rating"):
            meta_rows.append((L["rating"], render_stars(summary["rating"])))
        if summary.get("last_made"):
            meta_rows.append((L["last_made"], summary["last_made"]))
        if summary.get("categories"):
            cat_links = ", ".join(
                f"[[{Path(self.files['categories']).stem}|{c}]]" for c in summary["categories"]
            )
            meta_rows.append((L["categories"], cat_links))
        if summary.get("tools"):
            meta_rows.append((L["tools"], ", ".join(summary["tools"])))
        links_cell = f"[{L['open_in_mealie']}]({mealie_recipe_url})"
        org_url = str(detail.get("orgURL") or "").strip()
        if org_url:
            links_cell += f" · [{L['source']}]({org_url})"
        meta_rows.append(("Links", links_cell))

        if meta_rows:
            lines.append("| Info | Waarde |" if self.cfg.language == "nl" else "| Info | Value |")
            lines.append("| :--- | :--- |")
            for k, v in meta_rows:
                lines.append(f"| **{k}** | {v} |")
            lines.append("")

        # Ingredients (grouped by optional section title, rendered as checkboxes)
        ingredients = detail.get("recipeIngredient") or []
        if ingredients:
            lines.append(f"## {L['ingredients']}")
            lines.append("")
            current_section: Optional[str] = None
            for ing in ingredients:
                if not isinstance(ing, dict):
                    continue
                sec = str(ing.get("title") or "").strip()
                if sec and sec != current_section:
                    if current_section is not None:
                        lines.append("")
                    lines.append(f"### {sec}")
                    lines.append("")
                    current_section = sec
                line_text = format_ingredient_line(ing)
                if line_text:
                    lines.append(f"- [ ] {line_text}")
            lines.append("")

        # Instructions (grouped by optional section title)
        instructions = detail.get("recipeInstructions") or []
        if instructions:
            lines.append(f"## {L['instructions']}")
            lines.append("")
            current_step_sec: Optional[str] = None
            step_num = 1
            for step in instructions:
                if not isinstance(step, dict):
                    continue
                sec = str(step.get("title") or "").strip()
                if sec and sec != current_step_sec:
                    if current_step_sec is not None:
                        lines.append("")
                    lines.append(f"### {sec}")
                    lines.append("")
                    current_step_sec = sec
                    step_num = 1
                step_summary = str(step.get("summary") or "").strip()
                step_text = str(step.get("text") or "").strip()
                if not step_text and not step_summary:
                    continue
                if step_summary and step_text:
                    lines.append(f"{step_num}. **{step_summary}** — {step_text}")
                elif step_text:
                    lines.append(f"{step_num}. {step_text}")
                else:
                    lines.append(f"{step_num}. {step_summary}")
                step_num += 1
            lines.append("")

        # Nutrition table
        nut_fields = [
            ("calories", L["calories"]),
            ("proteinContent", L["protein"]),
            ("carbohydrateContent", L["carbs"]),
            ("fatContent", L["fat"]),
            ("fiberContent", L["fiber"]),
            ("sugarContent", L["sugar"]),
            ("sodiumContent", L["sodium"]),
        ]
        nut_rows = [(label, str(nutrition[k]).strip()) for k, label in nut_fields if nutrition.get(k)]
        if nut_rows:
            lines.append(f"## {L['nutrition']}")
            lines.append("")
            lines.append("| " + " | ".join(k for k, _ in nut_rows) + " |")
            lines.append("| " + " | ".join(":---:" for _ in nut_rows) + " |")
            lines.append("| " + " | ".join(v for _, v in nut_rows) + " |")
            lines.append("")

        # Mealie recipe notes
        notes = detail.get("notes") or []
        valid_notes = [n for n in notes if isinstance(n, dict) and (n.get("title") or n.get("text"))]
        if valid_notes:
            lines.append(f"## {L['recipe_notes']}")
            lines.append("")
            for note in valid_notes:
                ntitle = str(note.get("title") or "").strip()
                ntext = str(note.get("text") or "").strip()
                if ntitle:
                    lines.append(f"### {ntitle}")
                if ntext:
                    lines.append(ntext)
                lines.append("")

        # Intelligent related recipes (fuels NoteDiscovery's Graph View!)
        if related:
            lines.append(f"## {L['related_recipes']}")
            lines.append("")
            for rel_id, _score, reasons in related:
                other = all_summaries.get(rel_id)
                if not other:
                    continue
                wlink = self._recipe_wikilink(other)
                if reasons:
                    lines.append(f"- {wlink} — *{L['shared']}: {', '.join(reasons)}*")
                else:
                    lines.append(f"- {wlink}")
            lines.append("")

        # Preserved user-notes block (never overwritten by sync!)
        lines.append("---")
        lines.append("")
        if preserved_user_notes:
            lines.append(preserved_user_notes)
        else:
            lines.append(USER_NOTES_START)
            lines.append(f"## {L['user_notes_heading']}")
            lines.append("")
            lines.append(f"<!-- {L['user_notes_hint']} -->")
            lines.append(USER_NOTES_END)
        lines.append("")
        return "\n".join(lines)

    def _render_mealplan_day_block(
        self,
        day_date: date,
        entries: List[Dict[str, Any]],
        summaries_by_id: Dict[str, Dict[str, Any]],
        summaries_by_slug: Dict[str, Dict[str, Any]],
    ) -> Tuple[List[str], int, Set[str]]:
        day_name = self.t["days"][day_date.weekday()]
        entry_order = {"breakfast": 0, "lunch": 1, "dinner": 2, "side": 3, "snack": 4, "dessert": 5, "drink": 6}
        sorted_entries = sorted(
            entries,
            key=lambda e: (entry_order.get(str(e.get("entryType") or "").lower(), 99), str(e.get("id") or "")),
        )
        lines = [f"### {day_name} {day_date.isoformat()}", ""]
        day_minutes = 0
        used_recipes: Set[str] = set()

        for entry in sorted_entries:
            etype_raw = str(entry.get("entryType") or "dinner").lower()
            etype = self.t["entry_types"].get(etype_raw, etype_raw.capitalize())
            rec_obj = entry.get("recipe") if isinstance(entry.get("recipe"), dict) else {}
            rec_id = str(entry.get("recipeId") or rec_obj.get("id") or "")
            rec_slug = str(rec_obj.get("slug") or "")

            summary = summaries_by_id.get(rec_id) or summaries_by_slug.get(rec_slug)
            if summary:
                used_recipes.add(summary["id"])
                title_part = self._recipe_wikilink(summary)
                mins = summary.get("total_minutes")
                if mins:
                    day_minutes += mins
                    title_part += f" *(⏱ {format_minutes(mins, self.cfg.language)})*"
            else:
                fallback_name = str(
                    rec_obj.get("name") or entry.get("title") or entry.get("text") or self.labels["planned_meal"]
                ).strip()
                title_part = fallback_name

            extra_note = str(entry.get("text") or "").strip()
            if extra_note and extra_note != title_part:
                lines.append(f"- **{etype}**: {title_part} — {extra_note}")
            else:
                lines.append(f"- **{etype}**: {title_part}")

        if day_minutes > 0:
            lines.append(f"  - *{self.labels['total_prep_day']}: {format_minutes(day_minutes, self.cfg.language)}*")
        lines.append("")
        return lines, day_minutes, used_recipes

    def _sync_mealplans(
        self,
        summaries: Dict[str, Dict[str, Any]],
        today: date,
    ) -> Tuple[int, List[Dict[str, Any]]]:
        start_d = today - timedelta(days=self.cfg.mealplan_days_past)
        end_d = today + timedelta(days=self.cfg.mealplan_days_ahead)
        entries = self.client.list_mealplans(start_d, end_d)

        summaries_by_slug = {s["slug"]: s for s in summaries.values() if s.get("slug")}

        by_week: Dict[Tuple[int, int], Dict[date, List[Dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
        by_date: Dict[date, List[Dict[str, Any]]] = defaultdict(list)

        for entry in entries:
            raw_d = format_iso_date(entry.get("date"))
            if not raw_d:
                continue
            try:
                d = date.fromisoformat(raw_d)
            except ValueError:
                continue
            iso_year, iso_week, _ = d.isocalendar()
            by_week[(iso_year, iso_week)][d].append(entry)
            by_date[d].append(entry)

        written = 0
        # 1. Per-ISO-week notes
        for (iso_year, iso_week), days_map in sorted(by_week.items()):
            week_label = f"{iso_year}-W{iso_week:02d}"
            title = f"{self.files['week_prefix']} {week_label}"
            fm = render_frontmatter({
                "title": title,
                "week": week_label,
                "tags": [t for t in (self.cfg.tag_prefix, self._tag(self.stags["mealplan"])) if t],
            })
            lines = [fm, "", f"# {title}", ""]
            total_week_mins = 0
            week_recipes: Set[str] = set()
            for d in sorted(days_map.keys()):
                block, dmins, used = self._render_mealplan_day_block(d, days_map[d], summaries, summaries_by_slug)
                lines.extend(block)
                total_week_mins += dmins
                week_recipes.update(used)

            lines.append(f"## {self.labels['week_summary']}")
            lines.append("")
            lines.append(f"- **{self.labels['unique_recipes']}**: {len(week_recipes)}")
            if total_week_mins > 0:
                lines.append(f"- **{self.labels['total_week_time']}**: {format_minutes(total_week_mins, self.cfg.language)}")
            lines.append("")

            rel = self._p(self.folders["mealplans"], f"{title}.md")
            if self.vault.write_text(rel, "\n".join(lines)):
                written += 1

        # 2. Rolling "Vandaag & Deze Week" note
        current_title = Path(self.files["current_week"]).stem
        fm_now = render_frontmatter({
            "title": current_title,
            "updated_date": today.isoformat(),
            "tags": [t for t in (self.cfg.tag_prefix, self._tag(self.stags["mealplan"])) if t],
        })
        now_lines = [fm_now, "", f"# {current_title}", ""]
        now_lines.append(f"## {self.labels['today_menu']} ({today.isoformat()})")
        now_lines.append("")
        if today in by_date:
            block, _, _ = self._render_mealplan_day_block(today, by_date[today], summaries, summaries_by_slug)
            now_lines.extend(block[2:])  # omit duplicate date subheading
        else:
            now_lines.append(f"*{self.labels['no_meals_today']}*")
            now_lines.append("")

        now_lines.append(f"## {self.labels['upcoming_week']}")
        now_lines.append("")
        has_upcoming = False
        for offset in range(1, 8):
            d = today + timedelta(days=offset)
            if d in by_date:
                has_upcoming = True
                block, _, _ = self._render_mealplan_day_block(d, by_date[d], summaries, summaries_by_slug)
                now_lines.extend(block)
        if not has_upcoming:
            now_lines.append(f"*{self.labels['no_upcoming_meals']}*")
            now_lines.append("")

        if self.vault.write_text(self._p(self.folders["mealplans"], self.files["current_week"]), "\n".join(now_lines)):
            written += 1

        return written, entries

    def _sync_shopping_lists(
        self,
        summaries: Dict[str, Dict[str, Any]],
        state: Dict[str, Any],
    ) -> Tuple[int, int]:
        lists = self.client.list_shopping_lists()
        written = 0
        total_open = 0
        active_files: Dict[str, str] = {}
        used_stems: Set[str] = set()

        for lst in lists:
            list_id = str(lst.get("id") or "")
            if not list_id:
                continue
            detail = self.client.get_shopping_list(list_id) or lst
            name = str(detail.get("name") or lst.get("name") or self.labels["shopping_list_default"]).strip()
            stem = sanitize_filename(name, fallback=self.labels["shopping_list_default"])
            if stem.lower() in used_stems:
                stem = f"{stem} ({list_id[:8]})"
            used_stems.add(stem.lower())

            items = detail.get("listItems") if isinstance(detail.get("listItems"), list) else []
            open_by_label: Dict[str, List[str]] = defaultdict(list)
            checked_items: List[str] = []

            for item in sorted(items, key=lambda i: int(i.get("position") or 0)):
                if not isinstance(item, dict):
                    continue
                text = format_ingredient_line(item)
                if not text:
                    continue

                # Backlinks to recipes if recipeReferences is populated
                refs = item.get("recipeReferences") or []
                ref_links: List[str] = []
                if isinstance(refs, list):
                    for ref in refs:
                        rid = str(ref.get("recipeId") or "") if isinstance(ref, dict) else ""
                        if rid and rid in summaries:
                            link = self._recipe_wikilink(summaries[rid])
                            if link not in ref_links:
                                ref_links.append(link)
                if ref_links:
                    text = f"{text} *({self.labels['from_recipes']} {', '.join(ref_links)})*"

                if item.get("checked"):
                    checked_items.append(text)
                else:
                    total_open += 1
                    label_obj = item.get("label")
                    if isinstance(label_obj, dict) and label_obj.get("name"):
                        lbl_name = str(label_obj["name"]).strip()
                    elif isinstance(item.get("food"), dict) and isinstance(item["food"].get("label"), dict):
                        lbl_name = str(item["food"]["label"].get("name") or self.labels["other_category"]).strip()
                    else:
                        lbl_name = self.labels["other_category"]
                    open_by_label[lbl_name].append(text)

            fm = render_frontmatter({
                "title": name,
                "mealie_shopping_list_id": list_id,
                "open_items": sum(len(v) for v in open_by_label.values()),
                "checked_items": len(checked_items),
                "tags": [t for t in (self.cfg.tag_prefix, self._tag(self.stags["shopping"])) if t],
            })
            lines = [fm, "", f"# {name}", ""]
            if not open_by_label and not checked_items:
                lines.append(f"*{self.labels['no_items']}*")
                lines.append("")
            else:
                lines.append(f"## {self.labels['open_items']} ({sum(len(v) for v in open_by_label.values())})")
                lines.append("")
                if open_by_label:
                    for lbl_name in sorted(open_by_label.keys(), key=lambda s: (s == self.labels["other_category"], s.lower())):
                        lines.append(f"### {lbl_name}")
                        lines.append("")
                        for entry_text in open_by_label[lbl_name]:
                            lines.append(f"- [ ] {entry_text}")
                        lines.append("")
                else:
                    lines.append(f"*{self.labels['no_items']}*")
                    lines.append("")

                if checked_items:
                    lines.append(f"## {self.labels['checked_items']} ({len(checked_items)})")
                    lines.append("")
                    for entry_text in checked_items:
                        lines.append(f"- [x] {entry_text}")
                    lines.append("")

            rel = self._p(self.folders["shopping"], f"{stem}.md")
            active_files[list_id] = rel
            if self.vault.write_text(rel, "\n".join(lines)):
                written += 1

        # Clean up renamed shopping list files
        old_map = state.get("shopping_files") or {}
        for old_id, old_rel in old_map.items():
            if old_id in active_files and active_files[old_id] != old_rel:
                self.vault.delete_file(old_rel)
        state["shopping_files"] = active_files

        return written, total_open

    def _write_indexes(
        self,
        summaries: Dict[str, Dict[str, Any]],
        cookbooks: List[Dict[str, Any]],
    ) -> int:
        written = 0
        L = self.labels
        idx_tags = [t for t in (self.cfg.tag_prefix, self._tag(self.stags["index"])) if t]

        # 1. Categories index
        by_cat: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for s in summaries.values():
            cats = s.get("categories") or [L["uncategorized"]]
            for c in cats:
                by_cat[c].append(s)

        cat_lines = [
            render_frontmatter({"title": Path(self.files["categories"]).stem, "tags": idx_tags}),
            "",
            f"# {Path(self.files['categories']).stem}",
            "",
            L["categories_intro"],
            "",
        ]
        for cat in sorted(by_cat.keys(), key=lambda c: (c == L["uncategorized"], c.lower())):
            recs = sorted(by_cat[cat], key=lambda r: r["name"].lower())
            times = [r["total_minutes"] for r in recs if isinstance(r.get("total_minutes"), int)]
            avg_part = f" · {L['avg_time']} {format_minutes(round(sum(times) / len(times)), self.cfg.language)}" if times else ""
            noun = L["recipe_count_one"] if len(recs) == 1 else L["recipes_count"]
            cat_lines.append(f"## {cat} ({len(recs)} {noun}{avg_part})")
            cat_lines.append("")
            for r in recs:
                extras = []
                if r.get("total_minutes"):
                    extras.append(f"⏱ {format_minutes(r['total_minutes'], self.cfg.language)}")
                if r.get("rating"):
                    extras.append(f"★ {r['rating']:g}")
                suffix = f" — {' · '.join(extras)}" if extras else ""
                cat_lines.append(f"- {self._recipe_wikilink(r)}{suffix}")
            cat_lines.append("")

        if self.vault.write_text(self._p(self.folders["indexes"], self.files["categories"]), "\n".join(cat_lines)):
            written += 1

        # 2. Reverse Ingredients Index ("Wat heb ik in huis?")
        by_ing: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for s in summaries.values():
            for tok in s.get("ingredients_norm") or []:
                by_ing[tok].append(s)

        ing_lines = [
            render_frontmatter({"title": Path(self.files["ingredients"]).stem, "tags": idx_tags}),
            "",
            f"# {Path(self.files['ingredients']).stem}",
            "",
            L["ingredients_intro"],
            "",
        ]
        # Prioritize ingredients shared by >= 2 recipes first, then alphabetical
        sorted_ings = sorted(by_ing.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        for ing_name, recs in sorted_ings[:150]:
            rec_links = ", ".join(self._recipe_wikilink(r) for r in sorted(recs, key=lambda x: x["name"].lower()))
            ing_lines.append(f"- **{ing_name.capitalize()}** ({len(recs)}): {rec_links}")
        ing_lines.append("")

        if self.vault.write_text(self._p(self.folders["indexes"], self.files["ingredients"]), "\n".join(ing_lines)):
            written += 1

        # 3. Cookbooks Index
        if self.cfg.sync_cookbooks:
            cb_lines = [
                render_frontmatter({"title": Path(self.files["cookbooks"]).stem, "tags": idx_tags}),
                "",
                f"# {Path(self.files['cookbooks']).stem}",
                "",
                L["cookbooks_intro"],
                "",
            ]
            if not cookbooks:
                cb_lines.append(f"*{L['no_cookbooks']}*")
                cb_lines.append("")
            else:
                for cb in sorted(cookbooks, key=lambda c: str(c.get("name") or "").lower()):
                    cb_name = str(cb.get("name") or self.labels["cookbook_default"]).strip()
                    cb_desc = str(cb.get("description") or "").strip()
                    cb_cats = {c.lower() for c in self._extract_named_list(cb.get("categories"))}
                    cb_tags = {t.lower() for t in self._extract_named_list(cb.get("tags"))}
                    cb_tools = {t.lower() for t in self._extract_named_list(cb.get("tools"))}
                    require_all_cats = bool(cb.get("requireAllCategories"))
                    require_all_tags = bool(cb.get("requireAllTags"))

                    matched: List[Dict[str, Any]] = []
                    for s in summaries.values():
                        s_cats = {c.lower() for c in (s.get("categories") or [])}
                        s_tags = {t.lower() for t in (s.get("tags") or [])}
                        s_tools = {t.lower() for t in (s.get("tools") or [])}
                        if not (cb_cats or cb_tags or cb_tools):
                            continue
                        ok = True
                        if cb_cats:
                            ok = ok and (cb_cats.issubset(s_cats) if require_all_cats else bool(cb_cats & s_cats))
                        if cb_tags:
                            ok = ok and (cb_tags.issubset(s_tags) if require_all_tags else bool(cb_tags & s_tags))
                        if cb_tools:
                            ok = ok and bool(cb_tools & s_tools)
                        if ok:
                            matched.append(s)

                    cb_lines.append(f"## {cb_name} ({len(matched)})")
                    cb_lines.append("")
                    if cb_desc:
                        cb_lines.append(f"> {cb_desc}")
                        cb_lines.append("")
                    if matched:
                        for r in sorted(matched, key=lambda x: x["name"].lower()):
                            cb_lines.append(f"- {self._recipe_wikilink(r)}")
                    else:
                        cb_lines.append(f"*{L['empty_cookbook']}*")
                    cb_lines.append("")

            if self.vault.write_text(self._p(self.folders["indexes"], self.files["cookbooks"]), "\n".join(cb_lines)):
                written += 1

        return written

    def _write_dashboard(
        self,
        summaries: Dict[str, Dict[str, Any]],
        mealplan_entries: List[Dict[str, Any]],
        open_shopping_count: int,
        today: date,
    ) -> bool:
        L = self.labels
        summaries_by_slug = {s["slug"]: s for s in summaries.values() if s.get("slug")}

        all_cats: Dict[str, int] = defaultdict(int)
        for s in summaries.values():
            for c in s.get("categories") or [L["uncategorized"]]:
                all_cats[c] += 1

        today_entries: List[Dict[str, Any]] = []
        upcoming_by_date: Dict[date, List[Dict[str, Any]]] = defaultdict(list)
        end_7 = today + timedelta(days=7)
        for entry in mealplan_entries:
            raw_d = format_iso_date(entry.get("date"))
            if not raw_d:
                continue
            try:
                d = date.fromisoformat(raw_d)
            except ValueError:
                continue
            if d == today:
                today_entries.append(entry)
            elif today < d <= end_7:
                upcoming_by_date[d].append(entry)

        upcoming_total = len(today_entries) + sum(len(v) for v in upcoming_by_date.values())

        fm = render_frontmatter({
            "title": L["dashboard_title"],
            "tags": [t for t in (self.cfg.tag_prefix, self._tag(self.stags["dashboard"])) if t],
            "recipes_count": len(summaries),
            "updated_date": today.isoformat(),
        })
        lines = [
            fm,
            "",
            f"# {L['dashboard_title']}",
            "",
            f"*{L['last_sync']}: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}*",
            "",
            f"| {L['stats_recipes']} | {L['stats_categories']} | {L['stats_upcoming']} | {L['stats_shopping_open']} |",
            "| :---: | :---: | :---: | :---: |",
            f"| **{len(summaries)}** | **{len(all_cats)}** | **{upcoming_total}** | **{open_shopping_count}** |",
            "",
            f"## {L['navigation']}",
            "",
            f"- [[{Path(self.files['current_week']).stem}]]",
            f"- [[{Path(self.files['categories']).stem}]]",
            f"- [[{Path(self.files['ingredients']).stem}]]",
        ]
        if self.cfg.sync_cookbooks:
            lines.append(f"- [[{Path(self.files['cookbooks']).stem}]]")
        lines.append("")

        # Today on the menu
        lines.append(f"## {L['today_menu']}")
        lines.append("")
        if today_entries:
            block, _, _ = self._render_mealplan_day_block(today, today_entries, summaries, summaries_by_slug)
            lines.extend(block[2:])
        else:
            lines.append(f"*{L['no_meals_today']}*")
            lines.append("")

        # Quick recipes
        quick = sorted(
            [s for s in summaries.values() if isinstance(s.get("total_minutes"), int) and 0 < s["total_minutes"] <= self.cfg.quick_recipe_minutes],
            key=lambda s: (s["total_minutes"], -(s.get("rating") or 0), s["name"].lower()),
        )[:8]
        if quick:
            lines.append(f"## {L['quick_recipes']} (≤ {self.cfg.quick_recipe_minutes} min)")
            lines.append("")
            for r in quick:
                lines.append(f"- {self._recipe_wikilink(r)} — ⏱ {format_minutes(r['total_minutes'], self.cfg.language)}")
            lines.append("")

        # Top favorites
        favs = sorted(
            [s for s in summaries.values() if isinstance(s.get("rating"), (int, float)) and s["rating"] >= 4],
            key=lambda s: (-(s.get("rating") or 0), s["name"].lower()),
        )[:8]
        if favs:
            lines.append(f"## {L['top_favorites']}")
            lines.append("")
            for r in favs:
                lines.append(f"- {self._recipe_wikilink(r)} — {render_stars(r['rating'])}")
            lines.append("")

        # Not made recently / inspiration
        inspiration = sorted(
            summaries.values(),
            key=lambda s: (s.get("last_made") != "", s.get("last_made") or "", s["name"].lower()),
        )[:8]
        if inspiration:
            lines.append(f"## {L['inspiration']}")
            lines.append("")
            for r in inspiration:
                lm = r.get("last_made") or L["never_made"]
                lines.append(f"- {self._recipe_wikilink(r)} *({lm})*")
            lines.append("")

        # Mermaid pie chart of top categories (natively rendered in NoteDiscovery!)
        if len(all_cats) >= 2:
            lines.append(f"## {L['recipes_per_category']}")
            lines.append("")
            lines.append("```mermaid")
            lines.append(f"pie title {L['recipes_per_category']}")
            for cat, count in sorted(all_cats.items(), key=lambda kv: (-kv[1], kv[0].lower()))[:10]:
                safe_cat = cat.replace('"', "'")
                lines.append(f'    "{safe_cat}" : {count}')
            lines.append("```")
            lines.append("")

        return self.vault.write_text(self._p(self.files["dashboard"]), "\n".join(lines))

    # -- Main Sync Entry Point -----------------------------------------------

    def sync(self, force: bool = False, today: Optional[date] = None) -> SyncStats:
        t0 = time.monotonic()
        now_today = today or date.today()
        stats = SyncStats(started_at=datetime.now(timezone.utc).isoformat())
        state = self._load_state()
        prev_recipes: Dict[str, Dict[str, Any]] = dict(state.get("recipes") or {})

        new_summaries: Dict[str, Dict[str, Any]] = {}
        fetched_details: Dict[str, Dict[str, Any]] = {}

        # 1. Recipes sync (incremental)
        if self.cfg.sync_recipes:
            try:
                remote_list = self.client.list_recipes()
                stats.recipes_total = len(remote_list)

                # Deterministic note stems handling duplicate recipe titles cleanly
                used_stems: Set[str] = set()
                remote_by_id: Dict[str, Dict[str, Any]] = {}
                assigned_stems: Dict[str, str] = {}

                for item in sorted(remote_list, key=lambda r: str(r.get("slug") or r.get("id") or "")):
                    rid = str(item.get("id") or item.get("slug") or "")
                    slug = str(item.get("slug") or "")
                    if not rid or not slug:
                        continue
                    remote_by_id[rid] = item
                    base_stem = sanitize_filename(str(item.get("name") or slug), fallback=slug)
                    stem = base_stem
                    if stem.lower() in used_stems:
                        stem = f"{base_stem} ({slug})"
                    used_stems.add(stem.lower())
                    assigned_stems[rid] = stem

                for rid, item in remote_by_id.items():
                    slug = str(item.get("slug") or "")
                    stem = assigned_stems[rid]
                    remote_updated = str(item.get("dateUpdated") or item.get("updatedAt") or "")
                    prev = prev_recipes.get(rid)
                    expected_rel = self._p(self.folders["recipes"], f"{stem}.md")

                    needs_fetch = (
                        force
                        or prev is None
                        or prev.get("updated_at") != remote_updated
                        or prev.get("rel_path") != expected_rel
                        or not self.vault.exists(expected_rel)
                    )

                    if not needs_fetch and prev is not None:
                        new_summaries[rid] = prev
                        continue

                    try:
                        detail = self.client.get_recipe(slug)
                        stats.recipes_fetched += 1
                    except MealieAPIError as exc:
                        msg = f"Failed to fetch recipe '{slug}': {exc}"
                        self.log.warning(msg)
                        stats.errors.append(msg)
                        if prev is not None:
                            new_summaries[rid] = prev
                        continue

                    image_rel = ""
                    if self.cfg.download_images and detail.get("image"):
                        candidate_img_rel = self._p(self.folders["recipes"], self.folders["images"], f"{slug}.webp")
                        if force or not self.vault.exists(candidate_img_rel) or (prev and prev.get("updated_at") != remote_updated):
                            img_data = self.client.download_recipe_image(rid)
                            if img_data:
                                raw_bytes, ext = img_data
                                candidate_img_rel = self._p(self.folders["recipes"], self.folders["images"], f"{slug}{ext}")
                                if self.vault.write_bytes(candidate_img_rel, raw_bytes):
                                    stats.images_downloaded += 1
                                image_rel = candidate_img_rel
                        elif self.vault.exists(candidate_img_rel):
                            image_rel = candidate_img_rel

                    summary = self._build_recipe_summary(detail, stem, image_rel)
                    new_summaries[rid] = summary
                    fetched_details[rid] = detail

                # Handle recipes deleted from Mealie
                for old_id, old_summary in prev_recipes.items():
                    if old_id in new_summaries:
                        continue
                    old_rel = old_summary.get("rel_path")
                    if not old_rel or not self.vault.exists(old_rel):
                        continue
                    if self.cfg.archive_deleted:
                        existing_text = self.vault.read_text(old_rel) or ""
                        archive_banner = f"> [!NOTE]\n> {self.labels['archived_notice']}\n\n"
                        if self.labels["archived_notice"] not in existing_text:
                            if existing_text.startswith("---"):
                                parts = existing_text.split("---", 2)
                                if len(parts) == 3:
                                    existing_text = f"---{parts[1]}---\n\n{archive_banner}{parts[2].lstrip()}"
                                else:
                                    existing_text = archive_banner + existing_text
                            else:
                                existing_text = archive_banner + existing_text
                        arch_rel = self._p(self.folders["archive"], Path(old_rel).name)
                        self.vault.write_text(arch_rel, existing_text)
                        self.vault.delete_file(old_rel)
                        stats.recipes_archived += 1
                    else:
                        self.vault.delete_file(old_rel)

                # Compute related recipes & write changed/new/relinked recipe notes
                for rid, summary in new_summaries.items():
                    related = compute_related_recipes(
                        rid,
                        new_summaries,
                        limit=self.cfg.related_recipes_count,
                    )
                    rel_sig = hashlib.sha256(
                        json.dumps([[r_id, reasons] for r_id, _, reasons in related], ensure_ascii=False).encode("utf-8")
                    ).hexdigest()[:16]
                    prev = prev_recipes.get(rid)
                    rel_changed = prev is None or prev.get("related_sig") != rel_sig
                    summary["related_sig"] = rel_sig

                    if rid not in fetched_details and not rel_changed:
                        continue

                    detail = fetched_details.get(rid)
                    if detail is None:
                        try:
                            detail = self.client.get_recipe(summary["slug"])
                            stats.recipes_fetched += 1
                        except MealieAPIError as exc:
                            self.log.warning("Could not refresh recipe '%s' for relation updates: %s", summary["slug"], exc)
                            continue

                    # Preserve user notes even across recipe renames!
                    preserved: Optional[str] = None
                    if prev and prev.get("rel_path") and prev["rel_path"] != summary["rel_path"]:
                        preserved = extract_user_notes_block(self.vault.read_text(prev["rel_path"]))
                    if preserved is None:
                        preserved = extract_user_notes_block(self.vault.read_text(summary["rel_path"]))

                    markdown = self._render_recipe_note(detail, summary, related, new_summaries, preserved)
                    if self.vault.write_text(summary["rel_path"], markdown):
                        stats.recipes_written += 1

                    # Clean up old path after rename migration
                    if prev and prev.get("rel_path") and prev["rel_path"] != summary["rel_path"]:
                        self.vault.delete_file(prev["rel_path"])

                state["recipes"] = new_summaries
            except MealieAPIError as exc:
                msg = f"Recipe sync failed: {exc}"
                self.log.error(msg)
                stats.errors.append(msg)
                new_summaries = prev_recipes
        else:
            new_summaries = prev_recipes

        # 2. Mealplans sync
        mealplan_entries: List[Dict[str, Any]] = []
        if self.cfg.sync_mealplans:
            try:
                mp_written, mealplan_entries = self._sync_mealplans(new_summaries, now_today)
                stats.mealplans_synced = len(mealplan_entries)
                stats.indexes_written += mp_written
            except MealieAPIError as exc:
                msg = f"Mealplan sync failed: {exc}"
                self.log.warning(msg)
                stats.errors.append(msg)

        # 3. Shopping lists sync
        open_shopping_count = 0
        if self.cfg.sync_shopping_lists:
            try:
                sl_written, open_shopping_count = self._sync_shopping_lists(new_summaries, state)
                stats.shopping_lists_synced = len(state.get("shopping_files") or {})
                stats.indexes_written += sl_written
            except MealieAPIError as exc:
                msg = f"Shopping list sync failed: {exc}"
                self.log.warning(msg)
                stats.errors.append(msg)

        # 4. Cookbooks & Smart Indexes
        cookbooks: List[Dict[str, Any]] = []
        if self.cfg.sync_cookbooks:
            try:
                cookbooks = self.client.list_cookbooks()
                stats.cookbooks_synced = len(cookbooks)
            except MealieAPIError as exc:
                msg = f"Cookbook fetch failed: {exc}"
                self.log.warning(msg)
                stats.errors.append(msg)

        try:
            stats.indexes_written += self._write_indexes(new_summaries, cookbooks)
            if self._write_dashboard(new_summaries, mealplan_entries, open_shopping_count, now_today):
                stats.indexes_written += 1
        except Exception as exc:
            msg = f"Index/dashboard generation failed: {exc}"
            self.log.error(msg, exc_info=True)
            stats.errors.append(msg)

        self._save_state(state)
        stats.finished_at = datetime.now(timezone.utc).isoformat()
        stats.duration_seconds = time.monotonic() - t0
        return stats


# ---------------------------------------------------------------------------
# NoteDiscovery Plugin Class
# ---------------------------------------------------------------------------

class Plugin:
    """NoteDiscovery plugin for periodic intelligent Mealie synchronization."""

    def __init__(self):
        self.name = "Mealie Sync"
        self.version = __version__
        self.author = __author__
        self.contributors = list(__contributors__)
        self.description = (
            "Periodically syncs recipes, meal plans, shopping lists, and cookbooks "
            "from Mealie into an intelligently linked NoteDiscovery knowledge base."
        )
        self.enabled = True

        self.ctx: Any = None
        self.notes_dir: Optional[Path] = None
        self.log: logging.Logger = logging.getLogger("notediscovery.plugins.mealie_sync")
        self.cfg: MealieSyncConfig = MealieSyncConfig()

        self._sync_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._is_syncing = False
        self._last_stats: Optional[Dict[str, Any]] = None
        self._last_error: Optional[str] = None
        self._next_sync_at: Optional[str] = None

    def setup(self, ctx: Any) -> None:
        """Called once by NoteDiscovery at application startup."""
        self.ctx = ctx
        self.notes_dir = Path(ctx.notes_dir)
        if getattr(ctx, "logger", None) is not None:
            self.log = ctx.logger

        self.cfg = MealieSyncConfig.load(getattr(ctx, "config", None))

        if not self.cfg.is_configured:
            self.log.warning(
                "Mealie Sync plugin loaded, but MEALIE_URL and/or MEALIE_API_TOKEN "
                "are missing. Configure them via environment variables or config.yaml."
            )
            return

        self.log.info(
            "Mealie Sync v%s ready: url=%s, folder=%s, interval=%d min",
            self.version,
            self.cfg.url,
            self.cfg.target_folder,
            self.cfg.sync_interval_minutes,
        )

        atexit.register(self.shutdown)
        self._start_scheduler()

    def _start_scheduler(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        if not self.cfg.sync_on_startup and self.cfg.sync_interval_minutes <= 0:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._scheduler_loop,
            name="notediscovery-mealie-sync",
            daemon=True,
        )
        self._thread.start()

    def shutdown(self) -> None:
        """Gracefully stop the background sync thread."""
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)

    def _scheduler_loop(self) -> None:
        # Optional brief delay on startup so NoteDiscovery finishes booting quickly
        if self.cfg.sync_on_startup:
            if self.cfg.startup_delay_seconds > 0:
                if self._stop_event.wait(self.cfg.startup_delay_seconds):
                    return
            if self.enabled:
                self.run_sync(force=False)

        interval_sec = self.cfg.sync_interval_minutes * 60
        if interval_sec <= 0:
            return

        while not self._stop_event.is_set():
            next_dt = datetime.now(timezone.utc) + timedelta(seconds=interval_sec)
            self._next_sync_at = next_dt.isoformat()
            if self._stop_event.wait(interval_sec):
                break
            if self.enabled:
                self.run_sync(force=False)

    def _build_engine(self) -> MealieSyncEngine:
        if self.notes_dir is None:
            raise RuntimeError("Plugin has not been initialized via setup(ctx).")
        client = MealieClient(self.cfg, self.log)
        vault = VaultAdapter(self.ctx, self.notes_dir, self.log)
        return MealieSyncEngine(self.cfg, client, vault, self.log)

    def run_sync(self, force: bool = False) -> Dict[str, Any]:
        """Execute a single sync cycle safely (thread-safe, fail-quietly)."""
        if not self.cfg.is_configured:
            err = "MEALIE_URL and/or MEALIE_API_TOKEN are not configured."
            self._last_error = err
            return {"status": "unconfigured", "error": err}

        if not self._sync_lock.acquire(blocking=False):
            return {"status": "already_running", "last_stats": self._last_stats}

        self._is_syncing = True
        try:
            engine = self._build_engine()
            stats = engine.sync(force=force)
            self._last_stats = stats.to_dict()
            self._last_error = "; ".join(stats.errors) if stats.errors else None
            self.log.info(
                "Mealie sync completed in %.2fs: %d recipes (%d written), "
                "%d mealplans, %d shopping lists, %d indexes.",
                stats.duration_seconds,
                stats.recipes_total,
                stats.recipes_written,
                stats.mealplans_synced,
                stats.shopping_lists_synced,
                stats.indexes_written,
            )
            return {"status": "ok" if not stats.errors else "partial", "stats": self._last_stats}
        except Exception as exc:
            self._last_error = str(exc)
            self.log.error("Unexpected error during Mealie sync: %s", exc, exc_info=True)
            return {"status": "error", "error": str(exc)}
        finally:
            self._is_syncing = False
            self._sync_lock.release()

    def get_routes(self) -> Any:
        """Register REST endpoints mounted under /api/plugins/mealie_sync/."""
        if APIRouter is None:
            return None

        router = APIRouter()

        @router.get("/status")
        async def status():
            return {
                "plugin": self.name,
                "version": self.version,
                "author": self.author,
                "contributors": self.contributors,
                "enabled": self.enabled,
                "configured": self.cfg.is_configured,
                "syncing": self._is_syncing,
                "next_sync_at": self._next_sync_at,
                "last_stats": self._last_stats,
                "last_error": self._last_error,
                "config": self.cfg.safe_dict(),
            }

        @router.post("/sync")
        def trigger_sync(force: bool = False):
            if not self.enabled:
                raise HTTPException(status_code=403, detail="Mealie Sync plugin is disabled.")
            if not self.cfg.is_configured:
                raise HTTPException(
                    status_code=400,
                    detail="Mealie Sync is not configured (set MEALIE_URL and MEALIE_API_TOKEN).",
                )
            return self.run_sync(force=force)

        @router.get("/health")
        def health():
            if not self.enabled:
                raise HTTPException(status_code=403, detail="Mealie Sync plugin is disabled.")
            if not self.cfg.is_configured:
                return {"connected": False, "detail": "Not configured"}
            try:
                client = MealieClient(self.cfg, self.log)
                about = client.check_health()
                return {"connected": True, "mealie": about}
            except MealieAPIError as exc:
                return {"connected": False, "detail": str(exc)}

        return router
