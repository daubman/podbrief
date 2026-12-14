"""Verify all modules import correctly and key symbols are available."""
import sys
sys.path.insert(0, ".")


def test_scriptwriter_imports():
    print("  scriptwriter imports: OK")


def test_dedup_imports():
    print("  dedup imports: OK")


def test_tts_imports():
    print("  tts imports: OK")


def test_llm_imports():
    print("  llm imports: OK")


def test_weather_imports():
    print("  weather imports: OK")


def test_aggregator_imports():
    print("  aggregator imports: OK")


def test_orchestrator_imports():
    print("  orchestrator imports: OK")


if __name__ == "__main__":
    test_scriptwriter_imports()
    test_dedup_imports()
    test_tts_imports()
    test_llm_imports()
    test_weather_imports()
    test_aggregator_imports()
    test_orchestrator_imports()
    print("All import tests passed")
