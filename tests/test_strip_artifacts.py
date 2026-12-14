import sys
sys.path.insert(0, ".")
from pipeline.scriptwriter import _strip_tts_artifacts


def test_removes_asterisks():
    assert "*" not in _strip_tts_artifacts("This is *bold* text")


def test_removes_markdown_headers():
    result = _strip_tts_artifacts("# Heading\nContent")
    assert "#" not in result
    assert "Content" in result


def test_removes_markdown_links():
    result = _strip_tts_artifacts("[click here](https://example.com)")
    assert "click here" in result
    assert "https" not in result


def test_removes_backticks():
    assert "`" not in _strip_tts_artifacts("Use `code` here")


def test_removes_summary_paragraphs():
    text = "Good content here.\n\nThese developments highlight the ongoing challenges."
    result = _strip_tts_artifacts(text)
    assert "These developments" not in result
    assert "Good content" in result


def test_removes_in_summary():
    text = "Real facts here.\n\nIn summary, everything is changing."
    result = _strip_tts_artifacts(text)
    assert "In summary" not in result


def test_dedup_repetition():
    text = "First point. Second point. Third point. First point. Second point. Third point. First point. Second point. Third point. First point. Second point."
    result = _strip_tts_artifacts(text)
    # Should have fewer sentences than original
    assert len(result.split('. ')) < len(text.split('. '))


def test_preserves_normal_content():
    text = "The Fed raised rates by 25 basis points. Markets reacted with a 2% drop."
    result = _strip_tts_artifacts(text)
    assert "Fed raised rates" in result
    assert "2% drop" in result


def test_ngram_repetition_detection():
    """Catch rephrased repetition loops like the Finance deep dive had."""
    text = (
        "The program launched on July 4. The Treasury clarified eligible funds. "
        "The program's success will depend on its ability to attract participants. "
        "The focus on low-cost index funds reflects a trend toward passive investing. "
        "The government's role in this initiative highlights the importance of education. "
        "The program's success will depend on its ability to meet the needs of users. "
        "The focus on low-cost index funds and clear guidelines is a key component. "
        "The government's role in this initiative underscores the growing recognition. "
        "The program's success will depend on its ability to provide a reliable framework. "
        "The focus on low-cost index funds reflects a broader trend toward simplifying. "
        "The government's role in this initiative highlights the growing need for access. "
        "The program's success will depend on attracting a wide range of participants. "
        "The focus on low-cost index funds is intended to minimize fees. "
        "As the program gains traction it has the potential to influence broader trends."
    )
    result = _strip_tts_artifacts(text)
    # Should be significantly shorter than the degenerate input
    assert len(result.split()) < len(text.split()) * 0.6, f"Got {len(result.split())} words, expected < {int(len(text.split()) * 0.6)}"


def test_editorial_stripping():
    text = "The report underscores the risks of investing in memecoins."
    result = _strip_tts_artifacts(text)
    assert "underscores" not in result
    assert "notes" in result

    text2 = "The tournament fostering a spirit of camaraderie and shared experience."
    result2 = _strip_tts_artifacts(text2)
    assert "fostering a spirit of" not in result2

    text3 = "The case has sparked a debate about the role of social media."
    result3 = _strip_tts_artifacts(text3)
    assert "sparked a debate" not in result3


def test_strips_article_concludes():
    text = "The investor leverages technology. The article concludes by emphasizing that the key to success lies in adaptation."
    result = _strip_tts_artifacts(text)
    assert "The article concludes" not in result
    assert "leverages technology" in result


def test_strips_combination_summary():
    text = "Netflix released new content.\n\nThe combination of these events highlights the dynamic nature of the industry."
    result = _strip_tts_artifacts(text)
    assert "The combination of" not in result
    assert "Netflix" in result


def test_strips_symbolizing():
    text = "A tall ships parade was held, symbolizing the nation's enduring spirit and resilience."
    result = _strip_tts_artifacts(text)
    assert "symbolizing" not in result


def test_strips_photo_credits():
    text = "Pope Leo presides over mass at Vatican City, 29 June 2026. Photograph: Maria Grazia Picciarella/Shutterstock\n\nThe pope addressed the crowd."
    result = _strip_tts_artifacts(text)
    assert "Shutterstock" not in result
    assert "pope addressed" in result


def test_strips_setext_headers():
    text = "The immorality of leaders\n========================\nSimon Tisdall\n\nThe article discusses leadership."
    result = _strip_tts_artifacts(text)
    assert "===" not in result
    assert "discusses leadership" in result


def test_paragraph_dedup():
    text = "The Sourdough Sidekick automates baking. The device helps with fermentation.\n\nRockstar Games releases GTA VI on November 19th.\n\nThe Sourdough Sidekick, developed with King Arthur, automates tedious aspects. The device assists fermentation.\n\nRockstar Games is set to release Grand Theft Auto VI. The game launches November 19th."
    result = _strip_tts_artifacts(text)
    # Should have fewer paragraphs - duplicates removed
    para_count = len([p for p in result.split('\n\n') if p.strip()])
    assert para_count <= 2, f"Expected <= 2 paragraphs after dedup, got {para_count}"


def test_strips_political_fallout_filler():
    text = "The judge ruled against Trump. The political fallout continues to unfold, with lawmakers reacting."
    result = _strip_tts_artifacts(text)
    assert "political fallout" not in result
    assert "judge ruled" in result


def test_strips_highlighting_broader():
    text = "Oil prices surged 6%, highlighting the broader challenges facing the energy sector."
    result = _strip_tts_artifacts(text)
    assert "highlighting the broader" not in result
    assert "surged 6%" in result


def test_strips_looking_ahead():
    text = "The Fed raised rates.\n\nLooking ahead, the market faces uncertainty."
    result = _strip_tts_artifacts(text)
    assert "Looking ahead" not in result


