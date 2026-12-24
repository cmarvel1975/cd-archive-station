import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import dlconns  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def test_a_connection_goes_from_connecting_to_downloading_to_done_and_shows_its_speed():
    clk = Clock()
    b = dlconns.Board(clock=clk)
    c = b.open("https://ia800700.us.archive.org/27/items/rap-us/a.mp3", "a.mp3", 8_000_000)
    row = b.snapshot()["conns"][0]
    assert row["server"] == "ia800700.us.archive.org" and row["state"] == "connecting" and row["file"] == "a.mp3"
    b.connected(c, "https://ia600700.us.archive.org/27/items/rap-us/a.mp3")
    clk.t += 2
    b.got(c, 4_000_000)
    row = b.snapshot()["conns"][0]
    assert row["server"] == "ia600700.us.archive.org" and row["state"] == "downloading"
    assert row["got"] == 4_000_000 and row["size"] == 8_000_000
    assert 1_900_000 <= row["speed"] <= 2_100_000
    b.close(c, "done")
    snap = b.snapshot()
    assert snap["conns"][0]["state"] == "done" and snap["conns"][0]["speed"] == 0
    kinds = [e["text"] for e in snap["log"]]
    assert any("Connecting to ia800700" in t for t in kinds) and any("Finished a.mp3" in t for t in kinds)


def test_finished_rows_go_away_after_a_few_seconds_and_running_ones_stay():
    clk = Clock()
    b = dlconns.Board(clock=clk)
    a, c = b.open("https://x.archive.org/a", "a", 10), b.open("https://y.archive.org/b", "b", 10)
    b.close(a, "done")
    assert len(b.snapshot()["conns"]) == 2
    clk.t += dlconns.LINGER + 0.1
    rows = b.snapshot()["conns"]
    assert [r["file"] for r in rows] == ["b"]


def test_the_total_speed_adds_up_the_running_connections():
    clk = Clock()
    b = dlconns.Board(clock=clk)
    a, c = b.open("https://x.archive.org/a", "a", 10 ** 8), b.open("https://y.archive.org/b", "b", 10 ** 8)
    b.connected(a)
    b.connected(c)
    clk.t += 1
    b.got(a, 1_000_000)
    b.got(c, 3_000_000)
    snap = b.snapshot()
    assert snap["running"] == 2 and 3_900_000 <= snap["speed"] <= 4_100_000


def test_a_dropped_connection_is_logged_with_its_reason_and_a_retry_note():
    b = dlconns.Board(clock=Clock())
    c = b.open("https://x.archive.org/a", "song.mp3", 10, piece="3 of 9")
    b.close(c, "failed", "timed out")
    b.note("Trying song.mp3 again in 5 seconds")
    snap = b.snapshot()
    assert snap["conns"][0]["state"] == "failed" and snap["conns"][0]["piece"] == "3 of 9"
    texts = [e["text"] for e in snap["log"]]
    assert any("Lost x.archive.org" in t and "timed out" in t for t in texts)
    assert texts[-1] == "Trying song.mp3 again in 5 seconds"


def test_the_log_keeps_only_the_newest_lines():
    b = dlconns.Board(clock=Clock(), keep=5)
    for i in range(20):
        b.note(f"line {i}")
    assert [e["text"] for e in b.snapshot()["log"]] == [f"line {i}" for i in range(15, 20)]


def test_unknown_ids_and_no_board_do_nothing():
    b = dlconns.Board(clock=Clock())
    b.got(99, 5)
    b.close(99, "done")
    b.connected(None)
    assert b.snapshot()["conns"] == []
    n = dlconns.NOBOARD
    c = n.open("https://x/a", "a", 1)
    n.got(c, 1)
    n.close(c, "done")


def test_clear_empties_the_rows_and_the_log():
    b = dlconns.Board(clock=Clock())
    b.open("https://x.archive.org/a", "a", 1)
    b.clear()
    assert b.snapshot() == {"conns": [], "log": [], "running": 0, "speed": 0}
