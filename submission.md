# Project 5: Mixtape Bug Hunt

Branch: `bugfix/mixtape`

I ended up fixing all five bugs plus adding a couple of regression tests. Notes below.

---

## How I used AI

I used Claude Code mostly to get oriented and to double-check my reasoning, not to hand me answers. A few concrete things:

- **Getting my bearings.** At the start I had it walk me through what each file in `services/` and `routes/` was responsible for, and trace a couple of the route-to-service call chains (like what happens when you POST a rating). That's basically where the "every route just calls one service function" note in my codebase map came from. I checked each chain myself by opening the route file and following the import.

- **The Sunday thing (issue #1).** Once I'd narrowed the streak bug down to the `today.weekday() != 6` line, I asked it to confirm what `weekday()` actually returns for Sunday. It said 6 (Monday is 0). I didn't just take its word for it — the existing test file already spells this out in its comments (`Saturday -> weekday()==5`, `Sunday -> weekday()==6`), so that lined up.

- **Where it was wrong (issue #3).** This is the one worth calling out. When I asked about the search bug it confidently told me the tag join would make `search_songs('Anthem')` return the song three times. But when I actually ran that search it came back once, not three times. So its explanation was off for this setup. I dug into why and found that SQLAlchemy's older-style `Query.all()` quietly de-dupes full model objects by primary key, which hides the problem at the list level. To prove the join really is fanning things out I ran the same query but selecting just the id/title columns, and that came back with three rows. So the AI pointed me at the right line but got the symptom wrong, and I had to correct the actual explanation myself.

- **Comparing the two notification paths (issue #4).** I pasted `add_to_playlist` and `rate_song` side by side and asked what was different. It pointed out `rate_song` never calls `create_notification`. I confirmed that by just reading both functions.

Basically the AI was good for "explain this code" and "is my understanding of X right," and it was not reliable for "tell me what's broken" before I'd read the code — the search one is a clear example.

---

## Codebase map
(I wrote this before touching any of the bugs.)

**The main files:**

- `app.py` — the Flask app factory. It creates the one shared `db` object, points it at the SQLite database, and wires up the four blueprints (`/songs`, `/playlists`, `/users`, `/feed`). Worth noting you have to start it with `FLASK_APP=app:create_app flask run`; running `python app.py` breaks because of a double import.

- `models.py` — all the database models. There are seven of them (`User`, `Tag`, `Song`, `ListeningEvent`, `Rating`, `Playlist`, `Notification`) plus three link tables. The one that matters most is `playlist_entries`: it's not a plain link table, it also stores a `position` number, who added the song, and when. So a playlist's order is stored on purpose, not just "whatever order they went in." Also, ratings are their own table with a unique constraint on (user, song), not a field on `Song`.

- `routes/` — one file per blueprint, and they're all thin. Each route reads the request, calls a single service function, and turns the result into JSON. Nothing interesting happens here.

- `services/` — this is where all the real logic lives, and it's where all five bugs are. One file per area: streaks, the feed, search, notifications, playlists.

- `seed_data.py` — wipes and rebuilds the database with five users, some friendships, 13 songs (deliberately a mix of songs with 0, 1, and 3 tags), three playlists, a bunch of listening events at different ages, and one already-working notification.

**One feature end to end — rating a song (this is the issue #4 path):**

You POST to `/songs/<id>/rate` with a `user_id` and `score`. That hits the `rate` function in `routes/songs.py`, which checks the inputs and calls `rate_song` in `notification_service.py`. `rate_song` makes sure the score is 1–5, loads the song and the person rating it, and then either updates their existing rating or creates a new one, and commits. The idea is that it should then let the person who *shared* the song know it got rated — the same way `add_to_playlist` right above it notifies the sharer when their song gets added to a playlist. That last step was just missing (issue #4). Later, `GET /users/<id>/notifications` reads the `Notification` rows back out, newest first.

**Patterns I noticed:**

- Routes never do real work, they just delegate to a service. So if an endpoint is misbehaving, the bug is almost certainly in the service it calls.
- Everything time-related uses UTC, but the datetimes that come back out of the database can be naive (no timezone), which is why `streak_service` re-attaches UTC before comparing. Anything to do with dates felt like a likely spot for off-by-one bugs, and two of the five (streak and feed) turned out to be exactly that.
- Every notification goes through one function, `create_notification`. So "does a notification get sent here?" just comes down to "does this code path call `create_notification`?"

---

## The bugs

### Issue #1 — streak keeps resetting on Sundays
Service: `streak_service.py` · commit `fcc130e`

**Reproducing it:** I just ran the existing tests and `test_streak_increments_on_sunday` was failing — after listening Saturday (streak 1) and then Sunday, the streak was 1 instead of 2. That's kenji's exact complaint about it dropping to 1 on a Sunday.

**Finding it:** The streak endpoint only reads the number, so whatever's corrupting it has to be on the write side, which is `record_listening_event` -> `update_listening_streak`. Reading that function, the line that jumped out was `elif days_since_last == 1 and today.weekday() != 6:`. That `!= 6` bit isn't mentioned anywhere in the rules in the docstring, and the failing test's comments confirmed 6 means Sunday. At that point it was pretty obvious the code was singling out Sundays for no reason.

**What was actually wrong:** `datetime.weekday()` returns 6 for Sunday. The "you listened yesterday, so bump the streak" branch was guarded by `today.weekday() != 6`. So any time the new listen landed on a Sunday, the "it's been exactly one day" part was true but the guard was false, and it fell through to the `else` that resets the streak to 1. That's why kenji's streak survived all week and then got wiped Sunday morning. Whether a day got skipped only depends on how many days passed since the last listen — the day of the week doesn't tell you anything about that, so it shouldn't be in the condition at all.

**Fix + what I checked:** Deleted the `and today.weekday() != 6` part. Then I reran the other four streak tests to make sure I didn't break the real reset logic — new user starts at 1, weekdays increment, listening twice in one day doesn't double count, and genuinely skipping a day still resets. All still pass, so the reset only fires when more than one day has actually gone by now.

### Issue #2 — Friends Listening Now shows people from last night
Service: `feed_service.py` · commit `03bbfce`

**Reproducing it:** In a Python shell I deleted darius's listening events and added a single one 20 hours ago (so, late yesterday), then called `get_friends_listening_now` for nova. darius showed up. That's nova's report — someone whose last listen was last night still showing as listening "now" this morning.

**Finding it:** Followed `/feed/<id>/listening-now` into `get_friends_listening_now`. The filter is `listened_at >= cutoff`, and the cutoff is `now - timedelta(hours=24)`. Seeing a hardcoded 24 hours on a feature that's supposed to mean "today" was enough — a rolling 24-hour window and "since midnight" are not the same thing.

**What was actually wrong:** "Recent" was defined as "in the last 24 hours" instead of "since the start of today." With a rolling window that's anchored to the current moment, an 11pm listen stays inside the window until 11pm the next day, so last night's stuff hangs around all morning. "Listening today" is a calendar-day idea, so the cutoff needs to be midnight of the current day — that way the feed clears out yesterday's entries the moment the date changes, which a fixed 24-hour window can never do.

**Fix + what I checked:** Replaced the `now - 24h` cutoff with a small helper that returns midnight of today (UTC). The thing I was worried about was over-correcting and hiding early-morning listens, so I tested both sides of the line: a listen at 11pm yesterday is now gone from the feed, and a listen at 12:30am today still shows up. Both behave right. I also checked the other function in the file, `get_activity_feed` — it has no recency filter on purpose and doesn't touch any of this, so it's unaffected.

### Issue #3 — same song shows up two or three times in search
Service: `search_service.py` · commit `89be602`

**Reproducing it:** This one was tricky because at the normal level it *didn't* reproduce — `search_songs('Anthem')` gave me one result for the three-tag song, not three. So I reproduced the underlying problem at the SQL level instead: running the same query but selecting `Song.id, Song.title` and joining `song_tags` gave three rows for that one song, versus one row for a song with no tags. That matches simone's "some songs come back three times, others once" — it tracks with how many tags a song has.

**Finding it:** Went from `/songs/search` into `search_songs`. It does `.outerjoin(song_tags, ...)` but the filter only looks at title and artist, so the join isn't doing anything useful for the search. An outer join against `song_tags` gives you one row per tag, so a three-tag song becomes three rows. The column-level query returning three rows for one song is what confirmed it.

**What was actually wrong:** The `outerjoin(song_tags)` multiplies the results by each song's tag count. Since the search only matches on title/artist, the join has no reason to be there except to duplicate matching rows. The reason it *looks* fine right now is that the older SQLAlchemy Query style de-dupes whole model objects by primary key when you call `.all()`, so the returned list of `Song` objects gets collapsed back down. But that's a fragile accident — it goes away the second you select specific columns (which is exactly how I reproduced it), or count rows, or switch to the newer `select()` style, and the query is returning the wrong number of rows either way. The right fix is to not join a table you're not actually filtering on.

**Fix + what I checked:** Removed the `.outerjoin(song_tags, ...)` line and the two imports that were only there for it. Tags still show up on each result because `song.to_dict()` builds the tag list from the song's own relationship, not from the query. I reran all five search tests (the 0-tag, 1-tag, and 3-tag "appears exactly once" cases plus the empty search), confirmed the SQL fan-out is gone (`Anthem` is now one row), and did a broad search to check the number of rows equals the number of unique song ids.

### Issue #4 — no notification when someone rates your song
Service: `notification_service.py` · commit `a682ee5`

**Reproducing it:** In a shell I made a song shared by aaliya, checked her notifications (zero), had kenji rate it 5 stars, and checked again. Still zero, and the rating itself did save. That's exactly aaliya's report — the rating goes through but she never hears about it.

**Finding it:** The report basically told me how to find it: playlist-adds notify, ratings don't, so I put the two functions next to each other. `add_to_playlist` finishes with `if song.shared_by != added_by_user_id: create_notification(...)`. `rate_song` finishes with `db.session.commit()` and `return rating`, and never calls `create_notification` anywhere. Since every notification in the app goes through that one function, the fact that it's never called on the rating path is the whole bug. This matched the hint that it's a design gap, not a typo.

**What was actually wrong:** `rate_song` saves the rating and returns without ever creating a notification, so nothing ever gets made for the person who shared the song. The notify step that exists for playlist-adds just never got written for ratings — the two paths were built inconsistently. To match, the rating path needs to do the same thing after it commits: notify `song.shared_by`, unless you're the one who shared it.

**Fix + what I checked:** After the existing commit, I added a `create_notification` call with type `song_rated`, guarded by `if song.shared_by != user_id:` so you don't get notified for rating your own song — same shape as `add_to_playlist`. Then I checked three things: a friend rating makes exactly one `song_rated` notification with the right message; rating your *own* song makes none (checked this specifically, since that guard is easy to get wrong); and re-rating a song you already rated still works and doesn't error (it goes through the "update existing rating" branch). All good.

### Issue #5 — last song in a playlist never shows
Service: `playlist_service.py` · commit `830d4ec`

**Reproducing it:** The existing playlist tests were already failing — a playlist with 5 songs came back with 4, and the order test showed `Track 1` through `Track 4`, missing the last one. That's darius's "7 songs, only 6 show, and it's always the newest one" report.

**Finding it:** Went into `get_playlist_songs`. The query itself is fine — it joins the entries table, filters by playlist, and orders by ascending position. The problem is the very last line: `return [song.to_dict() for song in songs[:-1]]`. That `[:-1]` drops the last item off the list.

**What was actually wrong:** `songs[:-1]` cuts off the last element. Because the list is ordered by position and new songs get the highest position, the last element is always the most recently added song, so exactly one song is always hidden and it's always the newest. When you add another song, *it* becomes the new last one, which pushes the previously-hidden song back into view — which is exactly the weird "adding a song un-hides the old one" behavior darius saw. There's just no reason to drop the last song; it should return everything.

**Fix + what I checked:** Changed `songs[:-1]` to `songs`. Reran the playlist tests: 5 songs come back, in the right order, and the empty-playlist case still returns an empty list without erroring (I checked that one on purpose — `[:-1]` on an empty list happens to be safe, and I wanted to be sure plain iteration is fine on empty and single-song playlists too). All pass.

---

## Commits

Screenshot: [`git_log_screenshot.png`](git_log_screenshot.png)

```
3dd3cb5 test: add tests for rating notifications and the listening-now feed
830d4ec fix: include the last song when listing a playlist
a682ee5 fix: send a notification when someone rates your song
89be602 fix: stop search returning a song once per tag
03bbfce fix: only show today's listens in Friends Listening Now
fcc130e fix: stop streaks resetting on Sundays
```

Each bug is its own commit with a `fix:` message, and the tests are a separate `test:` commit.

---

## Regression tests (stretch)

I added `tests/test_notifications.py` and `tests/test_feed.py`, covering the two bugs that didn't already have tests. Both fail on the old code.

- `test_rating_notifies_the_sharer` — starts with the sharer having zero notifications, has someone else rate their song, and expects exactly one `song_rated` notification. On the old `rate_song` (which never called `create_notification`) this stayed at zero, so the `== 1` check failed. There's a second test making sure rating your own song doesn't notify you.

- `test_listening_now_excludes_yesterday_includes_today` — adds one listen at 11pm "yesterday" and one at 12:30am "today," and expects only today's friend in the feed. On the old 24-hour-window code the 11pm listen was still inside the window, so that friend showed up and the "not in the feed" check failed.

The repo also already had tests for the other three bugs (`test_streak_increments_on_sunday`, `test_search_no_duplicates_multi_tag_song`, `test_playlist_returns_all_songs`) — they were all failing before and pass now. Whole suite is 16 passing.
