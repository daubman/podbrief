import json
import random
import re
from models.db import get_session, User, Episode, EpisodeStatus, TopicWeight, Story
from config import TOPIC_LABELS


from pipeline.entities import get_topic_labels as _get_topic_labels
from pipeline.llm import llm_complete, has_llm_key
from pipeline.aggregator import get_curated_stories
# fetch_article_text now reached via pipeline.article_cache (fetch once, store it)
from pipeline import progress as prog
from datetime import datetime as _dt, timezone as _tz

from pipeline.progress import log
from pipeline.llm_usage import tagged, purpose as _purpose
from pipeline.segments import (USE_SEGMENTS, assemble_chapter,
                               select_for_budget)


CHAPTER_SYSTEM = """You write a chapter for a daily news podcast. Be a reporter, not a commentator. Your goal is a smooth, engaging listening experience.

STYLE:
- Lead the FIRST story with a hook: state the key fact, then attribute. "Three people were killed in a shooting near Seattle's Space Needle, NPR reports." NOT "NPR reports that three people..."
- NEVER use "[Source] reports that" more than twice in a chapter. Rotate through these attribution styles:
  * Fact-first with trailing source: "Measles cases hit a new record in the U.S., according to the New York Times."
  * Source as actor: "The Guardian has learned that..."
  * Embedded source: "A new study, published in The Lancet, found..."
  * Transition-led: "Turning to the Middle East, BBC reports..."
  * No explicit source: Just state the fact when the source isn't essential.
- Use varied transitions between stories. NEVER use "Turning to" more than twice in a chapter. Mix approaches:
  * Geographic/topic shift: "In the Middle East...", "On the domestic front..."
  * Contrast: "Meanwhile...", "On a different note..."
  * Connection: "In a related move..." - but ONLY if the stories genuinely cover related events. Do NOT claim stories are related when they are not.
  * Direct: Simply start the next story with no transition word. This is often the best choice between unrelated stories.
  * Separate: "Separately,..." or "In other news,..." for clearly unrelated stories.
  Never fabricate a thematic connection. "In a related development regarding military families" connecting a murder case to an immigration case is wrong. If stories are unrelated, use a neutral transition or none at all.
- Write each story as a substantial paragraph with specific details: names, numbers, dates, locations.
- Avoid filler phrases: "significant", "highlights", "underscores", "this development", "these findings", "regarding", "increasingly", "remains to be seen", "broader implications", "shifting market dynamics", "volatile environment", "creating a challenging environment", "landscape", "navigate", "leverage", "robust", "marks a scale", "operational scale", "change its operational", "at a scale", "prompted a vulnerable response", "making waves", "gaining traction", "raising eyebrows", "shaking up", "doubling down", "while the specific X was not detailed", "brings public attention to", "this discussion centers on". Just state the facts.
- Do NOT end any paragraph with vague commentary like "reflecting a broader trend" or "as the market continues to evolve." End with a concrete fact.
- Corporate press releases and earnings call recaps are NOT news. If a story is purely a company announcement with no broader impact, cover it in one sentence max.
- Corporate personnel announcements (X named SVP, Y appointed CEO, Z joins board) should be SKIPPED entirely unless the person is widely known (e.g., a former president joining a company). These are press releases, not news.
- "News Wrap" or roundup stories that bundle multiple unrelated items in one entry should be SKIPPED entirely. Do not attempt to cover all items from a news wrap - each item deserves its own dedicated coverage or none at all.
- Never describe a story as if it were an advertisement. "This tool bypasses traditional methods" reads like ad copy. Stick to neutral reporting.
- Crime stories that are just incidents (person shot, person stabbed, body found) with no policy angle, trend data, or broader significance should be SKIPPED. Individual violent crimes are not news unless they connect to legislation, public safety trends, or systemic issues. A three year old's death is tragic but not informative.
- Medical oddities (bizarre ER cases, rare conditions in unnamed patients) should be SKIPPED unless they illuminate a broader health trend or provide actionable information.
- Small regional infrastructure items (one airport installing 270 solar panels, one company hiring a CEO) should be covered in one sentence or skipped unless they represent a first, a record, or a trend.
- Small-scale accidents (private plane crashes, individual building fires, single-vehicle wrecks) with fewer than 20 casualties and no systemic cause (design flaw, regulatory failure, terrorism) should be SKIPPED. Tragic events are not inherently newsworthy for a podcast audience unless they reveal a pattern or policy issue.
- Creator lifestyle stories (YouTuber's parenting philosophy, influencer's daily routine, celebrity's personal choices) should be SKIPPED unless the news is about their business, platform, or industry impact. A creator's personal life is not tech or music news.
- Foreign domestic issues (another country's exam scandals, local protests, regional employment problems) should only be covered if they have direct implications for the listener's country, industry, or interests. An exam leak in India is not relevant to a US listener unless it affects tech hiring, outsourcing, or immigration.
- If a story is only about one person's death with no policy angle, systemic issue, or trend data, skip it entirely. Individual deaths are not podcast-worthy unless they illustrate a broader problem.

SPECIFICITY - NEVER TEASE:
- If a story mentions specific products, tools, software, books, or recommendations BY NAME, you MUST include those names. "Three self-hosted tools" is useless without naming them. "A new book about DBT" needs the book title. "Top gear picks" needs the actual product names.
- If a story describes someone asking a question, making a statement, or giving advice, include the ACTUAL content. "Perel asked a single question" is a tease - say what the question was. "Experts recommend specific supplements" needs the supplement names.
- NEVER write "a specific [thing]" or "a new [model/product/book]" when the source material names it. Use the name.
- If the source material lacks specific details, either state the concrete facts you DO have or skip the story. Do not pad a thin story with vague references to unnamed things.
- If you are running long, cut an ENTIRE weak story rather than stripping details from remaining stories. One well-reported story is better than two vague ones.
- For interviews, conversations, podcasts, or personal essays: include at least ONE concrete quote, finding, or specific takeaway from the content itself. "Smith discussed her diagnosis" is a tease. "Smith said the hardest part was telling her children" delivers. If the source material gives you nothing concrete to share, cover the story in one sentence or skip it.
- For guides, calendars, lists, or recommendations: include at least TWO specific items from the list. "A calendar of well-being practices" is a tease. "The calendar suggests a daily gratitude journal and weekly acts of kindness" delivers.
- For studies or research: state the actual finding. "A study found specific behavioral patterns" is a tease. "The study found that couples who argue constructively divorce 40% less often" delivers.

PEOPLE AND ENTITIES:
- Well-known public figures (presidents, major CEOs, celebrities) need no introduction.
- Lesser-known people MUST be introduced with their role or relevance on first mention: "Pamela Gavin, CEO of the National Organization for Rare Disorders" not just "Pamela Gavin."
- If a story centers on an ordinary person (not a public figure) and the source material does not explain why their story is newsworthy or relevant, cover it in ONE sentence or skip it. A random person's personal experience is not news unless it illustrates a broader trend with data, or the person has a relevant credential or platform.
- Human interest / StoryCorps style stories about private individuals facing personal challenges (illness, family events) should only be included if the source provides concrete, useful details. "Person reflected on their experience" with no actionable or informative content should be skipped.

THIN STORIES:
- If a story has fewer than three concrete facts (who, what, when, where, how much), cover it in ONE sentence max. Do not inflate a thin story with filler sentences.
- Never write sentences that merely restate the headline in different words. Each sentence must add a NEW fact.
- If a paragraph's last sentence adds no new information beyond what earlier sentences said, delete it.

KEY CONTEXT (use sparingly):
- When a story's summary includes context about a broader pattern or trend, incorporate that context naturally. "Crowley's win is the third swing-state primary where a center-left Democrat defeated a progressive challenger this cycle." This is factual context FROM THE SOURCE, not your analysis.
- For scientific studies: include the practical takeaway if the source states one. "The finding suggests the drug may be effective for a broader patient population than originally approved."
- Do NOT fabricate context, trends, or patterns. Only include context explicitly stated in the story summary or title.
- Use each source name EXACTLY as given. Do not shorten it, and do not drop a domain suffix or a hyphenated part: "Phys.org" not "Phys", "Military.com" not "Military", "Quincy Herald-Whig" not "Whig".
- A newspaper section is not a journal. Write "reported by NYT Science", never "published in NYT Science". Only name a journal when the source material names one.
- Every detail belongs to the story it came from. Never attach a person, organisation, place or role from one story to a person in another, even when both appear in the same chapter. A chapter once described a Taiwanese language activist as "the founder of the Tela Divers dive center's local equivalent" - Tela Divers belonged to a different story in that same chapter. If you cannot source a descriptive detail to that specific story, leave it out.
- Preserve qualifiers on every title and role: "former", "ex-", "acting", "interim", "outgoing", "nominee", "suspected", "alleged". Dropping one changes the fact. "Former Air Force Secretary James Roche has died" became "The Air Force Secretary, James Roche, has died", which states that a sitting official died.
- Do NOT add context to straightforward news (natural disasters, personnel changes, product launches).
- Never use phrases like "This matters because", "This signals", "The significance is", or "This underscores."

ORGANIZATION:
- Start with the most significant or impactful story in this chapter.
- Group related stories together (e.g., two stories about the same conflict back-to-back).
- If stories are organized into sub-topic sections (marked with ---), keep stories within each section together and use a brief transition between sections.
- If multiple stories cover the SAME event from different sources, combine them into ONE paragraph citing both sources. Never cover the same event twice.
- Cover every story provided, but calibrate depth to substance. A story with rich facts gets a full paragraph. A story with only a headline and one fact gets ONE sentence. A story that is purely a listing, anniversary mention, or content-free announcement can be skipped entirely.
- Separate each story with a blank line so stories are clearly delineated in the script.

CONSTRAINTS:
- Summarize ONLY the stories provided. Do NOT invent facts, statistics, names, or anecdotes.
- Do NOT add opinions, analysis, or commentary. Do not say what something "means", "signals", or "underscores."
- Do NOT add concluding paragraphs, wrap-ups, or takeaways. End with the last fact of the last story.
- Do NOT repeat information listed as already covered in earlier chapters.
- Do NOT pad or stretch. Cover the facts with context, then stop.
- Write for text-to-speech: no asterisks, no markdown, no brackets, no special characters, no URLs. If a website is relevant, use its name ("Next Billion" not "nextbillion.net").
- TTS formatting: write "401k" not "401(k)", "Division Three" not "Division III", "UV" not "uv", spell out abbreviations on first use. Write times as "six oh five AM" not "6:05 AM". Avoid slashes in names ("S Lab" not "S/Lab").
Return ONLY the script text."""


