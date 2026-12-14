"""Skip capture must distinguish rejecting a story from merely passing it.

Skipping is the most abundant negative signal available - a listener skips
several stories per episode but rarely leaves an explicit thumbs-down. It is
also the easiest to poison, because seeking happens for reasons that have
nothing to do with disliking a story: the resume-on-load jump, scanning ahead
and coming back, rewinding to re-hear something.

Three kinds, and they are not equal evidence:

- `button`  - pressed "next story". The clearest statement short of a rating.
- `bailout` - was inside it (>=3s) and left FORWARD before the quarter mark.
- `jumped`  - leapt clean over it to reach something further down. HELD until
              they prove they are not coming back, then reported at half weight.

These tests pull the real predicate out of index.html and run it in node, so
loosening the rule fails the test rather than merely rewording it.
"""
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
INDEX = ROOT / "templates" / "index.html"

# Four 60s stories laid end to end.
STORIES = {str(i): {"start_ms": (i - 1) * 60000, "duration_ms": 60000}
           for i in range(1, 5)}


def _block():
    src = INDEX.read_text()
    start = src.index("        const prevMs = lastMsRef.current;")
    end = src.index("        // Track which stories have been listened to", start)
    return src[start:end]


def _run(steps, heard=None, listened=()):
    """Feed a sequence of playback positions through the real predicate."""
    harness = """
    const reported = [];
    const storyDurations = %s;
    const lastMsRef = { current: null };
    const pendingJumpRef = { current: null };
    const storyListenTimeRef = { current: %s };
    const listenedStoriesRef = { current: new Set(%s) };
    const reportSkipRef = { current: (id, reason) => reported.push([String(id), reason]) };
    function step(msIn) {
      const ms = msIn;
%s
    }
    %s
    console.log(JSON.stringify(reported));
    """ % (
        json.dumps(STORIES),
        json.dumps(heard or {}),
        json.dumps(list(listened)),
        _block(),
        "\n    ".join("step(%d);" % m for m in steps),
    )
    out = subprocess.run(["node", "-e", harness], capture_output=True, text=True, cwd=ROOT)
    assert out.returncode == 0, out.stderr
    return [tuple(x) for x in json.loads(out.stdout.strip())]


def test_bailing_out_early_is_a_skip():
    """Heard 5s of story 1, then jumped past it."""
    assert _run([5000, 65000], heard={"1": 5000}) == [("1", "bailout")]


def test_resume_on_load_is_not_a_skip():
    assert _run([250, 600000], heard={"1": 250}) == []


def test_rewinding_is_not_a_skip():
    assert _run([150000, 1000], heard={"3": 4000}) == []


def test_hearing_most_of_it_is_not_a_skip():
    assert _run([40000, 130000], heard={"1": 40000}) == []


def test_normal_playback_is_not_a_skip():
    assert _run([5000, 5250, 5500], heard={"1": 5500}) == []


def test_stories_leapt_over_are_held_then_confirmed():
    """Jump from story 1 to story 4, keep listening: 2 and 3 were rejected."""
    got = _run([5000, 185000, 200000, 206000], heard={"1": 5000})
    assert ("2", "jumped") in got and ("3", "jumped") in got


def test_the_story_they_jumped_into_is_never_a_skip():
    """Story 4 is what they wanted; only what they passed counts."""
    got = _run([5000, 185000, 200000, 206000], heard={"1": 5000})
    assert "4" not in [sid for sid, _ in got], got


def test_a_held_jump_is_not_reported_before_it_is_confirmed():
    """Immediately after the leap we do not yet know they meant it."""
    got = _run([5000, 185000, 186000], heard={"1": 5000})
    assert not any(r == "jumped" for _, r in got)


def test_scanning_ahead_and_coming_back_cancels_the_jump():
    """They leapt to story 4, then seeked back into 2 and stayed. Not a rejection.

    The cancel must trigger on returning BEFORE WHERE THEY LANDED. Comparing
    against the start of the earliest skipped story instead never fires: seeking
    back into that story leaves you past its own start.
    """
    # Play on past the confirm deadline, so a broken cancel would fire.
    tail = list(range(67000, 215000, 2000))
    got = _run([5000, 185000, 190000, 65000] + tail, heard={"1": 5000})
    assert not any(r == "jumped" for _, r in got), got


def test_a_story_is_never_reported_twice():
    got = _run([5000, 185000, 210000, 230000, 250000], heard={"1": 5000})
    assert len(got) == len(set(got))
    ids = [s for s, _ in got]
    assert len(ids) == len(set(ids)), ids


@pytest.mark.parametrize("listened", [("1",)])
def test_a_story_already_credited_as_listened_is_not_a_skip(listened):
    assert _run([5000, 65000], heard={"1": 5000}, listened=listened) == []
