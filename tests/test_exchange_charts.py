"""An exchange's own chart (one series, as the exchange reports it), the search list that offers every chart of a
ticker, and the clean-up of data nobody opens any more. Fake exchanges, no network. Run with
`python tests/test_exchange_charts.py` or `pytest`."""
import json
import os
import shutil
import sys
import tempfile
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bybit_sync as X  # noqa: E402
import markets as MK  # noqa: E402
import userdata as U  # noqa: E402
import venues as V  # noqa: E402

M = V.MINUTE
DAY_S = 86_400
CLOCK = [0.0]                                                    # the exchanges' "now" (seconds), moved by the test


class Solo(V.Venue):
    """A forward exchange holding minutes [first, CLOCK] at 100, but for one off-price minute (`spike`) at 1000."""
    title = "Solo"
    window = 100
    pause = 0

    def __init__(self, name, first_ms, spike=None):
        self.name, self.first, self.spike = name, first_ms, spike

    def row(self, t):
        px = 1000.0 if t == self.spike else 100.0
        return [t, px, px * 1.01, px * 0.99, px, 10.0, 10.0 * px]

    def first_ms(self, symbol):
        return self.first

    def fetch(self, symbol, start_ms, end_ms, stop=None):
        cap = int(CLOCK[0] * 1000) // M * M
        return [self.row(t) for t in range(max(int(start_ms), self.first), min(int(end_ms), cap) + 1, M)]

    def latest(self, symbol, n=3):
        cap = int(CLOCK[0] * 1000) // M * M
        return [self.row(t) for t in range(cap - (n - 1) * M, cap + 1, M)]


class Sandbox:
    """A data folder of its own and the server's state put back afterwards."""
    def __enter__(self):
        import server as S
        self.S = S
        self.d = Path(tempfile.mkdtemp(prefix="dbc-exch-"))
        self.saved = (X.DATA, V.DATA, V.time, dict(V.VENUES), dict(S.STATE), {k: (dict(v) if isinstance(v, dict) else v) for k, v in S.USED.items()})
        X.DATA = V.DATA = self.d
        V.time = types.SimpleNamespace(time=lambda: CLOCK[0], sleep=time.sleep)
        S.STATE.update(markets={}, watchlist=[], watch_done=set(), index=[])
        S.USED.update(files={}, swept=0.0, dirty=False)
        return self

    def __exit__(self, *exc):
        S = self.S
        X.DATA, V.DATA, V.time, venues, state, used = self.saved
        V.VENUES.clear()
        V.VENUES.update(venues)
        S.STATE.clear()
        S.STATE.update(state)
        S.USED.update(used)
        shutil.rmtree(self.d, ignore_errors=True)

    def lists(self, **venues):
        """The exchanges' market lists on disk: venue=[(symbol, base, quote, kind, list_ms), ...]."""
        body = {name: {"fetched": int(time.time()), "rows": [dict(zip(("symbol", "base", "quote", "kind", "list_ms"), r)) for r in rows]}
                for name, rows in venues.items()}
        V.instruments_path().write_text(json.dumps(body), encoding="utf-8")

    def file(self, name, age_days=0.0, now=None, text="x"):
        p = self.d / name
        p.parent.mkdir(exist_ok=True)
        p.write_text(text, encoding="utf-8")
        at = (now or time.time()) - age_days * DAY_S
        os.utime(p, (at, at))
        return p


