# NoteDiscovery — Mealie Intelligent Sync Plugin

**Version:** `1.0.1` · **Author:** Radiotechniman · **Contributor:** Gemini

A self-contained (single-file, zero-dependency) plugin for **[NoteDiscovery](https://github.com/gamosoft/NoteDiscovery)** that periodically fetches data from **[Mealie](https://mealie.io/)** and transforms it into an intelligently linked Markdown knowledge base.

## What makes this sync "intelligent"?

Instead of dumping raw JSON or flat text files, this plugin leverages NoteDiscovery's core features (YAML frontmatter, multi-tag filtering, `[[wikilinks]]`, Graph View, Mermaid diagrams, and MCP):

1. **Enriched Recipe Notes (`Mealie/Recipes/`)**
   - **Smart derived tags** in YAML frontmatter based on cooking time, rating, and nutrition:
     - `mealie/quick` (≤ 30 min), `mealie/elaborate` (≥ 90 min)
     - `mealie/favorite` (rating ≥ 4★)
     - `mealie/high-protein` (≥ 25 g protein)
     - `mealie/light` (≤ 450 kcal)
     - `mealie/untried` (never made yet)
     - plus all your Mealie categories and tags, so you can filter directly in NoteDiscovery (e.g., `mealie/quick` + `mealie/favorite`).
   - **Interactive ingredient checkboxes** (`- [ ]`), cleanly grouped by Mealie ingredient sections.
   - **Numbered instructions**, nutrition table, Mealie recipe notes, and optional locally cached cover images (`.webp`).
2. **Automatic Knowledge Graph Linking (Graph View)**
   - Computes recipe similarity across your entire collection using weighted overlap on core ingredients (ignoring pantry staples like water, salt, pepper, and oil), categories, and tags.
   - Adds a **Related Recipes** section to every recipe with `[[wikilinks]]` and shared attributes — automatically creating culinary clusters in NoteDiscovery's Graph View.
3. **100% Personal Note Preservation**
   - Anything you write in NoteDiscovery inside `<!-- mealie:user-notes:start -->` (**Personal Notes**) is preserved across every sync — even if you rename the recipe in Mealie!
   - Recipes deleted in Mealie are safely moved to `Mealie/Archive/` by default instead of being permanently deleted.
4. **Central Dashboard & Smart Indexes**
   - `Mealie/00 - Mealie Dashboard.md`: live stats, today's menu, quick meals, top favorites, *"Not Made Recently / Inspiration"*, and a **Mermaid pie chart** of recipes by category.
   - `Mealie/Indexes/Categories.md`: all categories with recipe counts and average cooking times.
   - `Mealie/Indexes/Ingredients Index.md`: reverse ingredient index (*"What can I cook with what's already in my fridge?"*).
   - `Mealie/Indexes/Cookbooks.md`: links your Mealie Cookbooks to matching recipe notes.
5. **Meal Plans & Shopping Lists**
   - `Mealie/Mealplans/Today & This Week.md` + weekly notes (`Mealplan YYYY-Www.md`) with `[[wikilinks]]` to recipes and estimated daily cooking time.
   - `Mealie/Shopping Lists/<List>.md`: grouped by supermarket label, split into *To Buy* and *Checked Off*, with `[[wikilinks]]` back to the recipes that requested each item.
6. **Incremental Periodic Sync**
   - Runs in the background in a daemon thread (default: every 30 minutes).
   - Only fetches full details for recipes that changed in Mealie (`dateUpdated`), while automatically updating related-recipe links whenever new recipes are added.

---

## Vault Folder Structure

```text
Mealie/
├── 00 - Mealie Dashboard.md
├── Recipes/
│   ├── images/
│   │   └── chicken-curry.webp
│   ├── Chicken Curry with Rice.md
│   └── ...
├── Mealplans/
│   ├── Today & This Week.md
│   └── Mealplan 2026-W52.md
├── Shopping Lists/
│   └── Weekly Groceries.md
├── Indexes/
│   ├── Categories.md
│   ├── Ingredients Index.md
│   └── Cookbooks.md
└── Archive/
```

---

## Installation

### Step 1 — Create a Mealie API Token
1. Open Mealie and go to **User Profile → API Tokens** (`/user/profile/api-tokens`).
2. Generate a new token (e.g., `NoteDiscovery Sync`) and copy it.

### Step 2 — Install the Plugin
Copy `mealie_sync.py` into the `plugins/` directory of your NoteDiscovery instance (no extra `pip` packages required!).

### Step 3 — Configure

You can configure the plugin via **environment variables** (recommended for Docker) or via `config.yaml` (see `config.example.yaml`). Environment variables always take precedence.

#### Example `docker-compose.yml`

```yaml
services:
  notediscovery:
    image: ghcr.io/gamosoft/notediscovery:latest
    ports:
      - "8000:8000"
    environment:
      - MEALIE_URL=http://mealie:9000
      - MEALIE_API_TOKEN=your-mealie-api-token
      - MEALIE_SYNC_INTERVAL_MINUTES=30
      - MEALIE_LANGUAGE=en
    volumes:
      - ./data:/app/data
      - ./config.yaml:/app/config.yaml
      - ./plugins:/app/plugins
```

Then restart NoteDiscovery:

```bash
docker compose restart notediscovery
```

---

## Configuration Reference

| Environment Variable | `config.yaml` Key | Default | Description |
| :--- | :--- | :--- | :--- |
| `MEALIE_URL` | `url` | *(required)* | Base URL of Mealie, e.g. `http://mealie:9000` |
| `MEALIE_API_TOKEN` | `api_token` | *(required)* | Mealie API Bearer token |
| `MEALIE_SYNC_INTERVAL_MINUTES` | `sync_interval_minutes` | `30` | Sync interval in minutes (`0` = manual only) |
| `MEALIE_SYNC_ON_STARTUP` | `sync_on_startup` | `true` | Run an initial sync right after startup |
| `MEALIE_STARTUP_DELAY_SECONDS` | `startup_delay_seconds` | `5` | Delay after boot before first sync runs |
| `MEALIE_TARGET_FOLDER` | `target_folder` | `Mealie` | Target folder inside your NoteDiscovery vault |
| `MEALIE_SYNC_RECIPES` | `sync_recipes` | `true` | Sync recipes |
| `MEALIE_SYNC_MEALPLANS` | `sync_mealplans` | `true` | Sync meal plans |
| `MEALIE_SYNC_SHOPPING_LISTS` | `sync_shopping_lists` | `true` | Sync shopping lists |
| `MEALIE_SYNC_COOKBOOKS` | `sync_cookbooks` | `true` | Sync cookbooks |
| `MEALIE_DOWNLOAD_IMAGES` | `download_images` | `true` | Cache recipe cover images locally (`.webp`) |
| `MEALIE_MEALPLAN_DAYS_PAST` | `mealplan_days_past` | `7` | Number of past days to include in meal plans |
| `MEALIE_MEALPLAN_DAYS_AHEAD` | `mealplan_days_ahead` | `14` | Number of upcoming days to include in meal plans |
| `MEALIE_ARCHIVE_DELETED` | `archive_deleted` | `true` | Move deleted Mealie recipes to `Archive/` instead of deleting |
| `MEALIE_TAG_PREFIX` | `tag_prefix` | `mealie` | Prefix for all generated frontmatter tags |
| `MEALIE_QUICK_RECIPE_MINUTES` | `quick_recipe_minutes` | `30` | Threshold in minutes for the `quick` smart tag |
| `MEALIE_RELATED_RECIPES_COUNT` | `related_recipes_count` | `4` | Max number of related recipes linked per note |
| `MEALIE_LANGUAGE` | `language` | `en` | Language for generated headings & folders (`en` or `nl`) |
| `MEALIE_VERIFY_SSL` | `verify_ssl` | `true` | Set to `false` for self-signed HTTPS certificates |
| `MEALIE_REQUEST_TIMEOUT` | `request_timeout` | `15` | HTTP request timeout in seconds |

---

## REST API Endpoints

The plugin automatically mounts endpoints under `/api/plugins/mealie_sync/`:

- **Check sync status:**
  ```bash
  curl http://localhost:8000/api/plugins/mealie_sync/status
  ```
- **Trigger an immediate sync** (pass `?force=true` to rebuild all notes):
  ```bash
  curl -X POST http://localhost:8000/api/plugins/mealie_sync/sync
  curl -X POST "http://localhost:8000/api/plugins/mealie_sync/sync?force=true"
  ```
- **Check connectivity to Mealie:**
  ```bash
  curl http://localhost:8000/api/plugins/mealie_sync/health
  ```

---

## Running Tests

```bash
python3 -m unittest -v test_mealie_sync.py
```

---

## Credits

- **Author:** Radiotechniman
- **Contributor:** Gemini
