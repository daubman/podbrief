import sys
sys.path.insert(0, ".")
from pipeline.tts import _preprocess_for_tts


def test_ai_pronunciation():
    assert "A.I." in _preprocess_for_tts("AI is changing everything")
    assert "A.I." in _preprocess_for_tts("The AI industry")
    assert "A.I." not in _preprocess_for_tts("PAID for this")


def test_dollar_amounts():
    assert "20 billion dollars" in _preprocess_for_tts("$20 billion deal")
    assert "5 million dollars" in _preprocess_for_tts("$5 million funding")
    assert "100 dollars" in _preprocess_for_tts("costs $100")


def test_percentages():
    assert "17 percent" in _preprocess_for_tts("dropped 17%")
    assert "0.5 percent" in _preprocess_for_tts("rose 0.5%")


def test_abbreviations():
    assert "E.C.B." in _preprocess_for_tts("The ECB announced")
    # GLP-1 must not go through the dotted-abbreviation map: neural voices
    # read "G.L.P.-1" as "g dot l p dash one" (flagged 2026-09-30).
    assert "G L P one" in _preprocess_for_tts("GLP-1 drugs")
    assert "F.D.A." in _preprocess_for_tts("FDA approved")
    # Should not expand FIRE, NATO, ABLE
    assert "FIRE" in _preprocess_for_tts("the FIRE movement")
    assert "NATO" in _preprocess_for_tts("NATO summit")


def test_stock_tickers_removed():
    assert "NasdaqGS" not in _preprocess_for_tts("Omada Health (NasdaqGS:OMDA) reported")


def test_urls_removed():
    assert "https" not in _preprocess_for_tts("Visit https://example.com for more")


def test_large_numbers():
    assert "10 billion dollars" in _preprocess_for_tts("worth $10,000,000,000 in revenue")
    assert "5 million dollars" in _preprocess_for_tts("raised $5,000,000 in funding")
    assert "100 billion" in _preprocess_for_tts("over 100,000,000,000 streams")


def test_square_brackets():
    assert "[" not in _preprocess_for_tts("[NPR Life Kit] How to improve")
    assert "NPR Life Kit" in _preprocess_for_tts("[NPR Life Kit] How to improve")


def test_rss_boilerplate():
    assert "appeared first on" not in _preprocess_for_tts("Good article. The post Good article appeared first on Backpacker.")


if __name__ == "__main__":
    test_ai_pronunciation()
    test_dollar_amounts()
    test_percentages()
    test_abbreviations()
    test_stock_tickers_removed()
    test_urls_removed()
    test_large_numbers()
    test_square_brackets()
    test_rss_boilerplate()
    print("All TTS preprocess tests passed")


def _format_time_words(hour, minute, ampm):
    """Mirror the scriptwriter's time formatting logic."""
    hour_words = ["twelve", "one", "two", "three", "four", "five",
                  "six", "seven", "eight", "nine", "ten", "eleven", "twelve"]
    tens = ["", "", "twenty", "thirty", "forty", "fifty"]
    ones = ["", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]
    teens = ["ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen",
             "sixteen", "seventeen", "eighteen", "nineteen"]
    if minute == 0:
        return f"{hour_words[hour]} {ampm}"
    elif minute < 10:
        return f"{hour_words[hour]} oh {ones[minute]} {ampm}"
    elif minute < 20:
        return f"{hour_words[hour]} {teens[minute - 10]} {ampm}"
    elif minute % 10 == 0:
        return f"{hour_words[hour]} {tens[minute // 10]} {ampm}"
    else:
        return f"{hour_words[hour]} {tens[minute // 10]} {ones[minute % 10]} {ampm}"


def test_time_words_in_intro():
    assert _format_time_words(5, 6, "AM") == "five oh six AM"
    assert _format_time_words(12, 0, "PM") == "twelve PM"
    assert _format_time_words(1, 30, "PM") == "one thirty PM"
    assert _format_time_words(9, 1, "AM") == "nine oh one AM"
    assert _format_time_words(3, 10, "PM") == "three ten PM"
    assert _format_time_words(7, 15, "AM") == "seven fifteen AM"
    assert _format_time_words(11, 45, "PM") == "eleven forty five PM"
    assert _format_time_words(6, 20, "AM") == "six twenty AM"
