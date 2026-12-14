import os
from dotenv import load_dotenv

load_dotenv()

LLM_PROVIDER = os.getenv("LLM_PROVIDER", "llamacpp")  # "llamacpp", "ollama", "anthropic", or "openai"
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
# Org-scoped Admin key (sk-ant-admin...) for the usage/cost reporting API.
# Optional: without it the spend view falls back to the local llm_spend ledger.
ANTHROPIC_ADMIN_KEY = os.getenv("ANTHROPIC_ADMIN_KEY", "")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://ollama:11434")
LLAMACPP_BASE_URL = os.getenv("LLAMACPP_BASE_URL", "http://llm:8080")

LLM_MODEL = os.getenv("LLM_MODEL", "")
if not LLM_MODEL:
    _MODEL_DEFAULTS = {
        "llamacpp": "gemma-4-12b",
        "ollama": "qwen3:8b",
        "anthropic": "claude-sonnet-4-20250514",
        "openai": "gpt-4o",
    }
    LLM_MODEL = _MODEL_DEFAULTS.get(LLM_PROVIDER, "qwen3:8b")

FLASK_SECRET_KEY = os.getenv("FLASK_SECRET_KEY", "dev-key-change-me")
FLASK_PORT = int(os.getenv("FLASK_PORT", "5124"))
SAVE_TO_SPOTIFY_BIN = os.getenv("SAVE_TO_SPOTIFY_BIN", "save-to-spotify")

SPOTIFY_CLIENT_ID = os.getenv("SPOTIFY_CLIENT_ID", "")
SPOTIFY_CLIENT_SECRET = os.getenv("SPOTIFY_CLIENT_SECRET", "")
SPOTIFY_REDIRECT_URI = os.getenv("SPOTIFY_REDIRECT_URI", "")
DAILY_GENERATION_HOUR = int(os.getenv("DAILY_GENERATION_HOUR", "6"))
DAILY_GENERATION_MINUTE = int(os.getenv("DAILY_GENERATION_MINUTE", "30"))

DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
EPISODES_DIR = os.path.join(DATA_DIR, "episodes")
SCRIPTS_DIR = os.path.join(DATA_DIR, "scripts")
COVERS_DIR = os.path.join(DATA_DIR, "covers")

TOPICS = [
    "world_news",
    "us_news",
    "local_news",
    "finance",
    "real_estate",
    "technology",
    "outdoor_activities",
    "running_weightlifting",
    "longevity_health",
    "muscle_building",
    "glp1_weight_loss",
    "fertility",
    "wearables",
    "ai_technology",    # shared
    "solar_energy",     # per-user
    "music_tech",       # per-user
    "health_tech",      # per-user
    "relationships",    # shared
    "homelab",          # per-user
    "travel_points",    # shared
    "animal_nature",    # shared
    "cybersecurity",
    "space_astronomy",
    "climate_environment",
    "food_cooking",
    "parenting_family",
    "personal_finance_fire",
    "electric_vehicles",
    "creator_economy",
    "gaming",
    "education_edtech",
]

TOPIC_LABELS = {
    "world_news": "World News",
    "us_news": "US News",
    "local_news": "Local News",
    "finance": "Finance",
    "real_estate": "Real Estate",
    "technology": "Technology",
    "outdoor_activities": "Outdoor Activities",
    "running_weightlifting": "Running & Weightlifting",
    "longevity_health": "Longevity & Health",
    "muscle_building": "Muscle Building",
    "glp1_weight_loss": "GLP-1 & Weight Loss",
    "fertility": "Fertility",
    "wearables": "Wearables",
    "ai_technology": "Artificial Intelligence",
    "solar_energy": "Solar & Home Energy",
    "music_tech": "Music & Streaming Tech",
    "health_tech": "Health Tech",
    "relationships": "Relationships & Psychology",
    "homelab": "Home Lab & Self-Hosting",
    "travel_points": "Travel & Points",
    "animal_nature": "Animal & Nature Science",
    "cybersecurity": "Cybersecurity",
    "space_astronomy": "Space & Astronomy",
    "climate_environment": "Climate & Environment",
    "food_cooking": "Food & Cooking",
    "parenting_family": "Parenting & Family",
    "personal_finance_fire": "Personal Finance & FIRE",
    "electric_vehicles": "Electric Vehicles",
    "creator_economy": "Podcasting & Creator Economy",
    "gaming": "Gaming",
    "education_edtech": "Education & EdTech",
    "surrogacy": "Surrogacy",
    "science_discovery": "Science & Discovery",
    "beauty_aesthetics": "Beauty & Aesthetics",
    "sex_sexuality": "Sex & Sexuality",
    "sports": "Sports",
    "entertainment": "Entertainment & Celebrity",
}