def test_market_keys():
    import server as S
    for key, parts in (("all:BTC", ("all", "BTC")), ("linear:BTCUSDT", ("linear", "BTCUSDT")), ("binance:spot:BTCUSDT", ("binance", "spot:BTCUSDT")),
                       ("okx:BTC-USDT-SWAP", ("okx", "BTC-USDT-SWAP")), ("coinbase:BTC-USD", ("coinbase", "BTC-USD")),
                       ("bitfinex:tNEAR:USD", ("bitfinex", "tNEAR:USD")), ("bitstamp:btcusd", ("bitstamp", "btcusd"))):
        assert S.parse_key(key) == parts, key
        assert U.KEY_RE.fullmatch(key), key                         # (its drawings are kept under the same key)
    for bad in ("bybit:linear:BTCUSDT", "binance:", "binance:BTC USDT", "nope:BTCUSDT", "okx:" + "A" * 41, "okx:BTC/USDT", "all:btc", "BTCUSDT"):
        try:
            S.parse_key(bad)
            assert False, f"{bad!r} was taken for a market"
        except ValueError:
            pass
    kinds = {k: (S.Market(k).combined, S.Market(k).single, S.Market(k).from_series) for k in ("all:BTC", "linear:BTCUSDT", "okx:BTC-USDT")}
    assert kinds == {"all:BTC": (True, False, True), "linear:BTCUSDT": (False, False, False), "okx:BTC-USDT": (False, True, True)}


def test_every_tickers_markets_at_once_are_the_ones_found_one_ticker_at_a_time():
    inst = {"binance": [{"symbol": "spot:BTCUSDC", "base": "BTC", "quote": "USDC", "kind": "spot", "list_ms": 2},
                        {"symbol": "spot:BTCUSDT", "base": "BTC", "quote": "USDT", "kind": "spot", "list_ms": 1},
                        {"symbol": "perp:BTCUSDT", "base": "BTC", "quote": "USDT", "kind": "perp", "list_ms": 3},
                        {"symbol": "perp:1000PEPEUSDT", "base": "1000PEPE", "quote": "USDT", "kind": "perp", "list_ms": 0},
                        {"symbol": "spot:PEPEUSDT", "base": "PEPE", "quote": "USDT", "kind": "spot", "list_ms": 0},
                        {"symbol": "spot:PUMPUSDC", "base": "PUMP", "quote": "USDC", "kind": "spot", "list_ms": 0}],
            "coinbase": [{"symbol": "BTC-USDT", "base": "BTC", "quote": "USDT", "kind": "spot", "list_ms": 0},
                         {"symbol": "BTC-USD", "base": "BTC", "quote": "USD", "kind": "spot", "list_ms": 0}],
            "kucoin": [{"symbol": "PUMPFUN-USDT", "base": "PUMPFUN", "quote": "USDT", "kind": "spot", "list_ms": 0},
                       {"symbol": "btc-USDT", "base": "btc", "quote": "USDT", "kind": "spot", "list_ms": 0}],
            "okx": [{"symbol": "BTC-USDT-SWAP", "base": "BTC", "quote": "USDT", "kind": "perp", "list_ms": 7},
                    {"symbol": "BTC-USDT", "base": "BTC", "quote": "USDT", "kind": "spot", "list_ms": 0}],
            "kraken": [{"symbol": "XBTUSD", "base": "BTC", "quote": "USD", "kind": "spot", "list_ms": 0}],
            "bitfinex": [{"symbol": "tBTCEUR", "base": "BTC", "quote": "EUR", "kind": "spot", "list_ms": 0},
                         {"symbol": "tBTCF0:USTF0", "base": "BTC", "quote": "UST", "kind": "future", "list_ms": 0}],
            "bitstamp": []}
    idx = V.by_ticker(inst, MK.ALIASES)
    assert set(idx) == {"BTC", "1000PEPE", "PEPE", "PUMP", "PUMPFUN"}
    for t in list(idx) + ["NOPE", "btc"]:
        assert V.markets_for(t, inst, MK.ALIASES) == idx.get(t.upper(), []), t
    assert [(g["venue"], g["symbol"]) for g in idx["BTC"]] == [("binance", "spot:BTCUSDT"), ("binance", "perp:BTCUSDT"), ("kucoin", "btc-USDT"),
                                                              ("coinbase", "BTC-USD"), ("kraken", "XBTUSD"), ("okx", "BTC-USDT"), ("okx", "BTC-USDT-SWAP")]
    assert [g["symbol"] for g in idx["PUMP"]] == ["spot:PUMPUSDC", "PUMPFUN-USDT"]   # the name people type covers the exchange's own name for it
    assert V.by_ticker({}) == {}


