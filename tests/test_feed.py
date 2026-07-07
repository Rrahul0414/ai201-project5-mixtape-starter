"""
tests/test_feed.py — Mixtape

Regression test for "Friends Listening Now" (Issue #2).

Before the fix, the feed used a rolling 24-hour window, so a friend who
listened late last night still showed as "listening now" the next morning.
This test pins a listen to 11pm "yesterday" and asserts it does NOT appear
the next morning, while a listen from earlier today DOES. It would have failed
against the buggy code because the 20-hour-old event fell inside the 24h window.
"""

import pytest
from datetime import datetime, timedelta, timezone
from app import create_app, db
from models import User, Song, ListeningEvent, friendships
from services.feed_service import get_friends_listening_now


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
        me = User(username="me", email="me@example.com")
        yesterday_friend = User(username="yesterday_friend", email="y@example.com")
        today_friend = User(username="today_friend", email="t@example.com")
        db.session.add_all([me, yesterday_friend, today_friend])
        db.session.flush()

        for friend in (yesterday_friend, today_friend):
            db.session.execute(
                friendships.insert().values(user_id=me.id, friend_id=friend.id)
            )

        song = Song(title="Song", artist="Artist", shared_by=me.id)
        db.session.add(song)
        db.session.commit()
        yield {
            "me": me,
            "yesterday_friend": yesterday_friend,
            "today_friend": today_friend,
            "song": song,
        }


def test_listening_now_excludes_yesterday_includes_today(app, seed):
    """Only friends who listened today appear; last night's listens drop off."""
    with app.app_context():
        me_id = seed["me"].id
        song_id = seed["song"].id
        now = datetime.now(timezone.utc)

        # yesterday_friend listened at 11pm yesterday (still within 24h if it's
        # before 11pm today — this is exactly the case the bug got wrong).
        yesterday_11pm = (now - timedelta(days=1)).replace(
            hour=23, minute=0, second=0, microsecond=0
        )
        db.session.add(ListeningEvent(
            user_id=seed["yesterday_friend"].id,
            song_id=song_id,
            listened_at=yesterday_11pm,
        ))
        # today_friend listened at 00:30 today.
        today_0030 = now.replace(hour=0, minute=30, second=0, microsecond=0)
        db.session.add(ListeningEvent(
            user_id=seed["today_friend"].id,
            song_id=song_id,
            listened_at=today_0030,
        ))
        db.session.commit()

        names = {f["friend"]["username"] for f in get_friends_listening_now(me_id)}
        assert "yesterday_friend" not in names  # bug: appeared inside 24h window
        assert "today_friend" in names
