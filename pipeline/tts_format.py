"""TTS-friendly text formatting for spoken output.

Converts numbers, times, dates, and other text patterns into forms
that text-to-speech engines read naturally."""


def format_time_for_tts(hour, minute, ampm=None):
    """Convert numeric time to TTS-friendly string.
    6:06 AM -> 'six oh six AM'
    8:17 PM -> 'eight seventeen PM'
    12:00 PM -> 'twelve PM'
    """
    h_words = _number_to_words(hour)
    if minute == 0:
        m_part = ""
    elif minute < 10:
        m_part = f" oh {_number_to_words(minute)}"
    else:
        m_part = f" {_number_to_words(minute)}"
    suffix = f" {ampm}" if ampm else ""
    return f"{h_words}{m_part}{suffix}"


def format_date_for_tts(date_str):
    """Convert date string to TTS-friendly format.
    'July 30, 2026' -> 'July thirtieth, twenty twenty-six'
    '2026-07-30' -> 'July thirtieth, twenty twenty-six'
    """
    from datetime import datetime
    try:
        if "-" in date_str and len(date_str) == 10:
            dt = datetime.strptime(date_str, "%Y-%m-%d")
        else:
            dt = datetime.strptime(date_str, "%B %d, %Y")
    except ValueError:
        return date_str

    month = dt.strftime("%B")
    day = _ordinal(dt.day)
    year = _year_to_words(dt.year)
    return f"{month} {day}, {year}"


def format_weather_time(hour, minute, ampm):
    """Format sunrise/sunset time for TTS."""
    return format_time_for_tts(hour, minute, ampm)


_ONES = ["", "one", "two", "three", "four", "five", "six", "seven",
         "eight", "nine", "ten", "eleven", "twelve", "thirteen",
         "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty",
         "seventy", "eighty", "ninety"]


def _number_to_words(n):
    if n < 0:
        return f"minus {_number_to_words(-n)}"
    if n < 20:
        return _ONES[n]
    if n < 100:
        tens = _TENS[n // 10]
        ones = _ONES[n % 10]
        return f"{tens}-{ones}" if ones else tens
    return str(n)


def _ordinal(n):
    """Convert number to ordinal word: 1 -> 'first', 30 -> 'thirtieth'."""
    special = {
        1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth",
        6: "sixth", 7: "seventh", 8: "eighth", 9: "ninth", 10: "tenth",
        11: "eleventh", 12: "twelfth", 13: "thirteenth", 14: "fourteenth",
        15: "fifteenth", 16: "sixteenth", 17: "seventeenth", 18: "eighteenth",
        19: "nineteenth", 20: "twentieth", 21: "twenty-first", 22: "twenty-second",
        23: "twenty-third", 24: "twenty-fourth", 25: "twenty-fifth",
        26: "twenty-sixth", 27: "twenty-seventh", 28: "twenty-eighth",
        29: "twenty-ninth", 30: "thirtieth", 31: "thirty-first",
    }
    return special.get(n, f"{n}th")


def _year_to_words(y):
    """Convert year to spoken form: 2026 -> 'twenty twenty-six'."""
    if y < 2000:
        return str(y)
    century = y // 100
    remainder = y % 100
    if remainder == 0:
        return _number_to_words(century) + " hundred"
    return f"{_number_to_words(century)} {_number_to_words(remainder)}"
