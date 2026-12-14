# PodBrief

Generate personalized daily news podcasts from RSS feeds, scored and written by a local LLM, converted to audio with Kokoro TTS, and optionally uploaded to Spotify.

Each user gets their own episode with their own topic mix, schedule, and preferences. Stories are fetched from 200+ configurable sources, deduplicated across 7 layers, scored for relevance with JSON Schema enforcement, and assembled into a natural-sounding script organized by topic chapters with adaptive length based on user interest.

## Features

- **Multi-user**: Each user gets independent topic weights, tier ordering, schedules, and preference learning
- **Self-service UI**: Manage topics, sources, schedules, entities, and preferences through the web interface
- **Local LLM**: Runs entirely on your hardware with llama.cpp and any GGUF model (or use cloud APIs)
- **Entity hierarchy**: Growing entity registry with parent-child relationships, home topic mapping, watchlist, and LLM-assisted discovery (starts with ~100 built-in aliases, grows automatically)
- **Subject concepts**: Broad topics like "AI safety" and "gene therapy" bridge across entities for better preference learning and dedup
- **Adaptive episode length**: Chapter word targets scale with user interest, story quality, and desired depth per topic
- **Smart dedup**: 7-layer deduplication including URL, same-topic text, LLM scorer, affinity-based cross-topic, cross-chapter, same-day exclusion, and freshness
- **Preference learning**: Four dimensions (source, topic, entity, concept) with explicit ratings, implicit episode-selection signals, parent propagation, and time decay
- **Content filtering**: Filters product reviews, stock picks, podcast promos, personnel news, self-help, gear guides, and advice columns
- **Multiple source types**: RSS, Hacker News, web scraping (for sites without feeds), location-based Google News
- **Authenticated feeds**: Support for Basic, Bearer, Cookie, Header, and Query Parameter auth for paid/private sources
- **TTS**: Kokoro text-to-speech with TTS-aware post-processing (domain stripping, file extension handling, measurement formatting)
- **Spotify upload**: Automatic upload with chapters via save-to-spotify CLI, with retry on transient errors
- **Local RSS feed**: Listen without Spotify at `/feed/<user_id>.xml`
- **Location-aware**: Auto-detects location for weather forecasts, local news, and timezone
- **Weekend backfill**: When fewer stories are available (weekends), backfills with top unused stories from the previous day
- **Mobile responsive**: Works on phones and tablets

## Setup

### Prerequisites

- Docker and Docker Compose
- 20-24 GB RAM for the default LLM model (or 8 GB for the smaller 12B model)
- 6+ CPU cores recommended
- ~16 GB disk for the LLM model file, plus storage for audio episodes

### Step 1: Clone and configure

```bash
git clone https://github.com/daubman/podbrief.git
cd podbrief

cp .env.example .env
# Edit .env - at minimum, change FLASK_SECRET_KEY to a random string
```

### Step 2: Download an LLM model

```bash
mkdir -p llm-models

# Option A: Gemma 4 26B-A4B QAT MoE (recommended, ~14 GB, ~10 tok/s on CPU)
# Best quality-to-speed ratio. QAT (quantization-aware training) gives Q8 quality
# at Q4 size. MoE means only 3.8B params active per token.
wget -O llm-models/gemma-4-26B-A4B-it-qat-UD-Q4_K_XL.gguf \
  "https://huggingface.co/unsloth/gemma-4-26B-A4B-it-qat-GGUF/resolve/main/gemma-4-26B-A4B-it-qat-UD-Q4_K_XL.gguf"

# Option B: Gemma 4 12B (smaller, ~8 GB, ~4 tok/s on CPU)
# Good for machines with less RAM. Update LLM_MODEL_FILE in .env.
# wget -O llm-models/gemma-4-12B-it-Q6_K.gguf \
#   "https://huggingface.co/google/gemma-4-12B-it-GGUF/resolve/main/gemma-4-12B-it-Q6_K.gguf"
```

### Step 3: Start

