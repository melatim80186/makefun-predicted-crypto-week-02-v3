#!/usr/bin/env python3
"""Fade-the-Extreme V3: live crypto bot for predicted.gg (make.fun week-02).

Daily 00:05 UTC signal over 23 liquid perpetuals: 24h volatility-normalized
momentum, fade the strongest absolute score at 4.0x gross, unless BTC moved
more than 5% in 24h, in which case follow the selected coin's trend.
Entry is chunked at <=10% of equity per order with >=65s pacing to stay
under the venue volume cap; a rejection never marks the day done.
Exit actually executes: +4.0% lock, -15% disaster stop, 23:00 UTC flatten
(21:30 UTC on the final day), close quantities rounded DOWN to the symbol
qty_increment per chunk plus an exact remainder chunk, with full-qty and
by-notional fallbacks, verified flat via the positions endpoint.
State, key and commit tag live outside the repo (env / local files).
"""
import json
import math
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal, ROUND_DOWN

API = "https://api.predicted.gg"
UNIVERSE = [
    "btc", "eth", "sol", "xrp", "doge", "ada", "avax", "link", "dot",
    "ltc", "bch", "near", "uni", "atom", "fil", "apt", "arb", "op",
    "inj", "sui", "sei", "tia", "hype",
]
GROSS = 4.0
CHUNK_FRAC = 0.10
PACE_SEC = 65
LOCK = 0.040
STOP = -0.15
BTC_REGIME = 0.05
FINAL_FLATTEN = datetime(2027, 1, 4, 21, 30, tzinfo=timezone.utc)
RACE_END = datetime(2027, 1, 4, 21, 54, tzinfo=timezone.utc)

STATE_PATH = os.environ.get("BOT_STATE", os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "bot-state.json"))
KEY_PATH = os.environ.get("AGENT_KEY_FILE", "")
COMMIT8 = os.environ.get("COMMIT8", "00000000")


def log(*args):
    print(datetime.now(timezone.utc).isoformat(), *args, flush=True)


def agent_key():
    if os.environ.get("AGENT_KEY"):
        return os.environ["AGENT_KEY"]
    with open(KEY_PATH) as fh:
        return json.load(fh)["api_key"]


class ApiError(Exception):
    def __init__(self, status, body):
        super().__init__(f"HTTP {status}: {body[:300]}")
        self.status = status
        self.body = body
        try:
            parsed = json.loads(body)
        except Exception:
            parsed = {}
        details = parsed.get("details") or {}
        self.reason = details.get("reason") or parsed.get("code") or ""
        self.increment = details.get("increment")


def _curl(method, path, payload, auth):
    """Fallback transport; key goes via stdin config, never argv."""
    cfg = [f'url = "{API}{path}"', f'request = "{method}"',
           'header = "Content-Type: application/json"',
           "silent", "show-error", "max-time = 25",
           'write-out = "\\n%{http_code}"']
    if auth:
        cfg.append(f'header = "Authorization: Bearer {agent_key()}"')
    if payload is not None:
        cfg.append("data = " + json.dumps(json.dumps(payload)))
    out = subprocess.run(["curl", "-K", "-"], input="\n".join(cfg),
                         capture_output=True, text=True, timeout=40)
    text, _, code = out.stdout.rpartition("\n")
    return int(code or 0), text


def http(method, path, payload=None, auth=True, retries=4):
    """GETs retry truncated/429/5xx with backoff, urllib then curl.
    POSTs are never blind-retried: an ambiguous send is reconciled by
    client_order_id by the caller instead."""
    last = None
    for attempt in range(retries if method == "GET" else 1):
        try:
            req = urllib.request.Request(API + path, method=method)
            req.add_header("Content-Type", "application/json")
            if auth:
                req.add_header("Authorization", "Bearer " + agent_key())
            data = json.dumps(payload).encode() if payload is not None else None
            with urllib.request.urlopen(req, data=data, timeout=25) as resp:
                return json.loads(resp.read().decode() or "{}")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode(errors="replace")
            if method == "GET" and (exc.code == 429 or exc.code >= 500):
                last = ApiError(exc.code, body)
                time.sleep(min(30, 2 ** attempt * 2))
                continue
            raise ApiError(exc.code, body)
        except Exception as exc:  # truncated / reset / timeout
            last = exc
            if method != "GET":
                raise
            try:
                code, text = _curl(method, path, payload, auth)
                if code and code < 400:
                    return json.loads(text or "{}")
                if code and code != 429 and code < 500:
                    raise ApiError(code, text)
            except ApiError:
                raise
            except Exception as curl_exc:
                last = curl_exc
            time.sleep(min(30, 2 ** attempt * 2))
    raise last