def test_strips_bottom_line():
    text = "Revenue grew 12%.\n\nThe bottom line is clear: growth remains strong."
    result = _strip_tts_artifacts(text)
    assert "bottom line" not in result


def test_strips_web_boilerplate():
    text = "The justices say these measures are necessary. Context: Please enable JS and disable any ad blocker."
    result = _strip_tts_artifacts(text)
    assert "enable JS" not in result
    assert "ad blocker" not in result
    assert "justices" in result


def test_strips_paywall_text():
    text = "A fight over recordings could shape AI licensing. Only MBW+ subscribers have unlimited access to these articles. MBW Explains is supported by Reservoir."
    result = _strip_tts_artifacts(text)
    assert "subscribers" not in result
    assert "supported by Reservoir" not in result
    assert "AI licensing" in result


def test_editorial_preserves_factual():
    text = "The Fed reports that inflation fell to 2.1 percent in June."
    result = _strip_tts_artifacts(text)
    assert result == text


def test_product_review_filter():
    from pipeline.scriptwriter import _is_product_review
    assert _is_product_review("The 15 best MagSafe wireless chargers for 2026")
    assert _is_product_review("The 5 best basic running watches")
    assert _is_product_review("Best pulse oximeters in 2026: tested and compared")
    assert _is_product_review("Best mattress for 2026")
    assert _is_product_review("Should You Buy Apple Stock Before July 30?")
    assert _is_product_review("Netflix Stock: Buy or Sell? My Final Verdict")
    assert _is_product_review("Dyson V16 Review: Powerful but Pricey")
    assert _is_product_review("Garmin Cirqa Hands-On: Everything You Need to Know!")
    assert _is_product_review("Prediction: 3 Unstoppable AI Stocks That Will Join the Club")
    assert _is_product_review("Best Gifts for Mom (2026): E-Readers, Digital Wall Calendar")
    assert not _is_product_review("NASA launches new mission to Mars")
    assert not _is_product_review("Trump launches new savings program")
    assert not _is_product_review("Ukraine's best hope for peace talks")
    assert not _is_product_review("Recursive Superintelligence signs $410 compute deal with Amazon")


def test_personnel_news_filter():
    from pipeline.scriptwriter import _is_personnel_news
    assert _is_personnel_news("Spencer LeBoff appointed Head of Revenue at Pipeline")
    assert _is_personnel_news("Jenni Pfaff promoted to Chief People Officer at HYBE")
    assert _is_personnel_news("Google hires new VP of Engineering")
    assert _is_personnel_news("Company taps John Smith as CEO")
    assert not _is_personnel_news("CEO announces layoffs at Meta")
    assert not _is_personnel_news("Apple launches new MacBook Pro")
    assert not _is_personnel_news("Fed Chair speaks on inflation outlook")


def test_selfhelp_filter():
    from pipeline.scriptwriter import _is_selfhelp_content
    assert _is_selfhelp_content("How to have better conversations")
    assert _is_selfhelp_content("How to build a morning routine")
    assert _is_selfhelp_content("5 ways to improve your sleep")
    assert _is_selfhelp_content("Why you should start journaling")
    assert not _is_selfhelp_content("How the Modern Food Environment Makes Overeating the Default")
    assert not _is_selfhelp_content("Measles Cases Hit New Record in U.S.")


def test_tts_time_conversion():
    result = _strip_tts_artifacts("She ran a 2:34:27 at the marathon")
    assert "2 hours, 34 minutes and 27 seconds" in result
    result2 = _strip_tts_artifacts("His time was 2:52 on the course")
    assert "hours" in result2 and "minutes" in result2


def test_tts_preserves_clock_times():
    result = _strip_tts_artifacts("Sunrise at 6:05 AM, sunset at 8:17 PM")
    assert "6:05 AM" in result
    assert "8:17 PM" in result


def test_tts_unicode_stripping():
    result = _strip_tts_artifacts("Visit Oahu, Hawaii Island")
    assert "Oahu" in result


def test_tts_measurement_hyphens():
    result = _strip_tts_artifacts("A 6.8-magnitude earthquake struck")
    assert "6.8 magnitude" in result
    assert "-magnitude" not in result


def test_tts_common_fixes():
    assert "401k" in _strip_tts_artifacts("Her 401(k) balance grew")
    assert "Division Three" in _strip_tts_artifacts("NCAA Division III track athlete")
    assert "S Lab" in _strip_tts_artifacts("Salomon S/Lab Genesis shoe")


def test_url_stripping():
    result = _strip_tts_artifacts("Read more at https://example.com/article about the topic")
    assert "https" not in result
    assert "topic" in result


def test_hollow_padding_stripped():
    """Sentences that describe-without-delivering should be removed."""
    text = "Amazon invested 50 billion in AI. This massive deployment marks a scale for the company's computing power. The deal was announced Friday."
    result = _strip_tts_artifacts(text)
    assert "marks a scale" not in result
    assert "50 billion" in result
    assert "announced Friday" in result


def test_hollow_resource_pattern_stripped():
    text = "Berkeley released a happiness calendar. The resource serves as a tool to help individuals build better habits. The calendar covers August."
    result = _strip_tts_artifacts(text)
    assert "serves as a tool to help" not in result
    assert "happiness calendar" in result


def test_emdash_converted():
    result = _strip_tts_artifacts("The plan — which was announced Friday — includes new funding.")
    assert "—" not in result
    assert " - " in result


if __name__ == "__main__":
    tests = [(name, obj) for name, obj in globals().items()
             if name.startswith("test_") and callable(obj)]
    for name, func in tests:
        func()
    print(f"All {len(tests)} tests passed")
