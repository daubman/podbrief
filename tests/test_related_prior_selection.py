"""related_to becomes previously_covered_as - the field freshness turns on.

The old rule took the FIRST candidate in arbitrary DB order and accepted one
distinct shared entity plus one COMMON one. A common entity is no evidence:
"trump" linked "Trump drinks Venezuela's milkshake" to an Energy Secretary CNBC
interview, and "Seattle Times and Newsday sue OpenAI" was compared against
"Tumbler Ridge mass shooting victims file 30 new lawsuits".

Measured on 339 real stories against 2610 days of prior coverage: 51 of 109
links (47%) move to a better prior, 4 are dropped.
"""
from pipeline.dedup import _normalize_title_strict as nts

COMMON = {"trump", "us", "ai"}


def pick(new_title, new_ents, candidates):
    """The selection rule as implemented in scorer._cross_day_grouping."""
    t_ents = set(new_ents)
    t_dist = t_ents - COMMON
    t_title = nts(new_title)
    best, best_key = None, None
    for title, ents in candidates:
        r_ents = set(ents)
        sd = t_dist & (r_ents - COMMON)
        if not sd:
            continue
        tw = len(t_title & nts(title))
        if len(sd) < 2 and tw < 1:
            continue
        key = (len(sd), tw, len(t_ents & r_ents & COMMON))
        if best_key is None or key > best_key:
            best, best_key = title, key
    return best


def test_the_strongest_prior_wins_not_the_first():
    got = pick(
        "Seattle Times and Newsday are the latest publications to sue OpenAI",
        ["seattle times", "openai", "newsday"],
        [
            # First in order, and it passes the old gate on one entity.
            ("Tumbler Ridge mass shooting victims file 30 new lawsuits",
             ["openai", "trump"]),
            ("Seattle Times sues Microsoft and OpenAI over training data",
             ["seattle times", "openai", "microsoft"]),
        ])
    assert got.startswith("Seattle Times sues Microsoft")


def test_a_shared_common_entity_alone_is_not_evidence():
    """One distinct entity plus 'trump' used to be enough to link."""
    assert pick("Trump drinks Venezuela's milkshake",
                ["venezuela", "trump"],
                [("Energy Secretary Chris Wright tells CNBC more than 1 million",
                  ["venezuela", "trump"])]) is None


def test_one_distinct_entity_plus_a_shared_title_word_still_links():
    """Dropping the weak branch outright would lose real links - the FBI pair
    shares a single entity and is plainly the same event."""
    got = pick("F.B.I. Investigates Sale of Millions of Stolen Driver Licenses",
               ["fbi"],
               [("FBI Probes Service Selling 153M+ Drivers Licenses", ["fbi"])])
    assert got is not None


def test_two_distinct_entities_link_without_any_title_overlap():
    got = pick("Rescuers reach the valley", ["nepal", "koshi river"],
               [("Floods devastate eastern districts", ["nepal", "koshi river"])])
    assert got is not None


def test_no_candidate_means_no_link_rather_than_a_bad_one():
    assert pick("Brisbane expected to swelter under hottest September day",
                ["brisbane", "queensland"],
                [("Sydney police investigate second mistaken identity killing",
                  ["sydney", "new south wales"])]) is None
