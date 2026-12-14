"""Geographic relevance for local news and geo-restricted content.

Two listener-flagged failure modes, measured 2026-09-28:

1. Hyper-local far-town stories narrated in local_news. A preschool
   lottery, a liquor license, a stop sign, or a 311 complaint is *town*
   business for a town the listener will never visit - each of those exact
   stories was flagged "Not actually local" within an hour of airing. But a
   fatal highway crash in the same ring was flagged the OTHER way, asked to
   count as local. So the rule is not "drop far towns" - it is that a
   far-town story has to clear a relevance bar a near-town story does not.

2. Geo-restricted deals. Doctor of Credit titles carry the eligible region
   in brackets ("[PA & MD only] ACNB $200 bonus", "[Northern KY] ... $200").
   Three of them were thumbed down and flagged "Very local"/"Hyper local"
   on 2026-09-28. The eligibility set is in the title; parsing it is
   deterministic and beats asking the LLM to notice.

Both checks run at selection time (episode AND feed), not at ingest - the
story is still scored and stored, it just does not reach the listener.
"""

import re

# The near-town ring: towns close enough that their town-level business is
# local to the listener. Configure per install with PODBRIEF_NEAR_TOWNS
# (comma-separated, lowercase) - typically the home town plus directly
# adjacent towns, possibly one adjoining larger town. The original tuning
# boundary, measured on listener feedback: a town-level story one ring out
# (a preschool lottery, a liquor license, a stop sign) was flagged "not
# actually local" every time, while a fatal highway crash in the same ring
# was flagged the OTHER way - so far towns are not dropped outright, they
# just have to clear the major-story bar near towns do not.
# Empty default = every town-level story faces the far-major bar, a strict
# but safe starting point for a new install.
import os as _os
NEAR_TOWNS = frozenset(
    t.strip().lower()
    for t in _os.getenv("PODBRIEF_NEAR_TOWNS", "").split(",")
    if t.strip())

