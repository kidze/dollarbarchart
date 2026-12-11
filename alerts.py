"""Alerts: the price crossing a line drawn on the chart, or a market trading unusually fast, sent to Telegram.

Two kinds, each on one market:
  line   a trend line on the chart (a level one too). It fires when the price crosses the line: crossing (either way),
         crossing up or crossing down; once, or at most once per bar. A sloped line is followed where the chart draws
         it, on the bars it was set on (its bar size or time frame, and its scale: on a log scale the line is straight
         in log prices), and past its ends as if it went on (an alert on a line that stopped in the past still means
         "this line, today"). The price is the chart's: the minutes' highs and lows since the last look count, so a
         wick through the line between two polls is seen.
  speed  dollars traded in the last `win` minutes against the median `win` minutes of the 30 days before: it fires
         when trading runs `k` times faster than normal (a crash, a squeeze), once, then not again until it has stayed
         under that for an hour. On BTC, 15 minutes at 40x would have fired on 10 Oct 2025 (21:04 UTC, 15 minutes
         before the low) and on 19 Aug 2026, about five times a year since 2024. preview() counts the past year's.

The server's live loop calls check() after each poll of a market with alerts (it keeps those markets loaded and live
even when no chart shows them, and stays running for them when the app window is closed: see server.py).

Where it all lives (data/, next to the candles, written the crash-safe way):
  data/alerts.json   {"alerts": [alert, ...], "log": [what fired, newest last]}
  data/notify.json   {"telegram": {"token", "bot", "chat", "who"}, "background": true}
The bot's token never leaves this machine but to Telegram itself; the page is only told the bot's name.

Messages go out through an outbox (a thread): a failed send is tried again for SEND_FOR_S, then marked failed in the log.
"""
import json
import math
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from bisect import bisect_right
from datetime import datetime, timezone

import numpy as np

import bybit_sync as X

TELEGRAM = os.environ.get("DOLLARBARS_TELEGRAM_API", "https://api.telegram.org")   # (tests point it at a fake)
MAX_ALERTS = 200
LOG_KEEP = 200
NOTE_MAX = 200
CONDS = ("cross", "up", "down")
REPEATS = ("once", "bar")
WINDOWS = (5, 15, 30, 60)                                        # minutes a speed alert can measure
SPEED_DEFAULT = {"win": 15, "k": 40.0}
NORMAL_DAYS = 30                                                 # "normal" = the median window of this many days before
NORMAL_EVERY_S = 3600                                            # ... worked out again this often
REARM_S = 3600                                                   # a speed alert fires again after this long under its threshold
PREVIEW_DAYS = 365
SEND_FOR_S = 1800                                                # a message that cannot be sent is given up after this
RETRY_S = 5                                                      # ... tried again after this, doubling up to RETRY_MAX_S
RETRY_MAX_S = 120
TIMEOUT_S = 10
MINUTE = 60_000
KEY_RE = re.compile(r"[a-z]+:[\w.:-]{1,40}")
ID_RE = re.compile(r"[A-Za-z0-9_-]{1,40}")
SET_RE = re.compile(r"(d:[0-9.e+]{1,30}|a:\d{1,3}|t:(1h|4h|1D|1W|1M))")
TF_S = {"1h": 3600, "4h": 14400, "1D": 86400, "1W": 604800}

market_name = lambda key: key                                    # server.py sets these two: "BTC", "BTC Binance perp"
get_drawings = lambda key: []                                    # ... and the market's drawings (userdata)

_LOCK = threading.RLock()
_data = None                                                     # alerts.json, as loaded
_conf = None                                                     # notify.json
_rev = [0]                                                       # bumped by every change the page should see
_run = {}                                                        # alert id -> what check() keeps between looks
_mkt = {}                                                        # market key -> the newest minute seen ({"ts", "h", "l"}) and its normals
_geo = {}                                                        # (market, set key) -> bar times, see geometry()
_outbox = []
_wake = threading.Event()


def alerts_path():
    return X.DATA / "alerts.json"


def notify_path():
    return X.DATA / "notify.json"


def _read(path) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(d, dict):
            raise ValueError("not an object")
        return d
    except FileNotFoundError:
        return {}
    except (ValueError, UnicodeDecodeError):                     # unreadable: kept aside, start empty (as userdata does)
        os.replace(path, path.with_name(path.name + ".damaged"))
        return {}


