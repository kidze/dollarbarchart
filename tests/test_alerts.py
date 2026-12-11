"""Alerts: a line crossed (level and sloped, wicks between polls, once / once per bar), a market trading unusually fast,
the line's place on the bars against the page's own code, Telegram (connect, send, retries) on a fake Telegram, the
server keeping alert markets live and itself running for them, and the HTTP routes. Run with `python tests/test_alerts.py`
or `pytest`."""
import http.server
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import alerts as A  # noqa: E402
import bars as B  # noqa: E402
import bybit_sync as X  # noqa: E402

M = 60_000
TOKEN = "123456789:" + "A" * 35
LOCK = threading.RLock()


class TempData:
    """alerts.json / notify.json in a fresh folder, a fake Telegram, quick retries."""

    def __enter__(self):
        self.d = Path(tempfile.mkdtemp(prefix="dbc-alerts-"))
        self.old = (X.DATA, A.TELEGRAM, A.RETRY_S, A.get_drawings, A.market_name)
        X.DATA = self.d
        self.tg = FakeTelegram()
        A.TELEGRAM, A.RETRY_S = self.tg.base, 0.05
        self.drawings = {}
        A.get_drawings = lambda key: self.drawings.get(key, [])
        A.market_name = lambda key: key.split(":")[-1]
        A.load()
        return self

    def __exit__(self, *exc):
        X.DATA, A.TELEGRAM, A.RETRY_S, A.get_drawings, A.market_name = self.old
        self.tg.close()
        A.load()                                                 # (the real data folder's, as it was)
        shutil.rmtree(self.d, ignore_errors=True)


class FakeTelegram:
    """The Bot API's three methods the app uses. fail = [(http code, body), ...] answers to the next sendMessage calls."""

    def __init__(self):
        self.sent, self.updates, self.fail, self.calls = [], [], [], []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                m = re.fullmatch(r"/bot([^/]+)/(\w+)", self.path)
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                token, method = m.group(1), m.group(2)
                outer.calls.append((method, body))
                if token != TOKEN:
                    return self.reply(401, {"ok": False, "description": "Unauthorized"})
                if method == "getMe":
                    return self.reply(200, {"ok": True, "result": {"username": "test_alerts_bot"}})
                if method == "getUpdates":
                    return self.reply(200, {"ok": True, "result": outer.updates})
                if method == "sendMessage":
                    if outer.fail:
                        code, j = outer.fail.pop(0)
                        return self.reply(code, j)
                    outer.sent.append(body)
                    return self.reply(200, {"ok": True, "result": {"message_id": len(outer.sent)}})
                self.reply(404, {"ok": False, "description": "Not Found"})

            def reply(self, code, j):
                b = json.dumps(j).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def connect(t: TempData):
    A.change({"telegram": {"token": TOKEN}})
    t.tg.updates = [{"update_id": 1, "message": {"chat": {"id": 42, "type": "private", "first_name": "Sam"}, "text": "/start"}}]
    assert A.change({"telegram": {"find": True}}) == {"found": True, "who": "Sam"}
    del t.tg.sent[:]