```bash
docker compose up -d
# First start takes 2-3 minutes (LLM model loading + pip install)

# Watch the startup
docker compose logs -f
# Wait for: "[Scorer] Pre-filtered X junk stories" or the health check to pass
```

### Step 4: Open the UI

Navigate to `http://localhost:5124` in your browser.

**First-time setup in the UI:**
1. Go to **Settings** and click **Add User** to create your first user
2. Go to **Topics** to enable/disable topics and adjust weights (0x-2x) and set desired chapter lengths
3. Go to **Sources** to review RSS feeds - add, remove, or test-fetch any source
4. Go to **Settings > Schedule** to set your desired episode times
5. Go to **Entities** to review auto-discovered entities, set parent relationships, home topics, and watch key entities
6. Click **Generate** to create your first episode, or wait for the scheduled time

**Entity management (Entities tab):**
- Click the expand arrow on any entity to see its children inline
- Click an entity name to open the detail panel with parent, children, home topic, relationships, aliases, and preferences
- **Watch** an entity (eye toggle) to ensure stories mentioning it always score high (+0.4 boost) - use this for niche interests like specific medical conditions, companies, or topics you never want to miss
- Set **home topic** to prevent the scorer from reclassifying stories about that entity to the wrong topic (e.g., Omada Health earnings stays in Health Tech, not Finance)
- Set **parent** relationships to enable preference propagation (rating an Apple TV story slightly boosts Apple)
- Manage **aliases** so different name variants (e.g., "HeFH", "familial hypercholesterolemia") resolve to the same entity
- The system automatically discovers new entities and parent-child relationships during scoring

### Step 5: Optional - Spotify upload

To auto-upload episodes to Spotify:

1. In the UI, go to **Settings > Spotify**
2. Click **Install CLI** to install the save-to-spotify tool
3. Click **Start Auth** and follow the Spotify authorization flow
4. Once connected, future episodes upload automatically with chapter markers

### Step 6: Optional - External access via Cloudflare Tunnel

```bash
# Copy and edit the tunnel config
cp cloudflare/tunnel.yml.example cloudflare/tunnel.yml
# Edit tunnel.yml with your tunnel UUID and hostname

# Create credentials directory
mkdir -p cloudflare/credentials
# Copy your tunnel credentials JSON here

# Start with tunnel profile
docker compose --profile tunnel up -d
```

Set `REQUIRE_CF_ACCESS=true` in `.env` to reject requests not from local network or Cloudflare Access.

### Step 7: Optional - Local-news geography

The local-news relevance engine uses a near-town ring: town-level stories
(a liquor license, a preschool lottery) only air if they are close to you,
while major stories (a fatal crash) air from the wider region. Configure in
`.env` - see `.env.example` for the four `PODBRIEF_*` variables. Unset, every
town-level story faces the stricter bar, which is safe but may starve your
local chapter. Note the built-in far-town reference data is currently
Massachusetts-shaped; contributions of other regions' town data welcome.

### Step 8: Optional extensions - none required

Everything below is optional and fails open: if unreachable or unconfigured,
the core pipeline is unaffected.

- **Second-machine screen (`M5_BASE_URL`)**: a pre-run quality pass on a
  second machine running llama.cpp (any reasonably fast host). Audits the
  story pool for over-merges, repeats against recent episodes, and misrouted
  local news before script assembly. Designed around a small home-lab
  machine; any OpenAI-compatible endpoint works.
- **DSPy prompt optimization (`DSPY_TASK_LM_BASE_URL`)**: a weekly background
  optimizer that tries to improve pipeline prompts against accumulated
  listener feedback, with strict promotion gates (must beat the trivial
  baseline on a holdout, calibrated noise margins, placeholder servability
  checks). Bearer-auth required on the endpoint. See
  `docs/prompt-optimization.md`.
- **Model learnings**: everything measured about open models as judges,
  ensembles, and decision models lives in `docs/open-model-learnings.md` -
  including why the ensemble can underperform its best member and where
  zero-decode decision models do and do not work.

