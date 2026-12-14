from pipeline.m5_screen import _under_merge_candidates


def _s(sid, title, dup=None):
    return {"id": sid, "title": title, "summary": "", "topic": "us_news",
            "llm_score": 0.5, "base_score": 0.5, "duplicate_of": dup,
            "url": ""}


def test_finds_same_event_title_overlap_pair():
    pool = [
        _s(1, "Florida executes James Robertson for 2008 murders"),
        _s(2, "Florida executes inmate James Robertson over killings"),
        _s(3, "Unrelated story about knitting"),
    ]
    cands = _under_merge_candidates(pool)
    pairs = [(c[0], c[2]) for c in cands]
    assert pairs == [(1, 2)]


def test_skips_suppressed_stories():
    pool = [
        _s(1, "Florida executes James Robertson for 2008 murders"),
        _s(2, "Florida executes inmate James Robertson over killings", dup=1),
        _s(3, "Florida executes James Robertson, state says", dup=1),
        _s(4, "Florida executes James Robertson after appeals fail"),
    ]
    cands = _under_merge_candidates(pool)
    pairs = {(c[0], c[2]) for c in cands}
    # Only the two unsuppressed stories can both serve - the pair to flag.
    assert pairs == {(1, 4)}


def test_short_or_empty_titles_produce_no_candidates():
    pool = [_s(1, ""), _s(2, "The"), _s(3, "Florida executes James Robertson")]
    assert _under_merge_candidates(pool) == []


def test_cap_limits_candidates_by_overlap_strength():
    pool = [_s(i, f"story {i} about cats dogs birds fish",
               dup=None) for i in range(10)]
    cands = _under_merge_candidates(pool, cap=5)
    assert len(cands) == 5
    # Highest-overlap pairs rank first.
    assert all(c[4] >= cands[-1][4] for c in cands[:4])


# --- pass E: embedding-assisted under-merge --------------------------------

import numpy as np
import pipeline.m5_screen as m5


class _FakeQuery:
    def __init__(self, stories):
        self._s = stories
    def filter(self, *a, **k):
        return self
    def all(self):
        return self._s
    def first(self):
        return self._s[0] if self._s else None
    def update(self, *a, **k):
        return 1


class _FakeSession:
    def __init__(self, stories):
        self._stories = stories
    def query(self, *a, **k):
        return _FakeQuery(self._stories)
    def close(self):
        pass


class _Row:
    def __init__(self, sid, title, topic, summary="", dup=None):
        self.id = sid
        self.title = title
        self.topic = topic
        self.summary = summary
        self.duplicate_of = dup


def _unit(v):
    v = np.asarray(v, dtype=np.float32)
    return v / np.linalg.norm(v)


def test_embed_candidates_finds_different_title_cross_topic_pair(monkeypatch):
    stories = [
        _Row(1, "DHS bans DeepSeek products across federal agencies", "ai_technology"),
        _Row(2, "U.S. moves to block Chinese chatbot on government devices", "technology"),
        _Row(3, "Local planning board approves new condos", "local_news"),
    ]
    # sims: 1-2 high, everything else low
    embs = [_unit([1, 0, 0]), _unit([0.95, 0.05, 0]), _unit([0, 0, 1])]
    monkeypatch.setattr(m5, "_embed", lambda texts: embs)
    monkeypatch.setattr("models.db.get_session", lambda: _FakeSession(stories))
    cands = m5._embed_under_merge_candidates("2026-11-12")
    assert [(c[0], c[2]) for c in cands] == [(1, 2)]


def test_embed_candidates_skips_same_topic_and_title_overlap(monkeypatch):
    stories = [
        _Row(1, "OpenBSD 8.0 Released with 64-vCPU VM Support", "homelab"),
        _Row(2, "OpenBSD 8.0 arrives with security record still intact", "homelab"),  # same topic
        _Row(3, "OpenBSD 8.0 Released with 64-vCPU VM Support and Arc Graphics", "technology"),  # title overlap
        _Row(4, "Unrelated market news", "finance"),
    ]
    embs = [_unit([1, 0, 0]), _unit([1, 0.02, 0]), _unit([1, 0.01, 0]), _unit([0, 0, 1])]
    monkeypatch.setattr(m5, "_embed", lambda texts: embs)
    monkeypatch.setattr("models.db.get_session", lambda: _FakeSession(stories))
    cands = m5._embed_under_merge_candidates("2026-11-12")
    # 1-2 same topic (excluded); 1-3 titles overlap >=50% (pass D ground,
    # excluded); 2-3 is the desired class: cross-topic, different titles
    # ("arrives with security record" vs "Released with 64-vCPU VM" share
    # only openbsd/8.0/with = 3 of 8), high sim.
    assert [(c[0], c[2]) for c in cands] == [(2, 3)]


def test_embed_candidates_empty_when_embed_fails(monkeypatch):
    stories = [_Row(1, "a b c", "us_news"), _Row(2, "x y z", "world_news")]
    monkeypatch.setattr(m5, "_embed", lambda texts: [])
    monkeypatch.setattr("models.db.get_session", lambda: _FakeSession(stories))
    assert m5._embed_under_merge_candidates("2026-11-12") == []


def test_apply_merges_writes_older_as_canonical(tmp_path, monkeypatch):
    # Real dev DB via models.db - use far-future ids to avoid collisions.
    from models.db import get_session, Story
    session = get_session()
    for sid in (995001, 995002, 995003):
        session.add(Story(id=sid, title=f"t{sid}", url=f"u{sid}",
                          source_id=1, topic="technology", episode_date="2026-11-12"))
    session.query(Story).filter(Story.id == 995003).update({"duplicate_of": 1})
    session.commit()
    session.close()
    try:
        n = m5._apply_merges([(995001, 995002), (1, 995003)])
        assert n == 1  # 995003 already had duplicate_of, skipped
        session = get_session()
        assert session.query(Story).get(995002).duplicate_of == 995001
        session.close()
    finally:
        session = get_session()
        for sid in (995001, 995002, 995003):
            session.query(Story).filter(Story.id == sid).delete()
        session.commit()
        session.close()


def test_apply_merges_refuses_oversized_set():
    assert m5._apply_merges([(i, i + 1000) for i in range(31)]) == 0


def test_fetchable_short_feed_hosts():
    from pipeline.scorer import _fetchable_short_feed
    assert _fetchable_short_feed("https://www.npr.org/2026/11/14/nx-s1-6040144/x")
    assert _fetchable_short_feed("https://text.npr.org/nx-s1-1")
    assert not _fetchable_short_feed("https://www.boston.com/x")
    assert not _fetchable_short_feed("https://npr.org.evil.com/x")