# Every Massachusetts city/town plus the Boston neighborhoods the local
# feeds headline by name (Universal Hub, Patch), and the southern-NH towns
# the geo feed covers. A town name in the TITLE is what makes a story
# town-scoped; town names buried in a body mention do not. Far towns are
# not dropped outright - see MAJOR below - only town-level stories are.
_FAR_TOWNS = NEAR_TOWNS | {
    # Boston and its named neighborhoods
    "boston", "fenway", "allston", "brighton", "charlestown", "dorchester",
    "east boston", "jamaica plain", "mattapan", "roslindale", "roxbury",
    "south boston", "south end", "back bay", "hyde park", "west roxbury",
    # Middlesex/Essex ring and Metrowest
    "acton", "amesbury", "andover", "north andover", "arlington", "ashland",
    "ayer", "belmont", "beverly", "boxborough", "boxford", "cambridge",
    "carlisle", "concord", "danvers", "dracut", "dunstable", "essex",
    "framingham", "georgetown", "gloucester", "groton", "hamilton",
    "haverhill", "ipswich", "lawrence", "lexington", "lincoln", "littleton",
    "lynn", "lynnfield", "malden", "marblehead", "marlborough", "maynard",
    "medford", "melrose", "methuen", "middleton", "natick", "newbury",
    "newburyport", "newton", "north reading", "peabody", "pepperell",
    "reading", "revere", "rockport", "rowley", "salem", "salisbury",
    "saugus", "sherborn", "somerville", "stoneham", "stow", "sudbury",
    "swampscott", "topsfield", "tyngsborough", "wakefield", "waltham",
    "watertown", "wayland", "wenham", "westford", "west newton", "weston",
    "wilmington", "winchester", "winthrop", "woburn",
    # Rest of Massachusetts (the full municipality list minus the near ring)
    "abington", "acushnet", "adams", "agawam", "alford", "amherst",
    "aquinnah", "ashburnham", "ashby", "ashfield", "athol", "attleboro",
    "auburn", "avon", "barnstable", "barre", "becket", "bellingham",
    "berkley", "berlin", "bernardston", "blandford", "bolton", "bourne",
    "boylston", "braintree", "brewster", "bridgewater", "brimfield",
    "brockton", "brookfield", "brookline", "buckland", "canton", "carver",
    "charlton", "chatham", "cheshire", "chester", "chesterfield",
    "chicopee", "chilmark", "clarksburg", "clinton", "cohasset",
    "colrain", "conway", "cummington", "dartmouth", "dedham", "deerfield",
    "dennis", "dighton", "douglas", "dover", "dudley", "duxbury",
    "east bridgewater", "east brookfield", "east longmeadow", "eastham",
    "easthampton", "easton", "edgartown", "egremont", "erving", "everett",
    "fairhaven", "fall river", "falmouth", "fitchburg", "foxborough",
    "franklin", "freetown", "gardner", "gay head", "goshen", "gosnold",
    "grafton", "granby", "granville", "great barrington", "greenfield",
    "groveland", "hadley", "halifax", "hampden", "hancock", "hanover",
    "hanson", "hardwick", "harvard", "harwich", "hatfield", "heath",
    "hingham", "hinsdale", "holbrook", "holden", "holland", "holliston",
    "holyoke", "hopedale", "hopkinton", "hubbardston", "hull",
    "huntington", "kingston", "lakeville", "lancaster", "lanesborough",
    "leicester", "lenox", "leominster", "leverett", "leyden",
    "longmeadow", "ludlow", "lunenburg", "manchester-by-the-sea",
    "mansfield", "marshfield", "mashpee", "mattapoisett", "medfield",
    "medway", "mendon", "merrimac", "middleborough", "middlefield",
    "milford", "millbury", "millis", "millville", "monson", "montague",
    "monterey", "montgomery", "mount washington", "nahant", "nantucket",
    "needham", "new ashford", "new bedford", "new braintree", "new marlborough",
    "new salem", "norfolk", "north adams", "north brookfield",
    "northampton", "northborough", "northbridge", "northfield", "norton",
    "norwell", "norwood", "oak bluffs", "oakham", "orleans", "otis",
    "oxford", "palmer", "paxton", "pelham", "pembroke", "peru",
    "petersham", "phillipston", "pittsfield", "plainfield", "plainville",
    "plymouth", "plympton", "princeton", "provincetown", "quincy",
    "randolph", "raynham", "rehoboth", "richmond", "rochester", "rockland",
    "rowe", "royalston", "russell", "rutland", "sandwich", "scituate",
    "seekonk", "sharon", "sheffield", "shelburne", "shirley",
    "shrewsbury", "shutesbury", "somerset", "south hadley", "southampton",
    "southborough", "southbridge", "southwick", "spencer", "springfield",
    "sterling", "stockbridge", "stoughton", "sturbridge", "sunderland",
    "sutton", "swansea", "taunton", "templeton", "tisbury", "tolland",
    "truro", "tyringham", "upton", "uxbridge", "wales", "walpole",
    "ware", "wareham", "warren", "warwick", "washington", "webster",
    "wellesley", "wellfleet", "wendell", "west boylston", "west bridgewater",
    "west brookfield", "west newbury", "west springfield", "west stockbridge",
    "west tisbury", "westborough", "westfield", "westhampton",
    "westminster", "westport", "westwood", "weymouth", "whately",
    "whitman", "wilbraham", "williamsburg", "williamstown", "winchendon",
    "worcester", "worthington", "wrentham", "yarmouth",
    # Southern New Hampshire towns the geo feed pulls in
    "nashua", "derry", "hudson", "londonderry", "merrimack", "pelham",
    "windham", "salem", "manchester", "concord", "portsmouth", "dover",
    "rochester", "keene", "laconia", "exeter", "hampton",
}

def _towns_in_text(text):
    """Town names present, matched case-insensitively as whole words. Town
    names that are also ordinary words (Reading, Salem) are still matched:
    the only caller is the local_news funnel, where a "Salem" headline is
    always the town."""
    hits = set()
    if not text:
        return hits
    tl = f" {text.lower()} "
    for town in _FAR_TOWNS:
        if f" {town} " in tl or tl.strip().startswith(town + " ") \
           or tl.strip().endswith(" " + town) or f" {town}:" in tl \
           or f" {town}," in tl or f" {town}-" in tl or f" {town}'" in tl \
           or f" {town}s " in tl:
            hits.add(town)
    return hits


