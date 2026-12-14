"""The same label must never appear twice in one story's chip row.

A concept can carry the same name as the topic it sits under - "surrogacy"
under `surrogacy`, "relationships" under `relationships`. RatedChips rendered
the topic chip AND the entity chip, so the reader saw the same word twice.
Worse, the two chips are independent tri-state controls writing to DIFFERENT
preference dimensions (topic vs entity), so the same visible word could show
green and red simultaneously, and clicking one did nothing to the other.

Found on 3 stories in episode 363 (2026-09-02).

These tests run the real dedup logic out of index.html through node, so a
rewrite that drops it fails here rather than merely reading differently.
"""
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
INDEX = ROOT / "templates" / "index.html"


def _labels(topic, entities, topic_label=None):
    """Run the real pushChip/seenLabels logic and return the rendered labels."""
    src = INDEX.read_text()
    start = src.index("      const seenLabels = new Set();")
    end = src.index("      if (chips.length === 0) return null;", start)
    block = src[start:end]
    # Replace the JSX push with a plain label record.
    block = block.replace(
        "chips.push(<RatedChip key={`${dimension}:${chipKey}`} label={label}\n"
        "          dimension={dimension} chipKey={chipKey} userId={userId} />);",
        "chips.push(label);")
    harness = """
    const chips = [];
    const topic = %s;
    const topicLabel = %s;
    const entities = %s;
%s
    console.log(JSON.stringify(chips));
    """ % (json.dumps(topic), json.dumps(topic_label), json.dumps(entities), block)
    out = subprocess.run(["node", "-e", harness], capture_output=True, text=True, cwd=ROOT)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip())


def test_the_real_episode_363_collisions_are_gone():
    got = _labels("surrogacy", ["Texas", "Kevin Stone", "surrogacy", "commercial surrogacy"])
    lowered = [x.lower() for x in got]
    assert lowered.count("surrogacy") == 1, got
    # The distinct concept must survive - it is not the same label.
    assert "commercial surrogacy" in lowered


def test_relationships_collision():
    got = _labels("relationships",
                  ["University of Queensland", "household tasks", "relationships", "psychology"])
    assert [x.lower() for x in got].count("relationships") == 1, got


def test_the_topic_chip_is_the_one_kept():
    """The topic control is broader and always present; it must win."""
    got = _labels("surrogacy", ["surrogacy"])
    assert got == ["surrogacy"]


def test_duplicate_entities_collapse_too():
    got = _labels("technology", ["OpenAI", "openai", "OpenAI"])
    assert len(got) == len(set(x.lower() for x in got))


def test_underscored_topics_render_readably():
    got = _labels("ai_technology", ["Anthropic"])
    assert got[0] == "ai technology"


@pytest.mark.parametrize("entities", [[], None])
def test_no_entities_still_renders_the_topic(entities):
    assert _labels("homelab", entities or []) == ["homelab"]


def test_unrelated_entities_are_all_kept():
    got = _labels("finance", ["Fed", "Treasury", "Jerome Powell"])
    assert len(got) == 4  # topic + 3



def test_the_topic_chip_shows_its_label_not_the_raw_key():
    """User 1: "How is 'running weightlifting' a topic?" and "'sex sexuality' is
    weird as a topic chip". Both were the underscore key with underscores
    stripped. The chip KEY stays the raw topic, so the preference it writes is
    unchanged - only the visible text differs."""
    labels = _labels("running_weightlifting", [], topic_label="Running & Weightlifting")
    assert "Running & Weightlifting" in labels
    assert "running weightlifting" not in labels


def test_it_falls_back_to_the_prettified_key_when_no_label_is_given():
    labels = _labels("sex_sexuality", [])
    assert "sex sexuality" in labels
