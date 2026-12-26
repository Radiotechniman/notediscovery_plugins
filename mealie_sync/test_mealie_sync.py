"""Unit & integration tests for the mealie_sync NoteDiscovery plugin."""

from __future__ import annotations

import io
import json
import logging
import os
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest import mock
from urllib.parse import parse_qs, urlparse

import mealie_sync as ms


# ---------------------------------------------------------------------------
# In-Process Mock Mealie API (Stdlib only)
# ---------------------------------------------------------------------------

class MockMealieState:
    def __init__(self, today: date):
        self.token = "secret-test-token"
        self.detail_fetches: List[str] = []
        self.recipes: Dict[str, Dict[str, Any]] = {
            "chicken-curry": {
                "id": "rec-1",
                "slug": "chicken-curry",
                "name": "Chicken Curry with Rice",
                "description": "Creamy chicken curry\nPerfect for weeknights.",
                "image": "abc.webp",
                "prepTime": "10 minutes",
                "cookTime": "15 minutes",
                "totalTime": "PT25M",
                "recipeServings": 4,
                "rating": 5,
                "lastMade": (today - timedelta(days=20)).isoformat() + "T18:00:00Z",
                "dateUpdated": "2026-12-01T10:00:00Z",
                "orgURL": "https://example.com/chicken-curry",
                "recipeCategory": [{"id": "c1", "name": "Dinner"}, {"id": "c2", "name": "Asian"}],
                "tags": [{"id": "t1", "name": "Weeknight"}],
                "tools": [{"id": "tl1", "name": "Wok"}],
                "nutrition": {
                    "calories": "420 kcal",
                    "proteinContent": "34 g",
                    "carbohydrateContent": "45 g",
                    "fatContent": "11 g",
                },
                "recipeIngredient": [
                    {"title": "Base", "quantity": 500, "unit": {"abbreviation": "g", "name": "gram"}, "food": {"name": "chicken breast"}, "note": "diced", "display": "500 g chicken breast, diced"},
                    {"title": "Base", "quantity": 2, "unit": {"name": "cloves"}, "food": {"name": "garlic"}, "display": "2 cloves garlic"},
                    {"title": "Sauce", "quantity": 200, "unit": {"abbreviation": "ml"}, "food": {"name": "coconut milk"}, "display": "200 ml coconut milk"},
                    {"title": "Sauce", "quantity": 1, "unit": {"name": "pinch"}, "food": {"name": "salt"}, "display": "1 pinch salt"},
                ],
                "recipeInstructions": [
                    {"id": "s1", "title": "Prep", "summary": "Dice", "text": "Cut the chicken into bite-sized cubes."},
                    {"id": "s2", "title": "Cook", "summary": "Saute", "text": "Brown the chicken with garlic and stir in coconut milk."},
                ],
                "notes": [
                    {"title": "Serving Tip", "text": "Serve with fresh cilantro and warm naan."},
                ],
            },
            "thai-chicken-soup": {
                "id": "rec-2",
                "slug": "thai-chicken-soup",
                "name": "Thai Chicken Coconut Soup",
                "description": "Fragrant soup with chicken and coconut milk.",
                "image": None,
                "prepTime": "15 min",
                "cookTime": "15 min",
                "totalTime": "30 minutes",
                "recipeServings": 4,
                "rating": 4,
                "lastMade": None,
                "dateUpdated": "2026-12-02T10:00:00Z",
                "orgURL": "",
                "recipeCategory": [{"id": "c1", "name": "Dinner"}, {"id": "c2", "name": "Asian"}],
                "tags": [{"id": "t1", "name": "Weeknight"}, {"id": "t2", "name": "Soup"}],
                "tools": [{"id": "tl2", "name": "Soup Pot"}],
                "nutrition": {"calories": "310 kcal", "proteinContent": "26 g"},
                "recipeIngredient": [
                    {"quantity": 400, "unit": {"abbreviation": "g"}, "food": {"name": "chicken breast"}, "display": "400 g chicken breast"},
                    {"quantity": 400, "unit": {"abbreviation": "ml"}, "food": {"name": "coconut milk"}, "display": "400 ml coconut milk"},
                    {"quantity": 2, "unit": {"name": "cloves"}, "food": {"name": "garlic"}, "display": "2 cloves garlic"},
                ],
                "recipeInstructions": [
                    {"id": "s1", "title": "", "text": "Simmer broth and coconut milk with chicken."},
                ],
                "notes": [],
            },
            "apple-pie": {
                "id": "rec-3",
                "slug": "apple-pie",
                "name": "Grandma's Apple Pie",
                "description": "Classic homemade apple pie.",
                "image": None,
                "prepTime": "35 min",
                "cookTime": "1 hour",
                "totalTime": None,
                "recipeServings": 10,
                "rating": 5,
                "lastMade": (today - timedelta(days=60)).isoformat(),
                "dateUpdated": "2026-12-03T10:00:00Z",
                "recipeCategory": [{"id": "c3", "name": "Baking"}],
                "tags": [{"id": "t3", "name": "Weekend"}],
                "tools": [{"id": "tl3", "name": "Springform Pan"}],
                "nutrition": {"calories": "390 kcal", "proteinContent": "5 g"},
                "recipeIngredient": [
                    {"quantity": 6, "food": {"name": "apples"}, "display": "6 apples"},
                    {"quantity": 2, "unit": {"name": "tsp"}, "food": {"name": "cinnamon"}, "display": "2 tsp cinnamon"},
                    {"quantity": 1, "unit": {"name": "pinch"}, "food": {"name": "salt"}, "display": "1 pinch salt"},
                ],
                "recipeInstructions": [
                    {"id": "s1", "title": "", "text": "Prepare the pastry dough and bake 60 minutes at 175°C."},
                ],
                "notes": [],
            },
        }
        self.mealplans: List[Dict[str, Any]] = [
            {
                "id": 10,
                "date": today.isoformat(),
                "entryType": "dinner",
                "recipeId": "rec-1",
                "recipe": {"id": "rec-1", "slug": "chicken-curry", "name": "Chicken Curry with Rice"},
                "title": "",
                "text": "Cook extra rice",
            },
            {
                "id": 11,
                "date": (today + timedelta(days=2)).isoformat(),
                "entryType": "dinner",
                "recipeId": "rec-2",
                "recipe": {"id": "rec-2", "slug": "thai-chicken-soup", "name": "Thai Chicken Coconut Soup"},
                "title": "",
                "text": "",
            },
        ]
        self.shopping_lists: Dict[str, Dict[str, Any]] = {
            "shop-1": {
                "id": "shop-1",
                "name": "Weekly Groceries",
                "listItems": [
                    {
                        "id": "i1",
                        "position": 1,
                        "checked": False,
                        "display": "500 g chicken breast",
                        "label": {"id": "l1", "name": "Meat & Fish"},
                        "recipeReferences": [{"recipeId": "rec-1"}],
                    },
                    {
                        "id": "i2",
                        "position": 2,
                        "checked": False,
                        "display": "400 ml coconut milk",
                        "label": {"id": "l2", "name": "World Foods"},
                        "recipeReferences": [{"recipeId": "rec-1"}, {"recipeId": "rec-2"}],
                    },
                    {
                        "id": "i3",
                        "position": 3,
                        "checked": True,
                        "display": "2 cloves garlic",
                        "label": {"id": "l3", "name": "Produce"},
                        "recipeReferences": [],
                    },
                ],
            }
        }
        self.cookbooks: List[Dict[str, Any]] = [
            {
                "id": "cb-1",
                "name": "Quick Asian Dinners",
                "description": "Favorite Asian dishes for busy weeknights.",
                "categories": [{"id": "c2", "name": "Asian"}],
                "tags": [],
                "tools": [],
                "requireAllCategories": False,
                "requireAllTags": False,
            }
        ]
        self.fake_webp = b"RIFF\x18\x00\x00\x00WEBPVP8 fakeimagebytes"