# What keeps a far-town story. Death, violence, disaster, major
# infrastructure, and events that move the whole region stay; everything
# else a far town produces is town business and drops.
_MAJOR = re.compile(
    r'\b(?:fatal|deadly|deaths?|died|dies|kill\w+|shooting|shot\b|'
    r'stabb\w+|murder\w*|homicide|manslaughter|arraign\w+|indict\w*|'
    r'missing|evacuat\w+|explosion|explod\w+|tornado|hurricane|'
    r"nor['’]?easter|blizzard|ice storm|tropical storm|bomb threat|"
    r'floods?|flooding|state of emergency|declares? emergency|water main|'
    r'gas leak|power outage|thousands without power|bridge collapse|'
    r'bridge.{0,25}(?:crack|shut|clos\w+)|derail\w*|sinkhole|'
    r'arson|on fire|blaze\b|(?:house|home|building|apartment)\w* fire|'
    r'kidnap\w*|captiv\w*|hostage|assault\w*|hate crime|'
    r'schools? (?:closed|closing|cancel)|stay[- ]at[- ]home|'
    r'curfew|manhunt|terror\w*|serial\b|recall\w*|'
    r'corruption|bribery|embezzl\w+|racketeer\w*|wire fraud|fraud charges|'
    r'power for (?:thousands|hundreds)|knocking out power|outages?|'
    r'i-\d+|interstate|route 1\b|route 3\b|route 9\b|route 128|'
    r'mbta|mass pike)\b', re.I)

# Lawsuits are major only at civic scale. Measured 2026-09-29 on a 3-day pool:
# "sues" was keeping BOTH "Boston sues the Trump administration" stories (the
# listener plays these) AND a Harvard resident tutor's private wage lawsuit
# (flagged not_local + irrelevant). The separating feature is a government or
# public institution as a party.
_GOV_PARTY = (r'(?:city|state|town|county|village|attorney general|'
              r'prosecutor\w*|district attorney|doj|fbi|sec|ftc|epa|fda|irs|'
              r'federal|government|administration|trump|biden|white house|'
              r'police|sheriff|school district|mbta|state police|'
              r'massachusetts|boston|worcester|springfield|cambridge|'
              r'somerville|lowell|brockton|quincy)')
_SUIT = (r'(?:sues?|suing|sued|files? (?:a )?(?:law)?suit|lawsuits?|'
         r'settlement|settle\w*)')
_GOV_SUIT = re.compile(
    rf'\b{_GOV_PARTY}\b[^.]{{0,45}}?\b{_SUIT}\b|'
    rf'\b{_SUIT}\b[^.]{{0,45}}?\b{_GOV_PARTY}\b', re.I)

# A strike that is actually on is regional news; a vote AUTHORIZING one is
# town business until it happens. "Brigham hospital nurses vote to authorize
# indefinite strike" was kept as far_major and flagged irrelevant 2026-09-29.
_LABOR_ACTION = re.compile(
    r'\b(?:strikes?|striking|walkout|on strike|lockout|layoffs?|'
    r'hundreds of jobs)\b', re.I)
_LABOR_HEDGED = re.compile(
    r'\b(?:votes?|voting|authorize\w*|ratif\w*|threaten\w*|looms?|possible|'
    r'proposed|considering|mulls?|weighs?|planned|could|may)\b'
    r'[^.]{0,30}?\b(?:strikes?|striking|walkout|on strike|lockout|layoffs?)\b|'
    r'\b(?:strikes?|walkout|lockout|layoffs?)\b[^.]{0,15}?'
    r'\b(?:vote|voting|authorized|proposed|looms?|threatened|possible)\b',
    re.I)

