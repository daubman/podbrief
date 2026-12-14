"""A cross-day prior is quoted as previous coverage only once it is verified.

`related_to` becomes `previously_covered_as`, the one field the freshness
decision turns on. Measured over 179 real linked pairs judged at temperature 0
and reweighted to the production mix of 6961 links, 58.8% of priors describe a
SEPARATE story - so on most linked stories the freshness prompt was answering a
question about the wrong event, and the story was dropped as stale.

The judge behind that number was validated against 30 pairs hand-labelled before
any judge output was read (92.9% agreement), and the batch form actually shipped
was then validated against the per-pair form (91.1% agreement, 89.3% against the
same blind labels). A deterministic gate over the link features was
pre-registered and rejected: only `shared+title >= 3` met the criterion on the
point estimate and its bootstrap CI spanned both limits.

These tests pin the fail-OPEN behaviour. An unavailable or failed judgement must
leave links exactly as they are, because unlinking everything silently would turn
every developing story into a daily repeat.
"""
import pipeline.prior_gate as PG


def _pairs(n):
    return [{"title": f"later {i}", "summary": "s",
             "prior_title": f"earlier {i}", "prior_summary": "p"}
            for i in range(n)]


def test_no_llm_key_keeps_every_link(monkeypatch):
    monkeypatch.setattr(PG, "has_llm_key", lambda: False)
    assert PG.verify_pairs(_pairs(5)) == {0, 1, 2, 3, 4}


def test_empty_input_costs_no_request(monkeypatch):
    monkeypatch.setattr(PG, "has_llm_key", lambda: True)
    monkeypatch.setattr(PG, "llm_complete_json",
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("should not be called")))
    assert PG.verify_pairs([]) == set()


def test_a_failed_call_leaves_links_alone(monkeypatch):
    """Fail OPEN. Dropping every prior because one request timed out would
    reintroduce the developing-story fatigue the freshness stage exists to
    prevent."""
    monkeypatch.setattr(PG, "has_llm_key", lambda: True)

    def boom(*a, **k):
        raise RuntimeError("timeout")

    monkeypatch.setattr(PG, "llm_complete_json", boom)
    assert PG.verify_pairs(_pairs(3)) == {0, 1, 2}


def test_separate_pairs_are_dropped(monkeypatch):
    monkeypatch.setattr(PG, "has_llm_key", lambda: True)
    monkeypatch.setattr(PG, "llm_complete_json",
                        lambda *a, **k: {"continues_indices": [0, 2]})
    assert PG.verify_pairs(_pairs(3)) == {0, 2}


def test_out_of_range_indices_are_discarded(monkeypatch):
    monkeypatch.setattr(PG, "has_llm_key", lambda: True)
    monkeypatch.setattr(PG, "llm_complete_json",
                        lambda *a, **k: {"continues_indices": [0, 99, -1]})
    assert PG.verify_pairs(_pairs(2)) == {0}


def test_indices_are_offset_per_chunk(monkeypatch):
    """The model answers with indices inside its own chunk. Reading them as
    global indices is the defect that made batch_ab discard every freshness
    answer."""
    monkeypatch.setattr(PG, "has_llm_key", lambda: True)
    monkeypatch.setattr(PG, "llm_complete_json",
                        lambda *a, **k: {"continues_indices": [0]})
    n = PG.BATCH * 2
    # first index of each chunk survives, and nothing else
    assert PG.verify_pairs(_pairs(n)) == {0, PG.BATCH}


def test_pairs_beyond_the_cap_are_never_unlinked(monkeypatch):
    """Anything past MAX_VERIFY was not asked about, so it keeps its link
    rather than being dropped for never having been judged."""
    monkeypatch.setattr(PG, "has_llm_key", lambda: True)
    monkeypatch.setattr(PG, "llm_complete_json",
                        lambda *a, **k: {"continues_indices": []})
    n = PG.MAX_VERIFY + 7
    keep = PG.verify_pairs(_pairs(n))
    assert keep == set(range(PG.MAX_VERIFY, n))


def test_the_gate_runs_at_temperature_zero(monkeypatch):
    """It was VALIDATED at 0, and production's llm_complete_json defaults to
    0.7. The first real batch ran at 0.7 and dropped 4 of 40 links where the
    temperature-0 measurement said ~59%, so this is not a preference."""
    seen = {}
    monkeypatch.setattr(PG, "has_llm_key", lambda: True)

    def capture(*a, **k):
        seen.update(k)
        return {"continues_indices": [0]}

    monkeypatch.setattr(PG, "llm_complete_json", capture)
    PG.verify_pairs(_pairs(2))
    assert seen.get("temperature") == 0


def test_verdicts_are_written_through_the_owning_session():
    """`stories` comes from get_curated_stories, which opens its OWN Session, so
    assigning to those objects marks them dirty in a session nobody commits. The
    run still behaved correctly and every link on 2026-09-11 and 09-12 was NULL
    in the database while the log said "verified 150 cross-day priors"."""
    import inspect

    from pipeline import scriptwriter
    src = inspect.getsource(scriptwriter._verify_priors)
    assert "verdicts[row.id]" in src, "must re-query and write by id"
    assert "session.query(_S).filter(_S.id.in_(" in src