def market(key, rows):
    """A market as the server holds one: candles and every bar set built from them."""
    cd = B.Candles(pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume", "turnover"]))
    sets, meta = B.build_all(cd)
    return types.SimpleNamespace(key=key, cd=cd, sets=sets, meta=meta, gen=1)


def poll(m, rows, now=None):
    """A live poll: the newest minutes arrive (a minute seen again replaces the one held), then the alerts look."""
    m.cd.upsert(rows)
    B.update_all(m.sets, m.cd)
    return A.check(m, LOCK, now)


def flat_rows(start, n, price=100.0, dollars=1000.0):
    return [[start + i * M, price, price, price, price, dollars / price, dollars] for i in range(n)]


def wait_for(cond, timeout=5.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.02)
    return False


def start_outbox():
    stop = threading.Event()
    th = threading.Thread(target=A.outbox_loop, args=(stop.is_set,), daemon=True)
    th.start()
    return stop


# ---------------------------------------------------------------- the line's place: as the page computes it

def page_logicals(mode, tf, bars, forming, times):
    """Runs the page's own timeToLogical (taken out of static/app.js) on these bars; None when no JS runtime is here."""
    src = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
    a, b = src.index("  var tCache = null"), src.index("  // ---------------------------------------------------------------- chart")
    js = ("var TF_S = {'1h':3600, '4h':14400, '1D':86400, '1W':604800}; var seq = 1;\n"
          f"var mode = {json.dumps(mode)}, tf = {json.dumps(tf)}, bars = {json.dumps(bars)}, forming = {json.dumps(forming)};\n"
          + src[a:b] + f"\nconsole.log(JSON.stringify({json.dumps(times)}.map(timeToLogical)));")
    run = shutil.which("deno") and ["deno", "run", "--quiet"] or shutil.which("node") and ["node"]
    if not run:
        return None
    with tempfile.TemporaryDirectory(prefix="dbc-alerts-js-") as d:
        f = Path(d) / "t.js"
        f.write_text(js, encoding="utf-8")
        out = subprocess.run(run + [str(f)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_a_lines_place_on_the_bars_is_the_pages():
    rng = np.random.default_rng(7)
    t, bars = 1_700_000_000, []
    for i in range(140):                                         # dollar bars: uneven lengths
        bars.append({"t": t, "e": t + 60})
        t += int(rng.integers(1, 40)) * 60
    forming = {"t": t, "e": t + 23 * 60}
    times = [bars[0]["t"] - 5000, bars[0]["t"], bars[3]["t"] + 17, bars[70]["t"], bars[-1]["t"] + 59, forming["t"],
             forming["t"] + 600, forming["e"] + 1, forming["e"] + 86_400, bars[139]["t"] - 1]
    cases = [("dollar", "1D", "d:100", bars, forming)]
    day = 86_400
    dbars = [{"t": 1_700_006_400 + i * day, "e": 1_700_006_400 + (i + 1) * day} for i in range(60)]
    cases.append(("time", "1D", "t:1D", dbars, {"t": dbars[-1]["t"] + day, "e": dbars[-1]["t"] + day + 3600}))
    months = pd.date_range("2024-01-01", periods=30, freq="MS", tz="UTC")
    mbars = [{"t": int(x.timestamp()), "e": 0} for x in months]
    cases.append(("time", "1M", "t:1M", mbars[:-1], mbars[-1]))
    checked = 0
    for mode, tf, key, bs, fm in cases:
        ts = times if mode == "dollar" else [bs[0]["t"] - 40 * day, bs[0]["t"], bs[10]["t"] + 3 * 3600, fm["t"], fm["t"] + 5 * day, fm["t"] + 400 * day]
        sets = {key: {"bars": bs, "forming": fm}}
        g = A.geometry(key, sets, 1, "x")
        mine = [A.logical(g, x) for x in ts]
        theirs = page_logicals(mode, tf, bs, fm, ts)
        if theirs is None:
            print("  (no deno or node here: the page's side of this check was skipped)")
            return
        assert all(abs(p - q) < 1e-9 for p, q in zip(mine, theirs)), (mode, tf, list(zip(mine, theirs)))
        checked += len(ts)
    assert checked == len(times) + 12


def test_a_lines_level_follows_the_scale():
    g = {"a": [0, 60, 120], "n": 3, "head": 60, "tail": 60, "end": 180, "monthly": False}
    pts = [{"t": 0, "p": 100}, {"t": 120, "p": 400}]             # bars 0 and 2
    assert A.line_level(pts, g, 1, False) == 250                 # straight in prices
    assert abs(A.line_level(pts, g, 1, True) - 200) < 1e-9       # straight in log prices: the geometric middle
    assert abs(A.line_level(pts, g, 4, True) - 1600) < 1e-6      # and on past its end
    assert A.line_level([{"t": 0, "p": 5}, {"t": 120, "p": 5}], g, 99, True) == 5    # a level line is its price anywhere
    assert A.line_level([{"t": 60, "p": 1}, {"t": 60, "p": 2}], g, 1, False) is None  # a vertical line has no level


# ---------------------------------------------------------------- line alerts

def test_a_level_line_alert_fires_on_a_wick_through_it_once():
    with TempData() as t:
        connect(t)
        stop = start_outbox()
        try:
            t0 = (int(time.time() * 1000) // M - 3000) * M
            m = market("all:TST", flat_rows(t0, 2000))
            line = {"id": "L1", "type": "trendline", "points": [{"t": t0 // 1000, "p": 101}, {"t": t0 // 1000 + 3600, "p": 101}]}
            t.drawings["all:TST"] = [line]
            a = A.change({"add": {"kind": "line", "market": "all:TST", "drawing": "L1", "set": "t:1h", "cond": "up", "repeat": "once", "note": "breakout"}})["alert"]
            assert A.markets() == {"all:TST"} and A.keep_running()
            nxt = t0 + 2000 * M
            assert poll(m, flat_rows(nxt, 1, 100.2)) == []      # first look: where the price is, nothing fired
            assert poll(m, [[nxt, 100.2, 100.8, 100.1, 100.5, 1, 100]]) == []   # the same minute, not there yet
            fired = poll(m, [[nxt, 100.2, 101.3, 100.1, 100.4, 1, 100]])        # it wicks through 101 and comes back
            assert len(fired) == 1 and fired[0]["text"].startswith("🔔 TST crossing up 101.0\nPrice 100.4 · level line\nbreakout"), fired
            assert wait_for(lambda: len(t.tg.sent) == 1) and t.tg.sent[0]["chat_id"] == 42
            v = A.view()
            assert v["alerts"][0]["active"] is False and v["alerts"][0]["count"] == 1   # once: switched off
            assert v["log"][-1]["sent"] is True and v["log"][-1]["id"] == a["id"]
            poll(m, [[nxt + M, 100.4, 100.4, 99, 99, 1, 100]])
            assert poll(m, [[nxt + 2 * M, 99, 102, 99, 101.5, 1, 100]]) == []   # crossed again: it is off
            assert TOKEN not in json.dumps(A.view())             # the page is never handed the token
        finally:
            stop.set()


def test_a_trend_line_alert_once_per_bar_and_a_line_moving_through_a_still_price():
    with TempData() as t:
        t0 = (int(time.time() * 1000) // 3_600_000 - 40) * 3_600_000   # on the hour, 40 hours ago
        m = market("all:TST", flat_rows(t0, 30 * 60))           # 30 hourly bars at 100
        h = 3600
        base = t0 // 1000
        up_line = {"id": "U", "points": [{"t": base + 20 * h, "p": 90}, {"t": base + 21 * h, "p": 91}]}   # +1 a bar: 100 on bar 30
        t.drawings["all:TST"] = [up_line]
        a = A.change({"add": {"kind": "line", "market": "all:TST", "drawing": "U", "set": "t:1h", "cond": "cross", "repeat": "bar"}})["alert"]
        nxt = t0 + 30 * 60 * M
        poll(m, flat_rows(nxt, 1))                               # bar 30 opens: the line is at 100, the price on it
        lv = A.view()["alerts"][0]["now"]["level"]
        assert abs(lv - 100) < 1e-9, lv
        assert poll(m, flat_rows(nxt + M, 59)) == []             # on the line all hour: neither side yet, nothing
        assert poll(m, flat_rows(nxt + 60 * M, 1)) == []         # bar 31: the line at 101, the price under it (a side at last)
        fired = poll(m, flat_rows(nxt + 61 * M, 1, 102))         # over it: crossing up
        assert len(fired) == 1 and "crossing up 101.0" in fired[0]["text"], fired
        assert poll(m, flat_rows(nxt + 62 * M, 1, 100)) == []    # back under it in the same bar: once per bar, not again
        assert A.view()["alerts"][0]["count"] == 1 and A.view()["alerts"][0]["active"]
        poll(m, flat_rows(nxt + 63 * M, 57, 100))
        poll(m, flat_rows(nxt + 120 * M, 1, 100))                # bar 32: the line is at 102, the price 100 under it
        fired = poll(m, flat_rows(nxt + 121 * M, 1, 103))        # crosses up again in the next bar: fires
        assert len(fired) == 1 and "crossing up 102.0" in fired[0]["text"] and "trend line, 1h bars" in fired[0]["text"], fired
        assert A.change({"delete": a["id"]}) == {"deleted": 1}
        # a falling line moving down through a still price: the line crosses the price, which counts
        t.drawings["all:TST"].append({"id": "D", "points": [{"t": base + 32 * h, "p": 104.5}, {"t": base + 33 * h, "p": 103.5}]})
        A.change({"add": {"kind": "line", "market": "all:TST", "drawing": "D", "set": "t:1h", "cond": "up", "repeat": "once"}})
        d_alert = lambda: [x for x in A.view()["alerts"] if x["drawing"] == "D"][0]
        assert poll(m, flat_rows(nxt + 122 * M, 58, 103)) == []  # bar 32: the line at 104.5 over the price
        assert abs(d_alert()["now"]["level"] - 104.5) < 1e-9
        assert poll(m, flat_rows(nxt + 180 * M, 60, 103)) == []  # bar 33: at 103.5, still over it
        fired = poll(m, flat_rows(nxt + 240 * M, 1, 103))        # bar 34: at 102.5, under the price that never moved
        assert len(fired) == 1 and "crossing up 102.5" in fired[0]["text"] and not d_alert()["active"], fired


def test_a_line_alert_needs_its_line_and_a_crossing_after_it_was_set():
    with TempData() as t:
        t0 = (int(time.time() * 1000) // M - 2000) * M
        m = market("all:TST", flat_rows(t0, 1500))
        t.drawings["all:TST"] = [{"id": "L", "points": [{"t": t0 // 1000, "p": 95}, {"t": t0 // 1000 + 60, "p": 95}]}]
        A.change({"add": {"kind": "line", "market": "all:TST", "drawing": "L", "set": "t:1h", "cond": "cross"}})
        nxt = t0 + 1500 * M
        poll(m, flat_rows(nxt, 1))                               # already above the line when it was set
        assert poll(m, flat_rows(nxt + M, 5)) == []              # staying there is not a crossing
        fired = poll(m, [[nxt + 6 * M, 100, 100, 94, 96, 1, 100]])   # a wick under it, back above: crossed down
        assert len(fired) == 1 and "crossing down 95.00" in fired[0]["text"]
        assert fired[0]["sent"] is False and fired[0]["error"] == "Telegram not connected"   # logged even with no Telegram
        A.change({"update": {"id": A.view()["alerts"][0]["id"], "active": True}})
        t.drawings["all:TST"] = []                               # the line was deleted on the chart
        poll(m, flat_rows(nxt + 7 * M, 1))
        assert A.view()["alerts"][0]["now"]["state"] == "line deleted"
        for bad in ({"kind": "line", "market": "all:TST", "set": "t:1h"},                 # no line
                    {"kind": "line", "market": "all:TST", "drawing": "L", "set": "t:2h"},  # no such bars
                    {"kind": "line", "market": "nope", "drawing": "L", "set": "t:1h"},
                    {"kind": "line", "market": "all:TST", "drawing": "L", "set": "t:1h", "cond": "sideways"},
                    {"kind": "speed", "market": "all:TST", "set": "t:1h", "win": 7},
                    {"kind": "speed", "market": "all:TST", "set": "t:1h", "k": 1},
                    {"kind": "line", "market": "all:TST", "drawing": "L", "set": "t:1h", "note": "x" * 201}):
            try:
                A.change({"add": bad})
            except ValueError:
                continue
            raise AssertionError(f"accepted {bad}")


# ---------------------------------------------------------------- speed alerts

def test_a_speed_alert_fires_once_in_a_crash_and_again_only_after_an_hour_of_calm():
    with TempData() as t:
        connect(t)
        day = 1440
        t0 = (int(time.time() * 1000) // M - 40 * day) * M
        m = market("all:TST", flat_rows(t0, 32 * day))           # 32 calm days: $15,000 every 15 minutes
        nxt = t0 + 32 * day * M
        A.change({"add": {"kind": "speed", "market": "all:TST", "set": "d:1440000", "win": 15, "k": 40}})
        clock = lambda r: r[0] / 1000 + 5                        # each poll a few seconds after its minute
        feed = lambda rows: sum((poll(m, [r], now=clock(r)) for r in rows), [])
        feed(flat_rows(nxt, 1))
        assert A.view()["alerts"][0]["now"]["normal"] == 15000.0
        crash = [[nxt + (1 + i) * M, 100 - i * 0.4, 100 - i * 0.4, 99.5 - i * 0.4, 99.6 - i * 0.4, 500, 50_000] for i in range(15)]
        fired = feed(crash)                                      # minute by minute, $50,000 a minute (50x normal over 15 minutes):
        assert len(fired) == 1, fired                            # it fires once, when the 15 minutes' dollars reach 40x
        txt = fired[0]["text"]
        assert txt.startswith("⚡ TST high volatility, crashing\nPrice ") and "faster than normal · " in txt and "$1.4M bars in 15 min" in txt, txt
        assert A.view()["alerts"][0]["active"] and A.view()["alerts"][0]["count"] == 1
        calm = flat_rows(crash[-1][0] + M, 20, 96)
        burst = [[calm[-1][0] + (1 + i) * M, 96, 97, 96, 97, 500, 60_000] for i in range(12)]
        assert feed(calm) + feed(burst) == []                    # under it for 20-odd minutes only: not again
        calm2 = flat_rows(burst[-1][0] + M, 70, 97)              # over an hour under it: armed again
        burst2 = [[calm2[-1][0] + (1 + i) * M, 97, 102, 97, 97.4 + i * 0.4, 500, 80_000] for i in range(12)]
        fired2 = feed(calm2) + feed(burst2)
        assert len(fired2) == 1 and "squeezing up" in fired2[0]["text"] and re.search(r"· 0\.\d × \$1\.4M bars in 15 min$", fired2[0]["text"]), fired2
        pv = A.preview(m, LOCK, 15, 40, "d:1440000")             # the past year counts the same way: the burst 20 minutes
        assert pv["count"] == 2 and pv["normal"] == 15000.0, pv  # after the crash is the crash; the squeeze is another
        assert pv["size"] == 1_400_000 and pv["bars"] == 40 * 15000 / 1_400_000 and pv["now"] > 40, pv   # (1.44M is not on the menu: its nearest, 1.4M)
        assert A.preview(m, LOCK, 15, 1000, None)["count"] == 0 and A.preview(m, LOCK, 15, 1000, None)["bars"] is None


# ---------------------------------------------------------------- Telegram

def test_telegram_connects_step_by_step_and_sends_through_failures():
    with TempData() as t:
        for bad in ("hello", "123:short"):
            try:
                A.change({"telegram": {"token": bad}})
                raise AssertionError("took a bad token")
            except ValueError:
                pass
        try:
            A.change({"telegram": {"token": "987654321:" + "B" * 35}})   # Telegram refuses it
            raise AssertionError("kept a token Telegram refused")
        except ValueError as e:
            assert "Unauthorized" in str(e)
        assert A.change({"telegram": {"token": TOKEN}}) == {"bot": "test_alerts_bot"}
        v = A.view()["telegram"]
        assert v == {"bot": "test_alerts_bot", "who": None, "connected": False, "pending": True}
        assert A.change({"telegram": {"find": True}}) == {"found": False}   # Start not pressed yet
        t.tg.updates = [{"update_id": 5, "message": {"chat": {"id": -100, "type": "group"}, "text": "hi"}},
                        {"update_id": 6, "message": {"chat": {"id": 77, "type": "private", "first_name": "Kim", "last_name": "Le"}, "text": "/start"}}]
        assert A.change({"telegram": {"find": True}}) == {"found": True, "who": "Kim Le"}   # a group is never picked
        assert t.tg.sent[-1]["chat_id"] == 77 and "arrive here" in t.tg.sent[-1]["text"]
        assert A.view()["telegram"]["connected"] and json.loads(A.notify_path().read_text())["telegram"]["chat"] == 77
        assert A.change({"telegram": {"test": True}}) == {"sent": True}
        stop = start_outbox()
        try:
            t.tg.fail = [(500, {"ok": False, "description": "Internal"}), (429, {"ok": False, "description": "Too Many Requests",
                                                                                 "parameters": {"retry_after": 0}})]
            e = A.send("one")
            assert wait_for(lambda: e["sent"] is True), e        # two failures, then through
            assert t.tg.sent[-1]["text"] == "one"
            t.tg.fail = [(400, {"ok": False, "description": "Bad Request: chat not found"})]
            e2 = A.send("two")
            assert wait_for(lambda: e2["sent"] is False) and "chat not found" in e2["error"]   # Telegram refused it: given up at once
        finally:
            stop.set()
        A.change({"telegram": {"forget": True}})
        assert not A.view()["telegram"]["connected"] and not A.keep_running()


# ---------------------------------------------------------------- the server: alert markets stay live, and so does it

def test_the_server_keeps_alert_markets_and_itself_running_for_them():
    import server as S
    with TempData() as t:
        saved = {k: S.STATE[k] for k in ("markets", "away", "started", "watchlist", "watch_done", "index", "index_stale", "bg_retry_at", "last_req", "restarting")}
        win, scan = S.window_open, S.scan_pending
        try:
            S.scan_pending = lambda: []
            S.STATE.update(markets={}, away=False, started=time.time() - 60, watchlist=["AAA"], watch_done=set(), index=[{"ticker": "AAA"}],
                           index_stale=False, bg_retry_at=0.0, restarting=False)
            S.window_open = lambda: False
            now = time.time()
            S.STATE["last_req"] = now - 3600
            assert S.should_exit(now)                            # no alerts: closed means closed
            A.change({"add": {"kind": "speed", "market": "all:BTC", "set": "d:100", "win": 15, "k": 40}})
            assert S.should_exit(now)                            # an alert, but nowhere to send it: still closes
            connect(t)
            assert not S.should_exit(now) and S.nobody_looking(now)   # an alert that can reach someone: it stays
            S.alert_markets()
            m = S.STATE["markets"]["all:BTC"]
            assert not S.on_screen(m) and S.wanted(m)
            assert S.next_job() == ("market", "all:BTC")         # the alert's market is loaded and caught up
            m.sync = "live"
            assert S.next_job() == ("watch", "AAA")              # then the usual background work, while somebody looks ...
            S.STATE["away"] = True
            assert S.next_job() is None                          # ... but not when nobody does
            S.STATE["away"] = False
            other = S.STATE["markets"]["all:OTHER"] = S.Market("all:OTHER")
            other.sync, other.last_req = "queued", time.time()
            assert S.next_job() == ("market", "all:OTHER")       # the chart on screen goes before the alerts' markets
            other.sync = "live"
            A.change({"update": {"id": A.view()["alerts"][0]["id"], "active": False}})
            assert not S.wanted(m) and S.should_exit(now)        # switched off: nothing keeps it
            assert "alerts.py" in S.sources()
        finally:
            S.STATE.update(saved)
            S.window_open, S.scan_pending = win, scan
        assert S.alert_name("all:BTC") == "BTC"                  # how a message names the combined chart


def test_http_routes():
    import server as S
    with TempData() as t:
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), S.H)
        port = srv.server_address[1]
        old_port, S.PORT = S.PORT, port
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{port}"

        def call(path, body=None, headers=None):
            data = json.dumps(body).encode() if body is not None else None
            h = {"Content-Type": "application/json", "Origin": base} if data is not None else {}
            h.update(headers or {})
            req = urllib.request.Request(base + path, data=data, headers=h, method="POST" if data is not None else "GET")
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read() or b"{}")
        markets = dict(S.STATE["markets"])
        try:
            st, j = call("/alerts")
            assert st == 200 and j["alerts"] == [] and j["telegram"]["connected"] is False and j["background"] is True
            st, j = call("/alerts", {"add": {"kind": "line", "market": "all:ZZZ", "drawing": "abc", "set": "d:5000000", "cond": "down"}})
            assert st == 200 and j["ok"] and j["alert"]["cond"] == "down" and j["alert"]["repeat"] == "once" and j["rev"]
            aid = j["alert"]["id"]
            assert "all:ZZZ" in S.STATE["markets"]                # its market is known to the worker at once
            st, j = call("/alerts", {"update": {"id": aid, "note": "watch it", "repeat": "bar"}})
            assert st == 200 and j["alert"]["note"] == "watch it" and j["alert"]["repeat"] == "bar" and j["alert"]["cond"] == "down"
            assert call("/alerts", {"add": {"kind": "line", "market": "all:ZZZ"}}, {"Origin": "https://evil.example"})[0] == 403
            assert call("/alerts", {"add": {"kind": "nope"}})[0] == 400
            assert call("/alerts", {"telegram": {"token": TOKEN}}) == (200, {"ok": True, "bot": "test_alerts_bot", "rev": A.rev()})
            st, j = call("/alerts")
            assert TOKEN not in json.dumps(j) and j["telegram"]["pending"]
            assert j["alerts"][0]["name"] == "ZZZ"                 # the list names each alert's market, as its messages do
            assert call("/alerts", {"background": False})[0] == 200 and call("/alerts")[1]["background"] is False
            assert call("/alerts/preview?m=all:NOTOPEN&win=15&k=40")[0] == 400
            assert call("/alerts", {"delete": aid})[1]["deleted"] == 1
            assert call("/alerts")[1]["alerts"] == []
        finally:
            S.PORT = old_port
            S.STATE["markets"] = markets
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            t0 = time.time()
            fn()
            print(f"ok {name} ({time.time() - t0:.1f}s)")