# A summary can anchor a story to a town when the title does not (the
# Fenway "311 complaint" headline names a street, not a place). But a
# state-level story that merely mentions Boston must stay regional, so a
# summary-only town match is vetoed by state markers.
_STATE_LEVEL = re.compile(
    r'\b(?:massachusetts|statewide|beacon hill|state house|state senate|'
    r'state rep\w*|legislature|governor|healey|attorney general|'
    r'across the state|m\.?a\.? residents)\b', re.I)


def local_scope(title, summary="", topic=None):
    """Classify a story's geographic relevance to the local listener.

    Returns one of:
      'near'      - a directly-adjacent town (or the home town itself); keep
      'far_major' - far town but major/regional-interest; keep
      'far_local' - far town, town-level business; drop
      'regional'  - no specific town identified; keep (state/regional story)

    Only meaningful for geographic-topic stories; callers should only apply
    the 'far_local' drop inside local_news.
    """
    text = title or ""
    towns = _towns_in_text(text)
    if towns & NEAR_TOWNS:
        return "near"
    if not towns:
        # Title names no town - let a town anchoring the LEAD of the summary
        # count, unless the story reads as state-level.
        lead = (summary or "")[:250]
        if _STATE_LEVEL.search(text) or _STATE_LEVEL.search(lead):
            return "regional"
        towns = _towns_in_text(lead)
        if towns & NEAR_TOWNS:
            return "near"
    if not towns:
        # The MA-town funnel cannot see wire stories set elsewhere: a
        # Sacramento dateline on a Boston local feed has no town to match
        # and fell through as 'regional'. Named non-New-England places in
        # the title make it a national story the local feeds carried -
        # drop it from local_news. An explicit New-England marker vetoes:
        # "Florida man walks 20M steps to New England" is a story ABOUT
        # here that happens to start in Florida.
        if _non_ne_place(text) and not _NE_MARKER.search(text):
            return "not_local"
        return "regional"
    lead = (summary or "")[:400]
    if _MAJOR.search(text) or _MAJOR.search(lead) \
            or _GOV_SUIT.search(text) or _GOV_SUIT.search(lead):
        return "far_major"
    if _LABOR_ACTION.search(text) or _LABOR_ACTION.search(lead):
        return "far_local" if _LABOR_HEDGED.search(text) \
            or _LABOR_HEDGED.search(lead) else "far_major"
    return "far_local"


# --- geo-restricted deals --------------------------------------------------
#
# Doctor-of-Credit style titles lead with the eligibility bracket:
#   "[PA & MD only] ACNB $200 Checking Bonus"
#   "[Northern KY] University of Kentucky FCU $200 Bonus"
#   "[UT, CO, NM, ID, WY, TX] AmaZing Business Card Up To $1,000"
# If the bracket is a geo list and no New England state is in it, the deal
# cannot be used by either listener - drop it regardless of topic.

_STATE_CODES = {
    "al", "ak", "az", "ar", "ca", "co", "ct", "de", "fl", "ga", "hi", "id",
    "il", "in", "ia", "ks", "ky", "la", "me", "md", "ma", "mi", "mn", "ms",
    "mo", "mt", "ne", "nv", "nh", "nj", "nm", "ny", "nc", "nd", "oh", "ok",
    "or", "pa", "ri", "sc", "sd", "tn", "tx", "ut", "vt", "va", "wa", "wv",
    "wi", "wy", "dc",
}
_REGION_WORDS = {
    "northern", "southern", "eastern", "western", "central", "socal",
    "nocal", "nyc", "dmv", "tristate", "tri-state", "midwest",
    "southwest", "northwest", "southeast", "northeast", "mid-atlantic",
    "new england", "bay area", "puget sound", "tampa bay", "gulf coast",
}
# Regions the listener can actually use. Configure with PODBRIEF_DEAL_REGIONS
# (comma-separated state/region tokens the listener can act on, e.g. their
# state plus drive-to neighbors); nationwide/us tokens are always usable.
_ALWAYS_OK = {"nationwide", "national", "usa", "us", "all states", "50 states"}
_configured = {t.strip().lower() for t in
               _os.getenv("PODBRIEF_DEAL_REGIONS", "").split(",") if t.strip()}