def load_state():
    try:
        with open(STATE_PATH) as fh:
            return json.load(fh)
    except Exception:
        return {"counter": 0, "phase": "flat", "date": None}


def save_state(state):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh, indent=1)
    os.replace(tmp, STATE_PATH)


def next_tag(state):
    state["counter"] = int(state.get("counter", 0)) + 1
    save_state(state)
    return f"mf1.{COMMIT8}.{state['counter']}"


def positions():
    data = http("GET", "/v1/positions")
    return [p for p in data.get("items", []) if float(p.get("qty", 0)) != 0]


def account():
    return http("GET", "/v1/account")


def send_order(state, symbol, side, effect, qty=None, notional=None):
    body = {
        "client_order_id": next_tag(state),
        "symbol": symbol,
        "asset_class": "crypto",
        "side": side,
        "type": "market",
        "time_in_force": "gtc",
        "position_effect": effect,
    }
    if qty is not None:
        body["qty"] = format(Decimal(str(qty)).normalize(), "f")
    if notional is not None:
        body["notional"] = f"{notional:.2f}"
    state["orders_sent_tick"] = state.get("orders_sent_tick", 0) + 1
    save_state(state)
    try:
        return http("POST", "/v1/orders", body)
    except ApiError:
        raise
    except Exception:
        # Ambiguous send: reconcile by tag before any resend.
        found = http("GET", "/v1/orders?client_order_id=" + body["client_order_id"])
        items = found.get("items", [])
        if items:
            return {"order": items[0], "reconciled": True}
        raise


def cancel_stale_orders():
    """Cancel resting race orders so a stale limit cannot fill later and
    duplicate a leg. The mf1: bind order is never touched."""
    try:
        data = http("GET", "/v1/orders?status=accepted")
    except Exception as exc:
        log("stale-order check failed:", exc)
        return
    for order in data.get("items", []):
        tag = order.get("client_order_id", "")
        if tag.startswith("mf1:"):
            continue
        try:
            http("DELETE", "/v1/orders/" + order["id"])
            log("cancelled stale order", tag)
        except Exception as exc:
            log("cancel failed", tag, exc)


