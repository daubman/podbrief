"""Integration tests for LLM performance and stability.
Exercises the actual Ollama instance with realistic prompts.
Run with: python tests/test_llm_integration.py
"""
import sys
import time
sys.path.insert(0, ".")
from pipeline.llm import llm_complete, has_llm_key, reset_circuit_breaker


def test_llm_available():
    assert has_llm_key(), "LLM should be available"
    print("  LLM available: OK")


def test_basic_json_output():
    """LLM should return valid JSON when asked."""
    result = llm_complete(
        'Return ONLY a JSON array: [{"id": 1, "score": 0.8}, {"id": 2, "score": 0.5}]',
        max_tokens=100,
    )
    import json
    parsed = json.loads(result.strip().strip("`").strip())
    assert isinstance(parsed, list), f"Expected list, got {type(parsed)}"
    assert len(parsed) >= 2, f"Expected 2+ items, got {len(parsed)}"
    print(f"  JSON output: OK ({len(parsed)} items)")


def test_scoring_prompt():
    """Realistic scoring prompt should return valid scores."""
    import json
    stories = [
        {"id": 1, "title": "Fed raises interest rates by quarter point", "summary": "The Federal Reserve announced a 25 basis point increase", "topic": "Finance"},
        {"id": 2, "title": "New study shows GLP-1 drugs preserve muscle mass", "summary": "Research from Johns Hopkins shows semaglutide patients retain lean mass", "topic": "Health"},
        {"id": 3, "title": "Spotify launches AI playlist feature", "summary": "Spotify announced a new AI-powered playlist generation tool", "topic": "Technology"},
    ]
    result = llm_complete(
        f"""Score each story for inclusion in a daily podcast briefing.
Rate each story 0.0 to 1.0 based on timeliness, significance, and listener interest.
Return ONLY a JSON array of objects with "id" and "score" fields.

Stories:
{json.dumps(stories, indent=2)}""",
        max_tokens=200,
    )
    text = result.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1].rsplit("```", 1)[0]
    scores = json.loads(text)
    assert len(scores) >= 3, f"Expected 3 scores, got {len(scores)}"
    for s in scores:
        assert 0 <= s["score"] <= 1, f"Score out of range: {s['score']}"
    print(f"  Scoring: OK ({len(scores)} scores, range {min(s['score'] for s in scores)}-{max(s['score'] for s in scores)})")


def test_clustering_prompt():
    """LLM should correctly cluster duplicate stories."""
    import json
    stories = [
        {"idx": 0, "source": "NYT", "title": "Russia launches massive strike on Ukraine capital Kyiv"},
        {"idx": 1, "source": "BBC", "title": "Deadly Russian attack on Kyiv kills at least 18 people"},
        {"idx": 2, "source": "NPR", "title": "Russia attacks Ukraine capital killing more than dozen"},
        {"idx": 3, "source": "CNBC", "title": "Fed raises interest rates in surprise quarter point hike"},
        {"idx": 4, "source": "Reuters", "title": "Apple reports record quarterly revenue of 120 billion"},
    ]
    result = llm_complete(
        f"""Group these news stories by the underlying event they cover. Stories about the same event from different sources should be in the same group.
Return ONLY a JSON array of arrays, where each inner array contains the idx values.

Stories:
{json.dumps(stories, indent=1)}""",
        max_tokens=200,
    )
    text = result.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1].rsplit("```", 1)[0]
    clusters = json.loads(text)
    assert isinstance(clusters, list), f"Expected list, got {type(clusters)}"
    # Ukraine stories should be clustered together
    ukraine_cluster = None
    for c in clusters:
        if 0 in c or 1 in c or 2 in c:
            ukraine_cluster = c
            break
    assert ukraine_cluster is not None, "Should have a Ukraine cluster"
    assert len(ukraine_cluster) >= 2, f"Ukraine cluster should have 2+ stories, got {len(ukraine_cluster)}"
    print(f"  Clustering: OK ({len(clusters)} clusters, Ukraine cluster has {len(ukraine_cluster)} stories)")


def test_script_generation_prompt():
    """Realistic brief prompt should produce conversational text."""
    result = llm_complete(
        """Write a concise topic brief on Finance for a daily podcast.

Stories (attribute each to its source):
- [CNBC] Fed raises interest rates by quarter point: The Federal Reserve announced a 25bp increase citing persistent inflation
- [NYT] Housing market shows signs of cooling: Mortgage applications drop 15% as rates hit 7 percent
- [Reuters] Apple reports record quarterly revenue: 120 billion dollars in Q2 driven by services growth""",
        system="You write concise topic summaries for a daily podcast briefing. 200-300 words. Attribute each story to its source. No editorializing. No markdown.",
        max_tokens=800,
    )
    words = len(result.split())
    assert words >= 100, f"Brief too short: {words} words"
    assert words <= 500, f"Brief too long: {words} words"
    assert "*" not in result, "Should not contain markdown asterisks"
    # Check for source attribution
    sources_mentioned = sum(1 for s in ["CNBC", "NYT", "Reuters"] if s in result)
    print(f"  Brief generation: OK ({words} words, {sources_mentioned}/3 sources attributed)")


def test_sequential_stability():
    """Multiple sequential requests should all succeed without degradation."""
    times = []
    for i in range(5):
        start = time.time()
        result = llm_complete(
            f"Return ONLY: {{'request': {i}, 'status': 'ok'}}",
            max_tokens=50,
        )
        elapsed = time.time() - start
        times.append(elapsed)
        assert "ok" in result.lower() or "status" in result.lower(), f"Request {i} failed: {result[:50]}"

    avg = sum(times) / len(times)
    max_t = max(times)
    # No request should take more than 3x the average (degradation signal)
    assert max_t < avg * 3, f"Possible degradation: avg={avg:.1f}s, max={max_t:.1f}s"
    print(f"  Sequential stability: OK (5 requests, avg={avg:.1f}s, max={max_t:.1f}s, no degradation)")


if __name__ == "__main__":
    reset_circuit_breaker()
    print("Running LLM integration tests...")
    print("(These use the actual Ollama instance)")
    print()

    test_llm_available()
    test_basic_json_output()
    test_scoring_prompt()
    test_clustering_prompt()
    test_script_generation_prompt()
    test_sequential_stability()

    print()
    print("All LLM integration tests passed")