_OK_REGION = _ALWAYS_OK | _configured

_GEO_BRACKET = re.compile(r'^\s*[\[\(]([^\]\)]+)[\]\)]')


def geo_deal_excluded(title):
    """True when a title's leading bracket restricts eligibility to regions
    outside New England. False for non-geo brackets ('[Targeted]',
    '[Expired]') and for any bracket that includes a New England state."""
    if not title:
        return False
    m = _GEO_BRACKET.match(title)
    if not m:
        return False
    inner = m.group(1).lower().strip()
    # tokenise on commas, ampersands, slashes, and ' only'
    inner_clean = re.sub(r'\bonly\b|\btargeted\b|\bexpired\b', '', inner)
    tokens = [t.strip() for t in re.split(r'[,&/]|\band\b', inner_clean)
              if t.strip()]
    geo_hits = 0
    for t in tokens:
        words = t.split()
        if t in _STATE_CODES or t in _REGION_WORDS:
            geo_hits += 1
            continue
        # "northern ky", "southern ca", "metro atlanta", "south florida"
        if (len(words) == 2
                and (words[0] in {"northern", "southern", "eastern",
                                  "western", "central", "south", "north",
                                  "east", "west", "metro", "greater"}
                     or words[1] in _STATE_CODES)):
            geo_hits += 1
    if geo_hits == 0:
        return False
    # Any recognised New-England / nationwide token keeps it.
    for t in tokens:
        if t in _OK_REGION:
            return False
        words = t.split()
        if words and words[-1] in {"ma", "massachusetts"}:
            return False
        if t in _REGION_WORDS and t in {"new england", "northeast"}:
            return False
    return True