## How it works

### Pipeline

```
Browser --> Flask UI (port 5124)
              |
              +--> Pipeline
              |      |
              |      +--> Aggregator (RSS fetch, URL dedup, weekend backfill)
              |      +--> Scorer (LLM enrichment, entities, preferences, hierarchy)
              |      +--> Scriptwriter (LLM chapters, adaptive word targets)
              |      +--> TTS (Kokoro audio synthesis, chapter markers)
              |      +--> Uploader (Spotify / local RSS)
              |
              +--> llama.cpp server (port 8080)
```

1. **Fetch**: Pull stories from all enabled RSS feeds, Hacker News, and web scrape sources. On weekends when fewer stories are published, backfill with top unused stories from the previous day.
2. **Score**: LLM extracts entities, summaries, and relevance scores. Detects duplicates and reclassifies misplaced topics. Discovers entity parent-child relationships. Applies user preference boosts.
3. **Filter**: 7-layer dedup (URL, text entity matching, LLM clustering, freshness with cross-day context, cross-chapter, within-chapter, same-day exclusion). Relevance filter removes low-quality stories with user preference awareness.
4. **Script**: LLM writes podcast chapters organized by topic tiers. Chapter length adapts to user interest (topic weight), story quality (relevance score), and desired depth (max minutes per topic).
5. **Audio**: Kokoro TTS converts script to speech. Post-processing strips domains, file extensions, markdown, and other artifacts for clean audio. Chapter markers added.
6. **Upload**: Push to Spotify with chapters and description, or serve via local RSS feed.

### Entity hierarchy

PodBrief maintains a growing entity registry (people, organizations, places, products, concepts) with:

- **Parent-child relationships**: Google -> Google DeepMind, Eli Lilly -> Zepbound/Mounjaro, Senate -> Senate Judiciary Committee
- **Home topic mapping**: OpenAI belongs to AI & Technology, Omada Health belongs to Health Tech - prevents the scorer from reclassifying their earnings stories to Finance
- **Watchlist**: Mark entities as "watched" to ensure you never miss stories about them. Watched entities get a +0.4 preference boost, equivalent to 8 positive ratings. Use this for niche interests like specific medical conditions or companies.
- **Preference propagation**: Rating a story propagates preferences in three ways:
  - **Parent propagation**: Rating "Apple TV" slightly boosts parent "Apple" (50% decay)
  - **Topic-entity bridging**: Rating a health chapter slightly boosts health-related entities, and vice versa
  - **Category propagation**: Rating "longevity_health" gives a tiny boost to sibling topics like "glp1_weight_loss" and "fertility"
- **Entity expansion**: Dedup and freshness checks expand entity sets to include parents, so stories about different Google products share the parent entity
- **LLM discovery**: The scorer automatically discovers new parent-child relationships during normal scoring
- **UI management**: Browse, search, edit parents, set home topics, watch entities, manage aliases and relationships, and view entity trees in the web UI

### Example: Tracking a niche medical interest

A user with familial hypercholesterolemia (HeFH) wants to never miss gene therapy news:

1. Add a Google News RSS source for "familial hypercholesterolemia OR HeFH gene therapy"
2. The system creates the entity automatically during scoring
3. Add aliases: "HeFH", "familial hypercholesterolaemia" (UK spelling), "FH gene therapy"
4. Set home_topic to "longevity_health" so the story stays in the right chapter
5. Toggle "Watch" on the entity - stories mentioning HeFH now get a massive score boost
6. Any article mentioning HeFH clinical trials, gene therapies, or treatments will surface in the episode regardless of how many other stories compete that day

### Adaptive episode length

Chapter word targets are not fixed - they scale based on:

- **User interest** (topic weight 0.5x-2.0x from the UI)
- **Desired depth** (max minutes per topic, set per-user)
- **Story quality** (higher relevance scores get more words)
- **Story count** (fewer stories = more depth per story)

