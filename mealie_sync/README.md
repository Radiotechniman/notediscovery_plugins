# NoteDiscovery — Mealie Intelligent Sync Plugin

Een zelfstandige (single-file, zero-dependency) plugin voor **[NoteDiscovery](https://github.com/gamosoft/NoteDiscovery)** die periodiek data uit **[Mealie](https://mealie.io/)** ophaalt en omzet naar een slim gekoppelde Markdown-kennisbank.

## Wat maakt deze sync "intelligent"?

In plaats van ruwe JSON of losse tekstbestanden te dumpen, benut de plugin alle sterke punten van NoteDiscovery (YAML frontmatter, multi-tag filtering, `[[wikilinks]]`, Graph View, Mermaid en MCP):

1. **Verrijkte receptnotities (`Mealie/Recepten/`)**
   - **Slimme automatische tags** in YAML frontmatter op basis van tijd, beoordeling en voedingswaarden:
     - `mealie/snel` (≤ 30 min), `mealie/uitgebreid` (≥ 90 min)
     - `mealie/favoriet` (beoordeling ≥ 4★)
     - `mealie/hoog-eiwit` (≥ 25 g eiwit)
     - `mealie/licht` (≤ 450 kcal)
     - `mealie/nieuw` (nog nooit gemaakt)
     - plus al je Mealie-categorieën en -tags, zodat je in NoteDiscovery direct kunt filteren (bijv. `mealie/snel` + `mealie/favoriet`).
   - **Afvinkbare ingrediënten** (`- [ ]`), netjes gegroepeerd per sectie uit Mealie.
   - **Genummerde bereidingsstappen**, voedingswaardentabel, Mealie-notities en optionele lokale receptfoto's (`.webp`).
2. **Automatische kenniskoppeling (Graph View)**
   - Berekent per recept de overeenkomst met alle andere recepten (gewogen overlap op hoofdingrediënten, categorieën en tags, waarbij basisproducten zoals water, zout, peper en olie worden uitgefilterd).
   - Voegt per recept een sectie **Gerelateerde recepten** met `[[wikilinks]]` en de gedeelde kenmerken toe — dit vormt automatisch culinaire clusters in de Graph View.
3. **100% behoud van je eigen notities**
   - Alles wat je in NoteDiscovery schrijft onder `<!-- mealie:user-notes:start -->` (**Eigen notities**) blijft behouden bij iedere volgende sync — zelfs als je het recept in Mealie hernoemt!
   - Recepten die je in Mealie verwijdert worden standaard veilig verplaatst naar `Mealie/Archief/` in plaats van gewist.
4. **Centraal Dashboard & Overzichten**
   - `Mealie/00 - Mealie Dashboard.md`: live statistieken, menu van vandaag, snelle recepten, topfavorieten, *"Lang niet gemaakt / Inspiratie"*, en een **Mermaid-taartdiagram** van je categorieën.
   - `Mealie/Overzichten/Categorieën.md`: alle categorieën met aantallen en gemiddelde bereidingstijd.
   - `Mealie/Overzichten/Ingrediënten Index.md`: omgekeerde index (*"Wat kan ik maken met kipfilet of kokosmelk?"*).
   - `Mealie/Overzichten/Kookboeken.md`: koppeling van je Mealie Cookbooks aan je receptnotities.
5. **Weekmenu's & Boodschappenlijsten**
   - `Mealie/Weekmenu/Vandaag & Deze Week.md` + wekelijkse notities (`Weekmenu YYYY-Www.md`) met `[[wikilinks]]` naar recepten en geschatte dagelijkse kooktijd.
   - `Mealie/Boodschappen/<Lijst>.md`: gegroepeerd op supermarkt-label, gesplitst in *Nog te halen* en *Afgevinkt*, met `[[wikilinks]]` terug naar de bijbehorende recepten.
6. **Incrementele periodieke sync**
   - Draait op de achtergrond in een daemon-thread (standaard elke 30 minuten).
   - Haalt alleen recepten opnieuw op die in Mealie daadwerkelijk zijn gewijzigd (`dateUpdated`), en heropent/herbouwt automatisch de relatie-links zodra nieuwe recepten worden toegevoegd.

---

## Mapstructuur in je NoteDiscovery Vault

```text
Mealie/
├── 00 - Mealie Dashboard.md
├── Recepten/
│   ├── images/
│   │   └── kip-kerrie.webp
│   ├── Kip Kerrie met Rijst.md
│   └── ...
├── Weekmenu/
│   ├── Vandaag & Deze Week.md
│   └── Weekmenu 2026-W52.md
├── Boodschappen/
│   └── Weekboodschappen.md
├── Overzichten/
│   ├── Categorieën.md
│   ├── Ingrediënten Index.md
│   └── Kookboeken.md
└── Archief/
```

---

## Installatie

### Stap 1 — Mealie API-token aanmaken
1. Open Mealie en ga naar **Gebruikersprofiel → API Tokens** (`/user/profile/api-tokens`).
2. Maak een nieuw token aan (bijv. `NoteDiscovery Sync`) en kopieer het.

### Stap 2 — Plugin plaatsen
Kopieer `mealie_sync.py` naar de `plugins/` map van je NoteDiscovery-installatie (geen extra `pip`-packages nodig!).

### Stap 3 — Configureren

Je kunt de instellingen opgeven via **omgevingsvariabelen** (aanbevolen voor Docker) of via `config.yaml` (zie `config.example.yaml`). Omgevingsvariabelen hebben altijd voorrang.

#### Voorbeeld voor `docker-compose.yml`

```yaml
services:
  notediscovery:
    image: ghcr.io/gamosoft/notediscovery:latest
    ports:
      - "8000:8000"
    environment:
      - MEALIE_URL=http://mealie:9000
      - MEALIE_API_TOKEN=jouw-mealie-api-token
      - MEALIE_SYNC_INTERVAL_MINUTES=30
      - MEALIE_LANGUAGE=nl
    volumes:
      - ./data:/app/data
      - ./config.yaml:/app/config.yaml
      - ./plugins:/app/plugins
```

Herstart daarna NoteDiscovery:

```bash
docker compose restart notediscovery
```

---

## Alle configuratie-opties

| Omgevingsvariabele | `config.yaml` sleutel | Standaard | Omschrijving |
| :--- | :--- | :--- | :--- |
| `MEALIE_URL` | `url` | *(verplicht)* | Basis-URL van Mealie, bijv. `http://mealie:9000` |
| `MEALIE_API_TOKEN` | `api_token` | *(verplicht)* | Mealie API Bearer token |
| `MEALIE_SYNC_INTERVAL_MINUTES` | `sync_interval_minutes` | `30` | Synchronisatie-interval in minuten (`0` = alleen handmatig) |
| `MEALIE_SYNC_ON_STARTUP` | `sync_on_startup` | `true` | Direct synchroniseren na opstarten |
| `MEALIE_STARTUP_DELAY_SECONDS` | `startup_delay_seconds` | `5` | Wachttijd na boot voordat eerste sync start |
| `MEALIE_TARGET_FOLDER` | `target_folder` | `Mealie` | Doelmap in je NoteDiscovery vault |
| `MEALIE_SYNC_RECIPES` | `sync_recipes` | `true` | Recepten synchroniseren |
| `MEALIE_SYNC_MEALPLANS` | `sync_mealplans` | `true` | Weekmenu's synchroniseren |
| `MEALIE_SYNC_SHOPPING_LISTS` | `sync_shopping_lists` | `true` | Boodschappenlijsten synchroniseren |
| `MEALIE_SYNC_COOKBOOKS` | `sync_cookbooks` | `true` | Kookboeken synchroniseren |
| `MEALIE_DOWNLOAD_IMAGES` | `download_images` | `true` | Receptfoto's lokaal opslaan (`.webp`) |
| `MEALIE_MEALPLAN_DAYS_PAST` | `mealplan_days_past` | `7` | Aantal dagen terug voor weekmenu |
| `MEALIE_MEALPLAN_DAYS_AHEAD` | `mealplan_days_ahead` | `14` | Aantal dagen vooruit voor weekmenu |
| `MEALIE_ARCHIVE_DELETED` | `archive_deleted` | `true` | Verwijderde recepten naar `Archief/` verplaatsen |
| `MEALIE_TAG_PREFIX` | `tag_prefix` | `mealie` | Prefix voor alle gegenereerde tags |
| `MEALIE_QUICK_RECIPE_MINUTES` | `quick_recipe_minutes` | `30` | Grens in minuten voor tag `snel` |
| `MEALIE_RELATED_RECIPES_COUNT` | `related_recipes_count` | `4` | Aantal gerelateerde recepten per recept |
| `MEALIE_LANGUAGE` | `language` | `nl` | Taal voor kopjes/dagen (`nl` of `en`) |
| `MEALIE_VERIFY_SSL` | `verify_ssl` | `true` | Zet op `false` voor self-signed certificaten |
| `MEALIE_REQUEST_TIMEOUT` | `request_timeout` | `15` | HTTP-timeout in seconden |

---

## REST API Endpoints

De plugin registreert automatisch endpoints onder `/api/plugins/mealie_sync/`:

- **Status bekijken:**
  ```bash
  curl http://localhost:8000/api/plugins/mealie_sync/status
  ```
- **Direct handmatig synchroniseren** (gebruik `?force=true` om alle notities opnieuw op te bouwen):
  ```bash
  curl -X POST http://localhost:8000/api/plugins/mealie_sync/sync
  curl -X POST "http://localhost:8000/api/plugins/mealie_sync/sync?force=true"
  ```
- **Verbinding met Mealie testen:**
  ```bash
  curl http://localhost:8000/api/plugins/mealie_sync/health
  ```

---

## Tests draaien

```bash
python3 -m unittest -v test_mealie_sync.py
```
