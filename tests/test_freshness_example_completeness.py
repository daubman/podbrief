"""A freshness example must pose the question production actually asked.

`days_covered` is passed to the production prompt and the entire "the bar rises
as a thread ages" rule turns on it: a first report of a disaster is a good
story, and the same thread on day three needs a genuine development. An example
that omits it asks "is this new information" instead of "would a listener who
heard the earlier coverage have to UPDATE what they understand".

Same defect class as `previously_covered_as` being dropped from the batch row,
and as the segment examples that stored `had_article_context: bool`.
"""
import inspect
import json

import pipeline.scriptwriter as sw


class E(dict):
    pass


def test_capture_records_days_covered():
    entry = {"idx": 0, "title": "Death toll surpasses 1,000 in Nepal floods",
             "entities": ["Nepal", "flooding"], "previously_covered_as": "Nepal floods",
             "days_covered": 3}
    out = sw._freshness_example(entry, "world_news", "some coverage", {0})
    assert out is not None
    payload = json.loads(out[0])
    assert payload["days_covered"] == 3, (
        "the thread's age is the input the freshness rule turns on")


def test_absent_thread_age_records_zero_not_missing():
    entry = {"idx": 1, "title": "Hundreds killed after flash floods in Nepal",
             "entities": ["Nepal"], "previously_covered_as": "prior"}
    payload = json.loads(sw._freshness_example(entry, "world_news", "cov", set())[0])
    assert payload["days_covered"] == 0


def test_production_actually_passes_days_covered_to_the_prompt():
    # If production stops sending it, capturing it becomes misleading rather
    # than merely redundant.
    src = inspect.getsource(sw)
    assert 'entry["days_covered"] = _days' in src


def test_the_loader_feeds_thread_age_to_the_candidate():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "pipeline" / "dspy_optimize.py").read_text()
    assert 'input_data.get("days_covered")' in src, (
        "the example records thread age but the optimiser never sees it")
