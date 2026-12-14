"""A developing story should recur only when the listener has to update.

Himalayan flood coverage ran five consecutive days across both listeners:

    08-29  Devastating scale of Himalayan floods comes into focus as rescuers arrive
    08-30  Nepal rescuers drill into tunnels in bid to reach trapped workers
    08-31  Desperate rescue attempts continue in Nepal to reach people thought trapped
    09-01  Relief as Australian missing in Nepal-Tibet flood disaster found alive
    09-01  Death toll from devastating floods in China and Nepal surpasses 1,000

The freshness prompt was partly to blame: it listed "death toll change" as an
ESCALATION worth marking FRESH. A bigger number is new information but not a new
story. The distinction that matters is whether something became KNOWN or SETTLED
("suspect identified" after an attack) versus the story progressing the way
anyone would expect (tolls rising, rescues continuing, vigils held).

`_is_continuation` is the deterministic backstop for the cases the prompt is
asked to catch and does not always catch. It only fires once the thread is
ALREADY covered, so the same headline still qualifies on day one.
"""
import sys

import pytest

sys.path.insert(0, ".")

from pipeline.scriptwriter import _days_running, _is_continuation  # noqa: E402

SHIPPED_CONTINUATIONS = [
    "Desperate rescue attempts continue in Nepal to reach people thought to be trapped",
    "Death toll from devastating floods in China and Nepal surpasses 1,000",
    "Devastating scale of Himalayan floods comes into focus as rescuers arrive",
    "Search for survivors enters third day",
    "Death toll rises to 93 in ferry disaster",
    "Photos: See the aftermath of deadly flash floods in Nepal",
    "Rescuers race to reach trapped miners",
    "Nepal floods: what we know so far",
    "More bodies recovered from collapsed building",
]

# Real day-6 headlines from the shipped 2026-09-01 pool. The prompt caught
# these; the backstop had no pattern for them, so it contributed nothing.
LATE_THREAD_HEADLINES = [
    "Relief as Australian missing in Nepal-Tibet flood disaster found alive",
    "Nepal's death toll from glacier collapse and flood exceeds 1,000",
    "Death toll from devastating floods in China and Nepal crosses 1,200",
    "Rescuers pulled alive from the rubble after six days",
]

REAL_DEVELOPMENTS = [
    "Suspect identified in shooting of congresswoman",
    "Police arrest man over Berlin Pride attack",
    "Investigators determine cause of Nepal dam collapse was illegal construction",
    "Judge blocks the Trump administration from moving FBI headquarters",
    "Zambia's president wins second term with 60% of the vote",
    "ABC Sues Trump Administration Over F.C.C. Threat to Its TV Licenses",
    "Nepal's prime minister resigns over flood response",
]


@pytest.mark.parametrize("title", SHIPPED_CONTINUATIONS)
def test_continuation_headlines_are_stale_once_covered(title):
    assert _is_continuation(title, days=2), title


@pytest.mark.parametrize("title", SHIPPED_CONTINUATIONS)
def test_the_same_headline_is_fine_on_day_one(title):
    """"Death toll rises to 93" is a good FIRST story about a disaster."""
    assert not _is_continuation(title, days=0), title


@pytest.mark.parametrize("title", REAL_DEVELOPMENTS)
def test_genuine_developments_survive(title):
    """The unknown becoming known is exactly what should still get through."""
    assert not _is_continuation(title, days=3), title


# Real shipped headlines that an over-generic pattern caught. Bare "still",
# "continues" and "search for" produced all of these; the operational phrases
# catch the true cases without them.
NOT_CONTINUATIONS = [
    "The universe is still speeding up, but nobody knows why",
    "Homeowner learns Tesla Powerwall 3 can keep lights on, but a split-second gap may still hit appliances",
    "NPR's 2-year search for the truth about deaths from heat",
    "Your Next Fan May Never Search for You",
    "What Can I Do When My Child Continues to Reject Me?",
    "The Legal Pile-On Continues: Sony Music Publishing and Warner Chappell Music Sue Anthropic",
]


@pytest.mark.parametrize("title", NOT_CONTINUATIONS)
def test_generic_words_do_not_trigger_the_backstop(title):
    """A too-eager pattern silently thins episodes; these are all real stories."""
    assert not _is_continuation(title, days=3), title