def _write(path, d: dict) -> None:
    body = json.dumps(d, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    X.write_durably(path, lambda f: f.write(body))


def load() -> None:
    """Read both files (at start-up; tests call it again after pointing X.DATA elsewhere)."""
    global _data, _conf
    with _LOCK:
        d = _read(alerts_path())
        _data = {"alerts": [a for a in d.get("alerts", []) if isinstance(a, dict) and isinstance(a.get("id"), str)],
                 "log": [e for e in d.get("log", []) if isinstance(e, dict)][-LOG_KEEP:]}
        for e in _data["log"]:
            if e.get("sent") is None:                            # queued when the app stopped: it never went
                e.update(sent=False, error="the app stopped before it was sent")
        _conf = _read(notify_path())
        _run.clear(); _mkt.clear(); _geo.clear(); del _outbox[:]
        _rev[0] += 1


def _ensure() -> None:
    if _data is None:
        load()


def _save() -> None:
    _write(alerts_path(), _data)
    _rev[0] += 1


def _save_conf() -> None:
    _write(notify_path(), _conf)
    _rev[0] += 1


def rev() -> int:
    return _rev[0]


def markets() -> set:
    """The markets with an alert switched on: the server keeps these loaded and live."""
    with _LOCK:
        _ensure()
        return {a["market"] for a in _data["alerts"] if a.get("active")}


def watched(key: str) -> bool:
    return key in markets()


def connected() -> bool:
    with _LOCK:
        _ensure()
        t = _conf.get("telegram") or {}
        return bool(t.get("token") and t.get("chat"))


def keep_running() -> bool:
    """Should the server stay when no chart window is open? Only to watch alerts that can reach someone."""
    with _LOCK:
        _ensure()
        return _conf.get("background", True) is not False and connected() and bool(markets())


# ---------------------------------------------------------------- what the page sees and changes

def view(full_log: bool = False) -> dict:
    with _LOCK:
        _ensure()
        t = _conf.get("telegram") or {}
        out = []
        for a in _data["alerts"]:
            r = _run.get(a["id"], {})
            out.append(dict(a, now={k: r.get(k) for k in ("level", "price", "ratio", "normal", "state") if k in r}))
        res = {"alerts": out, "log": _data["log"][-(LOG_KEEP if full_log else 50):],
               "telegram": {"bot": t.get("bot"), "who": t.get("who"), "connected": bool(t.get("token") and t.get("chat")),
                            "pending": bool(t.get("token") and not t.get("chat"))},
               "background": _conf.get("background", True) is not False, "rev": _rev[0]}
    names = {}                                                   # (named outside the lock: the server's lookups take its own)
    for a in out:
        if a["market"] not in names:
            try:
                names[a["market"]] = market_name(a["market"])
            except Exception:
                names[a["market"]] = a["market"]
        a["name"] = names[a["market"]]
    return res


def _clean(a: dict, old: dict = None) -> dict:
    """An alert as the page sent it, checked: the fields its kind needs, nothing else."""
    if not isinstance(a, dict):
        raise ValueError("an alert is an object")
    kind = a.get("kind", old and old["kind"])
    market = a.get("market", old and old["market"])
    if not isinstance(market, str) or not KEY_RE.fullmatch(market):
        raise ValueError(f"bad market {market!r}")
    note = a.get("note", old.get("note", "") if old else "")
    if not isinstance(note, str) or len(note) > NOTE_MAX:
        raise ValueError(f"a note is text of {NOTE_MAX} characters at most")
    out = {"kind": kind, "market": market, "note": note.strip(), "active": bool(a.get("active", old["active"] if old else True))}
    st = a.get("set", old and old.get("set"))
    if not isinstance(st, str) or not SET_RE.fullmatch(st):
        raise ValueError(f"bad bar set {st!r}")
    out["set"] = st
    if kind == "line":
        dr = a.get("drawing", old and old.get("drawing"))
        if not isinstance(dr, str) or not ID_RE.fullmatch(dr):
            raise ValueError("a line alert needs its drawing's id")
        cond, rep = a.get("cond", old and old.get("cond") or "cross"), a.get("repeat", old and old.get("repeat") or "once")
        if cond not in CONDS or rep not in REPEATS:
            raise ValueError("bad condition or repeat")
        out.update(drawing=dr, cond=cond, repeat=rep, log=bool(a.get("log", old.get("log") if old else False)))
    elif kind == "speed":
        win, k = a.get("win", old and old.get("win") or SPEED_DEFAULT["win"]), a.get("k", old and old.get("k") or SPEED_DEFAULT["k"])
        if win not in WINDOWS or not isinstance(k, (int, float)) or not 1.5 <= k <= 10_000:
            raise ValueError(f"window one of {WINDOWS} minutes, threshold 1.5 to 10000 times normal")
        out.update(win=int(win), k=float(k))
    else:
        raise ValueError("kind is line or speed")
    return out


def change(body: dict) -> dict:
    """One change from the page: {"add": alert} | {"update": {id, fields}} | {"delete": id} | {"clear_log": true}
    | {"background": bool} | {"telegram": {"token"} | {"find"} | {"test"} | {"forget"}}. Returns what the page needs."""
    if "telegram" in body:                                       # (asks Telegram: not while holding the lock the live loop needs)
        return _telegram(body["telegram"] if isinstance(body["telegram"], dict) else {})
    with _LOCK:
        _ensure()
        if "add" in body:
            if len(_data["alerts"]) >= MAX_ALERTS:
                raise ValueError(f"{MAX_ALERTS} alerts at most: delete some first")
            a = _clean(body["add"])
            a.update(id=uuid.uuid4().hex[:12], created=int(time.time()), count=0, fired=None)
            _data["alerts"].append(a)
            _save()
            return {"alert": a}
        if "update" in body:
            u = body["update"] if isinstance(body["update"], dict) else {}
            old = next((a for a in _data["alerts"] if a["id"] == u.get("id")), None)
            if old is None:
                raise ValueError("no such alert")
            new = _clean(u, old)
            if new["active"] and not old["active"]:              # switched on again: from now on (a once alert that fired)
                _run.pop(old["id"], None)
            if any(new.get(k) != old.get(k) for k in ("cond", "win", "k", "set", "log", "drawing")):
                _run.pop(old["id"], None)
            old.update(new)
            _save()
            return {"alert": old}
        if "delete" in body:
            ids = body["delete"] if isinstance(body["delete"], list) else [body["delete"]]
            before = len(_data["alerts"])
            _data["alerts"] = [a for a in _data["alerts"] if a["id"] not in ids]
            for i in ids:
                _run.pop(i, None)
            if len(_data["alerts"]) != before:
                _save()
            return {"deleted": before - len(_data["alerts"])}
        if body.get("clear_log"):
            _data["log"] = []
            _save()
            return {}
        if "background" in body:
            _conf["background"] = bool(body["background"])
            _save_conf()
            return {}
    raise ValueError("send add, update, delete, clear_log, background or telegram")


# ---------------------------------------------------------------- Telegram

class TelegramError(Exception):
    def __init__(self, text, retry_after=None, permanent=False):
        super().__init__(text)
        self.retry_after, self.permanent = retry_after, permanent


def tg(token: str, method: str, params: dict = None) -> dict:
    """One Bot API call; its `result`, or TelegramError (permanent: Telegram refused it, trying again will not help)."""
    url = f"{TELEGRAM}/bot{token}/{method}"
    data = json.dumps(params or {}).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            j = json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            j = json.loads(e.read() or b"{}")
        except ValueError:
            j = {}
        desc = j.get("description") or f"HTTP {e.code}"
        if e.code == 429:
            raise TelegramError(desc, retry_after=(j.get("parameters") or {}).get("retry_after", 30))
        raise TelegramError(desc, permanent=400 <= e.code < 500)
    except (urllib.error.URLError, OSError, ValueError) as e:     # no network, a timeout: try again later
        raise TelegramError(f"Telegram not reachable: {getattr(e, 'reason', None) or type(e).__name__}")
    if not j.get("ok"):
        raise TelegramError(j.get("description") or "Telegram said no", permanent=True)
    return j.get("result")


TOKEN_RE = re.compile(r"\d{3,15}:[A-Za-z0-9_-]{20,80}")


def _telegram(t: dict) -> dict:
    """The connection, step by step: the token (checked with getMe), then the chat (the person presses Start in the
    bot, getUpdates shows their chat), then a test; or forget it all. Telegram is asked outside the lock."""
    with _LOCK:
        _ensure()
        cur = dict(_conf.get("telegram") or {})
    if "token" in t:
        token = str(t["token"]).strip()
        if not TOKEN_RE.fullmatch(token):
            raise ValueError("that is not a bot token (it looks like 123456789:AAE…; @BotFather gives it)")
        try:
            me = tg(token, "getMe")
        except TelegramError as e:
            raise ValueError(f"Telegram did not accept the token: {e}")
        with _LOCK:
            _conf["telegram"] = {"token": token, "bot": me.get("username") or "", "chat": None, "who": None}
            _save_conf()
        return {"bot": me.get("username") or ""}
    if t.get("find"):
        if not cur.get("token"):
            raise ValueError("no bot yet: paste its token first")
        try:
            ups = tg(cur["token"], "getUpdates", {"limit": 100, "timeout": 0, "allowed_updates": ["message"]})
        except TelegramError as e:
            raise ValueError(f"could not read the bot's messages: {e}")
        chats = [u["message"]["chat"] for u in ups or [] if isinstance(u.get("message"), dict)
                 and (u["message"].get("chat") or {}).get("type") == "private"]
        if not chats:
            return {"found": False}
        c = chats[-1]
        cur.update(chat=c["id"], who=" ".join(x for x in (c.get("first_name"), c.get("last_name")) if x) or c.get("username") or "you")
        with _LOCK:
            if (_conf.get("telegram") or {}).get("token") != cur["token"]:
                raise ValueError("the bot was changed meanwhile")
            _conf["telegram"] = cur
            _save_conf()
        try:
            tg(cur["token"], "sendMessage", {"chat_id": cur["chat"], "text": "✅ kidze chart alerts will arrive here."})
        except TelegramError:
            pass
        return {"found": True, "who": cur["who"]}
    if t.get("test"):
        if not (cur.get("token") and cur.get("chat")):
            raise ValueError("Telegram is not connected")
        try:
            tg(cur["token"], "sendMessage", {"chat_id": cur["chat"], "text": "🔔 Test from kidze chart: alerts arrive here."})
        except TelegramError as e:
            raise ValueError(f"not sent: {e}")
        return {"sent": True}
    if t.get("forget"):
        with _LOCK:
            _conf.pop("telegram", None)
            _save_conf()
        return {}
    raise ValueError("send token, find, test or forget")


def send(text: str, alert_id: str = None, market: str = None) -> dict:
    """Log it and queue it for Telegram (sent by the outbox thread). Returns the log entry."""
    with _LOCK:
        _ensure()
        e = {"at": int(time.time()), "id": alert_id, "market": market, "text": text, "sent": None, "error": ""}
        _data["log"].append(e)
        del _data["log"][:-LOG_KEEP]
        if connected():
            _outbox.append({"e": e, "first": time.time(), "next": 0.0, "tries": 0})
        else:
            e.update(sent=False, error="Telegram not connected")
        _save()
    _wake.set()
    return e


def flush(timeout: float = 5.0) -> None:
    """Before the server goes (an exit, a restart): a moment for what is queued to go out."""
    end = time.time() + timeout
    while time.time() < end:
        with _LOCK:
            if not any(x["next"] <= time.time() for x in _outbox):
                return
        _wake.set()
        time.sleep(0.1)


def outbox_loop(stop=lambda: False) -> None:
    """Sends what send() queued, oldest first; a failure waits (5 s, doubling, at most 2 min; Telegram's own wait when
    it says so) and is given up after SEND_FOR_S. Never raises."""
    while not stop():
        with _LOCK:
            soonest = min((x["next"] for x in _outbox), default=time.time() + 5)
        _wake.wait(min(5.0, max(0.01, soonest - time.time())))   # (a retry due sooner than that wakes it on time)
        _wake.clear()
        while True:
            with _LOCK:
                now = time.time()
                due = [x for x in _outbox if x["next"] <= now]
                if not due:
                    break
                x = due[0]
                t = _conf.get("telegram") or {}
            try:
                if not (t.get("token") and t.get("chat")):
                    raise TelegramError("Telegram not connected", permanent=True)
                tg(t["token"], "sendMessage", {"chat_id": t["chat"], "text": x["e"]["text"], "disable_web_page_preview": True})
                ok, err, wait, final = True, "", 0, True
            except TelegramError as e:
                ok, err = False, str(e)
                wait = e.retry_after if e.retry_after is not None else min(RETRY_MAX_S, RETRY_S * 2 ** x["tries"])
                final = e.permanent or time.time() + wait - x["first"] > SEND_FOR_S
            except Exception as e:                               # never let the thread die
                ok, err, wait = False, f"{type(e).__name__}: {e}", RETRY_MAX_S
                final = time.time() + wait - x["first"] > SEND_FOR_S
            with _LOCK:
                x["tries"] += 1
                if final:
                    if x in _outbox:
                        _outbox.remove(x)
                    x["e"].update(sent=ok, error=err)
                    try:
                        _save()
                    except Exception:
                        pass
                else:
                    x["next"] = time.time() + wait
                    x["e"]["error"] = err
                    _rev[0] += 1


# ---------------------------------------------------------------- where a line is: the chart's own mapping of time to bars

def _median_step(a, i0, i1) -> float:
    d = sorted(a[i + 1] - a[i] for i in range(i0, i1))
    return (d[len(d) >> 1] if d else 60) or 60


def _month_add(t: float, k: float) -> float:
    """The month start k calendar months after t's month (k may have a fraction), as the page's monthAdd."""
    d = datetime.fromtimestamp(t, timezone.utc)
    f = math.floor(k)
    y, m = d.year, d.month - 1 + f
    t0 = datetime(y + m // 12, m % 12 + 1, 1, tzinfo=timezone.utc).timestamp()
    m1 = m + 1
    t1 = datetime(y + m1 // 12, m1 % 12 + 1, 1, tzinfo=timezone.utc).timestamp()
    return t0 + (k - f) * (t1 - t0)


def _months_from(t0: float, t: float) -> float:
    d0, d = datetime.fromtimestamp(t0, timezone.utc), datetime.fromtimestamp(t, timezone.utc)
    k = (d.year - d0.year) * 12 + d.month - d0.month
    s, e = _month_add(t0, k), _month_add(t0, k + 1)
    return k + (t - s) / (e - s)


def geometry(key: str, sets: dict, gen, market: str = "") -> dict:
    """What the page's timeToLogical works from, for one bar set: the bars' open times (the forming one last), the typical
    step at each end, and where the newest bar ends (tEnd). Kept (per market and set) while the set has the same bars."""
    s = sets.get(key)
    if s is None:
        return None
    bars, forming = s["bars"], s["forming"]
    n = len(bars) + (1 if forming else 0)
    sig = (gen, len(bars), forming and forming["t"], forming and forming.get("e"), bars[-1]["t"] if bars else None)
    hit = _geo.get((market, key))
    if hit and hit["sig"] == sig:
        return hit
    a = [b["t"] for b in bars] + ([forming["t"]] if forming else [])
    if not a:
        return None
    tf = key[2:] if key.startswith("t:") else None
    monthly = tf == "1M"
    fixed = TF_S.get(tf) if tf else None
    head = fixed or _median_step(a, 0, min(n - 1, 50))
    tail = fixed or _median_step(a, max(0, n - 51), n - 1)
    last = forming or bars[-1]
    t_end = _month_add(a[-1], 1) if monthly else max(a[-1] + tail, (last.get("e") or 0) if not tf else 0)
    g = _geo[(market, key)] = {"sig": sig, "a": a, "n": n, "head": head, "tail": tail, "end": t_end, "monthly": monthly}
    return g


def logical(g: dict, t: float) -> float:
    """The page's timeToLogical: where time t sits on the bars (whole numbers = bars' open times)."""
    a, n = g["a"], g["n"]
    if t < a[0]:
        return _months_from(a[0], t) if g["monthly"] else (t - a[0]) / g["head"]
    if t >= g["end"]:
        return n + (_months_from(g["end"], t) if g["monthly"] else (t - g["end"]) / g["tail"])
    if t >= a[n - 1]:
        return (n - 1) + (t - a[n - 1]) / (g["end"] - a[n - 1])
    lo = min(bisect_right(a, t) - 1, n - 2)
    return lo + (t - a[lo]) / (a[lo + 1] - a[lo])


def line_level(points, g: dict, at: float, log: bool):
    """The line's price at bar position `at`: straight between its two points (in log prices on a log scale) and on past
    them. None for a vertical line or one the chart cannot place."""
    try:
        (t1, p1), (t2, p2) = [(float(p["t"]), float(p["p"])) for p in points]
    except (KeyError, TypeError, ValueError):
        return None
    if p1 == p2:
        return p1
    l1, l2 = logical(g, t1), logical(g, t2)
    if l1 == l2:
        return None
    f = (at - l1) / (l2 - l1)
    if log and p1 > 0 and p2 > 0:
        return math.exp(math.log(p1) + (math.log(p2) - math.log(p1)) * f)
    return p1 + (p2 - p1) * f


# ---------------------------------------------------------------- watching a market

def _normal(m, cd, win: int, now: float) -> float:
    """Median dollars of a `win`-minute stretch over the NORMAL_DAYS before the newest minute (worked out once an hour)."""
    st = _mkt.setdefault(m.key, {})
    hit = st.get(("normal", win))
    if hit and now - hit[1] < NORMAL_EVERY_S and hit[2] == m.gen:
        return hit[0]
    n = cd.n
    end = int(cd.ts[n - 1]) // MINUTE * MINUTE
    start = end - NORMAL_DAYS * 1440 * MINUTE
    i0 = int(np.searchsorted(cd.ts[:n], start))
    k = ((cd.ts[i0:n] - start) // (win * MINUTE)).astype(np.int64)
    sums = np.bincount(k, weights=cd.d[i0:n], minlength=NORMAL_DAYS * 1440 // win)[:NORMAL_DAYS * 1440 // win]   # (the newest, partial one left out)
    val = float(np.median(sums)) if len(sums) else 0.0
    st[("normal", win)] = (val, now, m.gen)
    return val


def bar_size(st_key: str, sets: dict):
    """The dollars one bar of this set holds (an adaptive set: its forming bar's), None for time bars."""
    if st_key.startswith("d:"):
        try:
            return float(st_key[2:])
        except ValueError:
            return None
    s = sets.get(st_key) if sets else None
    if st_key.startswith("a:") and s:
        b = s["forming"] or (s["bars"][-1] if s["bars"] else None)
        return float(b["z"]) if b and b.get("z") else None
    return None


def _nearest_set(sets: dict, key: str) -> str:
    """A dollar size the chart no longer offers (the medians moved): the nearest one left, as the page picks."""
    if key in sets or not key.startswith("d:"):
        return key
    try:
        x = float(key[2:])
    except ValueError:
        return key
    have = [(abs(math.log(s["size"] / x)), k) for k, s in sets.items() if k.startswith("d:") and s.get("size")]
    return min(have)[1] if have else key


def check(m, lock, now: float = None) -> list:
    """Look at a market after a poll: fire the alerts on it whose condition happened since the last look. lock = the
    server's, held while the candles and bars are read. Returns the log entries of what fired (tests)."""
    now = now or time.time()
    with _LOCK:
        _ensure()
        mine = [a for a in _data["alerts"] if a.get("active") and a["market"] == m.key]
    if not mine:
        return []
    with lock:
        cd, sets = m.cd, m.sets
        if cd is None or not cd.n or not sets:
            return []
        n = cd.n
        i0 = max(0, n - 30)
        ts, hi, lo = cd.ts[i0:n].copy(), cd.h[i0:n].copy(), cd.l[i0:n].copy()
        price = float(cd.c[n - 1])
        cx = {"geo": {}, "at": {}, "size": {}, "set": {}, "speed": {}}
        for a in mine:
            k = cx["set"][a["id"]] = _nearest_set(sets, a["set"])
            if k in sets and k not in cx["geo"]:
                cx["geo"][k] = geometry(k, sets, m.gen, m.key)
                s = sets[k]
                cx["at"][k] = len(s["bars"]) + (1 if s["forming"] else 0) - 1   # the newest bar: where "now" is on the chart
                cx["size"][k] = bar_size(k, sets)
        speed = cx["speed"]
        for a in mine:
            if a["kind"] == "speed" and a["win"] not in speed:
                w = a["win"]
                newest = int(cd.ts[n - 1])
                j = int(np.searchsorted(cd.ts[:n], newest - (w - 1) * MINUTE))
                back = int(np.searchsorted(cd.ts[:n], newest - w * MINUTE, side="right")) - 1
                speed[w] = (float(cd.d[j:n].sum()), _normal(m, cd, w, now), float(cd.c[back]) if back >= 0 else float(cd.c[0]))
    # what is new since the last look: whole minutes after the last one seen, and that minute's new high or low
    st = _mkt.setdefault(m.key, {})
    last = st.get("seen")
    up = down = None
    if last is not None:
        for t, h, l in zip(ts.tolist(), hi.tolist(), lo.tolist()):
            if t > last[0] or (t == last[0] and h > last[1]):
                up = h if up is None else max(up, h)
            if t > last[0] or (t == last[0] and l < last[2]):
                down = l if down is None else min(down, l)
    st["seen"] = (int(ts[-1]), float(hi[-1]), float(lo[-1]))
    fired = []
    for a in mine:
        try:
            e = (_check_line if a["kind"] == "line" else _check_speed)(m, a, now, price, up, down, cx, last is None)
        except Exception as ex:                                  # one bad alert must not stop the others
            _run.setdefault(a["id"], {})["state"] = f"error: {type(ex).__name__}"
            e = None
        if e:
            fired.append(e)
    return fired


def _check_line(m, a, now, price, up, down, cx, first) -> dict:
    """Crossed = the price was on one side of the line at the last look, and since then (a new high or low, or the price
    now) it reached the other side of where the line is now. A sloped line moving through a still price counts too."""
    r = _run.setdefault(a["id"], {})
    d = next((x for x in get_drawings(m.key) if x.get("id") == a["drawing"]), None)
    k = cx["set"][a["id"]]
    if d is None or len(d.get("points") or []) != 2:
        r.update(state="line deleted", price=price, level=None)
        return None
    g = cx["geo"].get(k)
    if g is None:
        r.update(state="bars not built", price=price, level=None)
        return None
    at = cx["at"][k]
    level = line_level(d["points"], g, at, a.get("log", False))
    r.update(price=price, level=level, state="watching")
    if level is None:
        return None
    side = r.get("side")
    now_side = 1 if price > level else -1 if price < level else 0
    if now_side:
        r["side"] = now_side
    if side is None or first:
        return None
    top = price if up is None else max(up, price)
    bot = price if down is None else min(down, price)
    crossed_up = side < 0 and top >= level
    crossed_down = side > 0 and bot <= level
    hit = crossed_up if a["cond"] == "up" else crossed_down if a["cond"] == "down" else (crossed_up or crossed_down)
    if not hit:
        return None
    if a["repeat"] == "bar" and r.get("bar") == (k, at):
        return None                                              # once per bar: this bar already fired it
    r["bar"] = (k, at)
    way = "up" if crossed_up and a["cond"] != "down" else "down"
    flat = float(d["points"][0]["p"]) == float(d["points"][1]["p"])
    what = "level line" if flat else f"trend line, {set_label(k, cx['size'].get(k))}"
    text = f"🔔 {market_name(m.key)} crossing {way} {fmt_p(level)}\nPrice {fmt_p(price)} · {what}" + (f"\n{a['note']}" if a.get("note") else "")
    return _fire(a, text, now)


def _check_speed(m, a, now, price, up, down, cx, first) -> dict:
    r = _run.setdefault(a["id"], {"armed": True})
    recent, normal, before = cx["speed"][a["win"]]
    ratio = recent / normal if normal > 0 else 0.0
    r.update(price=price, ratio=ratio, normal=normal, state="watching")
    if ratio < a["k"]:
        if not r.get("armed"):
            r["below"] = r.get("below") or now
            if now - r["below"] >= REARM_S:
                r["armed"], r["below"] = True, None
        return None
    r["below"] = None
    if not r.get("armed", True):
        return None
    r["armed"] = False
    move = price / before - 1 if before > 0 else 0.0
    word = ("crashing" if move <= -0.02 else "falling" if move <= -0.005 else
            "squeezing up" if move >= 0.02 else "rising" if move >= 0.005 else "both ways")
    sz = cx["size"].get(cx["set"][a["id"]])
    nb = recent / sz if sz else 0
    bars = f" · {nb:.1f} × {fmt_d(sz)} bars in {a['win']} min".replace(".0 ×", " ×") if sz and nb < 10 else \
        f" · {nb:.0f} × {fmt_d(sz)} bars in {a['win']} min" if sz else ""
    text = (f"⚡ {market_name(m.key)} high volatility, {word}\nPrice {fmt_p(price)} ({move * 100:+.1f}% in {a['win']} min)\n"
            f"Trading {ratio:.0f}× faster than normal{bars}" + (f"\n{a['note']}" if a.get("note") else ""))
    return _fire(a, text, now)


def _fire(a: dict, text: str, now: float) -> dict:
    with _LOCK:
        a["count"] = int(a.get("count") or 0) + 1
        a["fired"] = int(now)
        if a["kind"] == "line" and a["repeat"] == "once":
            a["active"] = False
    return send(text, a["id"], a["market"])


# ---------------------------------------------------------------- the speed alert's past: how often would it have fired

def preview(m, lock, win: int, k: float, st_key: str = None) -> dict:
    """A speed alert's year: how many times it would have fired in the last PREVIEW_DAYS (and when), what normal is now,
    how fast the market trades right now, and the threshold in bars of the chart's size."""
    if win not in WINDOWS or not k > 0:
        raise ValueError("bad window or threshold")
    with lock:
        cd, sets = m.cd, m.sets
        if cd is None or not cd.n:
            raise ValueError("the chart is not loaded yet")
        n = cd.n
        newest = int(cd.ts[n - 1]) // MINUTE * MINUTE
        t0 = newest - (PREVIEW_DAYS + NORMAL_DAYS) * 1440 * MINUTE
        i0 = int(np.searchsorted(cd.ts[:n], t0))
        ts, d = cd.ts[i0:n].copy(), cd.d[i0:n].copy()
        sz = bar_size(_nearest_set(sets or {}, st_key), sets or {}) if st_key else None
    N = int((newest - t0) // MINUTE) + 1
    D = np.zeros(N)
    np.add.at(D, ((ts - t0) // MINUTE).astype(np.int64), d)
    cum = np.concatenate(([0.0], np.cumsum(D)))
    per_day = 1440 // win
    buckets = cum[win::win] - cum[:-win:win]                     # bucket j = minutes j*win .. (j+1)*win - 1
    first = NORMAL_DAYS * 1440                                   # the first minute with 30 days behind it
    ends = np.arange(max(first, win - 1), N)
    roll = cum[ends + 1] - cum[ends + 1 - win]
    day = ends // 1440
    norm = np.zeros(len(ends))
    for dd in np.unique(day):
        k1 = int(dd) * per_day
        b = buckets[max(0, k1 - NORMAL_DAYS * per_day):k1]
        norm[day == dd] = np.median(b) if len(b) else 0.0
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = np.where(norm > 0, roll / norm, 0.0)
    hits = ends[ratio >= k]
    starts = np.concatenate((hits[:1], hits[1:][np.diff(hits) > REARM_S // 60])) if len(hits) else hits
    when = [int((t0 + int(j) * MINUTE) // 1000) for j in starts]
    normal = float(np.median(buckets[-NORMAL_DAYS * per_day:])) if len(buckets) else 0.0
    return {"count": len(when), "when": when[-50:], "days": PREVIEW_DAYS, "normal": normal,
            "now": float(ratio[-1]) if len(ratio) else 0.0, "bars": (k * normal / sz) if sz else None, "size": sz}


# ---------------------------------------------------------------- formatting (as the page shows numbers)

def fmt_p(p) -> str:
    if p is None:
        return "?"
    if p < 0:
        return "-" + fmt_p(-p)
    if p >= 1000:
        return f"{p:,.0f}"
    if p >= 1:
        return f"{p:.1f}" if p >= 100 else f"{p:.2f}"
    if not p > 0:
        return str(p)
    return f"{p:.{min(20, 3 - math.floor(math.log10(p)))}f}"


def fmt_d(x) -> str:
    if x >= 1e9:
        return f"${x / 1e9:.0f}B" if x >= 1e10 else f"${x / 1e9:.1f}B"
    if x >= 1e6:
        return f"${x / 1e6:.0f}M" if x >= 1e7 else f"${x / 1e6:.1f}M"
    if x >= 1e4:
        return f"${x / 1e3:.0f}K"
    return f"${x / 1e3:.1f}K" if x >= 1e3 else f"${x:.0f}"


def set_label(key: str, size=None) -> str:
    if key.startswith("d:"):
        return f"{fmt_d(size or float(key[2:]))} bars"
    if key.startswith("a:"):
        return f"{key[2:]}/day bars"
    return f"{key[2:]} bars"
