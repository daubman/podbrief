DEFAULT_SOURCES = [
    # --- ai_technology ---
    {"name": "Andrej Karpathy", "source_type": "rss", "url": "https://karpathy.github.io/feed.xml", "topic": "ai_technology"},
    {"name": "Anthropic News", "source_type": "web_scrape", "url": "https://www.anthropic.com/news", "topic": "ai_technology", "config": {"article_pattern": "/news/", "max_items": 5}},
    {"name": "Anthropic Research", "source_type": "web_scrape", "url": "https://www.anthropic.com/research", "topic": "ai_technology", "config": {"article_pattern": "/research/", "max_items": 5}},
    {"name": "Ars Technica (AI)", "source_type": "rss", "url": "https://feeds.arstechnica.com/arstechnica/technology-lab", "topic": "ai_technology", "config": {"filter_keywords": ["AI", "artificial intelligence", "machine learning", "LLM", "neural", "OpenAI", "Anthropic", "model"]}},
    {"name": "Chip Huyen", "source_type": "rss", "url": "https://huyenchip.com/feed.xml", "topic": "ai_technology"},
    {"name": "Google News: AI", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22artificial+intelligence%22+OR+%22AI+model%22+OR+%22OpenAI%22+OR+%22Anthropic%22&hl=en-US&gl=US&ceid=US:en", "topic": "ai_technology"},
    {"name": "Hugging Face Blog", "source_type": "rss", "url": "https://huggingface.co/blog/feed.xml", "topic": "ai_technology"},
    {"name": "IEEE Spectrum AI", "source_type": "rss", "url": "https://spectrum.ieee.org/feeds/topic/artificial-intelligence.rss", "topic": "ai_technology"},
    {"name": "Import AI", "source_type": "rss", "url": "https://jack-clark.net/feed/", "topic": "ai_technology"},
    {"name": "Jason Liu (jxnl)", "source_type": "rss", "url": "https://jxnl.co/feed_rss_created.xml", "topic": "ai_technology"},
    {"name": "Lilian Weng", "source_type": "rss", "url": "https://lilianweng.github.io/index.xml", "topic": "ai_technology"},
    {"name": "MIT Tech Review (AI)", "source_type": "rss", "url": "https://www.technologyreview.com/topic/artificial-intelligence/feed", "topic": "ai_technology"},
    {"name": "One Useful Thing (Ethan Mollick)", "source_type": "rss", "url": "https://www.oneusefulthing.org/feed", "topic": "ai_technology"},
    {"name": "OpenAI Blog", "source_type": "rss", "url": "https://openai.com/blog/rss.xml", "topic": "ai_technology"},
    {"name": "OpenAI News", "source_type": "rss", "url": "https://openai.com/news/rss.xml", "topic": "ai_technology", "config": {"filter_keywords": ["AI", "model", "GPT", "research", "safety", "ChatGPT", "o1", "o3", "reasoning"]}},
    {"name": "Sebastian Raschka", "source_type": "rss", "url": "https://sebastianraschka.com/rss_feed.xml", "topic": "ai_technology"},
    {"name": "Simon Willison", "source_type": "rss", "url": "https://simonwillison.net/atom/everything/", "topic": "ai_technology", "config": {"filter_keywords": ["AI", "LLM", "GPT", "Claude", "model", "prompt", "neural", "OpenAI", "Anthropic", "Gemini"]}},
    {"name": "The Verge (AI)", "source_type": "rss", "url": "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml", "topic": "ai_technology"},
    {"name": "VentureBeat AI", "source_type": "rss", "url": "https://venturebeat.com/category/ai/feed", "topic": "ai_technology"},

    # --- animal_nature ---
    {"name": "BBC Science & Environment", "source_type": "rss", "url": "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml", "topic": "animal_nature", "config": {"filter_keywords": ["animal", "species", "wildlife", "evolution", "marine", "bird", "insect", "mammal", "fish", "fossil", "ecology", "biodiversity", "creature", "discovery"]}},
    {"name": "Earth Touch News", "source_type": "rss", "url": "https://www.earthtouchnews.com/rss-feeds/", "topic": "animal_nature"},
    {"name": "LiveScience (Animals)", "source_type": "rss", "url": "https://www.livescience.com/feeds.xml", "topic": "animal_nature", "config": {"filter_keywords": ["animal", "species", "wildlife", "evolution", "marine", "bird", "insect", "mammal", "fish", "fossil", "ecology", "biodiversity", "creature", "dinosaur"]}},
    {"name": "Mongabay", "source_type": "rss", "url": "https://news.mongabay.com/feed/", "topic": "animal_nature"},
    {"name": "Nature Ecology & Evolution", "source_type": "rss", "url": "https://www.nature.com/natecolevol.rss", "topic": "animal_nature"},
    {"name": "New Scientist Life", "source_type": "rss", "url": "https://www.newscientist.com/subject/life/feed/", "topic": "animal_nature"},
    {"name": "ScienceDaily Animals", "source_type": "rss", "url": "https://www.sciencedaily.com/rss/plants_animals.xml", "topic": "animal_nature"},
    {"name": "Smithsonian Science", "source_type": "rss", "url": "https://www.smithsonianmag.com/rss/science-nature/", "topic": "animal_nature"},
    {"name": "Wirecutter Pets", "source_type": "rss", "url": "https://www.nytimes.com/wirecutter/reviews/pets/feed/", "topic": "animal_nature"},

    # --- beauty_aesthetics ---
    {"name": "Allure", "source_type": "rss", "url": "https://www.allure.com/feed/rss", "topic": "beauty_aesthetics"},
    {"name": "Google News: Cosmetic Procedures", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22botox%22+OR+%22cosmetic+dermatology%22+OR+%22aesthetic+procedures%22+OR+%22filler%22+OR+%22microneedling%22&hl=en-US&gl=US&ceid=US:en", "topic": "beauty_aesthetics"},
    {"name": "Google News: Fashion Deals", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22clothing+deals%22+OR+%22capsule+wardrobe%22+OR+%22wardrobe+essentials%22+OR+%22fashion+sale%22&hl=en-US&gl=US&ceid=US:en", "topic": "beauty_aesthetics"},
    {"name": "Google News: Skincare", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22skincare+routine%22+OR+%22retinol%22+OR+%22hyaluronic+acid%22+OR+%22dermatologist+recommended%22+OR+%22anti-aging+skincare%22&hl=en-US&gl=US&ceid=US:en", "topic": "beauty_aesthetics"},
    {"name": "Wirecutter Beauty", "source_type": "rss", "url": "https://www.nytimes.com/wirecutter/beauty/feed/", "topic": "beauty_aesthetics"},
    {"name": "Wirecutter Skincare", "source_type": "rss", "url": "https://www.nytimes.com/wirecutter/beauty/skincare/feed/", "topic": "beauty_aesthetics"},

    # --- climate_environment ---
    {"name": "Carbon Brief", "source_type": "rss", "url": "https://www.carbonbrief.org/feed", "topic": "climate_environment"},
    {"name": "Google News: Climate", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22climate+change%22+OR+%22global+warming%22+OR+%22carbon+emissions%22+OR+%22renewable+energy%22&hl=en-US&gl=US&ceid=US:en", "topic": "climate_environment"},
    {"name": "Grist", "source_type": "rss", "url": "https://grist.org/feed/", "topic": "climate_environment"},
    {"name": "Inside Climate News", "source_type": "rss", "url": "https://insideclimatenews.org/feed/", "topic": "climate_environment"},
    {"name": "NYT Climate", "source_type": "rss", "url": "https://rss.nytimes.com/services/xml/rss/nyt/Climate.xml", "topic": "climate_environment"},
    {"name": "Guardian Environment (full text)", "source_type": "guardian", "url": "environment", "topic": "climate_environment"},
    {"name": "Yale Climate Connections", "source_type": "rss", "url": "https://yaleclimateconnections.org/feed/", "topic": "climate_environment"},

    # --- creator_economy ---
    {"name": "Google News: Creator Economy", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22creator+economy%22+OR+%22podcasting%22+OR+%22YouTube+creator%22+OR+%22content+creator%22&hl=en-US&gl=US&ceid=US:en", "topic": "creator_economy"},
    {"name": "Podnews", "source_type": "rss", "url": "https://podnews.net/rss", "topic": "creator_economy"},

    # --- cybersecurity ---
    {"name": "BleepingComputer", "source_type": "rss", "url": "https://www.bleepingcomputer.com/feed/", "topic": "cybersecurity"},
    {"name": "CISA Alerts", "source_type": "rss", "url": "https://www.cisa.gov/news.xml", "topic": "cybersecurity"},
    {"name": "Dark Reading", "source_type": "rss", "url": "https://www.darkreading.com/rss.xml", "topic": "cybersecurity"},
    {"name": "Krebs on Security", "source_type": "rss", "url": "https://krebsonsecurity.com/feed/", "topic": "cybersecurity"},
    {"name": "Schneier on Security", "source_type": "rss", "url": "https://www.schneier.com/blog/atom.xml", "topic": "cybersecurity"},
    {"name": "The Hacker News", "source_type": "rss", "url": "https://feeds.feedburner.com/TheHackersNews", "topic": "cybersecurity"},
    {"name": "The Record", "source_type": "rss", "url": "https://therecord.media/feed", "topic": "cybersecurity"},

    # --- education_edtech ---
    {"name": "EdSurge", "source_type": "rss", "url": "https://www.edsurge.com/articles_rss", "topic": "education_edtech"},
    {"name": "Higher Ed Dive", "source_type": "rss", "url": "https://www.highereddive.com/feeds/news/", "topic": "education_edtech"},
    {"name": "NYT Education", "source_type": "rss", "url": "https://rss.nytimes.com/services/xml/rss/nyt/Education.xml", "topic": "education_edtech"},
    {"name": "The Hechinger Report", "source_type": "rss", "url": "https://hechingerreport.org/feed/", "topic": "education_edtech"},

    # --- electric_vehicles ---
    {"name": "Electrek (EV)", "source_type": "rss", "url": "https://electrek.co/feed/", "topic": "electric_vehicles", "config": {"filter_keywords": ["EV", "electric vehicle", "Tesla", "Rivian", "charging", "battery pack"]}},
    {"name": "Google News: Electric Vehicles", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22electric+vehicle%22+OR+%22EV+sales%22+OR+%22electric+car%22+OR+%22EV+charging%22&hl=en-US&gl=US&ceid=US:en", "topic": "electric_vehicles"},
    {"name": "NYT Automobiles", "source_type": "rss", "url": "https://rss.nytimes.com/services/xml/rss/nyt/Automobiles.xml", "topic": "electric_vehicles"},

    # --- entertainment ---
    {"name": "Google News: Entertainment", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22box+office%22+OR+%22movie+review%22+OR+%22celebrity%22+OR+%22red+carpet%22+OR+%22Emmy%22+OR+%22Oscar%22&hl=en-US&gl=US&ceid=US:en", "topic": "entertainment"},
    {"name": "NYT Arts", "source_type": "rss", "url": "https://rss.nytimes.com/services/xml/rss/nyt/Arts.xml", "topic": "entertainment"},
    {"name": "NYT Books", "source_type": "rss", "url": "https://rss.nytimes.com/services/xml/rss/nyt/Books/Review.xml", "topic": "entertainment"},
    {"name": "NYT Fashion & Style", "source_type": "rss", "url": "https://rss.nytimes.com/services/xml/rss/nyt/FashionandStyle.xml", "topic": "entertainment"},
    {"name": "NYT Movies", "source_type": "rss", "url": "https://rss.nytimes.com/services/xml/rss/nyt/Movies.xml", "topic": "entertainment"},

    # --- fertility ---
    {"name": "Google News Fertility", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22fertility+treatment%22+OR+%22IVF%22+OR+%22reproductive+health%22&hl=en-US&gl=US&ceid=US:en", "topic": "fertility", "config": {"max_items": 10}},
    {"name": "IVF Babble", "source_type": "rss", "url": "https://www.ivfbabble.com/feed/", "topic": "fertility"},
    {"name": "News-Medical.net Fertility", "source_type": "rss", "url": "https://www.news-medical.net/tag/feed/Fertility.aspx", "topic": "fertility"},
    {"name": "RESOLVE", "source_type": "rss", "url": "https://resolve.org/feed/", "topic": "fertility"},
    {"name": "STAT Repro Health", "source_type": "rss", "url": "https://www.statnews.com/topic/reproductive-health/feed/", "topic": "fertility"},
    {"name": "ScienceDaily Fertility", "source_type": "rss", "url": "https://www.sciencedaily.com/rss/health_medicine/fertility.xml", "topic": "fertility"},

    # --- finance ---
    {"name": "CNBC Top News", "source_type": "rss", "url": "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114", "topic": "finance"},
    {"name": "Freakonomics Radio", "source_type": "rss", "url": "https://feeds.simplecast.com/Y8lFbOT4", "topic": "finance"},
    {"name": "Hacker News (Finance)", "source_type": "hackernews", "url": None, "topic": "finance", "config": {"filter_keywords": ["stock", "market", "economy", "fed", "interest rate", "inflation", "investing", "IPO", "earnings"]}},
    {"name": "MarketWatch", "source_type": "rss", "url": "https://feeds.marketwatch.com/marketwatch/topstories/", "topic": "finance"},
    {"name": "Morning Brew", "source_type": "rss", "url": "https://www.morningbrew.com/feed", "topic": "finance"},
    {"name": "NYT Business", "source_type": "rss", "url": "https://rss.nytimes.com/services/xml/rss/nyt/Business.xml", "topic": "finance"},
    {"name": "Planet Money (NPR)", "source_type": "rss", "url": "https://feeds.npr.org/510289/podcast.xml", "topic": "finance"},
    {"name": "Retire by 40", "source_type": "rss", "url": "https://retireby40.org/feed/", "topic": "finance"},
    {"name": "WSJ Markets", "source_type": "rss", "url": "https://feeds.content.dowjones.io/public/rss/RSSMarketsMain", "topic": "finance"},

    # --- food_cooking ---
    {"name": "Daily Coffee News", "source_type": "rss", "url": "https://dailycoffeenews.com/feed/", "topic": "food_cooking"},
    {"name": "Eater", "source_type": "rss", "url": "https://www.eater.com/rss/index.xml", "topic": "food_cooking"},
    {"name": "Google News: Food", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22recipe%22+OR+%22cooking%22+OR+%22food+science%22+OR+%22restaurant+industry%22&hl=en-US&gl=US&ceid=US:en", "topic": "food_cooking"},
    {"name": "NYT Dining & Wine", "source_type": "rss", "url": "https://rss.nytimes.com/services/xml/rss/nyt/DiningandWine.xml", "topic": "food_cooking"},
    {"name": "Perfect Daily Grind", "source_type": "rss", "url": "https://perfectdailygrind.com/feed/", "topic": "food_cooking"},
    {"name": "Sprudge Coffee", "source_type": "rss", "url": "https://sprudge.com/feed", "topic": "food_cooking"},
    {"name": "Wirecutter Coffee", "source_type": "rss", "url": "https://www.nytimes.com/wirecutter/reviews/coffee/feed/", "topic": "food_cooking"},

    # --- gaming ---
    {"name": "Google News: Gaming", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22video+games%22+OR+%22gaming+industry%22+OR+%22PlayStation%22+OR+%22Xbox%22+OR+%22Nintendo%22&hl=en-US&gl=US&ceid=US:en", "topic": "gaming"},
    {"name": "Kotaku", "source_type": "rss", "url": "https://kotaku.com/feed", "topic": "gaming"},
    {"name": "PC Gamer", "source_type": "rss", "url": "https://www.pcgamer.com/rss/", "topic": "gaming"},
    {"name": "Polygon", "source_type": "rss", "url": "https://www.polygon.com/feed/", "topic": "gaming"},
    {"name": "Wirecutter Gaming", "source_type": "rss", "url": "https://www.nytimes.com/wirecutter/reviews/gaming/feed/", "topic": "gaming"},

    # --- glp1_weight_loss ---
    {"name": "BioPharma Dive", "source_type": "rss", "url": "https://www.biopharmadive.com/feeds/news/", "topic": "glp1_weight_loss", "config": {"filter_keywords": ["GLP-1", "obesity", "semaglutide", "tirzepatide", "weight", "Novo Nordisk", "Eli Lilly", "Amgen", "Zepbound", "Wegovy", "retatrutide"]}},
    {"name": "Fierce Pharma (GLP-1)", "source_type": "rss", "url": "https://www.fiercepharma.com/rss/xml", "topic": "glp1_weight_loss", "config": {"filter_keywords": ["GLP-1", "obesity", "semaglutide", "tirzepatide", "weight loss", "Ozempic", "Wegovy", "Mounjaro", "Zepbound"]}},
    {"name": "STAT News (GLP-1)", "source_type": "rss", "url": "https://www.statnews.com/feed/", "topic": "glp1_weight_loss", "config": {"filter_keywords": ["GLP-1", "semaglutide", "tirzepatide", "Wegovy", "Ozempic", "Mounjaro", "Zepbound", "obesity", "weight loss drug", "compounding"]}},

    # --- health_tech ---
    # Re-enabled 2026-09-12 after being disabled with NO recorded reason, no
    # failures and no empties. health_tech is one of user 2's highest-weight
    # topics (1.7) and one of that user's thinnest pools, and the feed cannot be
    # personalised where there is nothing to choose from.
    #
    # Scored on their IN-WINDOW entries, which is the method correction that
    # Liliputing exposed - it got in on a score computed over articles
    # production never sees:
    #   Healthcare IT News  0.70 median / 0.77 mean   <- best in the topic
    #   MobiHealthNews      0.55 / 0.55
    #   Fierce Healthcare   0.52 (best incumbent, for scale)
    #   Endpoints News      0.10 / 0.11 - left OFF despite the highest volume of
    #                       the three. It is pharma TRADE news. Volume is not supply.
    {"name": "MobiHealthNews", "source_type": "rss", "url": "https://www.mobihealthnews.com/feed", "topic": "health_tech"},
    {"name": "Healthcare IT News", "source_type": "rss", "url": "https://www.healthcareitnews.com/feed", "topic": "health_tech"},
    {"name": "Fierce Healthcare", "source_type": "rss", "url": "https://www.fiercehealthcare.com/rss/xml", "topic": "health_tech"},
    {"name": "Google News: Omada Health", "source_type": "rss", "url": "https://news.google.com/rss/search?q=Omada+Health&hl=en-US", "topic": "health_tech"},
    {"name": "Google News: Omada Health", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22Omada+Health%22&hl=en-US&gl=US&ceid=US:en", "topic": "health_tech"},
    {"name": "Healthcare Dive", "source_type": "rss", "url": "https://www.healthcaredive.com/feeds/news/", "topic": "health_tech"},
    {"name": "STAT News (Health Tech)", "source_type": "rss", "url": "https://www.statnews.com/feed/", "topic": "health_tech", "config": {"filter_keywords": ["digital health", "telehealth", "Omada", "diabetes tech", "health tech", "wearable", "remote monitoring"]}},

    # --- homelab ---
    {"name": "Cloudflare Blog", "source_type": "rss", "url": "https://blog.cloudflare.com/rss/", "topic": "homelab", "config": {"filter_keywords": ["tunnel", "zero trust", "access", "warp", "cloudflared", "argo", "worker"]}},
    {"name": "Docker Blog", "source_type": "rss", "url": "https://www.docker.com/feed/", "topic": "homelab", "config": {"filter_keywords": ["compose", "self-host", "container", "home", "deploy", "docker desktop", "model runner"]}},
    {"name": "Google News: Homelab", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22home+lab%22+OR+%22homelab%22+OR+%22self-hosted%22+OR+%22home+server%22&hl=en-US&gl=US&ceid=US:en", "topic": "homelab"},
    {"name": "Home Assistant Blog", "source_type": "rss", "url": "https://www.home-assistant.io/atom.xml", "topic": "homelab"},
    {"name": "Jeff Geerling", "source_type": "rss", "url": "https://www.youtube.com/feeds/videos.xml?channel_id=UCR-DXc1voovS8nhAvccRZhg", "topic": "homelab"},
    {"name": "Lawrence Systems", "source_type": "rss", "url": "https://www.youtube.com/feeds/videos.xml?channel_id=UCHkYOD-3fZbuGhwsADBd9ZQ", "topic": "homelab"},
    {"name": "LinuxServer.io", "source_type": "rss", "url": "https://www.linuxserver.io/blog.rss", "topic": "homelab"},
    {"name": "ServeTheHome", "source_type": "rss", "url": "https://www.servethehome.com/feed/", "topic": "homelab"},
    # Added 2026-09-11 after measuring the homelab pool, which was 103 of ~140
    # stories from r/selfhosted and r/homelab at a mean quality of 0.17 and 0.12
    # - that is where "Homelable v3.4.1" reached an episode at 0.20. Candidate
    # feeds were scored by the same judge over their 10 most recent entries:
    #   Liliputing 0.53 mean   ServeTheHome 0.48 (existing best)
    #   XDA 0.42   Phoronix 0.41   HowToGeek 0.35   r/selfhosted 0.24
    # All four beat the Reddit feeds that dominate the pool. They are bimodal -
    # HowToGeek scores 0.90 on "Wi-Fi 8 is the first homelab upgrade to actually
    # get things right" and 0.00 on an Excel how-to - so they raise the ceiling
    # without displacing ServeTheHome, and the low tail is handled by the
    # existing score and relevance gates rather than by a new rule.
    # Liliputing is on probation, and the reason is a correction to the method
    # above. Those scores were taken over each feed's 20 most recent entries -
    # but production only ever ingests what falls inside the 72h window, and
    # Liliputing puts just 2 entries there, BOTH of them "News Roundup" digests.
    # Its 0.53 was earned by articles production never sees. Score the WINDOW,
    # not the feed. Re-evaluate after a week of real data; if it still yields
    # only digests, disable it.
    {"name": "Liliputing", "source_type": "rss", "url": "https://liliputing.com/feed", "topic": "homelab"},
    {"name": "XDA Developers", "source_type": "rss", "url": "https://www.xda-developers.com/feed/", "topic": "homelab"},
    {"name": "Phoronix", "source_type": "rss", "url": "https://www.phoronix.com/rss.php", "topic": "homelab"},
    {"name": "HowToGeek", "source_type": "rss", "url": "https://www.howtogeek.com/feed/", "topic": "homelab"},
    {"name": "Tailscale Blog", "source_type": "rss", "url": "https://tailscale.com/blog/index.xml", "topic": "homelab"},
    {"name": "Techno Tim", "source_type": "rss", "url": "https://technotim.live/feed.xml", "topic": "homelab"},
    {"name": "Wirecutter Networking", "source_type": "rss", "url": "https://www.nytimes.com/wirecutter/reviews/networking/feed/", "topic": "homelab"},
    {"name": "Wirecutter Smart Home", "source_type": "rss", "url": "https://www.nytimes.com/wirecutter/reviews/smart-home/feed/", "topic": "homelab"},
    {"name": "Wirecutter Storage", "source_type": "rss", "url": "https://www.nytimes.com/wirecutter/reviews/storage/feed/", "topic": "homelab"},
    {"name": "WunderTech", "source_type": "rss", "url": "https://www.wundertech.net/feed/", "topic": "homelab"},
    {"name": "noted.lol", "source_type": "rss", "url": "https://noted.lol/rss", "topic": "homelab"},
    {"name": "r/homelab", "source_type": "rss", "url": "https://www.reddit.com/r/homelab/.rss", "topic": "homelab", "config": {"filter_keywords": ["homelab", "server", "rack", "proxmox", "unraid", "truenas"]}},
    {"name": "r/selfhosted", "source_type": "rss", "url": "https://www.reddit.com/r/selfhosted/.rss", "topic": "homelab", "config": {"filter_keywords": ["self-hosted", "docker", "homelab", "server", "container"]}},
    # Added 2026-09-30, measured the same way as the 09-11 batch: each
    # candidate's 72h production window scored by gemma-4-26b on the M5
    # (scripts/score_feed_window.py, results in
    # docs/experiments/2026-09-30-candidate-feed-scores.json):
    #   MakeUseOf     0.40 median / 0.44 mean   (10 in window)
    #   CNX Software  0.47 / 0.49   (6)   ESP32/SBC devboards - direct match
    #   It's FOSS     0.50 / 0.55   (7)   local-AI + Linux, best of the set
    #   Linuxiac      0.45 / 0.50   (10)  skews to release notes - watch it
    #   selfh.st      unscored (0 in window; weekly digest lands Fridays)
    # Measured and NOT added: Pocket-lint 0.47 but consumer-AV content; Android
    # Police 0.53 and Android Authority 0.52 are mobile-consumer and Authority
    # alone puts 80 items in the window - volume without relevance. Tom's
    # Hardware was already measured and rejected 09-11 (retail/deal posts).
    # Hackster.io's RSS answers 200 with zero entries - the feed is dead.
    {"name": "MakeUseOf", "source_type": "rss", "url": "https://www.makeuseof.com/feed/", "topic": "homelab"},
    {"name": "CNX Software", "source_type": "rss", "url": "https://www.cnx-software.com/feed/", "topic": "homelab"},
    {"name": "It's FOSS", "source_type": "rss", "url": "https://itsfoss.com/feed/", "topic": "homelab"},
    {"name": "Linuxiac", "source_type": "rss", "url": "https://linuxiac.com/feed/", "topic": "homelab"},
    {"name": "selfh.st", "source_type": "rss", "url": "https://selfh.st/rss/", "topic": "homelab"},

    # --- local_news ---
    {"name": "Local News (auto)", "source_type": "google_news_local", "url": None, "topic": "local_news"},

    # --- longevity_health ---
    {"name": "Cell Metabolism", "source_type": "rss", "url": "https://www.cell.com/cell-metabolism/current.rss", "topic": "longevity_health", "config": {"filter_keywords": ["aging", "longevity", "metabolism", "mitochondria", "senescence", "autophagy", "NAD", "caloric", "fasting", "lifespan"]}},
    {"name": "Dan Go (High Performance)", "source_type": "web_scrape", "url": "https://www.dango.co/blog/", "topic": "longevity_health", "config": {"article_pattern": "/blog/", "max_items": 5, "filter_keywords": ["health", "fitness", "muscle", "sleep", "longevity", "weight", "nutrition", "gut", "supplement"]}},
    {"name": "Fight Aging!", "source_type": "rss", "url": "https://www.fightaging.org/feed/", "topic": "longevity_health"},
    {"name": "Huberman Lab", "source_type": "rss", "url": "https://feeds.megaphone.fm/hubermanlab", "topic": "longevity_health"},
    {"name": "InsideTracker Blog", "source_type": "rss", "url": "https://blog.insidetracker.com/rss.xml", "topic": "longevity_health"},
    {"name": "Lifespan Research", "source_type": "rss", "url": "https://www.lifespan.io/feed/", "topic": "longevity_health"},
    {"name": "KFF Health News", "source_type": "rss", "url": "https://kffhealthnews.org/feed/", "topic": "longevity_health"},
    {"name": "Sleep Foundation", "source_type": "rss", "url": "https://www.sleepfoundation.org/feed", "topic": "longevity_health"},
    {"name": "NPR Health", "source_type": "rss", "url": "https://feeds.npr.org/1128/rss.xml", "topic": "longevity_health"},
    {"name": "NPR Life Kit", "source_type": "rss", "url": "https://feeds.npr.org/510338/podcast.xml", "topic": "longevity_health"},
    {"name": "NYT Health", "source_type": "rss", "url": "https://rss.nytimes.com/services/xml/rss/nyt/Health.xml", "topic": "longevity_health"},
    {"name": "NYT Well (Health)", "source_type": "rss", "url": "https://rss.nytimes.com/services/xml/rss/nyt/Well.xml", "topic": "longevity_health"},
    {"name": "Nature Aging", "source_type": "rss", "url": "https://www.nature.com/nataging.rss", "topic": "longevity_health"},
    {"name": "Peter Attia", "source_type": "rss", "url": "https://peterattiamd.com/feed/", "topic": "longevity_health"},
    {"name": "ScienceDaily Health", "source_type": "rss", "url": "https://www.sciencedaily.com/rss/health_medicine.xml", "topic": "longevity_health"},
    {"name": "Wirecutter Sleep", "source_type": "rss", "url": "https://www.nytimes.com/wirecutter/reviews/sleep/feed/", "topic": "longevity_health"},

    # --- muscle_building ---
    {"name": "Breaking Muscle", "source_type": "rss", "url": "https://breakingmuscle.com/feed/", "topic": "muscle_building"},
    {"name": "Jeff Nippard (YouTube)", "source_type": "rss", "url": "https://www.youtube.com/feeds/videos.xml?channel_id=UC68TLK0mAEzUyHx5x5k-S1Q", "topic": "muscle_building"},
    {"name": "Nerd Fitness", "source_type": "rss", "url": "https://www.nerdfitness.com/blog/feed/", "topic": "muscle_building"},
    {"name": "Precision Nutrition", "source_type": "rss", "url": "https://www.precisionnutrition.com/feed", "topic": "muscle_building"},

    # --- music_tech ---
    {"name": "Digital Music News", "source_type": "rss", "url": "https://www.digitalmusicnews.com/feed/", "topic": "music_tech"},
    {"name": "Google News: Spotify", "source_type": "rss", "url": "https://news.google.com/rss/search?q=Spotify+company&hl=en-US", "topic": "music_tech"},
    {"name": "Music Ally", "source_type": "rss", "url": "https://musically.com/feed/", "topic": "music_tech"},
    {"name": "Music Business Worldwide", "source_type": "rss", "url": "https://www.musicbusinessworldwide.com/feed/", "topic": "music_tech"},
    {"name": "NYT Music", "source_type": "rss", "url": "https://rss.nytimes.com/services/xml/rss/nyt/Music.xml", "topic": "music_tech"},
    {"name": "Spotify Newsroom", "source_type": "rss", "url": "https://newsroom.spotify.com/feed/", "topic": "music_tech"},

    # --- outdoor_activities ---
    {"name": "AMC Outdoors", "source_type": "rss", "url": "https://www.outdoors.org/resources/amc-outdoors/feed/", "topic": "outdoor_activities"},
    {"name": "Backpacker", "source_type": "rss", "url": "https://www.backpacker.com/feed/", "topic": "outdoor_activities"},
    {"name": "Climbing Magazine", "source_type": "rss", "url": "https://www.climbing.com/feed/", "topic": "outdoor_activities"},
    {"name": "Google News: AMC", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22Appalachian+Mountain+Club%22&hl=en-US", "topic": "outdoor_activities"},
    {"name": "New England.com", "source_type": "rss", "url": "https://newengland.com/feed/", "topic": "outdoor_activities"},
    {"name": "Outside Magazine", "source_type": "rss", "url": "https://www.outsideonline.com/feed/", "topic": "outdoor_activities"},
    {"name": "Trail Runner", "source_type": "rss", "url": "https://www.trailrunnermag.com/feed/", "topic": "outdoor_activities"},
    {"name": "Wirecutter Camping", "source_type": "rss", "url": "https://www.nytimes.com/wirecutter/reviews/camping/feed/", "topic": "outdoor_activities"},
    {"name": "Wirecutter Outdoors", "source_type": "rss", "url": "https://www.nytimes.com/wirecutter/outdoors/feed/", "topic": "outdoor_activities"},

    # --- parenting_family ---
    {"name": "Google News: Parenting", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22parenting+advice%22+OR+%22child+development%22+OR+%22toddler+development%22+OR+%22screen+time+children%22+-celebrity+-gossip&hl=en-US&gl=US&ceid=US:en", "topic": "parenting_family"},
    {"name": "NYT Parenting", "source_type": "rss", "url": "https://rss.nytimes.com/services/xml/rss/nyt/Well/Family.xml", "topic": "parenting_family"},
    {"name": "NYT Well", "source_type": "rss", "url": "https://rss.nytimes.com/services/xml/rss/nyt/Well.xml", "topic": "parenting_family"},
    {"name": "ParentData (Emily Oster)", "source_type": "rss", "url": "https://parentdata.substack.com/feed", "topic": "parenting_family"},
    {"name": "ScienceDaily Child Development", "source_type": "rss", "url": "https://www.sciencedaily.com/rss/mind_brain/child_development.xml", "topic": "parenting_family"},
    {"name": "ScienceDaily Parenting", "source_type": "rss", "url": "https://www.sciencedaily.com/rss/mind_brain/parenting.xml", "topic": "parenting_family"},
    {"name": "Wirecutter Baby & Kid", "source_type": "rss", "url": "https://www.nytimes.com/wirecutter/reviews/baby/feed/", "topic": "parenting_family"},

    # --- personal_finance_fire ---
    {"name": "A Wealth of Common Sense", "source_type": "rss", "url": "https://awealthofcommonsense.com/feed/", "topic": "personal_finance_fire"},
    {"name": "ChooseFI", "source_type": "rss", "url": "https://feeds.feedburner.com/ChooseFi", "topic": "personal_finance_fire"},
    {"name": "Financial Samurai", "source_type": "rss", "url": "https://www.financialsamurai.com/feed/", "topic": "personal_finance_fire"},
    {"name": "Mad Fientist", "source_type": "rss", "url": "https://www.madfientist.com/feed/", "topic": "personal_finance_fire"},
    {"name": "Millennial Revolution", "source_type": "rss", "url": "https://www.millennial-revolution.com/feed/", "topic": "personal_finance_fire"},
    {"name": "Mr. Money Mustache", "source_type": "rss", "url": "https://www.mrmoneymustache.com/feed/", "topic": "personal_finance_fire"},
    {"name": "NYT Your Money", "source_type": "rss", "url": "https://rss.nytimes.com/services/xml/rss/nyt/YourMoney.xml", "topic": "personal_finance_fire"},
    {"name": "Of Dollars and Data", "source_type": "rss", "url": "https://ofdollarsanddata.com/feed/", "topic": "personal_finance_fire"},
    {"name": "Physician on FIRE", "source_type": "rss", "url": "https://www.physicianonfire.com/feed/", "topic": "personal_finance_fire"},
    {"name": "Ramit Sethi", "source_type": "rss", "url": "https://www.iwillteachyoutoberich.com/feed/", "topic": "personal_finance_fire"},
    {"name": "Root of Good", "source_type": "rss", "url": "https://rootofgood.com/feed/", "topic": "personal_finance_fire"},
    {"name": "Wirecutter Money", "source_type": "rss", "url": "https://www.nytimes.com/wirecutter/money/feed/", "topic": "personal_finance_fire"},

    # --- real_estate ---
    {"name": "BiggerPockets", "source_type": "rss", "url": "https://www.biggerpockets.com/blog/feed", "topic": "real_estate"},
    {"name": "HousingWire", "source_type": "rss", "url": "https://www.housingwire.com/feed/", "topic": "real_estate"},
    {"name": "Inman", "source_type": "rss", "url": "https://www.inman.com/feed/", "topic": "real_estate"},
    {"name": "NYT Real Estate", "source_type": "rss", "url": "https://rss.nytimes.com/services/xml/rss/nyt/RealEstate.xml", "topic": "real_estate"},
    {"name": "Zillow Research", "source_type": "rss", "url": "https://www.zillow.com/research/feed/", "topic": "real_estate"},

    # --- relationships ---
    {"name": "Esther Perel", "source_type": "rss", "url": "https://estherperel.substack.com/feed", "topic": "relationships"},
    {"name": "Google News: Relationship Science", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22relationship+research%22+OR+%22couples+therapy%22+OR+%22Esther+Perel%22+OR+%22Gottman%22+OR+%22attachment+theory%22&hl=en-US&gl=US&ceid=US:en", "topic": "relationships", "config": {"filter_keywords": ["relationship", "couples", "marriage", "partner", "attachment", "intimacy", "therapy", "therapist", "Perel", "Gottman", "dating"]}},
    {"name": "Gottman Institute Blog", "source_type": "rss", "url": "https://www.gottman.com/blog/feed/", "topic": "relationships", "config": {"filter_keywords": ["relationship", "couples", "marriage", "partner", "research", "study", "therapy", "love", "conflict", "trust"]}},
    {"name": "Greater Good (Berkeley)", "source_type": "rss", "url": "https://greatergood.berkeley.edu/rss", "topic": "relationships", "config": {"filter_keywords": ["relationship", "empathy", "compassion", "connection", "well-being", "couples", "love", "forgiveness", "gratitude", "mindfulness", "therapy"]}},
    {"name": "Mark Manson", "source_type": "rss", "url": "https://markmanson.net/feed", "topic": "relationships", "config": {"filter_keywords": ["relationship", "love", "partner", "marriage", "dating", "emotional", "attachment", "therapy", "psychology", "happiness"]}},
    {"name": "Psychology Today: Relationships", "source_type": "rss", "url": "https://www.psychologytoday.com/us/front/feed", "topic": "relationships", "config": {"filter_keywords": ["relationship", "couples", "marriage", "partner", "attachment", "intimacy", "therapy", "therapist", "love", "conflict", "communication", "trust", "emotional intelligence", "boundaries", "dating", "divorce"]}},

    # --- running_weightlifting ---
    {"name": "Barbell Medicine", "source_type": "rss", "url": "https://www.barbellmedicine.com/feed/", "topic": "running_weightlifting"},
    {"name": "Runner's World", "source_type": "rss", "url": "https://www.runnersworld.com/rss/all.xml/", "topic": "running_weightlifting"},
    {"name": "Stronger By Science", "source_type": "rss", "url": "https://www.strongerbyscience.com/feed/", "topic": "running_weightlifting"},

    # --- science_discovery ---
    {"name": "Ars Technica Science", "source_type": "rss", "url": "https://feeds.arstechnica.com/arstechnica/science", "topic": "science_discovery"},
    {"name": "LiveScience", "source_type": "rss", "url": "https://www.livescience.com/feeds/all", "topic": "science_discovery"},
    {"name": "NYT Science", "source_type": "rss", "url": "https://rss.nytimes.com/services/xml/rss/nyt/Science.xml", "topic": "science_discovery"},
    {"name": "Guardian Science (full text)", "source_type": "guardian", "url": "science", "topic": "science_discovery"},
    {"name": "The Conversation US", "source_type": "rss", "url": "https://theconversation.com/us/articles.atom", "topic": "science_discovery"},
    {"name": "MIT News", "source_type": "rss", "url": "https://news.mit.edu/rss/feed", "topic": "science_discovery"},
    {"name": "Nature News", "source_type": "rss", "url": "https://www.nature.com/nature.rss", "topic": "science_discovery"},
    {"name": "New Scientist", "source_type": "rss", "url": "https://www.newscientist.com/feed/home/", "topic": "science_discovery"},
    {"name": "Phys.org", "source_type": "rss", "url": "https://phys.org/rss-feed/", "topic": "science_discovery"},
    {"name": "ScienceDaily Top Science", "source_type": "rss", "url": "https://www.sciencedaily.com/rss/top/science.xml", "topic": "science_discovery"},

    # --- sex_sexuality ---
    {"name": "Google News: Sexual Wellness", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22sexual+wellness%22+OR+%22sexual+health%22+OR+%22intimacy%22+OR+%22sex+education%22&hl=en-US&gl=US&ceid=US:en", "topic": "sex_sexuality"},
    {"name": "Google News: Sexuality Research", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22sexuality+research%22+OR+%22sex+therapy%22+OR+%22sexual+dysfunction%22+OR+%22libido%22&hl=en-US&gl=US&ceid=US:en", "topic": "sex_sexuality"},

    # --- solar_energy ---
    {"name": "Canary Media", "source_type": "rss", "url": "https://www.canarymedia.com/feed", "topic": "solar_energy", "config": {"filter_keywords": ["solar", "battery", "storage", "grid", "rooftop", "inverter", "home energy"]}},
    {"name": "CleanTechnica", "source_type": "rss", "url": "https://cleantechnica.com/feed/", "topic": "solar_energy", "config": {"filter_keywords": ["solar", "battery", "inverter", "powerwall", "enphase", "panel", "storage", "grid"]}},
    {"name": "Electrek (Solar)", "source_type": "rss", "url": "https://electrek.co/guides/solar-panels/feed/", "topic": "solar_energy"},
    {"name": "Google News: Home Solar", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22home+solar%22+OR+%22solar+panels%22+OR+%22battery+storage%22+OR+%22balcony+solar%22&hl=en-US&gl=US&ceid=US:en", "topic": "solar_energy"},
    {"name": "PV Magazine", "source_type": "rss", "url": "https://pv-magazine.com/feed/", "topic": "solar_energy"},
    {"name": "Solar Builder", "source_type": "rss", "url": "https://solarbuildermag.com/feed/", "topic": "solar_energy"},
    {"name": "Solar Power World", "source_type": "rss", "url": "https://www.solarpowerworldonline.com/feed/", "topic": "solar_energy"},
    {"name": "Utility Dive", "source_type": "rss", "url": "https://www.utilitydive.com/feeds/news/", "topic": "solar_energy", "config": {"filter_keywords": ["solar", "battery", "storage", "renewable", "grid", "clean energy", "rooftop", "distributed"]}},

    # --- space_astronomy ---
    {"name": "EarthSky", "source_type": "rss", "url": "https://earthsky.org/feed/", "topic": "space_astronomy"},
    {"name": "Google News: Space", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22space+exploration%22+OR+%22NASA%22+OR+%22astronomy%22+OR+%22telescope%22&hl=en-US&gl=US&ceid=US:en", "topic": "space_astronomy"},
    {"name": "NASA Breaking News", "source_type": "rss", "url": "https://www.nasa.gov/feed/", "topic": "space_astronomy"},
    {"name": "NYT Space", "source_type": "rss", "url": "https://rss.nytimes.com/services/xml/rss/nyt/Space.xml", "topic": "space_astronomy"},
    {"name": "Space.com", "source_type": "rss", "url": "https://www.space.com/feeds.xml", "topic": "space_astronomy"},
    {"name": "SpaceNews", "source_type": "rss", "url": "https://spacenews.com/feed/", "topic": "space_astronomy"},
    {"name": "Universe Today", "source_type": "rss", "url": "https://www.universetoday.com/rss.xml", "topic": "space_astronomy"},

    # --- sports ---
    {"name": "ESPN Top", "source_type": "rss", "url": "https://www.espn.com/espn/rss/news", "topic": "sports"},
    {"name": "Google News: F1", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22Formula+1%22+OR+%22F1%22+%22Grand+Prix%22&hl=en-US&gl=US&ceid=US:en", "topic": "sports"},
    {"name": "Google News: MLB", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22MLB%22+OR+%22baseball%22+%22World+Series%22&hl=en-US&gl=US&ceid=US:en", "topic": "sports"},
    {"name": "Google News: NBA", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22NBA%22+OR+%22basketball%22+%22Lakers%22+OR+%22Celtics%22&hl=en-US&gl=US&ceid=US:en", "topic": "sports"},
    {"name": "Google News: NFL", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22NFL%22+OR+%22football%22+%22touchdown%22&hl=en-US&gl=US&ceid=US:en", "topic": "sports"},
    {"name": "Google News: Olympics", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22Olympics%22+OR+%22Olympic+Games%22+%22World+Championship%22&hl=en-US&gl=US&ceid=US:en", "topic": "sports"},
    {"name": "Google News: Soccer", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22Premier+League%22+OR+%22MLS%22+OR+%22Champions+League%22+OR+%22FIFA%22&hl=en-US&gl=US&ceid=US:en", "topic": "sports"},
    {"name": "Google News: UFC", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22UFC%22+OR+%22MMA%22+%22mixed+martial+arts%22&hl=en-US&gl=US&ceid=US:en", "topic": "sports"},
    {"name": "NYT Sports", "source_type": "rss", "url": "https://rss.nytimes.com/services/xml/rss/nyt/Sports.xml", "topic": "sports"},

    # --- surrogacy ---
    {"name": "Google News: Surrogacy", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22surrogacy%22+OR+%22gestational+carrier%22+OR+%22surrogate+mother%22+OR+%22surrogacy+law%22&hl=en-US&gl=US&ceid=US:en", "topic": "surrogacy"},
    {"name": "Google News: Surrogacy Law", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22surrogacy+law%22+OR+%22surrogacy+rights%22+OR+%22surrogacy+regulation%22&hl=en-US&gl=US&ceid=US:en", "topic": "surrogacy"},

    # --- technology ---
    {"name": "Ars Technica", "source_type": "rss", "url": "https://feeds.arstechnica.com/arstechnica/index", "topic": "technology"},
    {"name": "Hacker News", "source_type": "hackernews", "url": None, "topic": "technology"},
    {"name": "MIT Technology Review", "source_type": "rss", "url": "https://www.technologyreview.com/feed/", "topic": "technology"},
    {"name": "The Markup", "source_type": "rss", "url": "https://themarkup.org/feeds/rss.xml", "topic": "technology"},
    {"name": "IEEE Spectrum", "source_type": "rss", "url": "https://spectrum.ieee.org/feeds/feed.rss", "topic": "technology"},
    {"name": "404 Media", "source_type": "rss", "url": "https://www.404media.co/rss/", "topic": "technology"},
    {"name": "NYT Personal Tech", "source_type": "rss", "url": "https://rss.nytimes.com/services/xml/rss/nyt/PersonalTech.xml", "topic": "technology"},
    {"name": "Guardian Technology (full text)", "source_type": "guardian", "url": "technology", "topic": "technology"},
    {"name": "TechCrunch", "source_type": "rss", "url": "https://techcrunch.com/feed/", "topic": "technology"},
    {"name": "The Verge", "source_type": "rss", "url": "https://www.theverge.com/rss/index.xml", "topic": "technology"},
    {"name": "Wirecutter Computers", "source_type": "rss", "url": "https://www.nytimes.com/wirecutter/reviews/computers/feed/", "topic": "technology"},
    {"name": "Wirecutter Electronics", "source_type": "rss", "url": "https://www.nytimes.com/wirecutter/electronics/feed/", "topic": "technology"},
    {"name": "Wired", "source_type": "rss", "url": "https://www.wired.com/feed/rss", "topic": "technology"},

    # --- travel_points ---
    {"name": "Doctor of Credit", "source_type": "rss", "url": "https://www.doctorofcredit.com/feed/", "topic": "travel_points", "config": {"filter_keywords": ["points", "miles", "travel", "credit card", "airline", "hotel", "loyalty", "award", "bonus"]}},
    {"name": "Frequent Miler", "source_type": "rss", "url": "https://frequentmiler.com/feed/", "topic": "travel_points"},
    {"name": "NYT Travel", "source_type": "rss", "url": "https://rss.nytimes.com/services/xml/rss/nyt/Travel.xml", "topic": "travel_points"},
    {"name": "NerdWallet (Travel)", "source_type": "rss", "url": "https://www.nerdwallet.com/blog/feed/", "topic": "travel_points", "config": {"filter_keywords": ["points", "miles", "travel", "credit card", "airline", "hotel", "loyalty", "award"]}},
    {"name": "One Mile at a Time", "source_type": "rss", "url": "https://onemileatatime.com/feed/", "topic": "travel_points"},
    {"name": "The Points Guy", "source_type": "rss", "url": "https://thepointsguy.com/feed/", "topic": "travel_points"},
    {"name": "Upgraded Points", "source_type": "rss", "url": "https://upgradedpoints.com/feed/", "topic": "travel_points"},
    {"name": "Wirecutter Travel", "source_type": "rss", "url": "https://www.nytimes.com/wirecutter/travel/feed/", "topic": "travel_points"},

    # --- us_news ---
    {"name": "AP News US", "source_type": "rss", "url": "https://openrss.org/feed/apnews.com/us-news", "topic": "us_news"},
    {"name": "BBC US & Canada", "source_type": "rss", "url": "https://feeds.bbci.co.uk/news/world/us_and_canada/rss.xml", "topic": "us_news"},
    {"name": "NPR News", "source_type": "rss", "url": "https://feeds.npr.org/1001/rss.xml", "topic": "us_news"},
    {"name": "NYT US", "source_type": "rss", "url": "https://rss.nytimes.com/services/xml/rss/nyt/US.xml", "topic": "us_news"},
    {"name": "Guardian US (full text)", "source_type": "guardian", "url": "us-news", "topic": "us_news"},
    {"name": "ProPublica", "source_type": "rss", "url": "https://www.propublica.org/feeds/propublica/main", "topic": "us_news"},
    {"name": "PBS NewsHour", "source_type": "rss", "url": "https://www.pbs.org/newshour/feeds/rss/headlines", "topic": "us_news"},
    {"name": "The Guardian US", "source_type": "rss", "url": "https://www.theguardian.com/us-news/rss", "topic": "us_news"},

    # --- wearables ---
    {"name": "9to5Google (Pixel Watch)", "source_type": "rss", "url": "https://9to5google.com/guides/google-pixel-watch/feed/", "topic": "wearables"},
    {"name": "9to5Google (Wear OS)", "source_type": "rss", "url": "https://9to5google.com/guides/wear-os/feed/", "topic": "wearables"},
    {"name": "DC Rainmaker", "source_type": "rss", "url": "https://www.dcrainmaker.com/feed", "topic": "wearables"},
    {"name": "Google News: Wearables", "source_type": "rss", "url": "https://news.google.com/rss/search?q=%22smartwatch%22+OR+%22fitness+tracker%22+OR+%22wearable+technology%22+OR+%22health+wearable%22&hl=en-US&gl=US&ceid=US:en", "topic": "wearables"},
    {"name": "Quantified Self", "source_type": "rss", "url": "https://quantifiedself.com/feed/", "topic": "wearables"},
    {"name": "The Verge (Wearables)", "source_type": "rss", "url": "https://www.theverge.com/rss/wearables/index.xml", "topic": "wearables"},
    {"name": "Wirecutter Wearables", "source_type": "rss", "url": "https://www.nytimes.com/wirecutter/reviews/wearables/feed/", "topic": "wearables"},

    # --- world_news ---
    {"name": "AP News World", "source_type": "rss", "url": "https://openrss.org/feed/apnews.com/world-news", "topic": "world_news"},
    {"name": "Al Jazeera", "source_type": "rss", "url": "https://www.aljazeera.com/xml/rss/all.xml", "topic": "world_news"},
    {"name": "Axios Top", "source_type": "rss", "url": "https://api.axios.com/feed/top/", "topic": "world_news"},
    {"name": "BBC Top Stories", "source_type": "rss", "url": "https://feeds.bbci.co.uk/news/rss.xml", "topic": "world_news"},
    {"name": "BBC World", "source_type": "rss", "url": "https://feeds.bbci.co.uk/news/world/rss.xml", "topic": "world_news"},
    {"name": "NPR World", "source_type": "rss", "url": "https://feeds.npr.org/1004/rss.xml", "topic": "world_news"},
    {"name": "NYT World", "source_type": "rss", "url": "https://rss.nytimes.com/services/xml/rss/nyt/World.xml", "topic": "world_news"},
    {"name": "Guardian World (full text)", "source_type": "guardian", "url": "world", "topic": "world_news"},
    {"name": "The Guardian World", "source_type": "rss", "url": "https://www.theguardian.com/world/rss", "topic": "world_news"},
    {"name": "Hot Pod (The Verge)", "source_type": "rss", "url": "https://www.theverge.com/rss/hot-pod-podcast-news/index.xml", "topic": "creator_economy"},
    {"name": "Sounds Profitable", "source_type": "rss", "url": "https://soundsprofitable.com/feed/", "topic": "creator_economy"},
    {"name": "GamesIndustry.biz", "source_type": "rss", "url": "https://www.gamesindustry.biz/feed", "topic": "gaming"},
    {"name": "NASASpaceflight", "source_type": "rss", "url": "https://www.nasaspaceflight.com/feed/", "topic": "space_astronomy"},
    {"name": "Spaceflight Now", "source_type": "rss", "url": "https://spaceflightnow.com/feed/", "topic": "space_astronomy"},
    {"name": "This Week in Tech (TWiT)", "source_type": "rss", "url": "https://feeds.twit.tv/twit.xml", "topic": "technology"},
    {"name": "Science Magazine", "source_type": "rss", "url": "https://www.science.org/action/showFeed?type=etoc&feed=rss&jc=science", "topic": "science_discovery"},
    {"name": "The Spoon", "source_type": "rss", "url": "https://thespoon.tech/feed/", "topic": "food_cooking"},
    {"name": "Parenting Science", "source_type": "rss", "url": "https://parentingscience.com/feed/", "topic": "parenting_family"},
]


DEFAULT_TOPIC_WEIGHTS = {
    "world_news": {"weight": 1.0, "max_deep_dive_minutes": 5},
    "us_news": {"weight": 1.0, "max_deep_dive_minutes": 5},
    "local_news": {"weight": 0.9, "max_deep_dive_minutes": 4},
    "finance": {"weight": 1.0, "max_deep_dive_minutes": 5},
    "real_estate": {"weight": 1.0, "max_deep_dive_minutes": 4},
    "technology": {"weight": 1.0, "max_deep_dive_minutes": 5},
    "outdoor_activities": {"weight": 0.8, "max_deep_dive_minutes": 3},
    "running_weightlifting": {"weight": 0.8, "max_deep_dive_minutes": 3},
    "longevity_health": {"weight": 1.0, "max_deep_dive_minutes": 4},
    "muscle_building": {"weight": 0.8, "max_deep_dive_minutes": 3},
    "glp1_weight_loss": {"weight": 1.0, "max_deep_dive_minutes": 5},
    "fertility": {"weight": 1.0, "max_deep_dive_minutes": 4},
    "wearables": {"weight": 0.9, "max_deep_dive_minutes": 3},
    "ai_technology": {"weight": 1.2, "max_deep_dive_minutes": 5},
    "solar_energy": {"weight": 0.9, "max_deep_dive_minutes": 4},
    "music_tech": {"weight": 1.0, "max_deep_dive_minutes": 5},
    "health_tech": {"weight": 1.0, "max_deep_dive_minutes": 5},
    "relationships": {"weight": 1.0, "max_deep_dive_minutes": 4},
    "homelab": {"weight": 1.1, "max_deep_dive_minutes": 5},
    "travel_points": {"weight": 1.0, "max_deep_dive_minutes": 4},
    "animal_nature": {"weight": 0.8, "max_deep_dive_minutes": 3},
    "cybersecurity": {"weight": 0.9, "max_deep_dive_minutes": 4},
    "space_astronomy": {"weight": 0.8, "max_deep_dive_minutes": 3},
    "climate_environment": {"weight": 0.7, "max_deep_dive_minutes": 3},
    "food_cooking": {"weight": 0.7, "max_deep_dive_minutes": 3},
    "parenting_family": {"weight": 0.9, "max_deep_dive_minutes": 4},
    "personal_finance_fire": {"weight": 1.0, "max_deep_dive_minutes": 5},
    "electric_vehicles": {"weight": 0.8, "max_deep_dive_minutes": 3},
    "creator_economy": {"weight": 0.9, "max_deep_dive_minutes": 4},
    "gaming": {"weight": 0.8, "max_deep_dive_minutes": 3},
    "education_edtech": {"weight": 0.8, "max_deep_dive_minutes": 3},
    "surrogacy": {"weight": 0.9, "max_deep_dive_minutes": 4},
    "science_discovery": {"weight": 0.9, "max_deep_dive_minutes": 4},
    "beauty_aesthetics": {"weight": 0.8, "max_deep_dive_minutes": 3},
    "sex_sexuality": {"weight": 0.8, "max_deep_dive_minutes": 3},
    "sports": {"weight": 0.8, "max_deep_dive_minutes": 4},
    "entertainment": {"weight": 0.7, "max_deep_dive_minutes": 3},
}