def test_days_running_counts_distinct_episode_days():
    coverage = [
        {"title": "Himalayan floods", "topic": "world_news",
         "entities": ["Nepal", "Tibet", "floods"], "date": "2026-08-29"},
        {"title": "Nepal rescuers drill", "topic": "world_news",
         "entities": ["Nepal", "Tibet"], "date": "2026-08-30"},
        {"title": "Rescue attempts continue", "topic": "world_news",
         "entities": ["Nepal", "floods"], "date": "2026-08-31"},
        {"title": "Unrelated", "topic": "world_news",
         "entities": ["Sudan", "RSF"], "date": "2026-08-31"},
    ]
    assert _days_running(["Nepal", "Tibet", "floods"], "world_news", coverage) == 3
    assert _days_running(["Sudan", "RSF"], "world_news", coverage) == 1
    assert _days_running(["Spotify", "UMG"], "music_tech", coverage) == 0


def test_days_running_needs_two_shared_entities():
    """One shared entity is a coincidence, not a thread."""
    coverage = [{"title": "x", "topic": "us_news", "entities": ["Trump", "FBI"],
                 "date": "2026-08-30"}]
    assert _days_running(["Trump", "Fed"], "us_news", coverage) == 0
    assert _days_running(["Trump", "FBI"], "us_news", coverage) == 1


def test_a_thread_in_another_topic_does_not_count():
    coverage = [{"title": "x", "topic": "world_news", "entities": ["Nepal", "floods"],
                 "date": "2026-08-30"}]
    assert _days_running(["Nepal", "floods"], "climate_environment", coverage) == 0


@pytest.mark.parametrize("title", LATE_THREAD_HEADLINES)
def test_late_thread_followups_are_caught_once_covered(title):
    assert _is_continuation(title, days=3), title


@pytest.mark.parametrize("title", LATE_THREAD_HEADLINES)
def test_the_same_headlines_are_fine_on_day_one(title):
    assert not _is_continuation(title, days=0), title


# A decisive outcome must survive any continuation framing. The backstop's
# first production firing correctly dropped "Watch: BBC inside court as jury
# in Lindsay Clancy trial deadlocked" (the deadlock had run four times the day
# before) - but the identical pattern would have swallowed a verdict.
DECISIVE_IN_CONTINUATION_FRAMING = [
    "Watch: jury in Lindsay Clancy trial reaches verdict",
    "Photos: suspect arrested in Berlin Pride attack",
    "Live updates: minister resigns over flood response",
    "Death toll rises as investigators identify cause of dam collapse",
    "In pictures: former executive found guilty of fraud",
]


@pytest.mark.parametrize("title", DECISIVE_IN_CONTINUATION_FRAMING)
def test_a_decisive_outcome_is_never_stale(title):
    assert not _is_continuation(title, days=5), title


def test_the_deadlock_clip_is_still_caught():
    """The real firing must keep working - it was the correct call."""
    assert _is_continuation(
        "Watch: BBC inside court as jury in Lindsay Clancy trial deadlocked", days=1)


def test_freshness_remembers_longer_than_the_prompt_window():
    """A story can resurface after the 7-day prompt window and read as new.

    "Alarm over $20m plan to supply ICE officers with electric-shock gloves"
    aired to BOTH listeners on 2026-08-24. The same procurement story came back
    on 2026-09-03 as "ICE's $17 million electric shock gloves" - 10 days later,
    so the earlier coverage had fallen out of the 7-day window that BOTH the
    freshness prompt and the entity safety net read from. Nothing could have
    caught it.

    The prompt still sees one week (older lines would bloat it without helping),
    but the entity net now reads the full memory window.
    """
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent
           / "pipeline" / "scriptwriter.py").read_text()
    from pipeline.scriptwriter import FRESHNESS_MEMORY_DAYS
    assert FRESHNESS_MEMORY_DAYS >= 14, "a fortnight is the minimum useful memory"
    # Coverage is loaded over the memory window...
    assert "for d in range(FRESHNESS_MEMORY_DAYS)" in src, \
        "coverage is still loaded over a hardcoded 7 days"
    # ...but the prompt is still trimmed to a week.
    assert "recent_cut" in src and "days=7" in src, \
        "the prompt would now carry three weeks of coverage lines"
    assert "prompt_cov" in src