# Out-of-region place names that mark a wire story: a Boston local feed
# carries AP copy from all over, and none of those places are in _FAR_TOWNS
# by definition. States use full names only - two-letter codes collide with
# ordinary words. New-England states and their cities are deliberately NOT
# here; a Hartford or Portland ME story stays 'regional'.
_NON_NE_STATES = frozenset({
    "alabama", "alaska", "arizona", "arkansas", "california", "colorado",
    "delaware", "florida", "georgia", "hawaii", "idaho", "illinois",
    "indiana", "iowa", "kansas", "kentucky", "louisiana", "maryland",
    "michigan", "minnesota", "mississippi", "missouri", "montana",
    "nebraska", "nevada", "new jersey", "new mexico", "new york",
    "north carolina", "north dakota", "ohio", "oklahoma", "oregon",
    "pennsylvania", "south carolina", "south dakota", "tennessee", "texas",
    "utah", "virginia", "washington", "west virginia", "wisconsin",
    "wyoming",
})
_NON_NE_CITIES = frozenset({
    "los angeles", "san francisco", "san diego", "san jose", "sacramento",
    "fresno", "long beach", "chicago", "detroit", "atlanta", "houston",
    "dallas", "austin", "san antonio", "fort worth", "phoenix", "tucson",
    "seattle", "portland", "denver", "miami", "orlando", "tampa",
    "jacksonville", "nashville", "memphis", "baltimore", "philadelphia",
    "pittsburgh", "cleveland", "columbus", "cincinnati", "indianapolis",
    "minneapolis", "st louis", "kansas city", "milwaukee", "new orleans",
    "las vegas", "salt lake city", "boise", "anchorage", "honolulu",
    "charlotte", "raleigh", "oklahoma city", "albuquerque", "des moines",
    "omaha", "louisville", "birmingham", "dayton", "virginia beach",
    "tulsa", "wichita", "scottsdale", "reno", "spokane", "tacoma",
    "santa fe", "billings", "fargo", "sioux falls", "chattanooga",
    "knoxville", "little rock", "mobile", "savannah", "charleston",
    "uc davis", "uc berkeley", "ucla", "university of phoenix",
    # New York City's boroughs - the state name is "new york" and wire copy
    # headlines the borough alone. Measured 2026-11-12: "Six dead and others
    # injured in fire at Brooklyn building" was narrated in local_news.
    "brooklyn", "queens", "bronx", "staten island", "manhattan",
    "harlem", "long island",
})
# Foreign places a US local wire carries as datelines: AP/AFP disaster and
# conflict copy set abroad. Country and capital names only - small towns
# abroad almost never headline a US feed. The _NE_MARKER veto protects
# same-named NE towns (Paris ME says "Maine" in the copy). Measured
# 2026-11-12: "22 killed in Kenya bus crash" narrated in local_news with
# scope 'regional' because no matcher knew the place.
_NON_NE_FOREIGN = frozenset({
    # Africa
    "kenya", "nigeria", "zimbabwe", "sudan", "south sudan", "ethiopia",
    "somalia", "uganda", "rwanda", "tanzania", "ghana", "congo",
    "south africa", "morocco", "algeria", "tunisia", "libya", "egypt",
    "cameroon", "mozambique", "madagascar", "nairobi", "cairo", "lagos",
    "johannesburg", "cape town", "accra", "addis ababa", "dakar",
    "kinshasa", "khartoum", "mogadishu", "kigali", "harare",
    # Middle East / Central Asia
    "syria", "lebanon", "iraq", "iran", "yemen", "israel", "gaza",
    "west bank", "saudi arabia", "qatar", "uae", "united arab emirates",
    "afghanistan", "pakistan", "turkey", "ankara", "istanbul", "tehran",
    "baghdad", "beirut", "damascus", "riyadh", "doha", "dubai",
    "abu dhabi", "jeddah", "tel aviv", "jerusalem", "kabul", "karachi",
    "islamabad", "kurdistan",
    # Asia-Pacific
    "ukraine", "russia", "china", "india", "japan", "korea", "north korea",
    "south korea", "taiwan", "philippines", "indonesia", "vietnam",
    "thailand", "cambodia", "laos", "myanmar", "bangladesh", "nepal",
    "sri lanka", "malaysia", "singapore", "mongolia", "kyiv", "moscow",
    "beijing", "shanghai", "hong kong", "tokyo", "seoul", "bangkok",
    "jakarta", "manila", "hanoi", "mumbai", "delhi", "dhaka", "pyongyang",
    # Latin America / Caribbean
    "mexico", "brazil", "argentina", "chile", "peru", "colombia",
    "venezuela", "ecuador", "bolivia", "uruguay", "paraguay", "guyana",
    "suriname", "guatemala", "honduras", "nicaragua", "el salvador",
    "costa rica", "panama", "haiti", "cuba", "jamaica", "bahamas",
    "dominican republic", "puerto rico", "trinidad", "mexico city",
    "sao paulo", "rio de janeiro", "buenos aires", "santiago", "lima",
    "bogota", "caracas", "quito", "havana", "san juan", "port-au-prince",
    # Europe - capitals and countries that headline wire copy
    "london", "paris", "berlin", "madrid", "rome", "amsterdam",
    "brussels", "vienna", "stockholm", "oslo", "copenhagen", "helsinki",
    "dublin", "lisbon", "athens", "warsaw", "prague", "budapest",
    "bucharest", "belgrade", "sofia", "zagreb", "bratislava", "vilnius",
    "riga", "tallinn", "france", "germany", "italy", "spain", "portugal",
    "greece", "poland", "romania", "hungary", "austria", "switzerland",
    "sweden", "norway", "denmark", "finland", "iceland", "ireland",
    "belgium", "netherlands", "luxembourg", "croatia", "serbia",
    "bulgaria", "ukraine", "belarus", "czechia", "slovakia", "slovenia",
    "estonia", "latvia", "lithuania", "moldova", "albania", "kosovo",
    "bosnia", "montenegro", "north macedonia", "cyprus", "malta",
    "united kingdom", "britain", "england", "scotland", "wales",
    "northern ireland", "european union",
    # Oceania
    "australia", "new zealand", "fiji", "papua new guinea", "sydney",
    "melbourne", "brisbane", "auckland", "wellington", "canberra",
    # Canada - non-NE despite the shared border; a Toronto crime story is
    # as far as a Chicago one for a New England listener
    "canada", "toronto", "montreal", "vancouver", "ottawa", "calgary",
    "edmonton", "winnipeg", "quebec",
})
# Words that keep the story regional even when a non-NE place is named -
# the story is about here, it merely mentions there.
_NE_MARKER = re.compile(
    r'\b(?:massachusetts|new england|northeast|new hampshire|maine|vermont|'
    r'connecticut|rhode island|boston)\b', re.I)