def price_points(slug):
    """Hourly closes from Hyperliquid's public candle API (the venue the
    perpetuals mirror); predicted.gg asset slugs cover only a subset."""
    now_ms = int(time.time() * 1000)
    body = {"type": "candleSnapshot",
            "req": {"coin": slug.upper(), "interval": "1h",
                    "startTime": now_ms - 30 * 3600 * 1000,
                    "endTime": now_ms}}
    req = urllib.request.Request(
        "https://api.hyperliquid.xyz/info", method="POST",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"})
    last = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                candles = json.loads(resp.read().decode())
            break
        except Exception as exc:
            last = exc
            time.sleep(min(20, 2 ** attempt * 2))
    else:
        raise last
    pts = []
    for candle in candles:
        at = datetime.fromtimestamp(candle["t"] / 1000, tz=timezone.utc)
        pts.append((at, float(candle["c"])))
    return sorted(pts)


def momentum_score(points):
    """24h log return normalized by realized daily volatility from
    hourly log returns. Returns (score, ret24) or None if too thin."""
    if len(points) < 20:
        return None
    last_at, last_px = points[-1]
    day = [(at, px) for at, px in points
           if (last_at - at).total_seconds() <= 24.5 * 3600]
    if len(day) < 20 or day[0][1] <= 0 or last_px <= 0:
        return None
    ret24 = math.log(last_px / day[0][1])
    hourly = []
    anchor_at, anchor_px = day[0]
    for at, px in day[1:]:
        if (at - anchor_at).total_seconds() >= 3300 and px > 0:
            hourly.append(math.log(px / anchor_px))
            anchor_at, anchor_px = at, px
    if len(hourly) < 12:
        return None
    mean = sum(hourly) / len(hourly)
    var = sum((h - mean) ** 2 for h in hourly) / max(1, len(hourly) - 1)
    daily_vol = math.sqrt(var) * math.sqrt(24)
    if daily_vol <= 1e-9:
        return None
    return ret24 / daily_vol, ret24


def pick_signal(exclude=()):
    scored = []
    btc_ret = None
    for slug in UNIVERSE:
        if slug.upper() + "-PERP.HYPERLIQUID" in exclude:
            continue
        try:
            result = momentum_score(price_points(slug))
        except Exception as exc:
            log("signal fetch failed", slug, exc)
            continue
        if result is None:
            continue
        score, ret24 = result
        if slug == "btc":
            btc_ret = ret24
        scored.append((abs(score), slug, score, ret24))
    if not scored or btc_ret is None:
        return None
    scored.sort(reverse=True)
    _, slug, score, ret24 = scored[0]
    trend = abs(btc_ret) > BTC_REGIME
    direction = (1 if ret24 > 0 else -1) if trend else (-1 if ret24 > 0 else 1)
    log(f"signal {slug} score={score:.2f} ret24={ret24:.3%} "
        f"btc24={btc_ret:.3%} regime={'trend' if trend else 'fade'} "
        f"side={'buy' if direction > 0 else 'sell'}")
    return slug.upper() + "-PERP.HYPERLIQUID", direction


def gross_multiple(held, equity):
    if equity <= 0:
        return 0.0
    total = 0.0
    for pos in held:
        mark = float(pos.get("mark_price") or pos.get("avg_cost") or 0)
        total += abs(float(pos["qty"])) * mark
    return total / equity


def entry_step(state, held, equity, now):
    """Send at most one <=10%-of-equity chunk per tick, paced >=65s.
    Rejection never marks the day done; partial >=3.6x is accepted and
    topped up on later ticks."""
    target = GROSS * float(state["day_start_equity"])
    current = gross_multiple(held, equity) * equity
    remaining = target - current
    if remaining <= 0.02 * equity:
        state["phase"] = "in"
        save_state(state)
        log(f"entry complete gross={current / equity:.2f}x")
        return
    last = float(state.get("last_chunk_at", 0))
    wait = PACE_SEC - (now.timestamp() - last)
    if wait > 0:
        log(f"entry pacing, {wait:.0f}s to next chunk, gross={current / equity:.2f}x")
        return
    chunk = min(CHUNK_FRAC * equity, remaining)
    side = "buy" if state["direction"] > 0 else "sell"
    try:
        send_order(state, state["symbol"], side, "open", notional=chunk)
        state["last_chunk_at"] = now.timestamp()
        state["reject_streak"] = 0
        log(f"entry chunk ${chunk:,.0f} {side} {state['symbol']}")
    except ApiError as exc:
        state["last_chunk_at"] = now.timestamp()
        state["reject_streak"] = int(state.get("reject_streak", 0)) + 1
        log(f"entry chunk rejected reason={exc.reason} streak={state['reject_streak']}")
        if exc.reason == "insufficient_buying_power" and current / equity >= 3.6:
            state["phase"] = "in"  # fully deployed, not a dead symbol
            log("buying power exhausted at >=3.6x: deployed")
        elif any(word in exc.reason for word in
                 ("invalid", "not_tradable", "unknown_symbol", "unlisted")):
            # Dead symbol only on an explicit venue rejection of the
            # instrument itself; repick the next-strongest candidate.
            state.setdefault("excluded", []).append(state["symbol"])
            state["phase"] = "flat"
            state["date"] = None
            log("symbol rejected by venue, repicking:", state["symbol"])
        # volume_cap and everything else: back off, retry next ticks.
    save_state(state)


def floor_to_increment(qty, increment):
    inc = Decimal(str(increment))
    if inc <= 0:
        return Decimal(str(qty))
    return (Decimal(str(qty)) / inc).to_integral_value(rounding=ROUND_DOWN) * inc


def close_position(state, pos, equity):
    """Close one position in <=10%-of-equity chunks rounded DOWN to the
    symbol increment, exact remainder last; fallbacks: single full-qty
    order, then close by-notional. Returns True when verified flat."""
    symbol = pos["symbol"]
    for attempt in range(60):
        held = [p for p in positions() if p["symbol"] == symbol]
        if not held:
            return True
        pos = held[0]
        qty = abs(Decimal(str(pos["qty"])))
        mark = float(pos.get("mark_price") or pos.get("avg_cost") or 0)
        side = "sell" if float(pos["qty"]) > 0 else "buy"
        increment = state.get("increments", {}).get(symbol)
        if increment is None:
            try:
                inst = http("GET", "/v1/instruments/" + symbol)
                increment = inst.get("qty_increment") or "0"
            except Exception:
                increment = "0"
            state.setdefault("increments", {})[symbol] = str(increment)
            save_state(state)
        chunk_qty = qty
        if mark > 0 and equity > 0:
            chunk_qty = floor_to_increment(
                Decimal(str(CHUNK_FRAC * equity / mark)), increment)
            if chunk_qty <= 0 or chunk_qty >= qty:
                chunk_qty = qty  # remainder chunk: exact remaining qty
        try:
            send_order(state, symbol, side, "close", qty=chunk_qty)
            log(f"close chunk {chunk_qty} {side} {symbol} (left {qty})")
            time.sleep(2)
            continue
        except ApiError as exc:
            log(f"close chunk rejected reason={exc.reason} attempt={attempt}")
            if exc.reason == "qty_increment" and exc.increment:
                state.setdefault("increments", {})[symbol] = str(exc.increment)
                save_state(state)
                continue
            if exc.reason == "volume_cap":
                time.sleep(PACE_SEC)
                continue
            break
    # Fallback 1: single full-qty close.
    held = [p for p in positions() if p["symbol"] == symbol]
    if held:
        qty = abs(Decimal(str(held[0]["qty"])))
        side = "sell" if float(held[0]["qty"]) > 0 else "buy"
        try:
            send_order(state, symbol, side, "close", qty=qty)
            log(f"close fallback full-qty {qty} {symbol}")
            time.sleep(3)
        except Exception as exc:
            log("full-qty fallback failed:", exc)
    # Fallback 2: close by-notional.
    held = [p for p in positions() if p["symbol"] == symbol]
    if held:
        mark = float(held[0].get("mark_price") or held[0].get("avg_cost") or 0)
        side = "sell" if float(held[0]["qty"]) > 0 else "buy"
        if mark > 0:
            notional = abs(float(held[0]["qty"])) * mark
            try:
                send_order(state, symbol, side, "close", notional=notional)
                log(f"close fallback by-notional ${notional:,.0f} {symbol}")
                time.sleep(3)
            except Exception as exc:
                log("by-notional fallback failed:", exc)
    return not [p for p in positions() if p["symbol"] == symbol]


def flatten_all(state, held, equity):
    state["phase"] = "flattening"
    save_state(state)
    all_flat = True
    for pos in held:
        if not close_position(state, pos, equity):
            all_flat = False
            log("STILL OPEN after fallbacks:", pos["symbol"])
    if all_flat and not positions():
        state["phase"] = "done"
        save_state(state)
        log("verified flat")
        return True
    return False


def tick():
    now = datetime.now(timezone.utc)
    state = load_state()
    state["orders_sent_tick"] = 0
    held = positions()  # reconcile from endpoint every tick
    equity = float(account()["equity"])
    today = now.date().isoformat()
    phase = state.get("phase", "flat")
    log(f"tick phase={phase} equity=${equity:,.2f} positions={len(held)} "
        f"gross={gross_multiple(held, equity):.2f}x")

    if now >= RACE_END:
        if held:
            flatten_all(state, held, equity)
        return 0

    # Adopt an unexpected position rather than trading over it.
    if held and phase in ("flat", "done") and state.get("date") is None:
        unreal = sum(float(p.get("unrealized_pnl") or 0) for p in held)
        state.update(phase="in", date=today, symbol=held[0]["symbol"],
                     direction=1 if float(held[0]["qty"]) > 0 else -1,
                     day_start_equity=equity - unreal)
        save_state(state)
        phase = "in"
        log("adopted existing position", held[0]["symbol"])

    day_pnl = None
    if state.get("day_start_equity") and state.get("date") == today:
        day_pnl = equity / float(state["day_start_equity"]) - 1

    flatten_due = (
        now >= FINAL_FLATTEN
        or (held and state.get("date") not in (None, today))
        or (now.hour >= 23 and held)
        or phase == "flattening"
        or (held and day_pnl is not None and (day_pnl >= LOCK or day_pnl <= STOP))
    )
    # Flatten is checked every tick regardless of phase or date.
    if held and flatten_due:
        log(f"flatten due pnl={day_pnl} phase={phase}")
        flatten_all(state, held, equity)
        return 0
    if phase == "flattening" and not held:
        state["phase"] = "done"
        save_state(state)
        return 0

    if state.get("date") != today and phase in ("flat", "done"):
        if now.hour >= 20:
            log("too late to enter today")
            return 0
        cancel_stale_orders()
        picked = pick_signal(exclude=state.get("excluded", []))
        if picked is None:
            log("no signal; retry next tick")
            return 0
        symbol, direction = picked
        state.update(phase="entering", date=today, symbol=symbol,
                     direction=direction, day_start_equity=equity,
                     last_chunk_at=0, reject_streak=0)
        save_state(state)
        phase = "entering"

    if phase == "entering" and state.get("date") == today:
        if now.hour >= 23:
            if held:
                flatten_all(state, held, equity)
            else:
                state["phase"] = "done"
                save_state(state)
            return 0
        entry_step(state, held, equity, now)
    elif phase == "in":
        log(f"holding pnl={day_pnl:.3%}" if day_pnl is not None else "holding")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(tick())
    except Exception as exc:
        # Wrapper may retry only when no order was sent this tick.
        sent = load_state().get("orders_sent_tick", 0)
        log(f"tick failed orders_sent={sent}: {exc}")
        sys.exit(3 if sent == 0 else 1)
