"""
tests/test_notifications.py — Mixtape

Regression tests for notification creation (Issue #4).

Before the fix, rate_song() saved the Rating but never created a Notification,
so the song's sharer was never told their song had been rated. These tests
would have failed against the buggy code because get_notifications() returned
an empty list after a rating.
"""

import pytest
from app import create_app, db
from models import User, Song
from services.notification_service import rate_song, get_notifications


@pytest.fixture
def app():
    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"})
    with app.app_context():
        db.create_all()
        yield app
        db.drop_all()


@pytest.fixture
def seed(app):
    with app.app_context():
        sharer = User(username="sharer", email="sharer@example.com")
        rater = User(username="rater", email="rater@example.com")
        db.session.add_all([sharer, rater])
        db.session.flush()

        song = Song(title="Shared Song", artist="Artist", shared_by=sharer.id)
        db.session.add(song)
        db.session.commit()
        yield {"sharer": sharer, "rater": rater, "song": song}


def test_rating_notifies_the_sharer(app, seed):
    """Rating a song notifies its original sharer (Issue #4 regression)."""
    with app.app_context():
        sharer_id = seed["sharer"].id
        rater_id = seed["rater"].id
        song_id = seed["song"].id

        assert get_notifications(sharer_id) == []  # nothing yet

        rate_song(rater_id, song_id, 5)

        notifs = get_notifications(sharer_id)
        assert len(notifs) == 1  # bug: stayed 0
        assert notifs[0]["type"] == "song_rated"
        assert "rater" in notifs[0]["body"]


def test_self_rating_does_not_notify(app, seed):
    """Rating your own song should not create a notification for yourself."""
    with app.app_context():
        sharer_id = seed["sharer"].id
        song_id = seed["song"].id

        rate_song(sharer_id, song_id, 4)

        assert get_notifications(sharer_id) == []
