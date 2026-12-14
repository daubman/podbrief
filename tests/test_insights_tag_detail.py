"""tag-detail must filter stories for entity AND concept tags.

Bugs measured 2026-09-29 on prod:

1. type=concept had no branch - the query ran unfiltered and the panel
   showed the 20 globally-newest stories for every concept.
2. stories.entities is DOUBLE-encoded JSON on ~all rows (a JSON string
   containing a JSON array, elements stored as \\"name\\"), so the plain
   %"name"% LIKE never matched - the entity branch was silently empty too.
"""
import json
import sys

import pytest
from flask import Flask
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, ".")

from models.db import Base, Story, User  # noqa: E402
import routes.insights as insights  # noqa: E402


@pytest.fixture
def client(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.add(User(id=1, name="user1", show_name="Show", voice="af_heart"))
    # Production assigns a JSON STRING into the JSON column, so it is
    # serialized twice - at rest it reads "[\"Ohio\", \"sex education\"]".
    session.add(Story(id=1, title="Ohio sex ed fight",
                      topic="sex_sexuality",
                      entities=json.dumps(["Ohio", "sex education"])))
    session.add(Story(id=2, title="List-encoded row",
                      topic="us_news",
                      entities=["sex education"]))
    session.add(Story(id=3, title="Unrelated Apple story",
                      topic="technology",
                      entities=json.dumps(["Apple"])))
    session.commit()

    monkeypatch.setattr(insights, "get_session", lambda: session)
    app = Flask(__name__)
    app.register_blueprint(insights.insights_bp)
    return app.test_client()


def test_concept_detail_is_filtered(client):
    r = client.get("/api/insights/tag-detail"
                   "?user_id=1&type=concept&text=sex%20education")
    assert r.status_code == 200
    ids = {s["id"] for s in r.get_json()}
    assert ids == {1, 2}  # both encodings, never the unrelated story


def test_entity_detail_matches_double_encoded(client):
    r = client.get("/api/insights/tag-detail"
                   "?user_id=1&type=entity&text=Apple")
    assert r.status_code == 200
    assert {s["id"] for s in r.get_json()} == {3}
