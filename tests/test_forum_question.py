"""A help request on a subreddit is not news - but a question mark alone is.

Measured over 251 subreddit stories: 49 end in "?" and were not otherwise
filtered, every one a personal setup question at base_score <= 0.40. Six
reached the LLM relevance call on 2026-09-09 and drained homelab to nothing.
"""
import pytest

from pipeline.scriptwriter import _is_forum_question

FORUM = [
    ("what OS should i go with? (server)", "r/selfhosted"),
    ("Any tips for my current setup?", "r/selfhosted"),
    ("is intel optane worth the nvme slot to supplement low ram?", "r/homelab"),
    ("Moving from Tailscale to other VPN, worth it?", "r/selfhosted"),
    ("Containerized [Docker] POS? Does such a thing exist?", "r/homelab"),
]

REAL_NEWS_QUESTIONS = [
    # ordinary journalism - the rule must NOT be global
    ("Why is Argentina reigniting the Falklands dispute?", "BBC World"),
    ("What Is Navier-Stokes?", "NYT Science"),
    ("Can dogs sniff cancer? AI joins the hunt in India", "Phys.org"),
    ("Does 'Ferritin Face' Mean You Have an Iron Deficiency?", "Well+Good"),
]


@pytest.mark.parametrize("title,src", FORUM)
def test_subreddit_questions_are_filtered(title, src):
    assert _is_forum_question(title, src)


@pytest.mark.parametrize("title,src", REAL_NEWS_QUESTIONS)
def test_a_question_mark_elsewhere_is_not_filtered(title, src):
    assert not _is_forum_question(title, src)


def test_a_subreddit_statement_is_not_filtered():
    """Only questions - r/selfhosted also posts real project announcements."""
    assert not _is_forum_question("Easy S3 backups for self-hosted SQLite apps",
                                  "r/selfhosted")


def test_missing_source_is_safe():
    assert not _is_forum_question("anything?", "")
    assert not _is_forum_question("anything?", None)


def test_a_trailing_parenthetical_does_not_hide_the_question():
    assert _is_forum_question("what OS should i go with? (server)", "r/selfhosted")


def test_a_rhetorical_announcement_is_kept():
    """"Do you run X? You can now do Y" is a project announcement, not a help
    request - a real post for this topic. Requiring the title to END with the
    question mark keeps it."""
    assert not _is_forum_question(
        "Do you run bitwarden-lite on Docker? You can now go rootless+readonly",
        "r/selfhosted")
