import sys
sys.path.insert(0, ".")
from sources.weather import get_weather_brief


def test_valid_zipcode():
    result = get_weather_brief("10001")  # NYC
    assert result is not None, "Should return weather for valid zip"
    assert "New York" in result or "Manhattan" in result, f"Expected NYC location, got: {result[:80]}"
    assert "degrees" in result, "Should contain temperature"
    print(f"  NYC: {result[:80]}...")


def test_valid_city():
    result = get_weather_brief("London")
    assert result is not None, "Should return weather for city name"
    assert "London" in result, f"Expected London, got: {result[:80]}"
    print(f"  London: {result[:80]}...")


def test_empty_location():
    result = get_weather_brief("")
    assert result is None, "Empty location should return None"
    print("  Empty: None (correct)")


def test_none_location():
    result = get_weather_brief(None)
    assert result is None, "None location should return None"
    print("  None: None (correct)")


def test_invalid_location():
    result = get_weather_brief("xyznonexistent12345")
    assert result is None, "Invalid location should return None"
    print("  Invalid: None (correct)")


def test_weather_has_periods():
    result = get_weather_brief("Chicago")
    if result:
        assert "Morning:" in result or "Afternoon:" in result or "Evening:" in result, \
            f"Should have time periods, got: {result[:100]}"
        print("  Chicago periods: OK")


if __name__ == "__main__":
    test_valid_zipcode()
    test_valid_city()
    test_empty_location()
    test_none_location()
    test_invalid_location()
    test_weather_has_periods()
    print("All weather tests passed")