# A place token followed by a street suffix is an address, not a dateline:
# "Washington Street" is a Boston street, not the state or the capital.
_STREET_SUFFIX = re.compile(
    r'^\s+(?:street|st\.?|avenue|ave\.?|road|rd\.?|boulevard|blvd\.?|'
    r'drive|dr\.?|highway|route|square|sq\.?|lane|ln\.?|court|ct\.?)\b',
    re.I)

# Wire-style dateline abbreviations the place sets cannot see: "Vienna, Ga."
# or "L.A." never reach "georgia"/"los angeles" without expansion. Measured
# 2026-10-05: three blotter stories ("Shooting in Vienna, Ga.", "Bus Driver
# in L.A.") went untagged and unrouted on this gap. Longest-first ordering so
# " l.a." is consumed before " la." can see its tail. Only non-NE places
# belong here - this feeds both the not_local drop and the routine_crime
# anchor, and NE abbreviations (Ma., Ct., N.H.) must NOT expand or local
# stories would silently exclude themselves. Ambiguous abbrevs are skipped
# on purpose: "mo." (months), "in.", "or.", "ok.", "me.", "ut." all collide
# with ordinary words.
_PLACE_ABBREV = {
    "l.a.": "los angeles", "n.y.c.": "new york", "s.f.": "san francisco",
    "d.c.": "washington", "w.va.": "west virginia", "n.j.": "new jersey",
    "n.m.": "new mexico", "n.y.": "new york", "n.c.": "north carolina",
    "n.d.": "north dakota", "s.c.": "south carolina", "s.d.": "south dakota",
    "ga.": "georgia", "fla.": "florida", "ala.": "alabama", "ariz.": "arizona",
    "ark.": "arkansas", "calif.": "california", "colo.": "colorado",
    "del.": "delaware", "ill.": "illinois", "ind.": "indiana",
    "kan.": "kansas", "ky.": "kentucky", "la.": "louisiana",
    "md.": "maryland", "mich.": "michigan", "minn.": "minnesota",
    "miss.": "mississippi", "mont.": "montana", "neb.": "nebraska",
    "nev.": "nevada", "okla.": "oklahoma", "ore.": "oregon",
    "pa.": "pennsylvania", "tenn.": "tennessee", "tex.": "texas",
    "va.": "virginia", "wash.": "washington", "wis.": "wisconsin",
    "wyo.": "wyoming",
}


def _non_ne_place(text):
    """A recognized non-New-England place name in the text, matched as whole
    words; tokens followed by a street suffix are addresses, not places."""
    if not text:
        return False
    tl = f" {text.lower()} "
    # Expand dateline abbreviations ("vienna, ga." -> " georgia") so the
    # whole-word matcher below can see them. Sorted longest-first so
    # " l.a." is consumed before " la." can match inside it.
    for ab in sorted(_PLACE_ABBREV, key=len, reverse=True):
        if " " + ab in tl:
            tl = tl.replace(" " + ab, " " + _PLACE_ABBREV[ab] + " ")
    for place in _NON_NE_STATES | _NON_NE_CITIES | _NON_NE_FOREIGN:
        for needle in (f" {place} ", f" {place}:", f" {place},",
                       f" {place}-", f" {place}'", f" {place}’",
                       f" {place}s "):
            idx = tl.find(needle)
            if idx < 0:
                continue
            if _STREET_SUFFIX.match(tl[idx + len(place) + 1:]):
                continue
            return True
        if tl.strip().endswith(" " + place):
            return True
    return False