class FakeHTTPResponse:
    def __init__(self, body: bytes, status: int = 200):
        self._body = body
        self.status = status

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "FakeHTTPResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


def make_mock_urlopen(state: MockMealieState):
    def fake_urlopen(req: urllib.request.Request, timeout: float = 15, context: Any = None):
        auth = req.get_header("Authorization") or ""
        parsed = urlparse(req.full_url)
        path = parsed.path
        qs = parse_qs(parsed.query)

        def json_resp(payload: Any) -> FakeHTTPResponse:
            return FakeHTTPResponse(json.dumps(payload).encode("utf-8"), status=200)

        def http_err(code: int, payload: Any) -> None:
            raise urllib.error.HTTPError(
                req.full_url,
                code,
                str(payload),
                hdrs={},
                fp=io.BytesIO(json.dumps(payload).encode("utf-8")),
            )

        if auth != f"Bearer {state.token}":
            http_err(401, {"detail": "Unauthorized"})

        if path == "/api/app/about":
            return json_resp({"version": "v2.5.0", "production": True})

        if path == "/api/recipes":
            # Simulate pagination (2 per page) to exercise pagination logic
            all_items = [
                {
                    "id": r["id"],
                    "slug": r["slug"],
                    "name": r["name"],
                    "dateUpdated": r["dateUpdated"],
                }
                for r in state.recipes.values()
            ]
            page = int(qs.get("page", ["1"])[0])
            per_page = 2
            total_pages = max(1, (len(all_items) + per_page - 1) // per_page)
            start = (page - 1) * per_page
            return json_resp(
                {
                    "page": page,
                    "perPage": per_page,
                    "total": len(all_items),
                    "total_pages": total_pages,
                    "items": all_items[start : start + per_page],
                }
            )

        if path.startswith("/api/recipes/"):
            slug = path.split("/api/recipes/", 1)[1]
            if slug in state.recipes:
                state.detail_fetches.append(slug)
                return json_resp(state.recipes[slug])
            http_err(404, {"detail": "Not found"})

        if path.startswith("/api/media/recipes/") and path.endswith("/min-original.webp"):
            return FakeHTTPResponse(state.fake_webp, status=200)

        if path == "/api/households/mealplans":
            return json_resp({"page": 1, "total_pages": 1, "items": state.mealplans})

        if path == "/api/households/shopping/lists":
            summaries = [{"id": v["id"], "name": v["name"]} for v in state.shopping_lists.values()]
            return json_resp({"page": 1, "total_pages": 1, "items": summaries})

        if path.startswith("/api/households/shopping/lists/"):
            lid = path.split("/api/households/shopping/lists/", 1)[1]
            if lid in state.shopping_lists:
                return json_resp(state.shopping_lists[lid])
            http_err(404, {"detail": "Not found"})

        if path == "/api/households/cookbooks":
            return json_resp({"page": 1, "total_pages": 1, "items": state.cookbooks})

        http_err(404, {"detail": f"Unknown path: {path}"})

    return fake_urlopen


class FakeContext:
    """Mimics NoteDiscovery's PluginContext including write_note/read_note hooks."""

    def __init__(self, notes_dir: Path, config: Optional[Dict[str, Any]] = None):
        self.notes_dir = notes_dir
        self.config = config or {}
        self.logger = logging.getLogger("test.mealie_sync")
        self.write_note_calls: List[str] = []

    def read_note(self, rel_path: str) -> Optional[str]:
        p = self.notes_dir / rel_path
        return p.read_text(encoding="utf-8") if p.exists() else None

    def write_note(self, rel_path: str, content: str) -> None:
        p = self.notes_dir / rel_path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        self.write_note_calls.append(rel_path)


# ---------------------------------------------------------------------------
# Unit Tests for Pure Intelligence Helpers
# ---------------------------------------------------------------------------

class HelperTests(unittest.TestCase):
    def test_parse_duration_minutes(self):
        self.assertEqual(ms.parse_duration_minutes("PT30M"), 30)
        self.assertEqual(ms.parse_duration_minutes("PT1H15M"), 75)
        self.assertEqual(ms.parse_duration_minutes("P1DT2H"), 1560)
        self.assertEqual(ms.parse_duration_minutes("45 minutes"), 45)
        self.assertEqual(ms.parse_duration_minutes("1 uur 20 min"), 80)
        self.assertEqual(ms.parse_duration_minutes("1.5 hours"), 90)
        self.assertEqual(ms.parse_duration_minutes("20"), 20)
        self.assertIsNone(ms.parse_duration_minutes(""))
        self.assertIsNone(ms.parse_duration_minutes(None))

    def test_normalize_ingredient_filters_pantry_stopwords(self):
        self.assertIsNone(ms.normalize_ingredient_token({"food": {"name": "salt"}}))
        self.assertIsNone(ms.normalize_ingredient_token({"food": {"name": "Olive Oil"}}))
        self.assertIsNone(ms.normalize_ingredient_token({"food": {"name": "zout"}}))
        self.assertEqual(ms.normalize_ingredient_token({"food": {"name": "Chicken Breast"}}), "chicken breast")
        self.assertEqual(
            ms.normalize_ingredient_token({"note": "400 g red bell pepper, sliced"}),
            "red bell pepper",
        )

    def test_user_notes_preservation(self):
        md = (
            "# Recipe\n\n---\n\n"
            f"{ms.USER_NOTES_START}\n"
            "## Personal Notes\n\n"
            "A splash of lime juice at the end elevates this!\n"
            f"{ms.USER_NOTES_END}\n"
        )
        block = ms.extract_user_notes_block(md)
        self.assertIsNotNone(block)
        self.assertIn("splash of lime juice", block)

    def test_yaml_frontmatter_escaping(self):
        fm = ms.render_frontmatter({
            "title": "Grandma's Pie: Special #1",
            "tags": ["mealie", "mealie/quick"],
            "rating": 5,
            "empty": "",
        })
        self.assertIn('title: "Grandma\'s Pie: Special #1"', fm)
        self.assertIn("  - mealie/quick", fm)
        self.assertNotIn("empty:", fm)


# ---------------------------------------------------------------------------
# Full Integration Tests Against Mock Mealie API
# ---------------------------------------------------------------------------

class MealieSyncIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.today = date(2026, 12, 26)
        self.state = MockMealieState(self.today)
        self.base_url = "http://mealie.local:9000"
        self.patcher = mock.patch("urllib.request.urlopen", side_effect=make_mock_urlopen(self.state))
        self.patcher.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.notes_dir = Path(self.tmp.name)

    def tearDown(self):
        self.patcher.stop()
        self.tmp.cleanup()

    def _make_engine(self, **cfg_overrides):
        ctx_cfg = {
            "plugins": {
                "mealie_sync": {
                    "url": self.base_url,
                    "api_token": self.state.token,
                    "sync_interval_minutes": 0,
                    "sync_on_startup": False,
                    **cfg_overrides,
                }
            }
        }
        ctx = FakeContext(self.notes_dir, config=ctx_cfg)
        cfg = ms.MealieSyncConfig.load(ctx.config)
        client = ms.MealieClient(cfg, ctx.logger)
        vault = ms.VaultAdapter(ctx, self.notes_dir, ctx.logger)
        return ms.MealieSyncEngine(cfg, client, vault, ctx.logger), ctx

    def test_full_intelligent_sync_and_incremental_behavior(self):
        engine, ctx = self._make_engine()
        stats1 = engine.sync(today=self.today)

        self.assertEqual(stats1.errors, [])
        self.assertEqual(stats1.recipes_total, 3)
        self.assertEqual(stats1.recipes_fetched, 3)
        self.assertEqual(stats1.recipes_written, 3)
        self.assertEqual(stats1.images_downloaded, 1)
        self.assertEqual(stats1.mealplans_synced, 2)
        self.assertEqual(stats1.shopping_lists_synced, 1)
        self.assertEqual(stats1.cookbooks_synced, 1)
        # Verify ctx.write_note hook was respected
        self.assertGreater(len(ctx.write_note_calls), 5)

        # 1. Verify Recipe Note Intelligence (smart tags, checkboxes, image, related wikilinks)
        curry_path = self.notes_dir / "Mealie/Recipes/Chicken Curry with Rice.md"
        self.assertTrue(curry_path.exists())
        curry_md = curry_path.read_text(encoding="utf-8")
        self.assertIn("mealie/quick", curry_md)
        self.assertIn("mealie/favorite", curry_md)
        self.assertIn("mealie/high-protein", curry_md)
        self.assertIn("mealie/light", curry_md)
        self.assertIn("![Chicken Curry with Rice](images/chicken-curry.webp)", curry_md)
        self.assertTrue((self.notes_dir / "Mealie/Recipes/images/chicken-curry.webp").exists())
        self.assertIn("- [ ] 500 g chicken breast, diced", curry_md)
        self.assertIn("### Base", curry_md)
        self.assertIn("### Sauce", curry_md)
        # Culinary similarity should link Chicken Curry <-> Thai Chicken Soup (and NOT Apple Pie, despite shared salt!)
        self.assertIn("[[Thai Chicken Coconut Soup]]", curry_md)
        self.assertNotIn("[[Grandma's Apple Pie]]", curry_md)

        # Apple Pie has prep 35m + cook 60m = 95m -> smart tag 'elaborate'
        pie_md = (self.notes_dir / "Mealie/Recipes/Grandma's Apple Pie.md").read_text(encoding="utf-8")
        self.assertIn("mealie/elaborate", pie_md)
        self.assertIn("total_time_minutes: 95", pie_md)

        # 2. Verify Dashboard with Mermaid chart, today's menu, quick, favorites, inspiration
        dash_md = (self.notes_dir / "Mealie/00 - Mealie Dashboard.md").read_text(encoding="utf-8")
        self.assertIn("# Mealie Knowledge Dashboard", dash_md)
        self.assertIn("```mermaid", dash_md)
        self.assertIn("[[Chicken Curry with Rice]]", dash_md)
        self.assertIn("never made", dash_md)

        # 3. Verify Mealplan notes
        today_week_md = (self.notes_dir / "Mealie/Mealplans/Today & This Week.md").read_text(encoding="utf-8")
        self.assertIn("[[Chicken Curry with Rice]]", today_week_md)
        self.assertIn("Cook extra rice", today_week_md)
        self.assertIn("[[Thai Chicken Coconut Soup]]", today_week_md)

        # 4. Verify Shopping list grouped by label + recipe backlinks + checked split
        shop_md = (self.notes_dir / "Mealie/Shopping Lists/Weekly Groceries.md").read_text(encoding="utf-8")
        self.assertIn("### Meat & Fish", shop_md)
        self.assertIn("### World Foods", shop_md)
        self.assertIn("[[Chicken Curry with Rice]]", shop_md)
        self.assertIn("- [x] 2 cloves garlic", shop_md)

        # 5. Verify Indexes (Categories, Ingredients, Cookbooks)
        ing_md = (self.notes_dir / "Mealie/Indexes/Ingredients Index.md").read_text(encoding="utf-8")
        self.assertIn("**Chicken breast** (2):", ing_md)
        self.assertNotIn("**Salt**", ing_md)

        cb_md = (self.notes_dir / "Mealie/Indexes/Cookbooks.md").read_text(encoding="utf-8")
        self.assertIn("## Quick Asian Dinners (2)", cb_md)
        self.assertIn("[[Chicken Curry with Rice]]", cb_md)
        self.assertIn("[[Thai Chicken Coconut Soup]]", cb_md)

        # 6. Incremental second sync should fetch ZERO recipe details
        self.state.detail_fetches.clear()
        stats2 = engine.sync(today=self.today)
        self.assertEqual(stats2.recipes_fetched, 0)
        self.assertEqual(stats2.recipes_written, 0)
        self.assertEqual(self.state.detail_fetches, [])

    def test_user_notes_preserved_across_update_and_rename_and_archive(self):
        engine, _ = self._make_engine()
        engine.sync(today=self.today)

        # User adds personal notes to Chicken Curry
        curry_path = self.notes_dir / "Mealie/Recipes/Chicken Curry with Rice.md"
        original = curry_path.read_text(encoding="utf-8")
        edited = original.replace(
            ms.USER_NOTES_END,
            "My secret tip: add half a diced mango!\n" + ms.USER_NOTES_END,
        )
        curry_path.write_text(edited, encoding="utf-8")

        # Rename & update Chicken Curry in Mealie, and delete Apple Pie in Mealie
        self.state.recipes["chicken-curry"]["name"] = "Best Chicken Curry Ever"
        self.state.recipes["chicken-curry"]["dateUpdated"] = "2026-12-20T12:00:00Z"
        del self.state.recipes["apple-pie"]

        stats = engine.sync(today=self.today)
        self.assertEqual(stats.recipes_archived, 1)

        # Old filename removed, new filename exists WITH preserved personal notes
        self.assertFalse(curry_path.exists())
        renamed_path = self.notes_dir / "Mealie/Recipes/Best Chicken Curry Ever.md"
        self.assertTrue(renamed_path.exists())
        renamed_md = renamed_path.read_text(encoding="utf-8")
        self.assertIn("My secret tip: add half a diced mango!", renamed_md)

        # Deleted recipe safely archived instead of deleted
        self.assertFalse((self.notes_dir / "Mealie/Recipes/Grandma's Apple Pie.md").exists())
        archived_path = self.notes_dir / "Mealie/Archive/Grandma's Apple Pie.md"
        self.assertTrue(archived_path.exists())
        self.assertIn("automatically archived", archived_path.read_text(encoding="utf-8"))

    def test_plugin_lifecycle_and_scheduler(self):
        plugin = ms.Plugin()
        ctx = FakeContext(
            self.notes_dir,
            config={
                "plugins": {
                    "mealie_sync": {
                        "url": self.base_url,
                        "api_token": self.state.token,
                        "sync_on_startup": True,
                        "startup_delay_seconds": 0,
                        "sync_interval_minutes": 60,
                    }
                }
            },
        )
        plugin.setup(ctx)
        # Wait up to 3 seconds for initial background startup sync to complete
        deadline = time.monotonic() + 3.0
        while plugin._last_stats is None and time.monotonic() < deadline:
            time.sleep(0.05)
        plugin.shutdown()

        self.assertIsNotNone(plugin._last_stats)
        self.assertEqual(plugin._last_stats["recipes_total"], 3)
        self.assertTrue((self.notes_dir / "Mealie/00 - Mealie Dashboard.md").exists())

    def test_env_overrides_config_yaml(self):
        old_env = os.environ.get("MEALIE_TARGET_FOLDER")
        try:
            os.environ["MEALIE_TARGET_FOLDER"] = "Kitchen"
            cfg = ms.MealieSyncConfig.load({"plugins": {"mealie_sync": {"target_folder": "Mealie"}}})
            self.assertEqual(cfg.target_folder, "Kitchen")
        finally:
            if old_env is None:
                os.environ.pop("MEALIE_TARGET_FOLDER", None)
            else:
                os.environ["MEALIE_TARGET_FOLDER"] = old_env

    def test_duplicate_recipe_titles_and_dutch_localization(self):
        self.state.recipes["chicken-curry-2"] = {
            **self.state.recipes["chicken-curry"],
            "id": "rec-4",
            "slug": "chicken-curry-2",
            "name": "Chicken Curry with Rice",
            "image": None,
        }
        engine, _ = self._make_engine(language="nl")
        stats = engine.sync(today=self.today)
        self.assertEqual(stats.errors, [])
        self.assertEqual(stats.recipes_total, 4)
        self.assertTrue((self.notes_dir / "Mealie/Recepten/Chicken Curry with Rice.md").exists())
        self.assertTrue((self.notes_dir / "Mealie/Recepten/Chicken Curry with Rice (chicken-curry-2).md").exists())
        dash_md = (self.notes_dir / "Mealie/00 - Mealie Dashboard.md").read_text(encoding="utf-8")
        self.assertIn("# Mealie Kennisbank Dashboard", dash_md)

    def test_fail_quietly_on_invalid_token(self):
        plugin = ms.Plugin()
        ctx = FakeContext(
            self.notes_dir,
            config={
                "plugins": {
                    "mealie_sync": {
                        "url": self.base_url,
                        "api_token": "wrong-token",
                        "sync_on_startup": False,
                        "sync_interval_minutes": 0,
                    }
                }
            },
        )
        plugin.setup(ctx)
        result = plugin.run_sync()
        self.assertEqual(result["status"], "partial")
        self.assertIn("401", plugin._last_error or "")

    def test_dynamic_importlib_loading_without_sys_modules(self):
        """Regression test: NoteDiscovery loads plugins via spec_from_file_location
        without registering them in sys.modules."""
        import importlib.util

        plugin_file = Path(__file__).resolve().parent / "mealie_sync.py"
        spec = importlib.util.spec_from_file_location("nd_dynamic_mealie_sync", plugin_file)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        # Intentionally DO NOT add to sys.modules (mimics NoteDiscovery's plugin loader)
        spec.loader.exec_module(module)

        plugin = module.Plugin()
        self.assertEqual(plugin.version, "1.0.1")
        self.assertEqual(plugin.author, "Radiotechniman")
        self.assertIn("Gemini", plugin.contributors)
        ctx = FakeContext(
            self.notes_dir,
            config={
                "plugins": {
                    "mealie_sync": {
                        "url": self.base_url,
                        "api_token": self.state.token,
                        "sync_on_startup": False,
                        "sync_interval_minutes": 0,
                    }
                }
            },
        )
        plugin.setup(ctx)
        result = plugin.run_sync()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["stats"]["recipes_total"], 3)


if __name__ == "__main__":
    unittest.main()
