from scripts.mine_screen_disagreements import (
    detect_job,
    categorize_disagreements,
    print_summary,
    list_examples,
)


def test_detect_job():
    fresh_record = [{"example_id": 1, "production_said_fresh": True, "screen_says_fresh": False}]
    dedup_record = [{"example_id": 2, "production_merged": True, "screen_says_duplicate": False}]
    assert detect_job(fresh_record) == "freshness"
    assert detect_job(dedup_record) == "dedup"
    assert detect_job([]) == "freshness"


def test_categorize_dedup_disagreements(capsys):
    records = [
        # Agree
        {"example_id": 1, "production_merged": False, "screen_says_duplicate": False, "verdict": "agree"},
        # False merge (over-merge)
        {
            "example_id": 2,
            "a": "Volufiline A",
            "b": "Volufiline B",
            "a_topic": "health",
            "b_topic": "health",
            "production_merged": True,
            "screen_says_duplicate": False,
            "verdict": "suspect",
            "reason": "Different events",
        },
        # False split (missed dup)
        {
            "example_id": 3,
            "a": "Trump Deal A",
            "b": "Trump Deal B",
            "a_topic": "news",
            "b_topic": "news",
            "production_merged": False,
            "screen_says_duplicate": True,
            "verdict": "suspect",
            "reason": "Exact same event",
        },
    ]
    cat = categorize_disagreements(records, job="dedup")
    assert cat["job"] == "dedup"
    assert cat["total"] == 3
    assert cat["suspects"] == 2
    assert len(cat["false_merges"]) == 1
    assert cat["false_merges"][0]["example_id"] == 2
    assert len(cat["false_splits"]) == 1
    assert cat["false_splits"][0]["example_id"] == 3

    print_summary(cat)
    out = capsys.readouterr().out
    assert "SCREEN DISAGREEMENT SUMMARY (DEDUP)" in out
    assert "False Merges" in out
    assert "False Splits" in out

    list_examples(cat, limit=5)
    out2 = capsys.readouterr().out
    assert "Volufiline A" in out2
    assert "Trump Deal A" in out2