This means a health tech chapter with one important Omada Health story gets ~750 words of depth, while a world news chapter the user has downvoted gets ~250 words.

## Configuration

### Topics

Topics are fully dynamic. Create new topics and add RSS sources through the UI. Each user subscribes to the topics they want and sets:

- **Weight** (0x-2x): How much this topic matters to you
- **Tier**: Which section of the podcast this topic appears in
- **Max minutes**: Maximum chapter length for this topic

### Sources

Add any RSS feed as a source through the UI. Sources can have:

- **Filter keywords**: Only pass through stories containing specific terms
- **Authentication**: Basic Auth, Bearer Token, Custom Header, Cookie, or Query Parameter
- **Topic assignment**: Each source belongs to a topic

### LLM Providers

| Provider | Config | Notes |
|----------|--------|-------|
| llamacpp (default) | `LLM_PROVIDER=llamacpp` | Local, free. Set `LLM_MODEL_FILE` in .env |
| ollama | `LLM_PROVIDER=ollama` | Local, free. Set `OLLAMA_BASE_URL` |
| anthropic | `LLM_PROVIDER=anthropic` | Cloud. Set `ANTHROPIC_API_KEY` |
| openai | `LLM_PROVIDER=openai` | Cloud. Set `OPENAI_API_KEY` |

## Development

```bash
# Install dependencies locally (Python 3.12+)
pip install -r requirements.txt
pip install ruff pytest bandit

# Run without Docker (needs an LLM server running separately)
LLM_PROVIDER=llamacpp LLAMACPP_BASE_URL=http://localhost:8080 python app.py

# Run the full CI check locally before pushing
ruff check .                    # Lint (undefined names, unused imports)
bandit -r pipeline/ routes/ models/ sources/ app.py config.py -ll -q  # Security scan
python -m pytest tests/         # Tests (1,400+ tests)

# Run specific test suites
python -m pytest tests/test_dedup.py tests/test_entity_hierarchy.py -v
```

### Project structure

```
app.py                  # Flask app setup, middleware, scheduler
config.py               # Topic definitions, LLM provider config
models/db.py            # SQLAlchemy models (User, Story, Episode, Entity, etc.)
pipeline/
  aggregator.py         # RSS fetching, URL dedup, weekend backfill
  scorer.py             # LLM scoring, entity extraction, hierarchy, preferences
  scriptwriter.py       # LLM script generation, adaptive word targets
  dedup.py              # Multi-layer deduplication (text + LLM)
  entities.py           # Entity resolution, aliases, hierarchy bootstrap
  tts.py                # Kokoro TTS audio generation
  uploader.py           # Spotify upload with retry, local RSS
  llm.py                # LLM provider abstraction
  orchestrator.py       # Pipeline orchestration with timing
routes/                 # Flask Blueprints (14 modules)
sources/
  seed.py               # Default sources for fresh installs (200+)
  rss.py                # RSS feed parsing with filtering
  web_scrape.py         # Web scraping for sites without feeds
templates/index.html    # Full React UI (inline Babel, no build step)
tests/                  # 1,400+ tests covering dedup, entities, scoring, TTS, word targets
```

### Deployment

The project includes a `deploy.sh` script for deploying to a remote Docker host:

```bash
# Set your server details
export DEPLOY_HOST=your-server-ip
export DEPLOY_DIR=/opt/podbrief

# Quick deploy (Python-only changes, no rebuild)
./deploy.sh quick

# Full deploy (rebuild container)
./deploy.sh

# Other commands
./deploy.sh status    # Show service status
./deploy.sh logs      # Tail logs
./deploy.sh db-pull   # Pull remote DB to local
./deploy.sh shell     # Open shell in container
```

### Access control

PodBrief has no built-in user authentication. Access control options:

- **Local network only** (default): Access from your LAN, no auth needed
- **Cloudflare Access**: Set `REQUIRE_CF_ACCESS=true` in `.env` to reject requests not from local network or Cloudflare Access

## License

MIT - see [LICENSE](LICENSE).