def drop_reason(title, summary="", topic=None):
    """Selection-time drop reason, or None to keep.

    'far_local'       - far-town municipal story inside local_news
    'geo_restricted'  - deal/offer with a state list excluding New England
    'not_local'       - wire story set outside New England carried by a
                        local feed (no MA town to match)
    """
    if geo_deal_excluded(title):
        return "geo_restricted"
    if topic == "local_news":
        scope = local_scope(title, summary)
        if scope in ("far_local", "not_local"):
            return scope
    return None


# Police-blotter shapes. Narrower than _MAJOR on purpose: _MAJOR is a KEEP
# rule inside the local funnel ("a far town's shooting still matters
# regionally"), while this set feeds a content-class preference - stories a
# listener marked boring in aggregate. Court/policy words (indict, sue,
# verdict) stay out: they scale to national news.
_ROUTINE_CRIME = re.compile(
    r'\b(?:murder\w*|homicide|manslaughter|shooting|shot\b|stab\w+|'
    r'assault|robber\w*|carjack\w*|arson|kidnap\w*|manhunt|arraign\w*|'
    r'hit[- ]and[- ]run|fatal (?:crash|accident|shooting|stabbing|attack)|'
    r'struck and killed|body found|found dead|deadly (?:shooting|crash|'
    r'stabbing|attack)|charged with (?:murder|manslaughter|rape|robbery|'
    r'assault)|officer[- ]involved shooting|drunken? driving|\bdui\b)\b',
    re.I)

# Events with their own national weight - a school shooting or serial killer
# is not a blotter item no matter where it happens.
_CRIME_BIG_EVENT = re.compile(
    r'\b(?:mass shooting|mass killing|school shooting|serial kill\w*|'
    r'active shooter|rampage|terroris\w+|terror attack|assassinat\w+|'
    r'\d+ (?:people|victims?) (?:killed|dead|shot)|kills? \d+)\b', re.I)

# Civic framing in the title means the story is ABOUT the policy, not the
# crime: "Tennessee governor suspends executions", "family sues ICE agent",
# "sexual assault law push". Measured 2026-10-02: matching the summary as
# well as the title tagged all three on their background facts.
_CIVIC_FRAME = re.compile(
    r'\b(?:sues?|suing|sued|lawsuit|bill\b|legislat\w*|governor|'
    r'lawmakers?|policy|signs|vetoes?|push to|referendum|ballot|'
    r'executions?\b|parole|pardon|exonerat\w*)\b', re.I)

# The crime is the backdrop, not the story: "mother turns to IVF after
# losing two children in fatal crash" is a fertility feature.
_HUMAN_INTEREST_FRAME = re.compile(
    r'\b(?:after losing|turns to|copes? with|grie(?:f|ves|ving)|'
    r'in memory of|memorial to|honou?rs? (?:his|her|their)|'
    r'remembering)\b', re.I)


def routine_crime_tag(title, summary=""):
    """A police-blotter story anchored outside New England.

    Non-local crime is the textbook 'common but uninteresting' class: the
    volume is high, the details interchangeable, and nothing about it is
    actionable for the listener. Title-only matching: summaries
    recount the underlying crime for civic stories ("convicted of murder"
    tagged the Tennessee executions-suspension story on a first pass). Local
    crime and national-scale events are deliberately out - the tag exists to
    carry a per-listener content-class preference, not to decide relevance.
    """
    text = title or ""
    if not text:
        return False
    if not _ROUTINE_CRIME.search(text):
        return False
    if (_CRIME_BIG_EVENT.search(text) or _CIVIC_FRAME.search(text)
            or _HUMAN_INTEREST_FRAME.search(text)):
        return False
    if _non_ne_place(text) and not _NE_MARKER.search(text):
        return True
    # Title says only "in the US" or nothing - anchor on a place in the
    # summary lead instead. Measured 2026-10-05: +6 stories in 3 days
    # ("Girl, 12, fatally shot in US" is set in Baltimore), all plausible
    # blotter-class. Only the PLACE reads the summary; the crime word stays
    # title-only, which is the half that false-tagged civic stories before.
    lead = (summary or "")[:250]
    return bool(_non_ne_place(lead)) and not _NE_MARKER.search(
        text + " " + lead)
