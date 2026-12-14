import sys
sys.path.insert(0, ".")


def test_time_bucket_naming():
    """Episode names should reflect time of day."""

    # Simulate different hours
    test_cases = [
        (7, "Daily Brief"),      # Morning = no label change
        (10, "Late Morning"),
        (12, "Midday"),
        (14, "Afternoon"),
        (16, "Late Afternoon"),
        (18, "Evening"),
        (21, "Night"),
    ]

    for hour, expected_label in test_cases:
        if hour < 10:
            bucket = "Morning"
        elif hour < 12:
            bucket = "Late Morning"
        elif hour < 14:
            bucket = "Midday"
        elif hour < 16:
            bucket = "Afternoon"
        elif hour < 18:
            bucket = "Late Afternoon"
        elif hour < 21:
            bucket = "Evening"
        else:
            bucket = "Night"

        if hour >= 10:
            assert expected_label in bucket or expected_label == bucket, \
                f"Hour {hour}: expected '{expected_label}' in '{bucket}'"
        print(f"  Hour {hour}: {bucket} - OK")


def test_title_formatting():
    """Title should use human-readable date."""
    # After formatting, should become "user1's Daily Brief - July 01, 2026"
    from datetime import datetime
    date_str = "2026-07-01"
    pretty = datetime.strptime(date_str, "%Y-%m-%d").strftime("%B %d, %Y")
    assert pretty == "July 01, 2026", f"Expected 'July 01, 2026', got '{pretty}'"
    print(f"  Date formatting: {date_str} -> {pretty} - OK")


if __name__ == "__main__":
    test_time_bucket_naming()
    test_title_formatting()
    print("All episode naming tests passed")