def test_an_exchanges_own_market_downloads_shows_as_reported_and_goes_live():
    with Sandbox() as box:
        S = box.S
        end = (int(time.time() * 1000) // M - 1) * M
        CLOCK[0] = end / 1000 + 30
        solo = V.VENUES["solox"] = Solo("solox", end - 499 * M, spike=end - 100 * M)
        key = "solox:T-USD"
        m = S.STATE["markets"][key] = S.Market(key)
        S.sync_all(m, ("market", key))
        assert m.sync == "live" and m.cd.n == 500 and m.sets, m.sync
        assert [s["status"] for s in m.venues] == ["done"] and m.venues[0]["label"] == "Solo T-USD"
        on_disk = V.load("solox", "T-USD")
        assert on_disk["close"].tolist() == [float(x) for x in m.cd.c[:m.cd.n]]   # the chart is the file ...
        assert float(m.cd.c[:m.cd.n].max()) == 1000.0 and float(m.cd.h[:m.cd.n].max()) == 1010.0   # ... off-price minute and all: nothing repaired
        assert sorted(p.name for p in box.d.iterdir()) == ["solox_T_USD.json", "solox_T_USD.parquet"]   # one series, no merge cache
        assert S.files_of(m) == [box.d / "solox_T_USD.parquet"]
        assert m.meta["sizes"] and m.meta["auto_size"] in m.meta["sizes"]            # with its own size menu

        meta = S.meta_of(m)
        assert meta["market"]["venue"] == "Solo" and meta["market"]["kind"] == "spot" and meta["market"]["symbol"] == "T-USD"
        assert meta["venues"][0]["label"] == "Solo T-USD" and "as the exchange reports them" in meta["source"]

        CLOCK[0] += 120                                             # two minutes later: the live poll's rows, as they are
        solo.spike = end + 2 * M
        rows, err = S.live_rows_all(m)
        assert err == "" and [r[0] for r in rows] == [end, end + M, end + 2 * M], (err, rows)
        assert rows[-1] == solo.row(end + 2 * M) and rows[-1][4] == 1000.0

        m2 = S.STATE["markets"][key] = S.Market(key)                # the app is opened again: shown from the file, then caught up
        S.sync_all(m2, ("market", key))
        assert m2.sync == "live" and m2.cd.n == 502 and int(m2.cd.ts[m2.cd.n - 1]) == end + 2 * M


def test_a_market_the_exchange_does_not_have_fails_at_once():
    with Sandbox() as box:
        S = box.S
        end = (int(time.time() * 1000) // M - 1) * M
        CLOCK[0] = end / 1000 + 30
        V.VENUES["solox"] = Solo("solox", None)                     # no candles at all for the symbol
        key = "solox:NOPE-USD"
        m = S.STATE["markets"][key] = S.Market(key)
        S.sync_all(m, ("market", key))
        assert m.sync.startswith("failed: ") and "no candles" in m.sync and m.retry_at == 0.0, m.sync

        V.VENUES["solox"] = Solo("solox", end - 9 * M)
        box.lists(solox=[("T-USD", "T", "USD", "perp", 5)])          # with the exchange's market list on disk it is the list that says
        assert S.plan_one("solox", "T-USD")["kind"] == "perp" and S.plan_one("solox", "T-USD")["list_ms"] == 5
        info = S.market_info("solox:T-USD")
        assert (info["ticker"], info["kind"], info["venue"], info["found"]) == ("T", "perp", "Solo", True)
        try:
            S.plan_one("solox", "NOPE-USD")
            assert False, "a symbol off the list was planned"
        except LookupError as e:
            assert "does not list NOPE-USD" in str(e)
        box.file("solox_GONE_USD.parquet")                           # one that left the list still opens while its file is here
        assert S.plan_one("solox", "GONE-USD")["kind"] == "spot"


RAW = {"fetched": 0,
       "spot": [{"symbol": "BTCUSDT", "base": "BTC", "quote": "USDT", "name": "", "type": "", "underlying": "", "launch": 0},
                {"symbol": "BTCUSDC", "base": "BTC", "quote": "USDC", "name": "", "type": "", "underlying": "", "launch": 0},
                {"symbol": "DEADUSDT", "base": "BTCD", "quote": "USDT", "name": "", "type": "", "underlying": "", "launch": 0}],
       "linear": [{"symbol": "BTCUSDT", "base": "BTC", "quote": "USDT", "name": "Bitcoin", "type": "", "underlying": "", "launch": 0},
                  {"symbol": "PUMPFUNUSDT", "base": "PUMPFUN", "quote": "USDT", "name": "pump-fun", "type": "", "underlying": "", "launch": 0}]}
FIRST = {"linear:BTCUSDT": 1584230400000, "spot:DEADUSDT": 0}


def test_the_search_lists_the_combined_chart_first_then_every_exchange():
    with Sandbox() as box:
        S = box.S
        assert S.H.search(None, "btc")["groups"] == []               # (no market list yet)
        S.STATE["index"] = MK.build_rows(RAW, FIRST)
        box.lists(binance=[("spot:BTCUSDT", "BTC", "USDT", "spot", 1502942400000), ("perp:BTCUSDT", "BTC", "USDT", "perp", 0),
                           ("spot:BTCUSDC", "BTC", "USDC", "spot", 0)],
                  okx=[("BTC-USDT-SWAP", "BTC", "USDT", "perp", 0), ("BTC-USDT", "BTC", "USDT", "spot", 0)],
                  coinbase=[("BTC-USD", "BTC", "USD", "spot", 0)],
                  kraken=[("XBTUSD", "BTC", "USD", "spot", 0)],
                  kucoin=[("BTCZ-USDT", "BTCZ", "USDT", "spot", 0), ("PUMPFUN-USDT", "PUMPFUN", "USDT", "spot", 0)])
        box.file("coinbase_BTC_USD.parquet")
        box.file("coinbase_BTC_USD.json", text='{"first": 1420070400000}')
        busy = S.STATE["markets"]["okx:BTC-USDT"] = S.Market("okx:BTC-USDT")
        busy.sync = "backfilling"

        out = S.H.search(None, " btc ")
        assert out["status"] == "ok" and [g["ticker"] for g in out["groups"]] == ["BTC", "BTCD", "BTCZ"]
        g = out["groups"][0]
        assert (g["name"], g["stock"], g["watch"]) == ("Bitcoin", False, False)
        assert g["combined"] == {"key": "all:BTC", "kinds": ["spot", "perp"], "venues": 5, "have": False, "status": ""}
        assert [(x["venue"], x["kind"], x["symbol"], x["key"]) for x in g["markets"]] == [
            ("Binance", "spot", "BTCUSDT", "binance:spot:BTCUSDT"), ("Binance", "perp", "BTCUSDT", "binance:perp:BTCUSDT"),
            ("Bybit", "spot", "BTCUSDT", "spot:BTCUSDT"), ("Bybit", "spot", "BTCUSDC", "spot:BTCUSDC"), ("Bybit", "perp", "BTCUSDT", "linear:BTCUSDT"),
            ("OKX", "spot", "BTC-USDT", "okx:BTC-USDT"), ("OKX", "perp", "BTC-USDT-SWAP", "okx:BTC-USDT-SWAP"),
            ("Coinbase", "spot", "BTC-USD", "coinbase:BTC-USD"), ("Kraken", "spot", "XBTUSD", "kraken:XBTUSD")]
        by = {x["key"]: x for x in g["markets"]}
        for k in by:
            S.parse_key(k)                                           # every chart offered can be opened
        assert (by["coinbase:BTC-USD"]["have"], by["coinbase:BTC-USD"]["first"]) == (True, 1420070400000)   # downloaded: its first candle
        assert (by["binance:spot:BTCUSDT"]["have"], by["binance:spot:BTCUSDT"]["first"]) == (False, 1502942400000)   # not yet: its listing day
        assert by["linear:BTCUSDT"]["first"] == 1584230400000 and by["kraken:XBTUSD"]["first"] is None
        assert by["okx:BTC-USDT"]["status"] == "backfilling" and by["okx:BTC-USDT-SWAP"]["status"] == ""
        dead = out["groups"][1]                                      # Bybit lists it without a candle: no chart of it to offer
        assert dead["markets"] == [] and dead["combined"]["venues"] == 0
        only = out["groups"][2]                                      # a ticker Bybit does not list at all
        assert only["combined"] == {"key": "all:BTCZ", "kinds": ["spot"], "venues": 1, "have": False, "status": ""}
        assert [(x["venue"], x["key"]) for x in only["markets"]] == [("KuCoin", "kucoin:BTCZ-USDT")]

        assert [g["ticker"] for g in S.H.search(None, "btcz")["groups"]] == ["BTCZ"]
        pump = S.H.search(None, "pump")["groups"]                    # one ticker, whatever each exchange calls it
        assert [g["ticker"] for g in pump] == ["PUMP"] and [x["key"] for x in pump[0]["markets"]] == ["linear:PUMPFUNUSDT", "kucoin:PUMPFUN-USDT"]
        assert S.H.search(None, "zzz")["groups"] == []

        S.STATE["watchlist"] = ["BTCZ", "BTC", "NOPE"]               # nothing typed: the watchlist, in its order
        box.file("all_BTC.parquet")
        wl = S.H.search(None, "")["groups"]
        assert [(g["ticker"], g["watch"], len(g["markets"])) for g in wl] == [("BTCZ", True, 1), ("BTC", True, 9), ("NOPE", True, 0)]
        assert wl[1]["combined"]["have"] and wl[2]["combined"] == {"key": "all:NOPE", "kinds": [], "venues": 0, "have": False, "status": ""}


def test_data_of_charts_not_opened_for_30_days_is_deleted():
    with Sandbox() as box:
        S = box.S
        now = time.time()
        old = dict(age_days=40, now=now)
        names = lambda: sorted(p.name for p in box.d.iterdir())

        for n in ("bybit_linear_OLDUSDT.parquet", "bybit_linear_OLDUSDT.json", "all_OLD.parquet", "all_OLD.json",      # nobody's: go
                  "bybit_linear_WLUSDT.parquet", "okx_WL_USDT.parquet", "okx_WL_USDT.json", "all_WL.parquet",          # the watchlist's: stay
                  "kucoin_NOTE_USDT.parquet", "binance_spot_SEENUSDT.parquet", "coinbase_OPEN_USD.parquet",
                  "bybit_linear_BTCUSDT.parquet.damaged", "drawings.json", "settings.json", "watchlist.json", "indicators/a.json"):
            box.file(n, **old)
        box.file("kucoin_NEW_USDT.parquet", age_days=5, now=now)     # written 5 days ago
        box.file("kucoin_NOTE_USDT.json", age_days=3, now=now)       # (a file's notes are written at every sync, its rows only when new ones came)
        everything = names()
        S.USED["files"]["binance_spot_SEENUSDT.parquet"] = now - 2 * DAY_S   # on screen 2 days ago
        S.STATE["watchlist"] = ["WL"]
        asked = S.STATE["markets"]["coinbase:OPEN-USD"] = S.Market("coinbase:OPEN-USD")   # on screen right now
        asked.last_req = now
        S.mark_used(asked, now)                                      # (what the live loop does for every chart on screen)

        S.STATE["index"] = None                                      # without the market lists nothing is judged
        assert S.sweep(now) == [] and names() == everything
        S.STATE["index"] = MK.build_rows({"spot": [], "linear": [{"symbol": "WLUSDT", "base": "WL", "quote": "USDT", "name": "", "type": "", "underlying": "", "launch": 0}]}, {})
        assert S.sweep(now) == [] and names() == everything
        box.lists(okx=[("WL-USDT", "WL", "USDT", "spot", 0)])
        everything = names()

        assert S.sweep(now) == ["all_OLD.parquet", "bybit_linear_OLDUSDT.parquet"]
        gone = {"all_OLD.parquet", "all_OLD.json", "bybit_linear_OLDUSDT.parquet", "bybit_linear_OLDUSDT.json"}
        assert names() == sorted(set(everything) - gone | {"used.json"})
        used = json.loads((box.d / "used.json").read_text(encoding="utf-8"))
        assert used["swept"] == now and used["files"] == {"binance_spot_SEENUSDT.parquet": now - 2 * DAY_S, "coinbase_OPEN_USD.parquet": now}
        S.load_used()
        assert S.USED["swept"] == now and S.USED["files"] == used["files"]

        assert S.sweep(now + 24 * DAY_S) == []                       # 29, 27, 26 days: not yet
        later = now + 29 * DAY_S
        opened = S.Market("kucoin:NOTE-USDT")                        # one of them is opened on day 29: on screen, its file is in use
        S.mark_used(opened, later)
        assert S.USED["files"]["kucoin_NOTE_USDT.parquet"] == later
        S.mark_used(opened, later + 10)                              # (stamped again only after a while)
        assert S.USED["files"]["kucoin_NOTE_USDT.parquet"] == later
        S.mark_used(opened, later + S.MARK_S)
        assert S.USED["files"]["kucoin_NOTE_USDT.parquet"] == later + S.MARK_S

        later = now + 31 * DAY_S                                     # a month on, nothing else was opened
        assert S.sweep(later) == ["binance_spot_SEENUSDT.parquet", "coinbase_OPEN_USD.parquet", "kucoin_NEW_USDT.parquet"]
        assert "coinbase:OPEN-USD" not in S.STATE["markets"]         # (it starts over when it is asked for again)
        left = names()
        assert {"kucoin_NOTE_USDT.parquet", "kucoin_NOTE_USDT.json", "bybit_linear_WLUSDT.parquet", "okx_WL_USDT.parquet", "okx_WL_USDT.json",
                "all_WL.parquet", "bybit_linear_BTCUSDT.parquet.damaged", "drawings.json", "settings.json", "watchlist.json", "indicators"} <= set(left)
        assert not [n for n in left if n.endswith(".parquet") and n.split("_")[1] in ("NEW", "spot", "OPEN")]
        assert set(S.USED["files"]) == {"kucoin_NOTE_USDT.parquet"}  # stamps of files that are gone go with them

        S.STATE["watchlist"] = []                                    # off the watchlist: its files count from when they were last written
        assert S.sweep(later + DAY_S) == ["all_WL.parquet", "bybit_linear_WLUSDT.parquet", "okx_WL_USDT.parquet"]
        assert not (box.d / "okx_WL_USDT.json").exists() and (box.d / "bybit_linear_BTCUSDT.parquet.damaged").exists()


def test_the_clean_up_is_the_workers_last_job_once_a_day():
    with Sandbox() as box:
        S = box.S
        scan = S.scan_pending
        try:
            S.scan_pending = lambda: []
            S.STATE.update(markets={}, started=time.time() - S.START_GRACE_S - 1, watchlist=["AAA"], watch_done=set(), index=[{"ticker": "AAA"}],
                           index_stale=False, bg_retry_at=0.0, index_retry_at=0.0, sweep_at=0.0)
            assert S.next_job() == ("watch", "AAA")                  # the watchlist's downloads come before it
            S.STATE["watch_done"].add("AAA")
            assert S.next_job() is None                              # no chart on screen yet: the page has not said what it wants
            m = S.STATE["markets"]["all:BBB"] = S.Market("all:BBB")
            assert S.next_job() == ("market", "all:BBB")             # a chart somebody asks for comes before everything
            m.sync = "live"
            assert S.next_job() == ("sweep", None)                   # it is served: now
            S.STATE["sweep_at"] = time.time() + S.SWEEP_S            # done for today
            assert S.next_job() is None
            S.STATE["sweep_at"] = 0.0
            m.last_req = time.time() - S.LOOK_S - 1                  # (a chart no longer on screen does not count)
            assert S.next_job() is None
        finally:
            S.scan_pending = scan


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