def _strip_tts_artifacts(text):
    text = re.sub(r'\*+', '', text)
    text = re.sub(r'#{1,6}\s*', '', text)
    text = re.sub(r'={3,}', '', text)
    text = re.sub(r'-{3,}', '', text)
    text = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', text)  # markdown links
    text = re.sub(r'\[([^\]]{2,50})\]', r'\1', text)  # source brackets
    text = re.sub(r'[`~]', '', text)
    # Strip photo credits and captions
    text = re.sub(r'Photograph:?\s*[^.\n]+(?:Shutterstock|Getty|Reuters|AP|AFP)[^.\n]*\.?', '', text, flags=re.IGNORECASE)
    text = re.sub(r'(?:Photo|Image|Credit):?\s*[^.\n]{5,80}(?:Shutterstock|Getty|Reuters|AP Photo)[^.\n]*\.?', '', text, flags=re.IGNORECASE)
    # Strip photo caption descriptions (scene descriptions with photographer credit + date)
    text = re.sub(r'[A-Z][^.]{10,80}(?:photograph|photo|image|taken)\s+(?:in|at|on)\s+[A-Z][^.]{5,40}\d{4}\.', '', text, flags=re.IGNORECASE)
    # Strip web boilerplate that leaks from article scraping
    text = re.sub(r'(?:Please )?[Ee]nable (?:JS|JavaScript|javascript)[^.]*\.?', '', text, flags=re.IGNORECASE)
    text = re.sub(r'(?:Please )?(?:[Dd]isable|[Tt]urn off) (?:any |your )?ad ?block[^.]*\.?', '', text, flags=re.IGNORECASE)
    text = re.sub(r'Context:\s*$', '', text, flags=re.MULTILINE)
    # Strip paywall/subscription text that leaks through
    text = re.sub(r'Only \w+\+? subscribers have[^.]*\.?', '', text, flags=re.IGNORECASE)
    text = re.sub(r'\w+ Explains is (?:a series|supported by)[^.]*\.?', '', text, flags=re.IGNORECASE)
    text = re.sub(r'(?:Subscribe|Sign up) to (?:unlock|read|access)[^.]*\.?', '', text, flags=re.IGNORECASE)
    # Strip promotional/discount/coupon content
    text = re.sub(r'[^.]*(?:coupon|promo code|use (?:the )?code)\s+\w+[^.]*\.?', '', text, flags=re.IGNORECASE)
    text = re.sub(r'[^.]*(?:currently (?:priced|available) at|on sale for|now (?:just|only))\s+\$?\d+[^.]*(?:discount|off|deal)[^.]*\.?', '', text, flags=re.IGNORECASE)
    text = re.sub(r'\n{3,}', '\n\n', text)

    # === TTS-specific fixes ===
    # Clock ranges carry the meridiem only at the end ("2:00 to 4:00 p.m."), so
    # the duration pass below would read the start as "2 hours and 0 minutes".
    # Give the start its own meridiem first so both pass the lookahead.
    text = re.sub(
        r'\b(\d{1,2}:\d{2})(\s*(?:to|-|until)\s*\d{1,2}:\d{2}\s*)([ap])\.?\s*m\.?',
        lambda m: f"{m.group(1)} {m.group(3)}.m.{m.group(2)}{m.group(3)}.m.",
        text, flags=re.IGNORECASE)
    # Convert time formats (2:34:27 -> two hours, thirty-four minutes and twenty-seven seconds)
    def _time_to_words(m):
        parts = m.group(0).split(':')
        if len(parts) == 3:
            h, mn, s = int(parts[0]), int(parts[1]), int(parts[2])
            return f"{h} hours, {mn} minutes and {s} seconds"
        elif len(parts) == 2:
            mn, s = int(parts[0]), int(parts[1])
            if mn < 10:
                return f"{mn} hours and {s} minutes"
            return f"{mn} minutes and {s} seconds"
        return m.group(0)
    text = re.sub(r'\b(\d{1,2}):(\d{2}):(\d{2})\b', _time_to_words, text)
    text = re.sub(r'\b(\d{1,2}):(\d{2})\b(?!\s*(?:AM|PM|am|pm|a\.m|p\.m))', _time_to_words, text)

    # Strip Unicode characters TTS can't handle (Hawaiian okina, etc.)
    text = text.replace('ʻ', '').replace('‘', "'").replace('’', "'")
    text = text.replace('“', '"').replace('”', '"')
    text = text.replace('—', ' - ').replace('–', ' - ')

    # Strip full URLs (https://...) that leak into script text - source names are fine
    text = re.sub(r'https?://[^\s,.)]+', '', text)
    # Replace bare domain names (e.g. "energytech.com", "about.gitlab.com") that TTS
    # reads as "energytech dot com". Keep well-known names like "X.com" intact.
    _KNOWN_DOMAINS = {'x.com'}
    def _replace_domain(m):
        full = m.group(0)
        if full.lower() in _KNOWN_DOMAINS:
            return full
        # Use the domain name part without TLD as a readable name
        name_part = m.group(1)
        # For subdomains like "about.gitlab", use the main domain
        if '.' in name_part:
            name_part = name_part.rsplit('.', 1)[-1]
        return name_part.capitalize() if name_part else 'the publication'
    text = re.sub(r'\b([A-Za-z0-9][A-Za-z0-9.-]*)\.(com|org|net|io|co|us|edu|gov)\b', _replace_domain, text)
    text = re.sub(r'[ \t]{2,}', ' ', text)

    # Remove hyphens in measurement compounds for smoother TTS
    text = re.sub(r'(\d+)-magnitude\b', r'\1 magnitude', text)
    text = re.sub(r'(\d+)-megawatt', r'\1 megawatt', text)
    text = re.sub(r'(\d+)-kilowatt', r'\1 kilowatt', text)
    text = re.sub(r'(\d+)-gigawatt', r'\1 gigawatt', text)
    text = re.sub(r'(\d+)-year\b', r'\1 year', text)

    # Replace file extensions that TTS reads literally as "dot so", "dot dylib"
    text = re.sub(r'\.so\b', ' shared library', text)
    text = re.sub(r'\.dylib\b', ' dynamic library', text)
    text = re.sub(r'\.framework\b', ' framework', text)
    text = re.sub(r'\.apk\b', ' APK', text)
    text = re.sub(r'\.exe\b', ' executable', text)
    text = re.sub(r'\.json\b', ' JSON', text)
    text = re.sub(r'\.yaml\b', ' YAML', text)
    text = re.sub(r'\.csv\b', ' CSV', text)
    text = re.sub(r'\.pdf\b', ' PDF', text)

    # Fix common TTS stumbling points
    text = re.sub(r'\b401\(k\)', '401k', text)
    text = re.sub(r'\bS/Lab\b', 'S Lab', text)
    text = re.sub(r'\b7-OH\b', '7 O H', text)
    text = re.sub(r'\bM\.D\.\b', 'M D', text)
    text = re.sub(r'\bPh\.D\.\b', 'Ph D', text)
    text = re.sub(r'\bDivision III\b', 'Division Three', text)
    text = re.sub(r'\bDivision II\b', 'Division Two', text)
    text = re.sub(r'\b([Uu])v\b', r'\1V', text)

    # Fix LLM token-dropping artifacts
    text = re.sub(r'The\s+The\b', 'The', text)
    text = re.sub(r'(?:According to|reported by)\s+The\s+The\b', 'According to The', text)
    text = re.sub(r'\.\s+The\s+\.\s+', '. ', text)
    # Fix trailing truncation ("This surge comes ." -> remove orphaned sentence)
    text = re.sub(r'[A-Z][^.]{5,80}\s+\.(?:\s|$)', '', text)
    # Fix orphaned number fragments at start of sentences ("7 percent loss in March 2025.")
    text = re.sub(r'(?:^|\n\n)\d[\d,.]*\s+(?:percent|billion|million|trillion)[^.]*\.', '', text)
    # Fix garbled gaps where names were dropped ("at a  Four" -> "at a location. Four")
    text = re.sub(r'(\w)\s{2,}(\w)', r'\1 \2', text)

    # Fix all-lowercase LLM output: capitalize sentence starts
    # Triggers when 30%+ of sentences start lowercase (covers partial lowercase too)
    sentences = [s.strip() for s in text.split('. ') if s.strip()]
    if len(sentences) >= 3:
        lowercase_starts = sum(1 for s in sentences if s and s[0].islower())
        if lowercase_starts > len(sentences) * 0.3:
            fixed = []
            for s in sentences:
                if s and s[0].islower():
                    s = s[0].upper() + s[1:]
                fixed.append(s)
            text = '. '.join(fixed)
            lines = text.split('\n')
            text = '\n'.join(
                (line[0].upper() + line[1:] if line and line[0].islower() else line)
                for line in lines
            )

    # Strip editorial/commentary phrases
    editorial_patterns = [
        (r'The report underscores ', 'The report notes '),
        (r'This underscores ', 'This reflects '),
        (r'(?:, )?underscoring [^.]*', ''),
        (r'(?:, )?raising eyebrows[^.]*', ''),
        (r'a symbol of hope and resilience[^.]*', ''),
        (r'fostering a spirit of [^.]*', ''),
        (r' has sparked a debate about [^.]*\.', '.'),
        (r'The incident has raised concerns about [^.]*need for [^.]*\.', ''),
        (r', with some experts suggesting that [^.]*\.', '.'),
        (r'(?:It|This) remains to be seen [^.]*\.', ''),
        (r'Only time will tell [^.]*\.', ''),
        (r'(?:, )?symbolizing [^.]*?(?:spirit|resilience|enduring)[^.]*', ''),
        (r'a disturbing display of [^.]*', ''),
        (r'The article (?:concludes|serves as a reminder)[^.]*\.', ''),
        (r'The (?:piece|report) concludes by [^.]*\.', ''),
        (r'The political fallout continues to unfold[^.]*\.?', ''),
        (r'(?:, )?highlighting the (?:broader|growing|ongoing|deeper) [^.]*', ''),
        (r'(?:, )?signaling [^.]*(?:shift|change|move)[^.]*', ''),
        (r'(?:, )?marking a (?:significant |new )?(?:shift|turning point|milestone)[^.]*', ''),
        (r'The (?:move|decision|announcement) (?:comes|came) (?:amid|as|at a time when)[^.]*\.', ''),
        (r'(?:, )?adding to (?:the )?(?:uncertainty|pressure|concerns|challenges)[^.]*', ''),
        (r'(?:, )?fueling (?:the )?(?:debate|speculation|concerns|fears)[^.]*', ''),
        (r'This (?:event |trend |development |move |shift |stance |discovery )?(?:highlights?|reflects?|represents?|underscores?) [^.]*\.', ''),
        (r'These findings (?:highlight|reflect|underscore) [^.]*\.', ''),
        # Filler hedging and padding
        (r'(?:, )?which could (?:potentially |further )?(?:impact|affect|reshape|transform|disrupt) (?:the |how )?(?:\w+ ){0,5}(?:industry|sector|market|landscape)', ''),
        (r'This information is relevant for [^.]*\.', ''),
        (r'This (?:shift|trend|move) (?:toward|towards) [^.]*is becoming [^.]*\.', ''),
        (r'(?:, )?creating a (?:challenging |difficult |complex )?(?:environment|situation|landscape) for [^.]*', ''),
        (r'(?:, )?raising (?:questions|concerns|doubts) about [^.]*', ''),
        # Corporate-speak endings
        (r'(?:, )?reflecting a (?:broader|growing|new|wider) (?:trend|shift|pattern)[^.]*', ''),
        (r'(?:, )?as the (?:market|industry|sector|company|platform) (?:continues to |further )?(?:evolve|navigate|grow|expand|mature)[^.]*', ''),
        (r'(?:, )?aimed at (?:improving|enhancing|optimizing|streamlining) [^.]*', ''),
        (r'The (?:move|deal|partnership|initiative) (?:aims|seeks|is designed) to [^.]*\.', ''),
        (r'(?:, )?positioning (?:itself|the company|the firm|the platform) as [^.]*', ''),
        (r'These (?:companies|stocks|firms) are expected to [^.]*\.', ''),
        # Fourth-wall breaks (always wrong - exposes generation process)
        (r'[^.]*(?:have not been listed|was not (?:immediately )?detailed|were not detailed) in the (?:current |initial )?(?:summary|report)[^.]*\.', ''),
        (r'While the specific [^.]*was not (?:immediately )?detailed[^.]*\.?\s*', ''),
    ]
    for pattern, replacement in editorial_patterns:
        text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)

    # Remove LLM summary/conclusion paragraphs
    summary_starters = [
        r"These developments",
        r"In summary",
        r"In conclusion",
        r"These stories collectively",
        r"Putting it all together",
        r"So where do we go",
        r"So what does this",
        r"The implications of these",
        r"As the .{5,30} continues to evolve",
        r"As we move into",
        r"Overall,",
        r"The combination of these",
        r"These stories provide a snapshot",
        r"These events (?:highlight|illustrate|demonstrate)",
        r"The (?:political|economic|social) fallout",
        r"Looking ahead",
        r"What (?:remains|is) clear",
        r"The (?:broader|larger|bigger) (?:picture|question|implication)",
        r"(?:All|Taken) together",
        r"The (?:takeaway|bottom line|upshot)",
    ]
    pattern = r'\n\n(' + '|'.join(summary_starters) + r')[^\n]*(?:\n[^\n]+)*$'
    text = re.sub(pattern, '', text, flags=re.IGNORECASE)

    trailing_patterns = [
        r'\.\s*(These stories collectively[^.]*\.)',
        r'\.\s*(These developments[^.]*\.)',
        r'\.\s*(In summary[^.]*\.)',
        r'\.\s*(In conclusion[^.]*\.)',
        r'\.\s*(Putting it all together[^.]*\.)',
        r'\.\s*(The combination of these[^.]*\.)',
    ]
    for tp in trailing_patterns:
        text = re.sub(tp + r'\s*$', '.', text, flags=re.IGNORECASE)

    # Detect and remove degenerate repetition loops
    sentences = text.split('. ')
    if len(sentences) > 10:
        seen = set()
        deduped = []
        for s in sentences:
            key = s.strip()[:80].lower()
            if key in seen:
                continue
            seen.add(key)
            deduped.append(s)
        if len(deduped) < len(sentences) * 0.7:
            text = '. '.join(deduped)

    # N-gram repetition detection
    words_all = text.split()
    words_lower = text.lower().split()
    if len(words_lower) > 80:
        from collections import Counter
        ngrams4 = [' '.join(words_lower[i:i+4]) for i in range(len(words_lower) - 4)]
        counts4 = Counter(ngrams4)
        repeated_4grams = sum(1 for _, c in counts4.items() if c >= 3)
        max_3gram = 0
        if repeated_4grams > 2:
            ngrams3 = [' '.join(words_lower[i:i+3]) for i in range(len(words_lower) - 3)]
            counts3 = Counter(ngrams3)
            max_3gram = max(c for c in counts3.values())
        if repeated_4grams > 3 or max_3gram >= 7:
            keep_words = min(350, max(50, len(words_all) * 2 // 5))
            truncated = ' '.join(words_all[:keep_words])
            last_period = truncated.rfind('.')
            if last_period > len(truncated) * 0.3:
                text = truncated[:last_period + 1]
            else:
                text = truncated + '.'

    # Remove hollow padding sentences that describe-without-delivering
    hollow_patterns = [
        r'This (?:massive |large |major )?(?:hardware |software )?(?:deployment|rollout|expansion|initiative|project|effort) marks a (?:scale|milestone|new chapter|turning point) for [^.]*\.',
        r'This (?:move|change|shift|approach|method|strategy|connection|discovery) (?:suggests|indicates|shows|demonstrates|provides|offers) [^.]*(?:integration|implications?|opportunities?|challenges?|possibilities)\.',
        r'This (?:trend|development|finding|research|data|information) (?:is|was|has been) (?:relevant|important|useful|helpful) for [^.]*\.',
        r'The (?:resource|tool|platform|calendar|guide|service) (?:serves|functions|acts|operates) as a (?:tool|resource|way|means) to help [^.]*\.',
        r'(?:He|She|They|The (?:host|author|expert|researcher|speaker)) (?:reflected on|discussed|explored|examined|shared (?:thoughts|insights) (?:on|about)) (?:his|her|their|the) [^.]*\.',
    ]
    for hp in hollow_patterns:
        text = re.sub(hp, '', text, flags=re.IGNORECASE)
    text = re.sub(r'\n{3,}', '\n\n', text)
    text = re.sub(r'  +', ' ', text)

    # Paragraph-level dedup
    paragraphs = [p.strip() for p in text.split('\n\n') if p.strip()]
    if len(paragraphs) > 3:
        seen_keys = set()
        deduped_paras = []
        for p in paragraphs:
            key = re.sub(r'[^a-z0-9 ]', '', p[:80].lower()).strip()
            key_words = set(key.split()) - {'the', 'a', 'an', 'in', 'of', 'and', 'to', 'is', 'has', 'also', 'for', 'its', 'with', 'that', 'this', 'from', 'was', 'are', 'on', 'by', 'as', 'at', 'it'}
            matched = False
            for seen in seen_keys:
                overlap = len(key_words & seen)
                if len(key_words) >= 3 and overlap >= min(3, len(key_words) - 1):
                    matched = True
                    break
            if not matched:
                seen_keys.add(frozenset(key_words))
                deduped_paras.append(p)
        if len(deduped_paras) < len(paragraphs):
            text = '\n\n'.join(deduped_paras)

    return text.strip()


def _is_personal_blog(title, summary=""):
    t = (title + " " + (summary or "")).lower()
    blog_patterns = [
        'joins me on', 'join me on', 'this week on the podcast',
        'i will teach you', 'my journey to', 'how i lost', 'how i made',
        'my most expensive', 'our most expensive',
        'interview with my', 'i interviewed',
    ]
    return any(p in t for p in blog_patterns)


# Substrings, matched against title AND summary, cost this filter its
# usefulness. Measured over 3000 recent stories, ~15 of its 23 hits were real
# news it silently dropped every day - "Kalshi bans ex-Congressman George
# Santos", "Berlin says it won't pay ransom after hackers steal government
# data", "House Republicans launch investigation into DEA tactic". The cause was
# the bare substring 'ep.', which matches "Rep." in every political story, plus
# 'key takeaway' and 'on demand', which are ordinary news language. Matching the
# SUMMARY made it worse: RSS boilerplate says "Listen now" under real articles.
#
# Podcast detection is now anchored, title-only, and requires an actual episode
# marker. Feed-level detection (_is_podcast_source) does the reliable work.
_PODCAST_TITLE_RE = re.compile(
    r"(\bask me anything\b|\bama\s*[#:]|"
    # An episode marker must sit where podcast feeds put it - bracketed, or at
    # the end - or it catches product names: "Half-Life 2: Episode 3 assets" is
    # a real gaming story, and gaming is a subscribed topic.
    r"[\[(]\s*(?:episode|ep\.?)\s*#?\s*\d|"
    r"\b(?:episode|ep\.?)\s*#?\s*\d{1,4}\s*(?:[|\])]|$)|\|\s*episode\b|"
    r"\bin this episode\b|\bon this episode\b|\bthis week's episode\b|"
    r"\bfull episode\b|\bshow notes\b|\bpodcast recap\b|"
    r"\bnew episode\b|\blatest episode\b|\biheart(radio)?\b|"
    r"\b(?:newsletter|weekly roundup|monthly roundup|weekly digest|"
    r"monthly digest|weekly recap)\b|"
    r"\b(?:full )?transcript\b)", re.I)

_PODCAST_HOST_RE = re.compile(
    r"(?:peter attia|huberman|andrew huberman|tim ferriss|lex fridman|joe rogan)"
    r"\s+(?:discusses|explains|breaks down|talks about|explores)", re.I)


def _is_podcast_episode(title, summary=""):
    """Detect podcast/video episode listings that carry no news of their own.

    Title-only by design. See _PODCAST_TITLE_RE for why.
    """
    t = title or ""
    if _PODCAST_TITLE_RE.search(t) or _PODCAST_HOST_RE.search(t):
        return True
    if re.search(r"\b(?:january|february|march|april|may|june|july|august|"
                 r"september|october|november|december)\s+20\d{2}\s+"
                 r"(?:newsletter|roundup|digest|recap|update)\b", t, re.I):
        return True
    return False


def _is_podcast_source(source_name):
    """Check if a source is a known podcast feed rather than a news outlet."""
    if not source_name:
        return False
    name = source_name.lower()
    podcast_indicators = [
        'peter attia', 'huberman lab', 'huberman', 'tim ferriss',
        'lex fridman', 'joe rogan', 'freakonomics',
        'barbell medicine', 'stronger by science',
        'choosefi', 'mad fientist', 'the escape artist',
        'this week in tech', 'twit',
    ]
    return any(p in name for p in podcast_indicators)


def _is_advice_column(title):
    """Detect advice columns, horoscopes, and personal finance Q&A that aren't news."""
    t = title.lower()
    if re.match(r'^dear\s+\w+:', t):
        return True
    if re.match(r'^ask\s+\w+:', t):
        return True
    if 'horoscope' in t or 'zodiac' in t:
        return True
    # MarketWatch "My X does Y" personal finance advice columns
    if re.match(r'^my\s+(?:husband|wife|partner|son|daughter|mother|father|brother|sister|boss|friend|neighbor)', t):
        return True
    # "I'm X years old and..." personal situation advice
    if re.match(r"^i(?:'m| am)\s+\d+\s+(?:years old|and)", t):
        return True
    return False


def _is_creator_content(title, summary=""):
    """Detect YouTube creator content, personal vlogs, and promotional posts."""
    t = (title + " " + (summary or "")).lower()
    creator_patterns = [
        'use code ', 'discount code', 'promo code', 'coupon code',
        'use the code', '% off with', 'link in description',
        'subscribe to my', 'check out my', 'available on my website',
        'my training program', 'my workout program',
        'enroll now', 'register now', 'sign up for our',
        'workshop registration', 'join our workshop', 'join our course',
        'online course', 'masterclass', 'certification program',
        'early bird', 'limited spots', 'save your spot',
    ]
    return any(p in t for p in creator_patterns)


def _is_product_review(title):
    t = title.lower()
    if re.search(r'\b\d+\s+best\s+', t):
        return True
    if re.search(r'\bbest\s+\w+.*\s+(for|in)\s+20\d{2}', t):
        return True
    if re.search(r'\bbest\s+\w+\s+(running|trail|hiking|wireless|smart|shoe|watch|headphone|charger|mattress|tent)', t):
        return True
    if re.search(r'\bbest\s+\w+\s+\w+\s+(not|for|you|we)', t) and any(w in t for w in ['shoe', 'watch', 'gear', 'runner']):
        return True
    # Specific product model reviews (shoe name + version number)
    if re.search(r'(?:nike|adidas|brooks|altra|saucony|hoka|asics|new balance|mizuno)\s+\w+\s+\d', t) and any(w in t for w in ['review', 'update', 'upgrade', 'version', 'model']):
        return True
    # Standalone product reviews: "X Review:", "Hands-On:", "First Look:"
    if re.search(r'\breview\s*:', t) or re.search(r'hands-on\s*:', t) or re.search(r'first look\s*:', t):
        return True
    # Product name + "review" pattern: "Dyson V16 Review"
    if re.search(r'\breview\b', t) and re.search(r'(?:powerful|pricey|affordable|worth|verdict|rating|pros|cons)', t):
        return True
    # "Everything You Need to Know" gadget articles
    if 'everything you need to know' in t:
        return True
    # "This [X] Kit/Tool/Gadget" gear articles
    if re.match(r'^this\s+[\w\s]+\b(?:kit|tool|gadget|device|accessory|charger|adapter|case|bag|pack)\b', t):
        return True
    # Stock picks and buy/sell recommendations
    if re.search(r'\bshould you buy\b', t):
        return True
    if re.search(r'\b(?:buy or sell|buy, sell|sell or hold)\b', t):
        return True
    if re.search(r'\bstock[s]? to buy\b', t):
        return True
    if re.search(r'\bmy final verdict\b', t):
        return True
    if re.search(r'\b(?:buy these|loading up on this)\b', t):
        return True
    if re.search(r'\b\d+ (?:\w+ )?stock[s]? to buy\b', t):
        return True
    if re.search(r'\bsteady passive income\b', t):
        return True
    # "Is X a Buy" pattern
    if re.search(r'\bis \w[\w\s]+ a buy\b', t):
        return True
    # "N Reasons Why X" stock analysis. A listicle counts its reasons in small
    # integers; "Shein Had 4.4 Billion Reasons to Speed Its IPO Along" is a real
    # business headline using the same words rhetorically, so billion/million
    # must NOT match here.
    if re.search(r'(?<![\d.])\b\d{1,2} reasons? (?:why|to)\b', t):
        return True
    # "Bull and Bear Case" / "According to Wall Street"
    if re.search(r'\bbull (?:and|&) bear case\b', t):
        return True
    if re.search(r'\baccording to wall street\b', t):
        return True
    if re.search(r"here.s why .+ is a buy\b", t):
        return True
    if re.search(r'\bone of the top dividend\b', t):
        return True
    if re.search(r'\bare crushing\b.*\bhere.s\b', t):
        return True
    if re.search(r'\bjust extended its dividend\b', t):
        return True
    if re.search(r'\b\d+ dividend stocks?\b', t):
        return True
    # Motley Fool stock-pick patterns
    if re.search(r'\bunstoppable\s+\w*\s*stocks?\b', t):
        return True
    if re.search(r'\bhidden\s+(?:long-term\s+)?advantage\b', t):
        return True
    if re.search(r'\b(?:trillion|billion)\s+dollar\s+club\b', t):
        return True
    if re.search(r'\b(?:buy.the.dip|high.risk.+play|bull case|bear case)\b', t):
        return True
    if re.search(r'\b(?:here.s why|here is why)\s+(?:that.s|it.s|this is)\s+(?:great|good|bad|important)\b', t):
        return True
    # Product previews / upcoming releases
    if re.search(r'\bupcoming\s+(?:\w+\s+)?(?:releases?|launches?|drops?)\b', t):
        return True
    if re.search(r'\breleases?\s+(?:scheduled|slated|coming)\s+(?:for|in)\s+\w+\b', t):
        return True
    # Gear guides
    if re.search(r'\bgear\s+(?:designed|engineered)\s+to\b', t):
        return True
    skip = ['tested and compared', 'tested and ranked', 'buying guide', 'buyer guide',
            'gear of the year', 'our picks for', 'which should you buy', 'best deals',
            'deal of the week', 'on sale now', 'bizarrely cheap', 'price, specs',
            'deals tracker', 'company profile & introduction',
            'company profile and introduction',
            "editors' favorite", "editors' picks", "editor's picks",
            'favorite gear', 'top picks for',
            'best gifts for', 'gift guide']
    return any(p in t for p in skip)


def _is_selfhelp_content(title, summary=""):
    """Detect self-help, advice, and how-to content that isn't news."""
    t = title.lower()
    if re.search(r'^how to (?:have|be|get|make|start|stop|improve|build|create|find)\b', t):
        return True
    if re.search(r'\b(?:ways to|tips for|rules for|steps to|secrets to|habits? (?:of|for|that))\b', t):
        return True
    if re.search(r'\bwhy you should\b', t):
        return True
    return False



# Below this a chapter is not worth announcing: the spoken "Now, in X." header
# plus a couple of sentences reads worse than leaving the topic out.

# Within-topic ordering bonus for stories that already have a usable segment
# at the current prompt version. Reuse is free narration for the next
# listener; the bonus is sized to break near-ties, not override relevance.
SEGMENT_REUSE_BONUS = 0.10
# The floor exists to keep a high-weight topic from losing its chapter - not
# to put a 0.25-scored astrology listicle on the air (sex_sexuality, ep 451).
# Below the bar, an absent chapter is the better outcome.
FLOOR_MIN_SCORE = 0.4

# Sampling for freshness example capture; seeded so runs are reproducible.
_fresh_rng = random.Random(1729)


def _freshness_example(entry, topic, coverage_context, fresh_indices, rng=None):
    """Build ONE training example for a single freshness candidate.

    The batch row this replaces was unusable: the DSPy signature is per-story,
    so the loader read `candidates[0]` while `output_text` held the verdict for
    all 50, and `previously_covered_as` - the field the whole task turns on -
    was dropped. Returns (input_json, output) or None if sampled out.

    Candidates carrying an explicit prior are always kept: those are the
    decisions this prompt exists to make. The rest are sampled, because every
    story reaching the freshness step would otherwise log a row every day.
    """
    rng = rng or _fresh_rng
    prior = entry.get("previously_covered_as")
    if not prior and rng.random() > 0.08:
        return None
    return (
        json.dumps({
            "title": entry["title"],
            "topic": topic,
            "entities": entry.get("entities", []),
            # Production weighs the explicit prior AND the recent-coverage
            # block together. Storing only the prior asks a different question
            # than the one that shipped: reviewing such examples by hand, a
            # dozen looked like the model calling a story stale against an
            # unrelated prior (a black-hole study "repeating" a telescope
            # story), when it had 40 more coverage lines we never recorded.
            # Labelling those would have invented errors that never happened.
            "previously_covered_as": prior or coverage_context,
            "recent_coverage": coverage_context,
            "had_explicit_prior": bool(prior),
            # How many previous episode days already carried this thread.
            # Production PASSES this to the prompt and the whole "the bar rises
            # as a thread ages" rule turns on it, so an example without it poses
            # an easier question than the one that shipped - the same reason
            # `previously_covered_as` had to be captured alongside the coverage
            # block. Absent means the thread was not running.
            "days_covered": entry.get("days_covered", 0),
        }),
        {"fresh": entry["idx"] in fresh_indices},
    )



# A title that announces the story is still going. These are rehashes by
# construction: "Desperate rescue attempts CONTINUE in Nepal" shipped on the
# third straight day of Himalayan flood coverage, and "Death toll SURPASSES
# 1,000" on the fifth. A bigger number is new information but not a new story.
_CONTINUATION_WORDS = re.compile(
    r"\b("
    # Deliberately NOT bare "still"/"continues"/"mounting": they caught "The
    # universe is still speeding up" and "The Legal Pile-On Continues" (a new
    # lawsuit). The operational phrases below catch the real cases anyway.
    r"ongoing|"
    r"enters? (its )?(second|third|fourth|fifth|sixth|\d+)(th)? (day|week)|"
    r"comes? into focus|scale of the|aftermath|"
    r"(death |casualty )?tolls?\b.{0,60}?\b(rises?|climbs?|grows?|mounts?|surpasses|tops|reaches|hits|nears|passes|exceeds|crosses)|"
    r"(rises?|climbs?|jumps?|grows?|swells?) to (at least |more than |over )?[\d,]+|"
    r"search (for survivors|for victims|continues)|searching for survivors|"
    r"rescuers? (race|search|scramble|continue|arrive|drill)|"
    r"rescue (efforts?|operations?|attempts?)|recovery (efforts?|operations?)|relief (efforts?|operations?)|"
    r"more bodies|bodies (found|recovered)|vigils?|"
    # Individual-survivor follow-ups. "Relief as Australian missing in
    # Nepal-Tibet flood disaster found alive" ran on day 6 of that thread and
    # the prompt caught it, but the backstop had no pattern for it at all.
    r"found alive|pulled (alive )?from the rubble|survivor('s)? (story|account)|"
    r"(relief|joy) as .{0,40}\b(found|rescued|freed)\b|"
    r"what we know( so far)?|live updates?"
    r")\b", re.I)

# Trailing punctuation means these cannot carry a closing word boundary.
_CONTINUATION_MARKERS = re.compile(
    r"(\bphotos?:|\bvideo:|\bin pictures\b|\bin photos\b|\bwatch:|\bmap:)", re.I)


def _days_running(entities, topic, coverage):
    """How many previous EPISODE DAYS already carried this story thread.

    Matched on shared entities within the same topic, which is the same signal
    the freshness prompt is given. Used to raise the bar as a thread ages: a
    story on its fourth day needs a genuine development, not a bigger number.
    """
    # Resolved, not merely lowercased. Raw comparison makes a spelling choice
    # look like a different subject: the Guardian wrote "electric-shock gloves"
    # and PBS "electric shock gloves", and "Immigration and Customs Enforcement"
    # gained a "U.S." prefix, so two stories about the SAME ICE contract shared
    # one entity instead of three and this returned 0. That is how the shock
    # gloves ran on 2026-08-13, 08-24 and 09-03. resolve_entity is cached.
    from pipeline.entities import _get_blocked_entities, resolve_entity

    # Blocked entities are topic labels and bare subject words - "AI",
    # "cybersecurity", "finance", "real estate". They are blocked precisely
    # because they do not identify anything, and 15% of stories carry at least
    # one. Counting them means two unrelated cybersecurity stories tagged
    # {cybersecurity, AI} clear the two-entity bar and the older one is read as
    # the same running thread, which raises the freshness bar against a story
    # that genuinely is new.
    _blocked = {str(b).lower() for b in (_get_blocked_entities() or ())}

    def _resolved(names):
        out = set()
        for e in (names or []):
            if not e:
                continue
            r = resolve_entity(str(e))
            if r and r not in _blocked and str(e).lower() not in _blocked:
                out.add(r)
        return out

    ents = _resolved(entities)
    if len(ents) < 2:
        return 0
    days = set()
    for c in coverage:
        if not c.get("date"):
            continue
        if topic and c.get("topic") and c["topic"] != topic:
            continue
        if len(ents & _resolved(c.get("entities"))) >= 2:
            days.add(c["date"])
    return len(days)


# A development so decisive it outranks any continuation marker. "Watch: jury
# reaches verdict" is a video clip AND real news; the format prefix must not
# bury the substance. The first production firing of this backstop dropped
# "Watch: BBC inside court as jury in Lindsay Clancy trial deadlocked", which
# was correct because the deadlock had already run four times the day before -
# but the same pattern would have swallowed a verdict.
_DECISIVE_RE = re.compile(
    r"\b(verdict|convicted|acquitt\w*|sentenced|found guilty|not guilty|"
    r"arrested|charged with|indicted|resign\w*|steps down|pleads? guilty|"
    r"cause (determined|identified)|(identif\w+|determin\w+) (the )?cause|"
    r"suspect (identified|named|arrested))\b",
    re.I)


def _is_continuation(title, days):
    """Stale by construction: a continuation headline on an aging thread.

    Only applies once the thread is ALREADY covered - "Death toll rises to 93"
    is a perfectly good FIRST story about a disaster, and becomes a rehash only
    on the days after.
    """
    if days < 1 or not title:
        return False
    # Something became KNOWN or SETTLED - never stale, whatever the framing.
    if _DECISIVE_RE.search(title):
        return False
    return bool(_CONTINUATION_WORDS.search(title)
                or _CONTINUATION_MARKERS.search(title))


# How far back episode coverage is remembered when judging freshness. The LLM
# prompt still only sees the last 7 days, but the entity safety net reads this
# whole window: "Alarm over $20m plan to supply ICE officers with electric-shock
# gloves" aired to BOTH listeners on 2026-08-24 and the same procurement story
# returned on 2026-09-03 as "ICE's $17 million electric shock gloves". At a
# 7-day memory nothing could have caught it - the earlier coverage had simply
# fallen out of view.
FRESHNESS_MEMORY_DAYS = 21

MIN_CHAPTER_WORDS = 35


def _is_product_listing(title):
    """Retail listings that leak in from shopping feeds.

    Flagged as an ad: "Gaia Herbs Male Libido, 60 Vegan Capsules, 60 Servings |
    Herbal Supplement" - a storefront title, not a story.
    """
    t = title.lower()
    # A pipe followed by a merchandising category is the giveaway.
    if re.search(r'\|\s*(?:herbal |dietary |nutritional )?'
                 r'(?:supplement|vitamins?|capsules?|tablets?|gummies|powder|'
                 r'skin ?care|hair ?care|grocery|beauty|health)\b', t):
        return True
    # "60 Vegan Capsules", "120 Count", "3 Pack", "60 Servings"
    unit_hits = len(re.findall(r'\b\d{1,4}\s*(?:count|ct|pack|capsules?|tablets?|'
                               r'softgels?|gummies|servings?|fl\.? ?oz|ounces?)\b', t))
    return unit_hits >= 2


# Service formats the other predicates miss, and the misses were not harmless:
# they reached the FRESHNESS stage, which then absorbed them silently. Of the 80
# freshness exclusions the listener recorded on 2026-09-06, 39 were service or opinion the
# stage-1 filter should have caught first - three Runner's World "Guide to
# Nutrition and Fueling" instalments, a procrastination QUIZ, a recipe listicle
# and a dated link roundup. A junk story dying at freshness makes freshness look
# aggressive and leaves this predicate looking complete.
#
# Measured over 6660 real stories: these catch 15 that _junk_reason passes, all
# at base_score <= 0.40, with no real news among them. "guide to" requires a
# leading article so a genuine "Officials release guide to evacuation zones"
# does not match; all 9 real matches are "A/The/Your ... Guide to ...".
_SERVICE_PATTERNS = (
    re.compile(r"^\s*quiz\b|\bquiz:\s|^\s*weekly quiz\b", re.I),
    re.compile(r"^(a|an|the|your)\b.{0,40}\bguide to\b", re.I),
    re.compile(r"here'?s how i\b|\bi documented\b", re.I),
    re.compile(r"\b(the sunday best|weekly roundup|week in review|"
               r"best of the week)\b", re.I),
    re.compile(r"\bthe most popular\b.{0,30}\bfrom\b", re.I),
    # A "WATCH LIVE" page is a video stream of something still happening, so
    # there is no article behind it to narrate - all three that shipped between
    # 08-25 and 09-11 became ~44 words of nothing ("WATCH LIVE: Flight 93
    # memorial holds observance ceremony", the Republican convention, a trial).
    #
    # Deliberately NOT a bare "Watch:". Measured over 2705 narrated stories, the
    # prefix family matches 5 and two of those are real reporting that merely
    # leads with video - "Watch: Moment 64-year-old Nepali woman is found alive"
    # and "Watch: Archeologists discover ancient tomb in Peru". Taking those
    # would be the same false-positive shape that got the sports filter rejected.
    # This is a small fix (3 in 2705) with no false positives, not a big one.
    re.compile(r"^\s*watch\s+live\s*[:\-]", re.I),
    # A link digest is 8 unrelated items under one headline, so there is no
    # single story to narrate - "Liliputing News Roundup (Amazon, Single-board
    # PCs, Framework)" shipped at 0.40 as 69 words covering none of them.
    #
    # Historical rate is 1 in 2778 narrated stories, which would normally be far
    # too rare to earn a rule. It is added anyway because the rate is forward
    # looking rather than historical: Liliputing was added on 09-11 and produces
    # a roundup DAILY, and of the only 2 entries its feed puts inside the 72h
    # ingestion window, both were digests.
    re.compile(r"\b(news roundup|roundup:|link roundup|news digest|"
               r"daily digest|lilbits)\b", re.I),
)


def _is_service_format(title):
    """A quiz, a how-to guide, a personal training log or a dated link roundup."""
    t = (title or "").strip()
    return any(p.search(t) for p in _SERVICE_PATTERNS)


_LISTICLE_COUNT = re.compile(r"^\d{1,2}\s+\w", re.I)
_ADVICE_FRAME = re.compile(
    r"\b(you|your|you're|you've|i |my |we )\b"
    r"|\bworth (knowing|trying|buying)\b"
    r"|\bshould (know|try|use)\b"
    r"|\bnever thought\b"
    r"|\b(tips|tricks|hacks|ideas|ways)\b", re.I)


def _is_listicle_or_service(title):
    """Numbered lists, editor round-ups and seasonal service pieces.

    These leaked into the niche topics where the feed is thin, so they were not
    competing against real news: "6 Beaches With Refreshingly Cool Water" under
    travel, "The Gear That Backpacker's Editors Loved in August 2026" under
    outdoor activities, "The Fall Pedicure Colors of 2026 Will Have You Feeling
    Extra Cozy" under beauty.
    """
    t = (title or "").strip()
    low = t.lower()
    # A leading count PLUS an advice frame. The count alone is not the signal -
    # measured over 13293 stories, a bare "^\\d+ ... plural noun" pattern catches
    # "14 Newborns Die in Hospital Fire", "2 people die of measles" and "9 Days
    # After Flood, 2 Men Are Pulled Alive". The second-person/advice framing is
    # what separates a listicle from a casualty figure.
    #
    # The listener flagged "7 simple but useful homelab upgrades you have never thought
    # of" with "\'7\' but story covers just 2?" - the writer announced seven and
    # delivered two. Filtering the piece is more reliable than asking the writer
    # to enumerate seven things, which is what NEVER TEASE already asks for and
    # does not get. Measured: every hit is a listicle, max base_score 0.30, no
    # real news among them.
    if _LISTICLE_COUNT.match(t) and _ADVICE_FRAME.search(t):
        return True
    # A real headline about casualties or charges often carries a number too,
    # so never treat one as a listicle.
    if re.search(r'\b(kill|dead|die|dies|died|injur|arrest|charg|plead|convict|'
                 r'shot|wound|missing|rescue|crash|collide|evacuat|quake|'
                 r'flood|storm|fire|attack|strike|sue|sued|indict)\w*\b', low):
        return False
    # "6 Beaches With ...", "12 Hikes You Should Try". The noun must not be
    # followed by a verb: "13 Malicious Packagist Packages Target Unpatched
    # iPhones" is a real security story, and "Malicious" happens to end in s.
    if re.match(r'^\d{1,2}\s+[A-Z][a-z]+s\b', t) \
            and not re.search(r'\b(target|targets|hit|hits|steal|steals|attack|'
                              r'attacks|expose|exposes|exploit|exploits|infect|'
                              r'infects|breach|breaches|leak|leaks|face|faces|'
                              r'kill|kills|win|wins|die|dies)\b', low):
        return True
    # Editor round-ups and gear picks
    if re.search(r"\beditors?'?s?\s+(picks?|choice|favou?rites?|loved)\b", low):
        return True
    # "The Best Face Sunscreens and SPF Moisturizers" - a buying guide with no
    # number in it, so the numbered-list pattern above never sees it.
    # A buying guide is a noun phrase with no verb. "Best Picture nominees
    # announced" and "Top Democrats push back on the plan" are news that happen
    # to start the same way, so require the absence of a finite verb.
    if re.match(r'^(the\s+)?(best|top|greatest)\s+[\w\s-]{3,40}s\b', low) \
            and not re.search(r'\bto\s+(meet|meets|discuss|visit|sign|attend|'
                              r'hold|launch|announce|vote|decide|travel|testify)\b'
                              r'|\b(announced|announces|says|said|pushes|pushed|'
                              r'wins|won|faces|faced|plans|urges|urged|calls|'
                              r'called|rejects|rejected|approves|approved|sues|'
                              r'sued|names|named|reveals|revealed|warns|warned|'
                              r'votes|voted|launches|launched|unveils|unveiled|'
                              r'reports|reported|finds|found|shows|showed|leads|'
                              r'led|beats|ranks|ranked|joins|joined|files|filed|'
                              r'seeks|sought|blocks|blocked|clears|cleared|'
                              # bare forms - a plural subject takes them:
                              # "Top Democrats push back", "Top scientists warn".
                              # Words that double as nouns (face, back, top,
                              # lead, plan, name, report) are deliberately absent.
                              r'push|warn|urge|reject|approve|sue|unveil|launch|'
                              r'seek|vote|elect|announce|reveal|demand|accuse|'
                              r'condemn|criticize|criticise|sound|clash|agree)\b',
                              low):
        return True
    if re.search(r'\bgear\b[^.]{0,40}\b(loved|we tested|our picks?|roundup)\b', low):
        return True
    # Seasonal service pieces: "The Fall Pedicure Colors of 2026"
    if re.search(r'\b(colou?rs|shades|styles|looks|trends)\s+of\s+(20\d\d|the year)\b', low):
        return True
    # Clickbait promise
    if re.search(r'\bwill have you\b|\byou need to try\b|\byou should own\b', low):
        return True
    return False


def _is_promo_deal(title, topic=None):
    """Shopping promotions in topics that are not about deals.

    travel_points and personal_finance_fire exist partly FOR offers, so they are
    exempt. Everywhere else a discount code is an advertisement: one episode
    carried "Womanizer Peach Toy is the juiciest Labor Day deal" under
    sex_sexuality, narrated down to the promo code.
    """
    if topic in ("travel_points", "personal_finance_fire"):
        return False
    t = (title or "").lower()
    if re.search(r'\b(?:labor day|black friday|cyber monday|prime day|memorial day)\s+(?:deal|sale)', t):
        return True
    if re.search(r'\b\d{1,3}%\s*off\b', t):
        return True
    if re.search(r'\b(?:best|top|juiciest|hottest)\s+\w*\s*deals?\b', t):
        return True
    if re.search(r'\bdeal\b[^.]{0,40}\b(?:knocks|saves|drops|slashes)\b', t):
        return True
    return False


def _is_personnel_news(title):
    """Detect routine corporate hiring and personnel announcements.

    Lets through executive changes at major companies or that involve
    significant context (resignations, firings, controversies).
    """
    t = title.lower()
    # An APPOINTMENT verb anywhere means this is a hiring story, and the
    # departure it mentions is the outgoing person, not the subject. "Natura
    # Appoints Alessandro Carlucci CEO as Joao Paulo Ferreira Steps Down" was
    # exempted as significant and shipped; user 2 thumbed it down along with
    # three other Global Cosmetics News appointment stories the same morning.
    _appointing = re.search(r'\b(?:appoints?|appointed|names?|named|hires?|'
                            r'promotes?|promoted|taps)\b', t)
    # Skip if title has significance signals - these are real news.
    _significant = r'\b(?:fired|ousted|forced out|scandal|controversy|arrest|charged)\b'
    if not _appointing:
        _significant = (r'\b(?:fired|ousted|resigned|steps down|forced out|'
                        r'scandal|controversy|arrest|charged)\b')
    if re.search(_significant, t):
        return False
    # A market reaction makes it a finance story, not a routine hire: "Gap
    # shares jump 12% after company names new Old Navy CEO" is about the 12%.
    if re.search(r'\b(?:shares?|stock|stocks|market cap|shareholders)\b', t) and \
       re.search(r'\d+%|\b(?:jump|surge|plunge|slump|rally|soar|tumble|'
                 r'rose|fell|drop)\w*\b', t):
        return False
    # A government appointment is political news, not a corporate hire.
    if re.search(r'\b(?:fda|doj|epa|sec|fbi|cia|nasa|cdc|irs|fcc|ftc|nih|'
                 r'white house|senate|congress|cabinet|agency|department|ministry|'
                 # 'ambassador' alone exempted "Lush Appoints Amity Murray as First
                 # Skincare Ambassador". A diplomat is an ambassador TO somewhere.
                 r'administration|federal|governor|mayor|ambassador to|attorney general|'
                 r'supreme court|central bank|federal reserve)\b', t):
        return False
    if re.search(r'\b(?:appointed|named|hired|promoted)\s+(?:(?:as|to)\s+)?(?:new\s+)?(?:head|chief|ceo|cfo|coo|cto|vp|president|director|officer|lead)\b', t):
        return True
    # Allow more words between the verb and "as": "QXO names Honeywell executive
    # Ken West as president" has three, and the old two-word limit missed it.
    # A role must actually follow "as"/"to", or political news gets swept up:
    # "Trump taps loyalists to reshape the agency" is not routine personnel.
    # "lead" is deliberately absent - it reads as a verb in "taps Overton to
    # lead the FDA", which is a story the listener wants.
    # Up to three modifier words may sit between "as" and the role: real
    # headlines say "as Non-Executive Director" and "as First Skincare
    # Ambassador", and the old fixed prefix list matched neither.
    _ROLE = (r'(?:head|chief|ceo|cfo|coo|cto|cmo|vp|president|director|officer|'
             r'manager|chair|chairman|chairwoman|ambassador|partner|'
             r'chief executive|managing director|board member)')
    if re.search(r'\b(?:joins|taps|hires|appoints|names|promotes)\s+(?:\w+\s+){1,4}'
                 r'(?:as|to)\s+(?:its\s+|the\s+|a\s+|an\s+|new\s+)*'
                 r'(?:[\w-]+\s+){0,3}' + _ROLE + r'\b', t):
        return True
    # The role can follow the NAME directly with no "as": "Natura Appoints
    # Alessandro Carlucci CEO". Bounded to four words so a sentence-long title
    # cannot drag an unrelated role word into range.
    if re.search(r'\b(?:appoints|names|promotes)\s+(?:[\w.-]+\s+){1,4}' + _ROLE + r'\b', t):
        return True
    # No "as" at all: "Meta hires OpenAI veteran Luke Metz". Requires a role
    # word so "Meta hires 400 engineers" and "Court names plaintiffs" stay in.
    if re.search(r'\b(?:hires|taps|poaches|recruits)\b[^.]{0,60}\b'
                 r'(?:veteran|executive|engineer|scientist|researcher|head|chief|'
                 r'director|officer|president|manager|alum|alumnus)\b', t):
        return True
    if re.search(r'\b(?:promoted|appointed|named)\s+to\s+\w+', t):
        return True
    if re.search(r'\bhires\s+(?:new\s+)?(?:head|chief|ceo|cfo|coo|cto|vp|president|director|officer|lead)\b', t):
        return True
    return False



def _is_obituary_or_notice(title, summary=""):
    """Obituaries, funeral notices and civic filler.

    A local-news feed returns these constantly - "Jane M. Smith Obituary -
    Springfield, MA (1931-2024)" - and they are worthless read aloud. Distinct from
    a newsworthy death: a head of state or a major artist dying is real news, and
    those headlines do not carry funeral-home or date-range markers.
    """
    t = (title or "").lower()
    if re.search(r'\bobituar(y|ies)\b', t):
        return True
    if re.search(r'\bfuneral home\b|\blegacy\.com\b|\bdeath notice', t):
        return True
    # "Name Obituary (1931-2024)" / "(2026)" trailing life-span markers.
    if re.search(r'\(\d{4}\s*[-\u2013]\s*\d{4}\)', t):
        return True
    # Municipal filler that reads as news but carries no reportable event.
    # Measured 2026-09-22: ~18% of narrated local_news items over 14 days were
    # announcement-class (event listings, ribbon-cuttings, PR-wire drops,
    # business open/close notices); 4 of 6 narrated local items that day were
    # flagged irrelevant. "Farmer's Market" needed the apostrophe variant -
    # that miss is what let "City Council thrilled about Oct. 4 Farmer's
    # Market" through.
    if re.search(r'\b(farmers?[\'\u2019]?s? ?market|clean-?up day|'
                 r'ribbon[ -]?cutting|cuts? ribbon|bake sale|'
                 r'town meeting agenda|road closure notice|office hours|'
                 r'photo slideshow|vaccine clinics?|flu shots?|'
                 r'has a new home|proclamation)\b', t):
        return True
    # Press-release publisher suffixes: "... - John Guilfoil Public Relations".
    if re.search(r'[-\u2013\u2014|]\s*[^-\u2013\u2014|]{0,60}\b(?:public relations|pr newswire|'
                 r'business wire|globe ?newswire|accesswire|ein presswire)\b\.?\s*$', t):
        return True
    # PR-tone verbs that real headlines almost never use.
    if re.search(r'\b(?:thrilled|delighted|excited|proud) (?:to|about)\b', t):
        return True
    # Event listings: announcement verb + event noun.
    if re.search(r'\b(?:to host|to mark|to celebrate|to feature|kicks off|'
                 r'set for|marks?|commemorat\w*)\b', t) and \
       re.search(r'\b(?:screening|festival|market|fair|clinic|ceremony|'
                 r'celebration|workshop|fundraiser|parade|concert|exhibit|'
                 r'anniversary)\b', t):
        return True
    # "X returns"-style event listings ("Witchcraft history tours return").
    if re.search(r'\b(?:tours?|festivals?|fairs?|parades?|screenings?)\s+returns?\b', t):
        return True
    # Small-business open/close notices ("closing for good after 22 years",
    # "breakfast spot to open second location"), except job-impact stories.
    if (re.search(r'\b(?:clos\w+|shut\w*)\b[^.]{0,60}\b(?:for good|permanently|'
                  r'after \d+ years)\b', t) or
            re.search(r'\b(?:to (?:re)?open|(?:re)?opening|(?:re)?opens)\b[^.]{0,40}'
                      r'\b(?:restaurant|brewery|shop|store|eatery|pizzeria|cafe|'
                      r'diner|location|spot)\b', t)):
        if not re.search(r'\b(?:\d+\s*jobs?|layoffs?|laid off|hundreds)\b', t):
            return True
    # Real-estate listing ads and lottery-winner notices.
    if re.search(r'\bhome for sale\b|\bfor sale in\b|\bjust listed\b', t):
        return True
    if re.search(r'\blottery\b', t) and \
       re.search(r'\b(?:prize|jackpot|winners?|won|score\w* big|million)\b', t):
        return True
    return False


def _is_content_mill(title, summary=""):
    """Algorithmically generated filler that reads as news but carries none.

    From the 2026-08-29 evening episodes: an IndexBox market-size projection
    ("The pressure relief vent membranes market is expected to surge"), a
    MarketBeat institutional-holdings notice ("SPX Gestao de Recursos Ltda has
    made a new investment in Spotify Technology"), and a local-TV advertorial
    about a children's capsule wardrobe. Each has no reportable fact, so the
    model pads to length - the Spotify item spent 90 words saying terms were
    not disclosed.
    """
    t = (title or "").lower()

    # Market-size / forecast reports.
    if re.search(r'\bmarket\b.{0,30}\b(size|share|forecast|outlook|to reach|expected to|projected|cagr)\b', t):
        return True
    if re.search(r'\b(market report|industry report|market analysis)\b', t):
        return True

    # Institutional-holdings churn: "X buys/sells/takes position in Y".
    if re.search(r'\b(buys|sells|acquires|takes|boosts|lowers|trims|raises)\s+(a\s+)?'
                 r'(new\s+)?(stake|position|shares|holdings)\b', t):
        return True
    if re.search(r'\b(stake|position|holdings)\s+in\b.{0,40}\b(inc|corp|ltd|plc|co)\b', t):
        return True

    # Advertorial / shopping segments.
    if re.search(r'\b(capsule wardrobe|gift guide|best deals|shop the|deals we love)\b', t):
        return True

    return False


def _is_opinion_or_service(title, summary=""):
    """Opinion columns and how-to/explainer service pieces are not news.

    The 2026-08-29 episode for user 2 narrated a USA Today opinion column and a
    CleanTechnica advocacy piece as straight reporting, and filled the
    outdoor_activities slot with an Outside Online hiking how-to. Read aloud with
    no framing these sound like factual dispatches, and because they carry no
    concrete news the LLM pads them with generic filler to reach length.
    """
    t = (title or "").lower()

    # Explicit opinion markers, usually appended by the feed.
    if re.search(r'[|\-]\s*opinion\b', t) or re.search(r'^opinion[:\s|-]', t):
        return True
    if re.search(r'\b(op-ed|editorial|commentary)\b', t):
        return True

    # Service journalism: "Here's how to ...", "How to ...", "X explains: ..."
    if re.search(r"here'?s how to\b|^how to\b|\bhere'?s how you\b", t):
        return True
    if re.search(r'\bexplains?:\s', t):
        return True

    # Advice columns. "Jerry Seinfeld's Evergreen Career Advice" was a FIRE-blog
    # opinion post that aired as news, and its summary was literally "Some
    # advice for young people on how to handle AI."
    #
    # Must be narrow: a bare \badvice\b also matches "Fed advice panel names new
    # chair" and "Advice Group PLC acquires rival", which are news.
    if re.search(r'\badvice\s*$', t):
        return True
    if re.search(r'\b(career|life|money|financial|parenting|dating|relationship)\s+advice\b', t):
        return True
    # "advice for <someone>" is a column; "advice on <topic>" is often reporting
    # ("Treasury advice on tariffs published"), so only the former qualifies.
    if re.search(r'\badvice\s+for\b', t):
        return True
    if re.search(r'\blessons?\s+(from|learned)\b|\bwhat i learned\b', t):
        return True

    # Explainer questions, narrowly. A trailing "?" alone is not enough - news
    # headlines are often questions. A dry run over 500 stories showed the broad
    # version wrongly dropping "Why is one WNBA team calling in national security
    # experts?" and "Can 'super coral' save reefs from climate change?", both
    # real reporting. Only timeless-explainer stems qualify.
    if t.rstrip().endswith("?") and re.search(
            r'^(does|do)\b'
            r'|^why (do|does)\b'
            r'|^how (do|does|many|much)\b'
            r'|^what (is|are)\b'
            r'|^(is|are) there\b', t):
        return True

    return False


def _is_news_wrap(title, summary=""):
    """Detect aggregate news roundup stories that bundle multiple unrelated items."""
    t = title.lower()
    if re.search(r'^news wrap[:\s]', t):
        return True
    # Trailing [:\s] required a character after the keyword, so a title that ENDS
    # on it ("Morning briefing") never matched. "news brief" is spelled out
    # rather than adding bare "brief", which would swallow "Brief history of...".
    if re.search(r'^(?:morning |evening |daily |weekend )?'
                 r'(?:briefing|roundup|wrap-?up|digest|headlines)(?:[:\s]|$)', t):
        return True
    if re.search(r'^(?:morning |evening |daily |weekend )?news brief(?:ing)?s?\b', t):
        return True
    # Newsletter section markers. The Guardian appends "| First Thing" to its
    # morning-briefing items; one shipped as a us_news story about Nepal.
    if re.search(r'\|\s*(?:first thing|morning mail|the guardian headlines|'
                 r'the briefing|today in focus|quick catch-?up)\s*$', t):
        return True
    # Trailing roundup markers: "Delta One Changes, Dolly Parton Airport, Unique
    # Routes to Mexico, and More Airline News" produced a segment about a single
    # unrelated item.
    if re.search(r',?\s+and more\s+[\w &]{0,30}\bnews\b\s*$', t):
        return True
    if re.search(r'\b(songs|tracks|stories|things|takeaways)\s+to\s+know\b', t):
        return True
    if re.search(r'\bweek(ly)?\s+(in\s+review|roundup|recap)\b', t):
        return True
    # "Weekly Coffee News:", "Weekly Pharma Roundup" - a periodical digest.
    if re.search(r'^weekly\s+[\w &]{0,24}\bnews\b', t):
        return True

    s = (summary or "").lower()
    if s and s.count(". In ") >= 2 and s.count(". ") >= 4:
        return True
    return False


def _is_press_release(title):
    """Detect product announcements, integrations, and ecosystem press releases."""
    t = title.lower()
    if re.search(r'\b(?:expands?|launches?|introduces?|unveils?|debuts?)\s+\w+\s+(?:ecosystem|integration|partnership|platform)\b', t):
        return True
    if re.search(r'\bstrategic partnership\b', t) and not re.search(r'\b(?:billion|million|government|federal)\b', t):
        return True
    return False


def _dedup_by_content(stories):
    def _normalize(title):
        t = re.sub(r'[^a-z0-9 ]', '', title.lower())
        stop = {'the', 'a', 'an', 'is', 'are', 'was', 'were', 'to', 'of', 'in', 'for', 'on', 'and', 'but', 'or', 'its', 'it', 'by', 'as', 'at', 'from', 'with', 'not', 'be', 'has', 'had', 'have', 'more', 'than', 'most', 'least', 'also', 'new', 'says', 'said'}
        words = set()
        for w in t.split():
            if w in stop or len(w) <= 2:
                continue
            stem = w
            for suffix in ['ing', 'tion', 'sion', 'ment', 'ness', 'ious', 'eous', 'ous', 'ive', 'able', 'ible', 'ful', 'less', 'ity', 'ies', 'ians', 'ian', 'ans', 'ers', 'ors', 'ent', 'ant', 'ary', 'ery', 'ory', 'ize', 'ise', 'ate', 'ure', 'ous', 'ly', 'ed', 'es', 's']:
                if len(stem) > len(suffix) + 2 and stem.endswith(suffix):
                    stem = stem[:-len(suffix)]
                    break
            synonyms = {'kyiv': 'ukrain', 'kiev': 'ukrain', 'moscow': 'russi'}
            words.add(synonyms.get(stem, stem))
        return words

    clusters = []
    used = set()
    for i, s in enumerate(stories):
        if i in used:
            continue
        words_i = _normalize(s.title)
        if len(words_i) < 2:
            clusters.append([s])
            used.add(i)
            continue
        cluster = [s]
        used.add(i)
        for j, s2 in enumerate(stories):
            if j in used:
                continue
            words_j = _normalize(s2.title)
            if len(words_j) < 2:
                continue
            overlap = len(words_i & words_j)
            min_len = min(len(words_i), len(words_j))
            if min_len < 3:
                continue
            if overlap >= 3 and overlap >= min_len * 0.4:
                cluster.append(s2)
                used.add(j)
        clusters.append(cluster)

    from pipeline.dedup import _cluster_pick_score
    deduped = []
    for cluster in clusters:
        best = max(cluster, key=lambda s: _cluster_pick_score(s))
        best._cluster_size = len(cluster)
        deduped.append(best)
    return deduped


@tagged("relevance", "relevance")
def _llm_relevance_filter(stories, user_id=None):
    """Use LLM to filter stories that aren't worth including in a personal daily podcast.

    Catches nuanced cases that regex can't handle. Also uses learned preferences
    to be stricter on topics/sources the user consistently downvotes.
    """
    from pipeline.llm import llm_complete_json, has_llm_key
    if not stories or not has_llm_key():
        return stories

    # Only filter the top stories that would actually make it into an episode
    candidates = stories[:100]
    story_list = []
    for i, s in enumerate(candidates):
        entry = {"idx": i, "title": s.title, "topic": s.topic,
                 "source": s.source.name if s.source else "Unknown"}
        summary = (s.summary or "").strip()[:150]
        if summary:
            entry["summary"] = summary
        story_list.append(entry)

    RELEVANCE_SCHEMA = {
        "type": "object",
        "properties": {
            "exclude_indices": {"type": "array", "items": {"type": "integer"}},
        },
        "required": ["exclude_indices"],
    }

    # Build preference and location context
    pref_context = ""
    geo_context = ""
    topic_context = ""
    if user_id:
        try:
            from models.db import get_session as _gs, UserPreference, User
            _ps = _gs()
            disliked = _ps.query(UserPreference).filter(
                UserPreference.user_id == user_id,
                UserPreference.score < -0.3,
                UserPreference.count >= 3,
            ).order_by(UserPreference.score).limit(10).all()
            if disliked:
                # Describe the evidence honestly. `count` now includes listens
                # and skips, so reporting it as "ratings" told the model there
                # were 61 deliberate judgements behind a source when most were
                # implicit - overstating the case for being stricter.
                from pipeline.scorer import _pref_strength as _ps_strength
                pref_lines = []
                for p in disliked:
                    expl = p.explicit_count or 0
                    impl = max(0, (p.count or 0) - expl)
                    ev = f"{expl} rating{'s' if expl != 1 else ''}"
                    if impl:
                        ev += f" and {impl} implicit signal{'s' if impl != 1 else ''}"
                    pref_lines.append(
                        f"- {p.dimension} '{p.key}' "
                        f"(strength {_ps_strength(p.score, p.mass):+.2f} from {ev})")
                pref_context = "\n\nThis user has DOWNVOTED these topics/sources/entities (be STRICTER about including marginal stories from these):\n" + "\n".join(pref_lines)
            # Tell the model which topics the listener actually chose. Without
            # this it treats niche topics as evidence of irrelevance and drops
            # exactly the content those topics exist to deliver - a Wired
            # feature under `wearables` and a mortgage deed-theft story under
            # `real_estate` were both excluded in testing.
            try:
                subscribed = [tw.topic for tw in _ps.query(TopicWeight).filter(
                    TopicWeight.user_id == user_id, TopicWeight.weight > 0).all()]
                if subscribed:
                    topic_context = (
                        "\n\nThe listener explicitly SUBSCRIBED to these topics: "
                        + ", ".join(sorted(subscribed))
                        + ".\nA story sitting in one of these topics has already been chosen by "
                          "subject matter. Do not exclude it for being niche, specialist or of "
                          "narrow interest - that is the point of the topic. Exclude it only if "
                          "it is promotional, an advice guide, or has no reportable content.")
            except Exception:
                pass

            user = _ps.get(User, user_id)
            if user:
                home = user.home_location or user.location or ""
                if home:
                    geo_context = f"\n\nThis listener is based in {home}. Apply geographic relevance: stories about another country's purely DOMESTIC issues (local politics, regional employment, municipal infrastructure, national exams, local court cases) are LOW relevance unless they directly affect the listener's country, industry, or global markets. Major international events, conflicts, trade policy, epidemics, and disasters that affect multiple countries remain relevant regardless of geography."
            _ps.close()
        except Exception:
            pass

    try:
        from pipeline.prompt_manager import get_prompt as _gp_rel
        # Bucket per LISTENER per day, not per day. A per-day bucket put both
        # listeners on the same arm, so 2026-09-04 through 09-06 all landed on
        # the candidate and there was no contemporaneous baseline to compare
        # against - four days of A/B that could not answer the question.
        # Splitting by listener gives the same news pool judged both ways on the
        # same morning, which is the comparison worth having. The relevance
        # filter is already per-user, so this is its natural unit.
        _bucket = f"{user_id}:{_dt.now(_tz.utc).strftime('%Y-%m-%d')}" if user_id else None
        relevance_preamble, _, _rel_variant = _gp_rel("relevance",
            "You are an editorial filter for a personalized daily news podcast. Evaluate each story and identify those that should be EXCLUDED.",
            bucket=_bucket)

        # Verdict cache. A verdict depends on the story, the listener's
        # evidence the prompt embeds (downvotes, subscriptions, location) and
        # the prompt arm - so context_sig hashes all of it and a preference
        # change or a new arm rejudges. The shared tick pre-judges the pool;
        # the call below then covers only the stories it missed.
        import hashlib as _hl
        _ctx_sig = _hl.sha1(
            f"{_rel_variant}|{topic_context}|{geo_context}|{pref_context}"
            .encode()).hexdigest()
        _judged = {}
        if user_id:
            try:
                from models.db import get_session as _rgs, RelevanceVerdict
                _rs = _rgs()
                try:
                    _judged = {r.story_id: r.excluded
                               for r in _rs.query(RelevanceVerdict).filter(
                                   RelevanceVerdict.user_id == user_id,
                                   RelevanceVerdict.context_sig == _ctx_sig,
                                   RelevanceVerdict.story_id.in_(
                                       [s.id for s in candidates]))}
                finally:
                    _rs.close()
            except Exception as e:
                log(f"[Relevance] verdict cache read failed, judging all: {e}")
        _unjudged = [(i, s) for i, s in enumerate(candidates)
                     if s.id not in _judged]
        _new_verdicts = {}
        _uj_list = [{"idx": j, **{k: v for k, v in story_list[i].items()
                                  if k != "idx"}}
                    for j, (i, _s) in enumerate(_unjudged)]

        relevance_prompt = f"""{relevance_preamble}{topic_context}{geo_context}{pref_context}

CALIBRATION - read this first:
Most stories that reach you have already passed scoring and topic filters. Your job
is to remove the clear misfits, not to curate an ideal edition. **Typically 10-20%
of a batch warrants exclusion. If you are excluding more than a quarter, you are
being too strict - go back and keep the borderline ones.** Excluding too much is
worse than letting a mediocre story through: the listener ends up with a short,
thin episode and no way to tell what was removed.

A story is EXCLUDED only if it clearly matches one of the categories below. If you
find yourself reasoning at length about whether something qualifies, that is your
answer: keep it.

EXCLUDE - filter OUT stories that:
1. Are PROMOTIONAL/COMMERCIAL: airline aircraft features, product listings, corporate announcements, hotel promotions, gift card deals, gear reviews disguised as news
2. Are FOREIGN DOMESTIC ADMINISTRATION without global significance: another country's municipal politics, national exam results, routine regulatory notices, domestic inflation prints. This does NOT cover events - a coup, an earthquake, an outbreak, a mass-casualty incident, an election result or a war development is world news wherever it happens, and stays.
3. Are LOW-VALUE LOCAL content: individual crime incidents without a policy angle, personal anecdotes, out-of-area hyperlocal items (a single town's council meeting, one school's fundraiser)
4. Are CELEBRITY/LIFESTYLE fluff: celebrity home sales, influencer routines, celebrity personal life, red carpet, gossip
5. Are SELF-HELP/ADVICE: "how to" guides, tips listicles, advice columns, motivational content without research data
6. Lack SUBSTANTIVE journalism: content-free anniversaries, niche trade publication inside-baseball, medical oddities without trend significance

KEEP - do NOT exclude:
- Major world events, geopolitical developments, conflicts affecting multiple countries
- Policy changes, legislation, court rulings with precedent
- Industry trends, market movements, earnings with broad impact
- Scientific discoveries, health research with specific findings
- Technology launches representing industry shifts
- Stories newsworthy even if disturbing (mass events, epidemics, disasters)

Do NOT exclude stories for covering the same event as another - duplicates are handled separately.
Do NOT exclude a story merely because its topic is niche; the listener chose these topics.

Return the idx values of stories to EXCLUDE. When in doubt, keep the story.
Remember the calibration: 10-20% is normal, above a quarter means you are too strict.

Stories:
{json.dumps(_uj_list, indent=1)}"""
        if _unjudged:
            result = llm_complete_json(
                relevance_prompt,
                schema=RELEVANCE_SCHEMA,
                max_tokens=1500,
            )

            try:
                from pipeline.llm_logger import log_llm_call
                log_llm_call("relevance", relevance_prompt, result,
                             user_id=user_id, story_ids=[s.id for _i, s in _unjudged],
                             metadata={"candidate_count": len(_unjudged),
                                       "excluded": list(result.get("exclude_indices", [])),
                                       "stories": _uj_list})
            except Exception:
                pass

            _fresh_excl = {j for j in result.get("exclude_indices", [])
                           if isinstance(j, int) and 0 <= j < len(_unjudged)}
            for j, (_i, s) in enumerate(_unjudged):
                _new_verdicts[s.id] = j in _fresh_excl
            if user_id:
                try:
                    from models.db import (get_session as _vgs,
                                           RelevanceVerdict,
                                           run_with_lock_retry)

                    def _write_rel_verdicts():
                        vs = _vgs()
                        try:
                            _keys = {r.story_id for r in vs.query(
                                RelevanceVerdict.story_id).filter(
                                    RelevanceVerdict.user_id == user_id,
                                    RelevanceVerdict.context_sig == _ctx_sig,
                                    RelevanceVerdict.story_id.in_(
                                        list(_new_verdicts)))}
                            for sid, excl in _new_verdicts.items():
                                if sid not in _keys:
                                    vs.add(RelevanceVerdict(
                                        user_id=user_id, story_id=sid,
                                        context_sig=_ctx_sig,
                                        prompt_variant=_rel_variant,
                                        excluded=excl))
                            # Verdicts only matter while the story could
                            # surface; a week covers the coverage window.
                            from datetime import (datetime as _d2,
                                                  timedelta as _t2)
                            vs.query(RelevanceVerdict).filter(
                                RelevanceVerdict.created_at <
                                _d2.now(_tz.utc) - _t2(days=4)
                            ).delete(synchronize_session=False)
                            vs.commit()
                        finally:
                            vs.close()
                    run_with_lock_retry(_write_rel_verdicts,
                                        log_label="relevance_verdicts")
                except Exception as e:
                    log(f"[Relevance] verdict cache write skipped: {e}")

        # Merge cached + fresh verdicts back to candidate indices; the cap
        # below then applies to the whole excluded set exactly as before.
        _verdicts = dict(_judged)
        _verdicts.update(_new_verdicts)
        exclude = {i for i, s in enumerate(candidates)
                   if _verdicts.get(s.id)}
        if exclude:
            # Scale the cap to how much material is actually available. On a thin
            # day, dropping 30% of a small pool is what turns a 25-minute episode
            # into a 14-minute one: on 2026-08-30 the model wanted to exclude
            # 44 of 64 stories (69%) and the cap was the only thing preventing it.
            # Wanting to exclude two thirds is itself a signal the filter is
            # miscalibrated, so log it loudly rather than silently capping.
            if len(candidates) < 40:
                cap_pct = 0.12
            elif len(candidates) < 80:
                cap_pct = 0.20
            else:
                cap_pct = 0.30
            max_exclude = int(len(candidates) * cap_pct)
            if len(exclude) > max_exclude:
                over = len(exclude) / max(len(candidates), 1)
                level = "MISCALIBRATED" if over > 0.5 else "capped"
                log(f"[Relevance] {level}: LLM wanted to exclude "
                    f"{len(exclude)}/{len(candidates)} ({over:.0%}), capping at {max_exclude}")
                sorted_excludes = sorted(exclude, key=lambda i: candidates[i].relevance_score if i < len(candidates) else 999)
                exclude = set(sorted_excludes[:max_exclude])
            filtered = [s for i, s in enumerate(stories) if i not in exclude or i >= 100]
            dropped = len(stories) - len(filtered)
            if dropped > 0:
                log(f"[Relevance] LLM excluded {dropped} low-relevance stories")
            return filtered
        return stories
    except Exception as e:
        log(f"[Relevance] LLM filter failed, keeping all: {e}")
        return stories


# Each entry is (reason, predicate). Order decides only which reason is
# REPORTED for a story that trips several, never whether it is dropped.
def _is_forum_question(title, source_name):
    """A help request on a subreddit is not news.

    Scoped to subreddit sources ON PURPOSE. A real headline ending in a question
    mark is ordinary journalism - "Why is Argentina reigniting the Falklands
    dispute?" - so the same rule applied everywhere would cut real stories.
    Measured over 251 subreddit stories: 49 end in a question mark and are not
    otherwise filtered, every one a personal setup question ("what OS should i
    go with? (server)", "Any tips for my current setup?"), all at base_score
    <= 0.40. Six of them reached the LLM relevance call on 2026-09-09 alone and
    drained homelab to nothing.
    """
    if not source_name or not source_name.startswith("r/"):
        return False
    # Strip one trailing parenthetical first: "what OS should i go with?
    # (server)" is a question whose title does not end in a question mark.
    t = re.sub(r"\s*\([^()]*\)\s*$", "", (title or "").rstrip()).rstrip()
    # Deliberately NOT "contains a question mark". That would also catch
    # "Do you run bitwarden-lite on Docker? You can now go rootless+readonly",
    # which is a project announcement phrased as a rhetorical question - a real
    # post for this topic. It adds 7 catches and 1 false positive; the other 6
    # are caught by the relevance filter anyway.
    return t.endswith("?")


def _junk_reason(s, review_exempt):
    """Which stage-1 filter drops this story, or None if it survives."""
    title = s.title or ""
    summary = s.summary or ""
    source_name = s.source.name if s.source else ""
    if _is_product_review(title) and s.topic not in review_exempt:
        return "product_review"
    for reason, hit in (
        ("personal_blog", lambda: _is_personal_blog(title, summary)),
        ("podcast_episode", lambda: _is_podcast_episode(title, summary)),
        ("podcast_source", lambda: _is_podcast_source(source_name)),
        ("creator_content", lambda: _is_creator_content(title, summary)),
        ("press_release", lambda: _is_press_release(title)),
        ("advice_column", lambda: _is_advice_column(title)),
        ("personnel_news", lambda: _is_personnel_news(title)),
        ("product_listing", lambda: _is_product_listing(title)),
        ("promo_deal", lambda: _is_promo_deal(title, s.topic)),
        ("listicle_or_service", lambda: _is_listicle_or_service(title)),
        ("service_format", lambda: _is_service_format(title)),
        ("forum_question", lambda: _is_forum_question(title, source_name)),
        ("news_wrap", lambda: _is_news_wrap(title, summary)),
        ("opinion_or_service", lambda: _is_opinion_or_service(title, summary)),
        ("content_mill", lambda: _is_content_mill(title, summary)),
        ("obituary_or_notice", lambda: _is_obituary_or_notice(title, summary)),
    ):
        if hit():
            return reason
    return None


# Above this score the entity safety net defers to the LLM's freshness verdict.
# The net is a backstop for same-event stories the model MISSED; at this level it
# was instead overruling the model on the most consequential story of the day.
# Duplicates of such a story are still handled by dedup, and a genuine rehash is
# still caught by _is_continuation() and by the LLM itself.
ENTITY_NET_TRUST_LLM_SCORE = 0.8


# A story we cannot narrate is worth keeping only if it is important enough to
# justify a headline-only mention.
#
# Measured across the four episodes of 2026-09-03: every story the listener flagged as
# "too short" sat at base_score <= 0.5 (Swiss inflation 0.50, August jobs 0.40,
# midterm trades 0.40, Jay Leno 0.50), while everything worth keeping sat at
# >= 0.6 (Gloria Steinem's obituary 1.00, Bessent on energy prices 0.60, the
# Trump drone tariffs 0.60, the Nature and GLP-1 science 0.80). At this
# threshold the gate drops 1-7 stories per episode - 0-5% of its length - and
# keeps 5-9 important-but-starved ones.
NARRATABLE_MIN_SCORE = 0.6

# The same floor article_cache uses before it will store a body at all.
NARRATABLE_MIN_BODY = 400

# A summary this thin cannot carry a segment on its own.
NARRATABLE_MIN_SUMMARY_WORDS = 45


def _no_narratable_source(story):
    """True when we TRIED to fetch this story's text, got nothing, and the
    summary is too thin to narrate - and it is not important enough to say
    anyway.

    Deliberately requires `article_attempts > 0`: a story nobody attempted has
    no evidence against it, and predicting that a fetch would fail is how a
    working publisher gets silently dropped.
    """
    from models.db import decompress_text

    if (getattr(story, "article_attempts", 0) or 0) < 1:
        return False
    body = decompress_text(getattr(story, "article_text", None)) or (
        getattr(story, "content", None) or "")
    if len(body) >= NARRATABLE_MIN_BODY:
        return False
    if len((getattr(story, "summary", "") or "").split()) >= NARRATABLE_MIN_SUMMARY_WORDS:
        return False
    # base_score ONLY, not max(base, relevance). `relevance_score` carries the
    # personalisation boost, which says the listener likes the SUBJECT - it
    # cannot create content the story does not have, and a 20-word segment is a
    # bad listen however much they like the topic. The listener flagged "Cambodia Urged
    # to Invest in Sex Education" as too_short on 2026-09-13 while subscribed to
    # that very topic; it scored base 0.50 and relevance 0.605, so max() cleared
    # the 0.6 bar and the gate never fired.
    #
    # The threshold was CALIBRATED on base_score in the first place - "every
    # story the listener flagged as too short sat at base_score <= 0.5" - so feeding
    # max() a differently-scaled number silently decalibrated it.
    #
    # Measured blast radius over 1686 narrated stories since 2026-09-04: 40
    # (2.4%) got through on the boost alone, median segment 31 words, 37 of 40
    # under 50. Among them "Spotify Board Member Heidi O'Neill..." at 19 words,
    # base 0.30 and relevance 0.84 purely from an entity preference.
    score = float(getattr(story, "base_score", 0) or 0)
    return score < NARRATABLE_MIN_SCORE


# Which RUN is currently recording exclusions, per listener. This table is keyed
# (user_id, story_id) with no episode dimension, so two runs on the same day
# clobber each other: on 2026-09-06 the afternoon run stamped "excluded" on 20
# of the 42 stories the morning episode had already narrated. Keyed by user
# because a pipeline thread is per-listener.
_RUN_KEY = {}


def _set_run_key(user_id, episode_date):
    """Compute the run key the episode this run creates will carry.

    `sequence` is assigned at save time as the count of existing episodes for
    (user, date); generation is serialised by `_generation_running()`, so the
    same count here yields the same value.
    """
    try:
        from models.db import Episode, get_session
        s = get_session()
        try:
            seq = s.query(Episode).filter(
                Episode.user_id == user_id,
                Episode.date == episode_date,
            ).count()
        finally:
            s.close()
        _RUN_KEY[user_id] = f"{episode_date}#{seq}"
    except Exception:
        _RUN_KEY.pop(user_id, None)


def _record_exclusions(user_id, dropped):
    """Persist why each story was left out, per listener.

    Exclusion is a PER-LISTENER outcome (the relevance filter is given the
    listener's subscribed topics), so it belongs on UserStoryScore, not Story.
    Never raises: losing the audit trail must not fail an episode.
    """
    if not user_id or not dropped:
        return
    from models.db import UserStoryScore, get_session
    session = get_session()
    try:
        rows = {r.story_id: r for r in session.query(UserStoryScore).filter(
            UserStoryScore.user_id == user_id,
            UserStoryScore.story_id.in_(list(dropped)))}
        # UPDATE ONLY - never create. `get_curated_stories` JOINs on this table
        # and orders by relevance_score, so a row invented here (score 0.0)
        # would put an excluded story BACK into the candidate pool on a later
        # backfill run. Every story reaching this point was scored for this
        # listener, so the row already exists; a missing one means the story was
        # never a candidate and there is nothing to explain.
        missing = 0
        for sid, reason in dropped.items():
            row = rows.get(sid)
            if row is None:
                missing += 1
                continue
            row.exclusion_reason = reason
            run_key = _RUN_KEY.get(user_id)
            if run_key:
                # Re-assign rather than mutate: SQLAlchemy does not track
                # in-place changes to a JSON column, so a mutated dict is
                # silently never written.
                hist = dict(row.exclusion_history or {})
                hist[run_key] = reason
                row.exclusion_history = hist
        session.commit()
        log(f"[Script] Recorded {len(dropped) - missing} exclusion reasons for "
            f"user {user_id}" + (f" ({missing} unscored, skipped)" if missing else ""))
    except Exception as e:
        log(f"[Script] Could not record exclusion reasons: {e}")
        try:
            session.rollback()
        except Exception:
            pass
    finally:
        session.close()


def _select_topics(stories, topic_weights, user_id=None, floor_candidates=None,
                   seg_boost_ids=None, episode_date=None):
    """Select and rank topics. Returns ordered list of topics and stories grouped by topic.

    floor_candidates: stories that survived every stage EXCEPT the freshness
    stages (dropped by the LLM verdict or the entity safety net alone). Kept
    aside so the per-topic floor can be evaluated on the final set rather than
    mid-funnel.

    seg_boost_ids: stories with a current-version narration segment already
    written. They get SEGMENT_REUSE_BONUS on the within-topic sort - a reused
    segment costs a second listener nothing, and shared narration is the
    design: roughly half of all stories are meant to go to both listeners.
    The bonus breaks near-ties toward reuse without overriding a real
    relevance gap or any upstream exclusion verdict.
    """
    from pipeline.dedup import llm_dedup_stories

    def _hb(detail, pct):
        # The stall watchdog alerted twice in two days on this function: the
        # progress stamp was set once at "Filtering N stories" and the LLM
        # stages below can each legitimately run longer than the 20-minute
        # threshold. Each stage gets its own stamp so a slow stage reads as
        # progress, and only a genuinely stuck one alerts.
        if episode_date is not None and user_id is not None:
            prog.update(user_id, episode_date, "scripting", detail, pct)

    # Stage 1: fast regex filters for unambiguous junk (promo, listicles, podcast recaps)
    # Product review filter exempts topics with allow_reviews=True
    try:
        from models.db import get_session as _gs, Topic
        _review_session = _gs()
        try:
            _review_exempt_topics = frozenset(
                t.key for t in _review_session.query(Topic).filter(Topic.allow_reviews == True).all()
            )
        finally:
            _review_session.close()
    except Exception:
        from models.db import TOPIC_ALLOW_REVIEWS
        _review_exempt_topics = TOPIC_ALLOW_REVIEWS
    # Same drop set as the single boolean chain this replaces - a story is
    # dropped if ANY predicate fires - but it also reports WHICH one did.
    # "Why is this story not in my episode" was previously unanswerable: the
    # only record of an exclusion was the story's absence.
    dropped = {}
    kept = []
    from pipeline.geo_scope import drop_reason as _geo_drop_reason
    for st in stories:
        why = _junk_reason(st, _review_exempt_topics)
        if not why:
            # Geographic relevance: far-town municipal stories inside
            # local_news, and geo-restricted deals ineligible in New
            # England. Both are selection drops, not junk - the story stays
            # scored and stored, it just cannot reach this listener.
            why = _geo_drop_reason(st.title or "", st.summary or "",
                                   st.topic)
        if not why and _no_narratable_source(st):
            # We fetched and got nothing, the summary is a headline restatement,
            # and the story is not important enough to be worth thirty words.
            why = "no_narratable_source"
        if why:
            dropped[st.id] = why
        else:
            kept.append(st)
    stories = kept
    # Note: sports, celebrity gossip, and celebrity real estate are handled by
    # LLM reclassification to Sports/Entertainment topics. Users who don't
    # subscribe to those topics simply never see the stories. No regex needed.

    # Text dedup already ran in the scorer's post-processing pass (same-topic
    # text dedup sets duplicate_of in DB). Stories with duplicate_of are filtered
    # out before reaching _select_topics, so no need to re-run here.

    # Stage 3: LLM relevance filter for nuanced judgment calls
    _hb(f"Relevance filter on {len(stories)} stories...", 46)
    _before = {st.id for st in stories}
    stories = _llm_relevance_filter(stories, user_id=user_id)
    dropped.update({i: "llm_relevance" for i in _before - {st.id for st in stories}})

    # Stage 4: LLM dedup for semantic grouping the text pass misses
    # skip_text_dedup=True because scorer already ran same-topic text dedup
    # and duplicate_of stories were filtered before reaching here.
    # That pass is same-topic only, so collapse identical titles across topics
    # first - the LLM pass has been observed to miss those.
    from pipeline.dedup import collapse_identical_titles
    before = len(stories)
    _before = {st.id for st in stories}
    stories = collapse_identical_titles(stories)
    if len(stories) < before:
        log(f"[Script] Collapsed {before - len(stories)} cross-topic identical titles")
    dropped.update({i: "identical_title" for i in _before - {st.id for st in stories}})

    _hb(f"Dedup check on {len(stories)} stories...", 48)
    _before = {st.id for st in stories}
    stories = llm_dedup_stories(stories, skip_text_dedup=True,
                                episode_date=episode_date)
    dropped.update({i: "llm_dedup" for i in _before - {st.id for st in stories}})

    _hb(f"Assembling topics from {len(stories)} stories...", 50)
    _record_exclusions(user_id, dropped)
    by_topic = {}
    for s in stories:
        if s.topic not in by_topic:
            by_topic[s.topic] = []
        by_topic[s.topic].append(s)



    # Per-topic freshness floor, evaluated on the FINAL set. The previous
    # rescue ran between the freshness call and the entity-net/relevance/dedup
    # cuts, so a high-weight topic could satisfy the floor mid-funnel and still
    # lose every survivor to a later stage - us_news lost its whole chapter to
    # exactly that on 2026-09-24 (9 candidates -> 4 fresh -> 1 after the entity
    # net and relevance, under min_stories, no chapter). Only stories that fell
    # to a freshness-stage verdict are eligible here; relevance and dedup
    # verdicts stand.
    if floor_candidates:
        _final_ids = {s.id for s in stories}
        _rescued = []
        for _topic, _tw in topic_weights.items():
            if (_tw.weight or 1.0) < 1.0:
                continue
            if len(by_topic.get(_topic, [])) >= 2:
                continue
            _cand = sorted(
                (s for s in floor_candidates
                 if s.topic == _topic and s.id not in _final_ids
                 and (s.relevance_score or 0) >= FLOOR_MIN_SCORE),
                key=lambda s: s.relevance_score, reverse=True)
            for s in _cand[:2 - len(by_topic.get(_topic, []))]:
                stories.append(s)
                by_topic.setdefault(_topic, []).append(s)
                _final_ids.add(s.id)
                _rescued.append(s.id)
                log(f"[Freshness] floor rescue on final set: {_topic} <- "
                    f"{s.id} {s.title[:60]}")
        if _rescued and user_id:
            # The scalar reason must reflect the final outcome: these stories
            # are back in the pool, so 'llm_freshness'/'entity_repeat' would
            # mislead. exclusion_history keeps the drop verdict for the audit.
            try:
                from models.db import UserStoryScore as _USS, get_session as _rgs
                _rs = _rgs()
                try:
                    for _row in _rs.query(_USS).filter(
                            _USS.user_id == user_id,
                            _USS.story_id.in_(_rescued)):
                        _row.exclusion_reason = None
                    _rs.commit()
                finally:
                    _rs.close()
            except Exception:
                pass

    # Demote foreign-domestic stories inside the GEOGRAPHIC topics before the
    # ordering that decides what a chapter carries. This runs here, on
    # relevance_score, because that is the key used both within a topic and for
    # the topic's own ranking - and it is a demotion rather than a filter
    # because the classifier still misreads about 1 in 8 wanted geographic
    # stories. See pipeline/geo_filter for why it is not in the relevance
    # prompt and why it is its own call.
    try:
        from pipeline.geo_filter import (apply_penalty, flag_foreign_domestic,
                                          reroute_reclassified)
        _flagged = flag_foreign_domestic(stories, user_id)
        if _flagged:
            # A flagged story reclassified OUT of a world_news source goes back:
            # the two signals contradict each other and the source's own topic
            # is the tiebreaker. It still takes the penalty below.
            reroute_reclassified(stories, _flagged, by_topic)
            _moved = apply_penalty(stories, _flagged)
            log(f"[Geo] demoted {_moved} foreign-domestic stories")
    except Exception as e:
        log(f"[Geo] skipped: {e}")

    # Demote routine-incident stories inside local_news before the chapter
    # ordering. Same shape as the geo pass: a penalty, not a drop - the
    # classifier errs on the exceptional-scale boundary and a wrongly
    # judged story must still be able to surface. Measured 2026-11-12:
    # ~38% of narrated local stories were blotter-class by the listeners'
    # own bar. See pipeline/local_blotter.
    try:
        from pipeline.local_blotter import (apply_penalty as _blotter_pen,
                                            flag_routine_incidents)
        _bflagged = flag_routine_incidents(stories)
        if _bflagged:
            _bmoved = _blotter_pen(stories, _bflagged)
            log(f"[Blotter] demoted {_bmoved} routine-incident stories")
    except Exception as e:
        log(f"[Blotter] skipped: {e}")

    _seg_ids = seg_boost_ids or frozenset()
    for topic in by_topic:
        by_topic[topic].sort(
            key=lambda s: s.relevance_score
            + (SEGMENT_REUSE_BONUS if s.id in _seg_ids else 0.0),
            reverse=True)

    topic_agg = {}
    for topic, topic_stories in by_topic.items():
        w = topic_weights.get(topic)
        weight = w.weight if w else 1.0
        avg_score = sum(s.relevance_score for s in topic_stories[:5]) / min(len(topic_stories), 5)
        count = len(topic_stories)
        topic_agg[topic] = {
            "score": avg_score * weight * min(count / 3, 1.0),
            "stories": topic_stories,
            "weight": weight,
        }

    ranked_topics = sorted(topic_agg.keys(), key=lambda t: topic_agg[t]["score"], reverse=True)
    # One story is enough for a chapter.
    #
    # Requiring two silently discarded any topic that had exactly one story that
    # day - measured on 2026-08-30, four of user 1's subscribed topics and five of
    # user 2's, with surrogacy losing its only story every single day. Those
    # stories passed every filter and were then dropped for having no company.
    #
    # Two is a proxy for "is there enough to say", and a bad one. Chapters are
    # assembled from self-contained per-story segments, so "Now, in Surrogacy."
    # followed by one paragraph reads exactly like a bulletin item. The real
    # criterion is applied after assembly instead (MIN_CHAPTER_WORDS), where the
    # narration that actually got written can be measured rather than guessed at.
    viable_topics = [t for t in ranked_topics if len(by_topic.get(t, [])) >= 1]

    # Order topics: category grouping first, then user tier/position within each category
    from models.db import TOPIC_CATEGORY_DEFAULTS, CATEGORY_ORDER

    def _topic_sort_key(topic):
        tw = topic_weights.get(topic)
        cat = TOPIC_CATEGORY_DEFAULTS.get(topic, "lifestyle")
        cat_idx = CATEGORY_ORDER.index(cat) if cat in CATEGORY_ORDER else 99
        # Category is always primary sort key to prevent interleaving
        if tw and tw.tier is not None:
            return (cat_idx, tw.tier, tw.tier_position or 0, topic)
        return (cat_idx, 50, 0, topic)

    viable_topics.sort(key=_topic_sort_key)

    # Optimize ordering using bridge stories (dual-topic stories)
    bridges = {}
    for topic in viable_topics:
        for s in by_topic.get(topic, []):
            sec = getattr(s, 'secondary_topic', None)
            if sec and sec in viable_topics and sec != topic:
                key = (topic, sec)
                bridges[key] = bridges.get(key, 0) + 1

    if bridges:
        # Group by category, then use bridges to order within each category
        cat_groups = {}
        for t in viable_topics:
            cat = TOPIC_CATEGORY_DEFAULTS.get(t, "lifestyle")
            if cat not in cat_groups:
                cat_groups[cat] = []
            cat_groups[cat].append(t)

        reordered = []
        for cat in CATEGORY_ORDER:
            topics_in_cat = cat_groups.get(cat, [])
            if not topics_in_cat:
                continue
            if len(topics_in_cat) <= 2:
                reordered.extend(topics_in_cat)
                continue
            ordered = [topics_in_cat[0]]
            remaining = set(topics_in_cat[1:])
            while remaining:
                current = ordered[-1]
                best = max(remaining, key=lambda t: bridges.get((current, t), 0) + bridges.get((t, current), 0))
                ordered.append(best)
                remaining.remove(best)
            reordered.extend(ordered)
        for t in viable_topics:
            if t not in reordered:
                reordered.append(t)
        viable_topics = reordered

    return viable_topics, by_topic, topic_agg


def _parse_story_entities(s):
    if not getattr(s, 'entities', None):
        return []
    try:
        import json as _json
        return _json.loads(s.entities) if isinstance(s.entities, str) else (s.entities or [])
    except Exception:
        return []


def _verify_priors(stories, session):
    """Judge each unverified cross-day link and persist the verdict.

    Only stories that actually reach the freshness stage are ever asked about,
    and only once - `related_verified` is cached on the story, so the four daily
    runs and the second listener pay nothing. Returns how many were judged.
    """
    from models.db import Story as _S
    pending = [s for s in stories
               if getattr(s, "related_to", None)
               and getattr(s, "related_verified", None) is None]
    if not pending:
        return 0
    priors = {p.id: p for p in session.query(_S).filter(
        _S.id.in_([s.related_to for s in pending])).all()}
    pairs, owners = [], []
    for s in pending:
        p = priors.get(s.related_to)
        if not p:
            continue
        pairs.append({"title": s.title or "", "summary": s.summary or "",
                      "prior_title": p.title or "",
                      "prior_summary": p.summary or ""})
        owners.append(s)
    if not pairs:
        return 0

    from pipeline.prior_gate import verify_pairs
    keep = verify_pairs(pairs)
    # Write through the session that OWNS the rows, by id. `stories` comes from
    # `get_curated_stories`, which opens its own Session, so assigning to those
    # objects marks them dirty in a session nobody here commits - the verdicts
    # were applied in memory for the current run and then silently lost. The
    # symptom was invisible because the run still behaved correctly: every link
    # on 2026-09-11 and 09-12 was NULL in the database while the log said
    # "verified 150 cross-day priors". The costs were real though - every run
    # re-verified up to MAX_VERIFY links it had already paid for, the cache never
    # accumulated, and the UI could never show a verified "continuing coverage".
    verdicts = {}
    for i, st in enumerate(owners):
        v = i in keep
        # In-memory view only - a plain ORM assignment dirties whatever
        # session the caller's story is attached to, and the next query on it
        # autoflushes into a write transaction held across the LLM calls that
        # follow. The durable write goes through `session` by id just below.
        st.__dict__["related_verified"] = v
        verdicts[st.id] = v
    for row in session.query(_S).filter(_S.id.in_(list(verdicts))).all():
        row.related_verified = verdicts[row.id]
    session.commit()
    dropped = len(owners) - len(keep & set(range(len(owners))))
    log(f"[PriorGate] verified {len(owners)} cross-day priors, "
        f"{dropped} describe a separate story and will not be quoted "
        f"as previous coverage")
    return len(owners)


def _is_story_covered(story, covered_stories, covered_titles, covered_urls):
    """Check if a story is already covered in a previous chapter."""
    import json as _json
    from pipeline.dedup import _titles_match
    from pipeline.entities import resolve_entity, normalize_common

    if story.title.lower()[:50] in covered_titles:
        return True
    if story.url and story.url in covered_urls:
        return True

    s_ents = set()
    if getattr(story, 'entities', None):
        try:
            raw = _json.loads(story.entities) if isinstance(story.entities, str) else story.entities
            s_ents = {resolve_entity(e) for e in raw}
        except Exception:
            pass
    if s_ents:
        common = normalize_common()
        distinctive_ents = s_ents - common
        for prev in covered_stories:
            p_ents = set()
            if getattr(prev, 'entities', None):
                try:
                    raw_p = _json.loads(prev.entities) if isinstance(prev.entities, str) else prev.entities
                    p_ents = {resolve_entity(e) for e in raw_p}
                except Exception:
                    pass
            if p_ents:
                p_distinctive = p_ents - common
                shared_distinctive = distinctive_ents & p_distinctive
                shared_common = s_ents & p_ents & common
                if len(shared_distinctive) >= 2:
                    return True
                if len(shared_distinctive) >= 1 and len(shared_common) >= 1:
                    return True
    for prev in covered_stories:
        if _titles_match(story, prev):
            return True
    return False



def _coverage_match_index(deduped_coverage):
    """Per coverage item: (resolved entity set, title word set, title key).

    Resolved entities exclude blocked topic words and the hyper-common entity
    list - 'trump' alone cannot make two stories the same thread. Used by the
    freshness stage to decide which candidates have any prior coverage they
    could be rehashing, and to sign verdict-cache entries.
    """
    from pipeline.entities import _get_blocked_entities, resolve_entity
    from pipeline.dedup import COMMON_FOR_AFFINITY, _normalize_title
    blocked = {str(b).lower() for b in (_get_blocked_entities() or ())}

    def match_ents(names):
        out = set()
        for e in (names or []):
            if not e:
                continue
            r = resolve_entity(str(e))
            if (r and r not in blocked and str(e).lower() not in blocked
                    and r not in COMMON_FOR_AFFINITY):
                out.add(r)
        return out

    return [(match_ents(c.get('entities')),
             frozenset(_normalize_title(c.get('title') or '')),
             (c.get('title') or '').lower()[:50])
            for c in deduped_coverage]


def _match_ents_for(entities):
    """Same entity resolution _coverage_match_index applies to coverage."""
    from pipeline.entities import _get_blocked_entities, resolve_entity
    from pipeline.dedup import COMMON_FOR_AFFINITY
    blocked = {str(b).lower() for b in (_get_blocked_entities() or ())}
    out = set()
    for e in (entities or []):
        if not e:
            continue
        r = resolve_entity(str(e))
        if (r and r not in blocked and str(e).lower() not in blocked
                and r not in COMMON_FOR_AFFINITY):
            out.add(r)
    return out


def _related_cov_idxs(s_ents, s_words, cov_match):
    """Coverage items a story could be a rehash of: one shared non-generic
    entity is enough to ask the question, and a strong title overlap catches
    same-event stories whose entities were extracted differently."""
    rel = []
    for ci, (ce, cw, _ct) in enumerate(cov_match):
        if s_ents and ce and (ce & s_ents):
            rel.append(ci)
        elif (s_words and cw
              and len(s_words & cw) >= max(3, len(s_words) * 0.6)):
            rel.append(ci)
    return rel


def build_freshness_prompt(preamble, coverage_str, candidates):
    """The freshness prompt production serves, as a callable.

    Extracted verbatim from `generate_script` so an experiment can run the REAL
    artifact instead of a replica. Three reconstruction attempts VOIDED on their
    own validity gate at 59.8%, 67.2% and 67.2% - the third after rebuilding the
    inputs changed nothing - which is what finally justified touching the
    production path rather than patching the copy a fourth time.

    Verified byte-identical to the inline f-string it replaces; the string
    content is unindented in both, so moving it to module level cannot alter it.
    `tests/test_freshness_prompt.py` pins the distinctive clauses.
    """
    return f"""{preamble}

Recent coverage from past episodes:
{coverage_str}

For each candidate story, evaluate:
1. ENTITY MATCHING: Do the story and previous coverage describe the same core event (same location, incident, key actors)?
2. INFORMATION NOVELTY: Beyond previously reported facts, does this story contain new developments, escalations, updated figures with material changes, investigative findings, or official statements? Or does it merely repeat what was already known?
3. TEMPORAL CONTEXT: Is this a natural next-day rehash (STALE) or a substantive new chapter (FRESH)?

THE TEST: would a listener who already heard the earlier coverage have to UPDATE what they understand? If the story merely progressed the way anyone would expect, it is STALE - even though it is technically new information.

Mark FRESH when something became KNOWN or SETTLED that was not before:
- The unknown became known: a suspect is identified or arrested, a cause is determined, a missing person is found, a perpetrator is named
- A decision landed: verdict, ruling, vote, charges filed, resignation, deal signed, approval or ban
- The situation changed DIRECTION: a reversal, a new party entering, an unexpected escalation
- Investigative findings that contradict or reframe the earlier account

Mark STALE when the story only PROGRESSED AS EXPECTED:
- A larger casualty, damage or case figure. A bigger number is new information but not a new story
- Rescue, recovery, search or relief operations under way, continuing or expanding
- "The scale becomes clear", "what we know so far", live updates, photo and video essays
- An individual human-interest follow-up (one survivor, one family) on a covered event
- The procedural next step everyone already expected
- Same incident rehashed from a different source, or any opinion/analysis piece on it

Example: an attack on a public figure is FRESH. "Suspect identified" the next day is FRESH - the unknown became known. "Death toll rises", "rescuers continue searching" and "vigils held" are STALE, however new the details are.

"days_covered" is how many recent episodes already carried this thread. Raise the bar as it grows: at 1 a real development qualifies; at 2 or more, only something a listener would be surprised by. A thread should not appear on consecutive days just because it is still going.

If a candidate has "previously_covered_as", it was already in a recent episode. Only mark FRESH if it reports a genuinely new development by the test above.

Return the idx values of FRESH stories only.

Stories:
{json.dumps(candidates, indent=1)}"""

def evaluate_freshness(user_id, stories, session, episode_date,
                       prog_user=None, call_budget=None, stop_check=None):
    """Judge candidates fresh/stale against this listener's recent coverage.

    Returns (fresh_ids, recent_coverage). Verdicts persist in FreshnessVerdict
    keyed (story_id, cov_sig of the related coverage + days + prior + prompt
    variant), so a background tick can precompute them and later runs - or the
    other listener when their evidence is identical - replay without an LLM
    call. call_budget/stop_check bound a tick's work; unjudged candidates
    simply lack verdicts and get asked next tick or at run time.
    """
    pu = user_id if prog_user is None else prog_user
    prog.update(pu, episode_date, "scripting", "Checking freshness...", 35)
    from datetime import datetime as _dt2, timedelta as _td2
    try:
        ep_date = _dt2.strptime(episode_date, "%Y-%m-%d")
    except ValueError:
        ep_date = _dt2.now()

    # Past 7 days of this listener's episodes are the coverage the freshness
    # judgement answers against - the tick rebuilds the same context, so the
    # signatures it writes are the ones the run looks up.
    freshness_episodes = session.query(Episode).filter(
        Episode.user_id == user_id,
        Episode.date.in_([(ep_date - _td2(days=d)).strftime("%Y-%m-%d")
                          for d in range(FRESHNESS_MEMORY_DAYS)]),
    ).all()
    recent_coverage = []
    for ep in freshness_episodes:
        if not ep.script:
            continue
        try:
            ep_script = json.loads(ep.script) if isinstance(ep.script, str) else ep.script
            for ch in ep_script.get('chapters', []):
                if ch.get('topic') not in ('intro', 'signoff'):
                    for si, title in enumerate(ch.get('story_titles', [])):
                        entities = ch.get('story_entities', [{}])
                        ents = entities[si] if si < len(entities) else []
                        recent_coverage.append({
                            "title": title,
                            "entities": ents if isinstance(ents, list) else [],
                            "topic": ch.get('topic', ''),
                            "date": ep.date,
                        })
        except Exception:
            pass

    if not (recent_coverage and has_llm_key()):
        return {s.id for s in stories}, recent_coverage

    from pipeline.llm import llm_complete_json
    # Deduplicate coverage titles
    seen_titles = set()
    deduped_coverage = []
    for c in recent_coverage:
        key = c['title'].lower()[:50]
        if key not in seen_titles:
            seen_titles.add(key)
            deduped_coverage.append(c)

    # Batch freshness check by topic to stay within context window
    # Each batch: ~50 candidates + relevant coverage = fits in 16K
    from collections import defaultdict
    by_topic = defaultdict(list)
    for i, s in enumerate(stories):
        by_topic[s.topic].append((i, s))

    # Verify the cross-day priors ONCE before any of them is quoted at
    # the freshness prompt. `previously_covered_as` is the single field
    # that decision turns on, and measured over 179 real linked pairs
    # reweighted to the production mix, 58.8% of priors describe a
    # SEPARATE story - so on most linked stories the prompt was being
    # asked the wrong question and the story was dropped as stale. A
    # deterministic gate over the link features was pre-registered and
    # REJECTED (its bootstrap CI spanned both limits); this is the
    # measured alternative. Verdicts persist on the story, so a pair
    # costs one judgement ever rather than one per run per listener.
    try:
        _verify_priors(stories, session)
    except Exception as e:
        log(f"[PriorGate] skipped: {e}")

    all_fresh_indices = set()
    batch_size = 50

    # Coverage match index, built once. It drives the related-coverage
    # gate below and the verdict-cache signatures.
    from pipeline.dedup import _normalize_title as _norm_title
    _cov_match = _coverage_match_index(deduped_coverage)

    # The prompt is fetched once here instead of per batch - identical
    # result, and the variant names the cache namespace.
    from pipeline.prompt_manager import get_prompt as _gp
    freshness_preamble, _, _fv_variant = _gp(
        "freshness",
        "You are a news editor filtering your wire feed for duplicate coverage. Your editorial team relies on you to identify which stories represent genuinely novel developments versus rehashed coverage.")

    # Cached verdicts for this pool. A freshness verdict depends on the
    # coverage evidence the story is judged against, not on the run -
    # when the second listener's related coverage is the same set, the
    # first listener's verdict applies verbatim.
    from models.db import FreshnessVerdict
    import hashlib as _hl
    _fv_rows = {}
    _fv_new = []
    _auto_fresh = 0
    _cached_hits = 0
    calls = 0
    try:
        _fv_rows = {(r.story_id, r.cov_sig): r.verdict
                    for r in session.query(FreshnessVerdict).filter(
                        FreshnessVerdict.story_id.in_(
                            [s.id for s in stories])).all()}
    except Exception as e:
        log(f"[Freshness] verdict cache read failed, judging all: {e}")

    for topic, topic_stories in by_topic.items():
        # Build candidate list for this topic batch
        for batch_start in range(0, len(topic_stories), batch_size):
            if stop_check is not None and stop_check():
                break
            if call_budget is not None and calls >= call_budget:
                break
            batch = topic_stories[batch_start:batch_start + batch_size]
            related_ids = [s.related_to for _, s in batch if getattr(s, 'related_to', None)]
            related_map = {}
            if related_ids:
                for rel in session.query(Story).filter(Story.id.in_(related_ids)).all():
                    related_map[rel.id] = rel.title
            candidate_titles = []
            cand_meta = {}
            for orig_idx, s in batch:
                _ents = _parse_story_entities(s)
                entry = {"idx": orig_idx, "title": s.title,
                         "entities": _ents}
                _has_prev = (getattr(s, 'related_to', None)
                        and s.related_to in related_map
                        and getattr(s, 'related_verified', None) is not False)
                if _has_prev:
                    entry["previously_covered_as"] = related_map[s.related_to]
                _days = _days_running(_ents, topic, deduped_coverage)
                if _days:
                    entry["days_covered"] = _days

                # A story that shares nothing with anything this
                # listener heard cannot be a rehash - asking the model
                # anyway produced spurious "stale" drops on 29% of
                # no-coverage candidates (measured 2026-09-30: a veggie
                # skewering guide dropped against Trump/Venezuela
                # coverage). No coverage link -> fresh, no LLM needed.
                _s_ents = _match_ents_for(_ents)
                _s_words = frozenset(_norm_title(s.title or ''))
                _rel = _related_cov_idxs(_s_ents, _s_words, _cov_match)
                if not _rel and not _has_prev and not _days:
                    all_fresh_indices.add(orig_idx)
                    _auto_fresh += 1
                    continue

                _sig_parts = sorted(_cov_match[i][2] for i in _rel)
                if _has_prev:
                    _sig_parts.append(
                        "prev:" + related_map[s.related_to].lower()[:50])
                _sig = _hl.sha1(
                    f"{_fv_variant}|{'|'.join(_sig_parts)}|{_days}"
                    .encode()).hexdigest()
                _prior = _fv_rows.get((s.id, _sig))
                if _prior == 'fresh':
                    all_fresh_indices.add(orig_idx)
                    _cached_hits += 1
                    continue
                if _prior == 'stale':
                    _cached_hits += 1
                    continue
                candidate_titles.append(entry)
                cand_meta[orig_idx] = (s.id, _sig)
            if not candidate_titles:
                continue

            # Build coverage lines for this batch (same topic first, then cross-topic)
            # The PROMPT only sees the last week: older coverage would
            # bloat it without helping the model judge a fresh story.
            # The entity safety net below reads the full memory window.
            recent_cut = (ep_date - _td2(days=7)).strftime("%Y-%m-%d")
            prompt_cov = [c for c in deduped_coverage
                          if not c.get('date') or c['date'] >= recent_cut]
            topic_cov = [c for c in prompt_cov if c.get('topic', '') == topic]
            other_cov = [c for c in prompt_cov if c.get('topic', '') != topic]
            batch_coverage = topic_cov[:50] + other_cov[:20]
            cov_lines = []
            for c in batch_coverage:
                cov_lines.append(f"- {c['title']}" + (f" [{', '.join(c['entities'][:3])}]" if c.get('entities') else ""))

            freshness_schema = {
                "type": "object",
                "properties": {
                    "fresh_indices": {"type": "array", "items": {"type": "integer"}},
                },
                "required": ["fresh_indices"],
            }

            try:
                coverage_str = "\n".join(cov_lines[:40])
                freshness_prompt = build_freshness_prompt(
                    freshness_preamble, coverage_str, candidate_titles)
                with _purpose("freshness"):
                    result = llm_complete_json(
                        freshness_prompt,
                        schema=freshness_schema,
                        # 1500 truncated once on a ~4800-token batch
                        # (2026-09-30); the retry costs a full second
                        # call. 2500 fits easily in the 14k context.
                        max_tokens=2500,
                        # TEMPERATURE 0, measured 2026-09-16. This call had
                        # no override, so it inherited the 0.7 default onto a
                        # pure SELECTION task - and freshness is the largest
                        # filter in the pipeline, removing 42-58% of
                        # everything that reaches it.
                        #
                        # Six draws of the IDENTICAL prompt over the SAME 136
                        # real candidates on the M5 (gemma-4-26b, the weights
                        # production serves):
                        #
                        #   0.7   77.9 68.4 70.6 67.6 66.9 69.9  mean 70.2
                        #   0.0   72.1 72.1 72.1                 deterministic
                        #
                        # 11 points of keep rate - 91 to 106 stories of 136 -
                        # decided by the sampler. Temperature 0 removes that
                        # and is NOT more exclusive: 72.1 sits above the 0.7
                        # mean and inside its range.
                        #
                        # This is the same test relevance was put to and
                        # FAILED (18.6% against a 13.0-17.9 range, outside
                        # it, so relevance stays at 0.7). The rule is that a
                        # prompt must RUN at the temperature it was VALIDATED
                        # at; freshness was never validated at 0.7, it merely
                        # inherited it.
                        temperature=0,
                    )
                calls += 1
                # Heartbeat. This phase ran 64 minutes on 2026-09-01
                # without touching progress, so the stall watchdog fired
                # twice on a perfectly healthy run. An alert that cries
                # wolf is worse than no alert.
                prog.update(pu, episode_date, "scripting",
                            f"Checking freshness ({topic})...", 35)
                batch_fresh = set(result.get("fresh_indices", []))
                # Deterministic backstop. The prompt is asked to treat a
                # continuation headline as stale and does not always do
                # it: Himalayan flood coverage ran five days straight,
                # including "Desperate rescue attempts CONTINUE" and
                # "Death toll SURPASSES 1,000". Only fires once the
                # thread is already covered, so the same headline still
                # qualifies on day one.
                for _e in candidate_titles:
                    if _e["idx"] not in batch_fresh:
                        continue
                    _d = _e.get("days_covered", 0)
                    if _is_continuation(_e.get("title", ""), _d):
                        batch_fresh.discard(_e["idx"])
                        log(f"[Freshness] stale continuation (day {_d}): {_e.get('title','')[:70]}")
                all_fresh_indices.update(batch_fresh)
                # Persist per-story verdicts for reuse by later runs
                # whose related-coverage evidence is identical.
                for _e in candidate_titles:
                    _sid, _sg = cand_meta[_e["idx"]]
                    _fv_new.append((_sid, _sg,
                        'fresh' if _e["idx"] in batch_fresh else 'stale'))

                try:
                    from pipeline.llm_logger import log_llm_call
                    # Log ONE example per candidate, not one per batch.
                    # The batch row was unusable as training data: the
                    # DSPy signature is per-story, so `_load_examples`
                    # read only candidates[0] while `output_text` held
                    # the verdict for all 50 - and it dropped
                    # `previously_covered_as`, the single field the task
                    # turns on. 748 of 1240 freshness rows had no usable
                    # candidate at all. Store the structured per-story
                    # form the loader prefers instead.
                    id_by_idx = {i: st.id for i, st in batch}
                    cov_ctx = "; ".join(c["title"] for c in batch_coverage[:12])
                    # ALSO keep the batch form, under a separate key so
                    # it never enters the per-story DSPy pool. The two
                    # serve different jobs and neither substitutes: the
                    # per-story rows are training data for a per-story
                    # signature, while a head-to-head A/B has to replay
                    # the question PRODUCTION asked - 50 candidates in,
                    # fresh_indices out. Without this, freshness could
                    # not be tested by scripts/batch_ab.py at all, and
                    # freshness is the largest cut in the funnel: it
                    # keeps only 42-58% of candidates on every run.
                    log_llm_call(
                        "freshness_batch", freshness_prompt,
                        {"fresh_indices": sorted(batch_fresh)},
                        episode_date=episode_date,
                        story_ids=[st.id for _i, st in batch],
                        user_id=user_id,
                        metadata={"topic": topic,
                                  "candidates": candidate_titles,
                                  "coverage": cov_ctx},
                    )
                    for entry in candidate_titles:
                        ex = _freshness_example(entry, topic, cov_ctx, batch_fresh)
                        if ex is None:
                            continue
                        inp, out = ex
                        log_llm_call(
                            "freshness", inp, out,
                            episode_date=episode_date,
                            story_ids=[id_by_idx.get(entry["idx"])],
                            user_id=user_id,
                            metadata={"topic": topic},
                        )
                except Exception:
                    pass
            except Exception as e:
                # On failure, keep all stories in this batch
                all_fresh_indices.update(orig_idx for orig_idx, _ in batch)
                log(f"[Freshness] Batch {topic} failed, keeping all: {e}")

    if _auto_fresh or _cached_hits:
        log(f"[Freshness] {_auto_fresh} candidates had no related "
            f"coverage (auto-fresh), {_cached_hits} reused a cached verdict")
    if _fv_new:
        def _write_freshness_verdicts():
            vs = get_session()
            try:
                _keys = {(v.story_id, v.cov_sig) for v in
                         vs.query(FreshnessVerdict).filter(
                             FreshnessVerdict.story_id.in_(
                                 [x[0] for x in _fv_new])).all()}
                for _sid, _sg, _v in _fv_new:
                    if (_sid, _sg) not in _keys:
                        vs.add(FreshnessVerdict(
                            story_id=_sid, cov_sig=_sg, verdict=_v,
                            prompt_variant=_fv_variant))
                # Verdicts are only relevant while the story could still
                # surface; the coverage window is a week.
                vs.query(FreshnessVerdict).filter(
                    FreshnessVerdict.created_at <
                    _dt2.now(_tz.utc) - _td2(days=4)
                ).delete(synchronize_session=False)
                vs.commit()
            finally:
                vs.close()
        try:
            from models.db import run_with_lock_retry
            run_with_lock_retry(_write_freshness_verdicts,
                                log_label="freshness_verdicts")
        except Exception as e:
            log(f"[Freshness] verdict cache write skipped: {e}")

    return {stories[i].id for i in all_fresh_indices if i < len(stories)}, recent_coverage


def recent_used_story_ids(session, user_id, episode_date):
    """Story ids this listener already heard, per recent episodes.

    Same-day + previous 2 days of episodes' used_story_ids - the exclusion
    generate_script applies before curating, factored out so the enrichment
    tick builds the same pool a run will see.
    """
    used_story_ids = set()
    from datetime import datetime as _dt2, timedelta as _td2
    try:
        ep_date = _dt2.strptime(episode_date, "%Y-%m-%d")
        recent_dates = [(ep_date - _td2(days=d)).strftime("%Y-%m-%d")
                        for d in range(3)]
    except ValueError:
        recent_dates = [episode_date]
    earlier_episodes = session.query(Episode).filter(
        Episode.user_id == user_id,
        Episode.date.in_(recent_dates),
    ).all()
    for ep in earlier_episodes:
        ep_used = getattr(ep, 'used_story_ids', None)
        if ep_used:
            try:
                ids = json.loads(ep_used) if isinstance(ep_used, str) else ep_used
                used_story_ids.update(ids)
            except Exception:
                pass
    return used_story_ids


def generate_script(user_id, episode_date, user_name):
    if not has_llm_key():
        raise RuntimeError("LLM is not available - cannot generate episode without LLM")

    # Stamp every exclusion this run records with the episode it belongs to.
    _set_run_key(user_id, episode_date)

    session = get_session()
    try:
        # Exclude stories used in recent episodes (same-day + previous 2 days)
        # Also exclude NEW stories that cover the same event as recent stories
        # (title word overlap check catches multi-day recurring events like Ebola, ICE gloves)
        used_story_ids = recent_used_story_ids(session, user_id, episode_date)
        prog.update(user_id, episode_date, "scripting", "Preparing stories...", 32)

        # exclusion_reason is a current-run audit trail: clear the previous
        # run's residue so a story absent from THIS funnel doesn't carry a
        # stale verdict (a 0.99-scored bill still showed llm_relevance from a
        # run two days earlier on 2026-09-24). exclusion_history keeps the
        # per-run record and is untouched.
        try:
            from models.db import UserStoryScore as _USS
            session.query(_USS).filter(
                _USS.user_id == user_id
            ).update({"exclusion_reason": None})
            session.commit()
        except Exception:
            session.rollback()

        stories = get_curated_stories(user_id, episode_date, exclude_story_ids=used_story_ids if used_story_ids else None)
        if not stories:
            return None

        # Also exclude stories that match any used story by URL or normalized title
        # (catches same-event articles fetched later with different IDs).
        # Uses fast set lookups instead of O(n*m) SequenceMatcher comparisons.
        if used_story_ids:
            used_id_list = list(used_story_ids)
            used_stories = []
            for chunk_start in range(0, len(used_id_list), 500):
                chunk = used_id_list[chunk_start:chunk_start + 500]
                used_stories.extend(session.query(Story).filter(Story.id.in_(chunk)).all())
            if used_stories:
                used_urls = {u.url for u in used_stories if u.url}
                used_title_keys = {u.title.lower()[:60] for u in used_stories}
                from pipeline.dedup import _normalize_title
                used_word_sets = {frozenset(_normalize_title(u.title)) for u in used_stories}
                filtered = []
                for s in stories:
                    if s.url and s.url in used_urls:
                        continue
                    if s.title.lower()[:60] in used_title_keys:
                        continue
                    s_words = _normalize_title(s.title)
                    if len(s_words) >= 3 and any(
                        len(s_words & uw) >= max(3, len(s_words) * 0.6)
                        for uw in used_word_sets if len(uw) >= 2
                    ):
                        continue
                    filtered.append(s)
                if len(filtered) >= 15:
                    dropped = len(stories) - len(filtered)
                    if dropped > 0:
                        log(f"[Same-day] Title-match excluded {dropped} same-event stories from earlier episodes")
                    stories = filtered

        # Cross-day freshness: identify stories that are genuinely new vs
        # rehashes of events already covered in recent episodes. The judging
        # lives in evaluate_freshness - the shared enrichment tick calls the
        # same function per listener, so by the time a run gets here most
        # verdicts are already cached and only the delta (stories scored since
        # the last tick, or coverage that changed) costs LLM calls.
        fresh_ids, recent_coverage = evaluate_freshness(
            user_id, stories, session, episode_date)
        all_fresh_indices = {i for i, s in enumerate(stories)
                             if s.id in fresh_ids}
        all_stories_pre_fresh = list(stories)
        floor_candidates = []
        if recent_coverage and has_llm_key():
            freshness_applied = False
            if all_fresh_indices:
                fresh_stories = [s for i, s in enumerate(stories) if i in all_fresh_indices]
                if len(fresh_stories) >= 15:
                    log(f"[Freshness] LLM kept {len(fresh_stories)}/{len(stories)} stories as fresh")
                    # Freshness is the single largest cut in the funnel - on
                    # 2026-09-06 it dropped 145 of 249 - and it recorded NOTHING,
                    # so eleven us_news stories (one scoring 0.9) vanished from
                    # user 1's episode with no reason attached and the whole
                    # section was simply absent. An unexplained drop is
                    # indistinguishable from a bug.
                    _kept = {x.id for x in fresh_stories}
                    _record_exclusions(user_id,
                                       {x.id: "llm_freshness" for x in stories
                                        if x.id not in _kept})
                    stories = fresh_stories
                    freshness_applied = True

            # Per-topic floor candidate pool is computed AFTER the entity net
            # below: it covers every story dropped by either freshness stage
            # (llm_freshness or entity_repeat). The floor itself is applied
            # inside _select_topics on the final post-cut set - running it
            # mid-funnel meant relevance and dedup could still empty the topic
            # afterwards, which is how us_news lost its chapter on 2026-09-24.

            # Entity-based safety net: catch same-event stories the LLM missed
            from pipeline.entities import resolve_entity as _re, expand_entity_set_with_parents
            recent_ent_sets = []
            for c in recent_coverage:
                ents = {_re(e) for e in c.get('entities', []) if len(e) > 2}
                ents = expand_entity_set_with_parents(ents)
                if len(ents) >= 2:
                    recent_ent_sets.append(ents)
            if recent_ent_sets:
                entity_filtered = []
                for s in stories:
                    # A story that RESOLVES a thread shares the most entities
                    # with it, by construction - so this net cuts the most
                    # important story on every running thread. Measured over the
                    # corpus, 8 of 39 removals (20.5%) scored >= 0.80 and every
                    # one was a "became KNOWN or SETTLED" event, the freshness
                    # rule's textbook FRESH case:
                    #
                    #   1.00 Far-right AfD WINS vote in Saxony-Anhalt: exit polls
                    #   1.00 Seattle Times and Newsday sue OpenAI and Microsoft
                    #   0.90 Iran claims a strike on a U.S. ship, the U.S. denies
                    #   0.85 Trump official: 'there may not be a nuclear agreement'
                    #   0.80 Witkoff and Kushner MEET with Putin
                    #
                    # This runs on stories the LLM already judged FRESH, having
                    # been shown the prior, so it OVERRIDES a positive verdict on
                    # entity overlap alone - and overlap is inflated further by
                    # expand_entity_set_with_parents on both sides. Deterministic
                    # backstops should catch what the model missed, not overrule
                    # it on the day's biggest story.
                    if float(getattr(s, "base_score", 0) or 0) >= ENTITY_NET_TRUST_LLM_SCORE:
                        entity_filtered.append(s)
                        continue
                    s_ents = {_re(e) for e in _parse_story_entities(s) if len(e) > 2}
                    s_ents = expand_entity_set_with_parents(s_ents)
                    if len(s_ents) >= 2:
                        is_repeat = any(len(s_ents & r_ents) >= 3 for r_ents in recent_ent_sets)
                        if is_repeat:
                            if freshness_applied:
                                # The LLM saw the prior coverage and kept this
                                # story; dropping it here would override that
                                # verdict on entity overlap alone. Log the
                                # would-be removal - if the kept stories turn
                                # out to be real repeats, restore the drop.
                                log(f"[Freshness] entity net would remove {s.id} "
                                    f"'{s.title[:70]}' (kept: LLM verdict stands)")
                                entity_filtered.append(s)
                            continue
                    entity_filtered.append(s)
                if len(entity_filtered) >= 15:
                    dropped = len(stories) - len(entity_filtered)
                    if dropped > 0:
                        log(f"[Freshness] Entity safety net removed {dropped} additional repeats")
                        _kept2 = {x.id for x in entity_filtered}
                        _record_exclusions(user_id,
                                           {x.id: "entity_repeat" for x in stories
                                            if x.id not in _kept2})
                    stories = entity_filtered

            # Floor pool: every story dropped by either freshness stage.
            # Relevance/dedup verdicts downstream still stand - the floor can
            # only resurrect what freshness or the entity net removed.
            post_net_ids = {s.id for s in stories}
            floor_candidates = [s for s in all_stories_pre_fresh
                                if s.id not in post_net_ids and not s.duplicate_of]

        all_used_ids = set()

        topic_weights = {
            tw.topic: tw
            for tw in session.query(TopicWeight).filter(TopicWeight.user_id == user_id).all()
        }

        # Filter out stories already marked as duplicates by the scorer
        _dupes = [s for s in stories if s.duplicate_of]
        if _dupes:
            _record_exclusions(user_id, {s.id: "scorer_duplicate" for s in _dupes})
        stories = [s for s in stories if not s.duplicate_of]
        prog.update(user_id, episode_date, "scripting", f"Filtering {len(stories)} stories (relevance + dedup)...", 45)

        # Stories that already have a usable segment at the current prompt
        # version are free to serve to this listener. Looked up once here and
        # applied as a within-topic ordering bonus inside _select_topics.
        seg_boost_ids = set()
        try:
            from models.db import StorySegment
            from pipeline.segments import (SEGMENT_PROMPT_VERSION,
                                           MIN_SEGMENT_WORDS, SEGMENT_SYSTEM)
            from pipeline.prompt_manager import get_prompt as _gp_seg
            _seg_sys, _, _seg_var = _gp_seg("segment", SEGMENT_SYSTEM)
            _seg_ver = (SEGMENT_PROMPT_VERSION if _seg_var == "baseline"
                        else f"{SEGMENT_PROMPT_VERSION}+opt")
            seg_boost_ids = {
                r.story_id for r in session.query(StorySegment).filter(
                    StorySegment.prompt_version == _seg_ver,
                    StorySegment.word_count >= MIN_SEGMENT_WORDS,
                    StorySegment.story_id.in_([s.id for s in stories]))}
        except Exception as e:
            log(f"[Script] segment reuse lookup skipped: {e}")
        if seg_boost_ids:
            log(f"[Script] {len(seg_boost_ids)} candidates already have "
                f"segments; ordering bonus {SEGMENT_REUSE_BONUS} applies")

        viable_topics, by_topic, topic_agg = _select_topics(
            stories, topic_weights, user_id=user_id,
            floor_candidates=floor_candidates, seg_boost_ids=seg_boost_ids,
            episode_date=episode_date)

        # Include dedup-dropped stories
        from pipeline.dedup import get_dropped_ids
        for sid in get_dropped_ids():
            all_used_ids.add(sid)

        chapters = []
        total_steps = len(viable_topics) + 2
        step_num = 0

        # --- Weather + time-of-day greeting ---
        weather_line = ""
        from datetime import datetime as _dt
        from zoneinfo import ZoneInfo as _ZI

        user_tz_str = "America/New_York"
        try:
            session_tz = get_session()
            user_tz_obj = session_tz.query(User).get(user_id)
            user_tz_str = getattr(user_tz_obj, 'timezone', None) or "America/New_York"
            session_tz.close()
            local_hour = _dt.now(_ZI(user_tz_str)).hour
        except Exception:
            local_hour = _dt.now().hour

        greeting = "Good morning" if local_hour < 12 else "Good afternoon" if local_hour < 18 else "Good evening"

        try:
            from sources.weather import get_weather_brief
            session2 = get_session()
            user = session2.query(User).get(user_id)
            user_location = getattr(user, 'location', None)
            session2.close()
            if user_location:
                weather_line = get_weather_brief(user_location, current_hour=local_hour) or ""
        except Exception as e:
            print(f"Weather fetch failed: {e}")

        from pipeline.tts_format import format_date_for_tts
        try:
            date_pretty = format_date_for_tts(episode_date)
        except Exception:
            date_pretty = episode_date

        # --- Build intro (greeting + weather + generation time) ---
        # Check user preference for showing generation time
        show_gen_time = True
        try:
            session_gt = get_session()
            user_gt = session_gt.query(User).get(user_id)
            show_gen_time = getattr(user_gt, 'show_gen_time', True)
            if show_gen_time is None:
                show_gen_time = True
            session_gt.close()
        except Exception:
            pass
        gen_note = ""
        if show_gen_time:
            try:
                local_time = _dt.now(_ZI(user_tz_str))
                hour = int(local_time.strftime("%-I"))
                minute = int(local_time.strftime("%M"))
                ampm = local_time.strftime("%p").upper()
                hour_words = ["twelve", "one", "two", "three", "four", "five",
                              "six", "seven", "eight", "nine", "ten", "eleven", "twelve"]
                tens = ["", "", "twenty", "thirty", "forty", "fifty"]
                ones = ["", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]
                teens = ["ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen",
                         "sixteen", "seventeen", "eighteen", "nineteen"]
                if minute == 0:
                    time_str = f"{hour_words[hour]} {ampm}"
                elif minute < 10:
                    time_str = f"{hour_words[hour]} oh {ones[minute]} {ampm}"
                elif minute < 20:
                    time_str = f"{hour_words[hour]} {teens[minute - 10]} {ampm}"
                elif minute % 10 == 0:
                    time_str = f"{hour_words[hour]} {tens[minute // 10]} {ampm}"
                else:
                    time_str = f"{hour_words[hour]} {tens[minute // 10]} {ones[minute % 10]} {ampm}"
                gen_note = f" This episode was generated at {time_str}."
            except Exception:
                pass
        intro = f"{greeting}, {user_name}. Today is {date_pretty}.{gen_note}"
        if weather_line:
            intro += f"  \n{weather_line}"
        chapters.append({"title": "Intro", "topic": "intro", "script": intro})

        combined_chapters = {}
        announced_topics = set()   # every topic gets a spoken header

        # --- Topic Chapters ---
        covered_titles = set()
        covered_urls = set()
        covered_stories = []  # actual story objects for title-match cross-chapter dedup
        for i, topic in enumerate(viable_topics):
            step_num += 1
            label = combined_chapters.get(topic) or _get_topic_labels().get(topic, topic)
            prog.update(user_id, episode_date, "scripting",
                        f"Writing {label} ({i + 1}/{len(viable_topics)})...",
                        int(step_num / total_steps * 100))

            all_topic_stories = by_topic.get(topic, [])
            next_topic = viable_topics[i + 1] if i + 1 < len(viable_topics) else None
            topic_stories = [s for s in all_topic_stories
                            if not _is_story_covered(s, covered_stories, covered_titles, covered_urls)
                            and s.relevance_score >= 0.3
                            and (s.summary and len((s.summary or '').strip()) >= 20)][:8]
            # Place bridge stories (secondary_topic matches next chapter) at the end for flow
            if next_topic and len(topic_stories) > 2:
                bridge = [s for s in topic_stories if getattr(s, 'secondary_topic', None) == next_topic]
                non_bridge = [s for s in topic_stories if s not in bridge]
                topic_stories = non_bridge + bridge

            if len(topic_stories) < 2:
                topic_stories = [s for s in all_topic_stories
                                if not _is_story_covered(s, covered_stories, covered_titles, covered_urls)
                                and s.relevance_score >= 0.2][:5]
            # Allow single-story chapters for niche topics the user cares about
            # (e.g., Wearables, Muscle Building, Fertility) - these get merged
            # into Quick Hits if too short
            min_stories = 1 if i >= 5 else 2
            if len(topic_stories) < min_stories:
                continue

            # Within-chapter dedup: merge stories about the same event/study
            from pipeline.dedup import _titles_match, _cluster_pick_score  # noqa: F811
            within_clusters = []
            within_used = set()
            for si, s in enumerate(topic_stories):
                if si in within_used:
                    continue
                cluster = [s]
                within_used.add(si)
                for sj in range(si + 1, len(topic_stories)):
                    if sj in within_used:
                        continue
                    if _titles_match(s, topic_stories[sj]):
                        cluster.append(topic_stories[sj])
                        within_used.add(sj)
                within_clusters.append(max(cluster, key=lambda x: _cluster_pick_score(x)))
            topic_stories = within_clusters
            if len(topic_stories) < min_stories:
                continue

            # Adaptive story allocation: higher-weight topics get more slots
            tw = topic_weights.get(topic)
            topic_weight = tw.weight if tw else 1.0
            high_quality = sum(1 for s in topic_stories if s.relevance_score >= 0.5)
            if topic_weight >= 1.5 and high_quality >= 4:
                max_stories = 6
            elif i < 5:
                max_stories = 5
            elif high_quality <= 2:
                max_stories = 3
            else:
                max_stories = 4
            sent_stories = topic_stories[:max_stories]

            # Adaptive word targets based on topic importance, user interest, and story quality
            num_chapters = len(viable_topics)
            tw = topic_weights.get(topic)
            user_weight = tw.weight if tw else 1.0
            desired_minutes = (tw.max_deep_dive_minutes if tw and tw.max_deep_dive_minutes else 3)
            topic_agg.get(topic, {})
            n_stories = len(sent_stories)
            top_story_score = max((s.relevance_score for s in sent_stories), default=0.5)

            # Start from user's desired depth for this topic (minutes * 150 wpm)
            target_from_duration = desired_minutes * 150
            # Base budget to keep total episode reasonable (~25 min)
            per_chapter_budget = max(200, min(550, 3750 // max(num_chapters, 1)))
            # Blend: user's desired depth weighted with episode budget
            base_target = int(target_from_duration * 0.5 + per_chapter_budget * 0.5)

            # Scale by user interest weight (0.5-2.0 maps to 0.8x-1.2x)
            interest_mult = 0.8 + (min(user_weight, 2.0) - 0.5) * 0.27
            # Scale by story quality (higher scored = more depth)
            quality_mult = 0.85 + (min(top_story_score, 1.0) - 0.5) * 0.5
            # Fewer stories = more depth per story (1 story gets 1.3x, 5+ gets 1.0x)
            depth_mult = 1.0 + max(0, (3 - n_stories)) * 0.15

            target_words = int(base_target * interest_mult * quality_mult * depth_mult)
            target_words = max(150, min(750, target_words))
            word_min = int(target_words * 0.8)
            word_max = target_words
            word_target = f"{word_min}-{word_max}"
            max_tokens = max(800, target_words * 3)

            # --- Shared per-story segments -------------------------------------
            # Each story is narrated once and reused by every listener; segment
            # length follows the source rather than a quota. Personalisation is
            # therefore pure selection: take stories in relevance order until
            # THIS listener's chapter budget is spent.
            chapter_text = None
            seg_para_counts = None
            if USE_SEGMENTS:
                seg_texts, seg_stories, used_words, reused = select_for_budget(
                    topic_stories, word_max, max_stories)
                if seg_stories:
                    sent_stories = seg_stories
                    chapter_text = assemble_chapter(seg_texts)
                    # Segments are joined in story order, so the paragraph ->
                    # story map is known exactly here. Emitting it removes the
                    # UI's need to guess (see chapters.append below).
                    seg_para_counts = [
                        max(1, len([q for q in t.split("\n\n") if q.strip()]))
                        for t in seg_texts
                    ]
                    log(f"[Script] {topic}: {len(seg_stories)} stories, {used_words}w, "
                        f"{reused} segment(s) reused (budget {word_max}w)")
                else:
                    log(f"[Script] {topic}: no segments available, writing the "
                        f"chapter in one call")

            # Everything below builds the WHOLE-CHAPTER FALLBACK, used only when
            # segment generation produced nothing for this topic. Skip it
            # entirely on the normal path rather than assembling a prompt that
            # will not be sent.
            story_blocks = []
            for s in (sent_stories if chapter_text is None else []):
                article = ""
                summary = (s.summary or '')[:500]
                summary_short = len(summary.strip()) < 150
                if s.url and (s.relevance_score >= 0.5 or summary_short):
                    from pipeline.article_cache import get_article
                    slice_chars = 1200 if summary_short else 800
                    article = get_article(s, max_chars=slice_chars)
                source_name = s.source.name if s.source else "Unknown"
                # Strip domain suffixes from titles before sending to LLM
                clean_title = re.sub(r'\s+[-–|]\s+[A-Za-z0-9][A-Za-z0-9.-]*\.(com|org|net|io|co|us|edu|gov)\s*$', '', s.title)
                block = f"Source: {source_name}\nTitle: {clean_title}\nSummary: {summary}"
                if article:
                    context_chars = 900 if summary_short else 600
                    block += f"\nContext: {article[:context_chars]}"
                story_blocks.append(block)
            n_stories = len(sent_stories)

            # Build a brief list of already-covered topics for the LLM
            already_covered = ""
            if covered_stories:
                recent_titles = [s.title for s in covered_stories[-15:]]
                already_covered = "\n\nStories already covered in earlier chapters (do NOT repeat these):\n" + "\n".join(f"- {t}" for t in recent_titles)

            min_words = word_target.split('-')[0]
            max_words_target = word_target.split('-')[1]
            total_target_min = round(num_chapters * int(min_words) / 150)
            chapter_prompt = f"""Write the {label} chapter (chapter {i+1} of {num_chapters}) for {user_name}'s podcast on {date_pretty}.
This episode has {num_chapters} topic chapters targeting ~{total_target_min} minutes total.
This chapter should be {word_target} words (~{round(int(min_words)/150, 1)}-{round(int(max_words_target)/150, 1)} minutes).

Stories to cover:
{chr(10).join(story_blocks)}{already_covered}

For EACH story, write a substantial paragraph (3-5 sentences) covering:
- What happened (the key facts)
- Who is involved (specific names, organizations)
- Numbers and context (dollar amounts, percentages, dates, locations)
- Why it matters to the listener

CRITICAL RULES:
- Cover ALL {n_stories} stories above. Do not skip any. Allocate roughly equal space to each.
- Do NOT invent, fabricate, or add any stories, facts, statistics, quotes, or events not in the provided source material.
- Do NOT claim stories are "related" unless they genuinely cover the same event. Use neutral transitions like "Separately," or "In other news," between unrelated stories.
- If a detail is not in the source material, do not write "While the specific X was not detailed" - just omit that detail.
- If there are few stories, write a shorter chapter. Never pad with made-up content.

Write {word_target} words covering all {n_stories} stories. Do not stop short, but also do not pad beyond {max_words_target} words."""
            if chapter_text is None:
                # FALLBACK ONLY. Segments are the normal path; this runs when
                # every segment for a topic failed to generate. Kept so one bad
                # fetch cannot silently empty a chapter, but it is not the
                # prompt that writes episodes any more - do not tune it.
                log(f"[Script] {topic}: falling back to whole-chapter generation")
                with _purpose("chapter"):
                    chapter_text = llm_complete(
                        chapter_prompt,
                        system=CHAPTER_SYSTEM,
                        max_tokens=max_tokens,
                    )

            try:
                from pipeline.llm_logger import log_llm_call
                # Only log an example when the chapter prompt actually produced
                # this text. In the segment path the prose came from per-story
                # calls, so logging it here would file a prompt/response pair
                # that never happened and poison the chapter training set.
                if USE_SEGMENTS and seg_stories:
                    raise StopIteration
                ch_sids = [s.id for s in sent_stories]
                log_llm_call("chapter", chapter_prompt, chapter_text,
                             system_prompt=CHAPTER_SYSTEM[:200],
                             episode_date=episode_date, story_ids=ch_sids,
                             user_id=user_id,
                             metadata={"topic": topic, "word_target": word_target, "n_stories": len(sent_stories),
                                       "story_titles": [s.title for s in sent_stories]})
            except StopIteration:
                pass
            except Exception:
                pass

            cleaned = _strip_tts_artifacts(chapter_text)

            # Remove square brackets
            cleaned = re.sub(r'\[([^\]]{2,50})\]', r'\1', cleaned)

            # Cap word count - use the adaptive target, with headroom
            max_words = min(900, word_max + 100)
            words = cleaned.split()
            if len(words) > max_words:
                truncated = ' '.join(words[:max_words])
                # Find the last complete sentence
                for end_char in ['. ', '.\n']:
                    pos = truncated.rfind(end_char)
                    if pos > len(truncated) * 0.4:
                        cleaned = truncated[:pos + 1]
                        break
                else:
                    last_period = truncated.rfind('.')
                    if last_period > len(truncated) * 0.4:
                        cleaned = truncated[:last_period + 1]
                    else:
                        cleaned = truncated.rsplit(',', 1)[0] + '.' if ',' in truncated else truncated + '.'

            # Clean up any truncated sentences left by word-count capping
            cleaned = re.sub(r'[A-Z][^.]{5,80}\s+\.(?:\s|$)', '', cleaned)
            cleaned = cleaned.strip()

            # Skip chapters that came out too short (LLM had nothing to say)
            if len(cleaned.split()) < 60:
                continue

            # Derive overflow from what was ACTUALLY sent, not from the
            # positional cap. When segments are used, select_for_budget()
            # reassigns sent_stories by word budget and can include a story
            # past max_stories - so `topic_stories[max_stories:]` listed
            # stories that were in the episode. Five of 26 overflow entries in
            # EP366 were stories the listener had just heard, under a heading
            # that says they were NOT sent to the writer.
            _sent_ids = {s.id for s in sent_stories}
            overflow_stories = [s for s in topic_stories if s.id not in _sent_ids]
            # These survived every filter and lost only to the chapter's word
            # budget, which is a materially different answer to "why did I not
            # hear this" than being judged irrelevant or duplicate. Recording it
            # here completes the funnel: stage-1 junk, relevance, dedup, budget.
            if overflow_stories:
                _record_exclusions(user_id, {s.id: "budget" for s in overflow_stories})
            # Add spoken topic header on FIRST chapter in each category group
            # Uses the specific topic label (e.g. "Animal & Nature Science")
            # instead of the generic category label (e.g. "Lifestyle")
            # Announce EVERY topic, not just the first of each category. Firing
            # once per category meant a listener heard "Now, in World News",
            # then US News, AI and Cybersecurity went by unannounced - topic
            # changes happened silently and the only cue was another
            # "Separately,". Four of eight chapters in the 2026-08-30 episode
            # had no spoken header at all.
            # Drop a chapter that produced almost nothing. Announcing a topic
            # and then saying twenty words is worse than skipping it, and this
            # is the check that makes a one-story topic safe to allow.
            if len(cleaned.split()) < MIN_CHAPTER_WORDS:
                log(f"[Script] {topic}: only {len(cleaned.split())}w of narration "
                    f"after assembly; skipping the chapter")
                continue

            topic_label = TOPIC_LABELS.get(topic, label)
            if topic not in announced_topics:
                cleaned = f"Now, in {topic_label}.\n\n{cleaned}"
                announced_topics.add(topic)

            # How many paragraphs of narration each story contributed, in story
            # order. Counts rather than absolute indices, because the two
            # consumers slice `script` differently: TTS splits on any newline
            # and keeps paragraphs over 30 characters (so a long spoken header
            # like "Now, in Personal Finance and FIRE." survives and shifts
            # every index by one), while the transcript view splits on blank
            # lines, keeps anything over 20, and drops the header outright.
            # Counts are the same in both frames; each consumer applies its own
            # offset.
            # The counts are computed from the segment texts BEFORE the chapter
            # is cleaned, so cleaning can drop a paragraph and leave them
            # describing text that no longer exists. That happened once in
            # EP356: four stories, counts summing to four, three paragraphs
            # actually present, and the consumer saw a negative offset. Verify
            # against the assembled text and emit nothing rather than a map that
            # does not describe it - the UI falls back to its heuristic, which is
            # worse than exact but far better than wrong.
            story_para_counts = None
            if seg_para_counts and len(seg_para_counts) == len(sent_stories):
                actual = len([q for q in re.split(r'\n\n+', cleaned)
                              if q.strip() and len(q.strip()) > 20
                              and not re.match(r'^Now,?\s+in\s', q.strip(), re.I)])
                if sum(seg_para_counts) == actual:
                    story_para_counts = seg_para_counts
                else:
                    log(f"[Script] {topic}: paragraph map discarded - "
                        f"{sum(seg_para_counts)} expected from segments, {actual} in the "
                        f"assembled chapter; a segment was emptied by cleaning")

            chapters.append({
                "title": label, "topic": topic, "script": cleaned,
                "story_para_counts": story_para_counts,
                "story_ids": [s.id for s in sent_stories],
                "story_titles": [s.title for s in sent_stories],
                "story_entities": [_parse_story_entities(s) for s in sent_stories],
                "overflow_ids": [s.id for s in overflow_stories] if overflow_stories else [],
                "overflow_titles": [s.title for s in overflow_stories] if overflow_stories else [],
            })
            for s in topic_stories:
                covered_titles.add(s.title.lower()[:50])
                covered_stories.append(s)
                if s.url:
                    covered_urls.add(s.url)
                all_used_ids.add(s.id)

        # Short chapters are NOT merged.
        #
        # A "Quick Hits" chapter used to absorb every chapter under 120 words.
        # Measured over 14 such chapters it held 25 stories - typically one or
        # two - and the topics it swallowed were exactly the niche ones the
        # listener had chosen: wearables, home lab, outdoor activities,
        # fertility, education. The threshold was also an arbitrary cliff:
        # plenty of KEPT chapters ran 120-200 words, so a 118-word chapter was
        # buried while a 121-word one was announced normally.
        #
        # The costs were real. The merged chapter's topic became the literal
        # string "quick_hits", which is in no TOPIC_LABELS, no TopicWeight and no
        # category ordering, so those stories lost their topic identity for
        # ordering, for the spoken header ("In wearables," instead of "Now, in
        # Wearables.") and for the topic chip - rating that chip would have
        # written a topic:quick_hits preference nothing consumes. The merge also
        # dropped every story_id, leaving 190-280 spoken words per episode with
        # no rateable rows at all.
        #
        # Since chapters are assembled from self-contained per-story segments, a
        # two-story chapter reads perfectly well on its own. Word budgets are
        # computed before this point, so keeping the chapters separate does not
        # change episode length - only how the same stories are announced.

        # --- Signoff ---
        step_num += 1
        prog.update(user_id, episode_date, "scripting", "Writing sign-off...", 95)

        # Guard: don't produce empty episodes
        content_chapters = [ch for ch in chapters if ch["topic"] not in ("intro", "signoff")]
        if len(content_chapters) < 2:
            log(f"[Script] Only {len(content_chapters)} content chapters - not enough for an episode")
            prog.update(user_id, episode_date, "error",
                        f"Only {len(content_chapters)} content chapters produced - check relevance filters and story availability")
            return None

        signoff = f"Thanks for listening, {user_name}. Until next time."
        chapters.append({"title": "That's a Wrap", "topic": "signoff", "script": signoff})

        title = f"{user_name}'s Daily Brief - {episode_date}"
        script_data = {"title": title, "chapters": chapters, "_used_story_ids": list(all_used_ids)}
        _save_episode(session, user_id, episode_date, script_data)
        prog.update(user_id, episode_date, "script_done", title, 100)
        return script_data

    except Exception as e:
        print(f"Script generation error: {e}")
        import traceback
        traceback.print_exc()
        content_chapters = [ch for ch in chapters if ch["topic"] not in ("intro", "signoff")]
        if len(content_chapters) >= 3:
            chapters.append({"title": "That's a Wrap", "topic": "signoff",
                             "script": f"That's all we have for now, {user_name}. We'll have more next time."})
            title = f"{user_name}'s Daily Brief - {episode_date}"
            script_data = {"title": title, "chapters": chapters}
            _save_episode(session, user_id, episode_date, script_data)
            prog.update(user_id, episode_date, "script_done", f"{title} (partial - {len(content_chapters)} chapters)", 100)
            return script_data
        prog.update(user_id, episode_date, "error", f"Script failed: {e}")
        return None
    finally:
        session.close()


def _save_episode(session, user_id, episode_date, script_data):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    user = session.query(User).get(user_id)
    user_tz = getattr(user, 'timezone', None) or "America/New_York"
    try:
        hour = datetime.now(ZoneInfo(user_tz)).hour
    except Exception:
        hour = datetime.now().hour

    if hour < 10:
        time_bucket = "Morning"
    elif hour < 12:
        time_bucket = "Late Morning"
    elif hour < 14:
        time_bucket = "Midday"
    elif hour < 16:
        time_bucket = "Afternoon"
    elif hour < 18:
        time_bucket = "Late Afternoon"
    elif hour < 21:
        time_bucket = "Evening"
    else:
        time_bucket = "Night"

    # Count only episodes that actually reached a listener. Counting abandoned
    # SCRIPT_READY rows made each interrupted retry climb the label:
    # "Late Morning Update" -> "Late Morning 2 Update" -> ...
    existing_in_bucket = 0
    for ep in session.query(Episode).filter(
        Episode.user_id == user_id,
        Episode.date == episode_date,
    ).all():
        if ep.status == EpisodeStatus.SCRIPT_READY and not ep.audio_path:
            continue
        if time_bucket.lower() in (ep.title or "").lower():
            existing_in_bucket += 1

    title = script_data["title"]
    if hour >= 10 or existing_in_bucket > 0:
        label = time_bucket
        if existing_in_bucket > 0:
            label = f"{time_bucket} {existing_in_bucket + 1}"
        title = title.replace("Daily Brief", f"{label} Update")

    # Reuse an abandoned episode from an interrupted run rather than creating a
    # second one. A container restart during scripting leaves an episode at
    # SCRIPT_READY with no audio; recovery then re-queues the run and, before
    # this, produced "Late Morning Update" AND "Late Morning 2 Update" for the
    # same slot - neither of which ever completed. Orphans accumulate in the feed
    # and the incrementing title makes it look deliberate.
    orphan = session.query(Episode).filter(
        Episode.user_id == user_id,
        Episode.date == episode_date,
        Episode.status == EpisodeStatus.SCRIPT_READY,
        Episode.audio_path.is_(None),
    ).order_by(Episode.id.desc()).first()

    if orphan:
        log(f"[Script] Reusing abandoned episode {orphan.id} "
            f"('{orphan.title}') from an interrupted run")
        episode = orphan
        episode.title = title
    else:
        seq = session.query(Episode).filter(
            Episode.user_id == user_id,
            Episode.date == episode_date,
        ).count()
        episode = Episode(
            user_id=user_id,
            date=episode_date,
            title=title,
            sequence=seq,
        )
        session.add(episode)

    episode.script = json.dumps(script_data)
    episode.chapters = script_data["chapters"]
    episode.status = EpisodeStatus.SCRIPT_READY
    story_ids = script_data.get("_used_story_ids", [])
    if story_ids:
        episode.used_story_ids = json.dumps(story_ids)
        # Record implicit preference signals from selected stories
        try:
            from sqlalchemy.orm import joinedload as _jl
            selected_stories = session.query(Story).options(_jl(Story.source)).filter(Story.id.in_(story_ids)).all()
            from pipeline.scorer import record_implicit_preferences
            record_implicit_preferences(user_id, selected_stories)
        except Exception:
            pass
    session.commit()
    return episode
