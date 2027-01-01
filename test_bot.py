#!/usr/bin/env python3
"""Offline tests: scoring sign, increment flooring, chunk math, gross."""
import math
import os
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("COMMIT8", "test1234")
import bot  # noqa: E402


def series(drift_per_hour, wiggle=0.002, hours=25):
    start = datetime(2027, 1, 2, tzinfo=timezone.utc)
    pts, px = [], 100.0
    for step in range(hours + 1):
        pts.append((start + timedelta(hours=step), px))
        px *= math.exp(drift_per_hour + wiggle * math.sin(step))
    return pts


def test_momentum_sign():
    up = bot.momentum_score(series(0.01))
    down = bot.momentum_score(series(-0.01))
    assert up and up[0] > 0 and up[1] > 0, up
    assert down and down[0] < 0 and down[1] < 0, down
    assert bot.momentum_score(series(0.01, hours=2)) is None


def test_floor_to_increment():
    assert bot.floor_to_increment("3.27", "0.01") == Decimal("3.27")
    assert bot.floor_to_increment("3.279", "0.01") == Decimal("3.27")
    assert bot.floor_to_increment("0.004", "0.01") == Decimal("0.00")
    assert bot.floor_to_increment("17.9", "1") == Decimal("17")
    assert bot.floor_to_increment("2.5", "0") == Decimal("2.5")


def test_close_chunk_math():
    # 4x on $100k, mark $50 -> 8000 units; 10% chunk = 200 units,
    # floored to a 0.01 increment stays exact, remainder is exact.
    equity, mark, qty = 100_000.0, 50.0, Decimal("8000")
    chunk = bot.floor_to_increment(
        Decimal(str(bot.CHUNK_FRAC * equity / mark)), "0.01")
    assert chunk == Decimal("200")
    assert qty / chunk == 40


def test_gross_multiple():
    held = [{"qty": "-8000", "mark_price": "50"}]
    assert abs(bot.gross_multiple(held, 100_000) - 4.0) < 1e-9
    assert bot.gross_multiple([], 100_000) == 0.0
    assert bot.gross_multiple(held, 0) == 0.0


def test_universe_and_constants():
    assert len(bot.UNIVERSE) == 23 and len(set(bot.UNIVERSE)) == 23
    assert bot.GROSS == 4.0 and bot.CHUNK_FRAC == 0.10
    assert bot.PACE_SEC >= 65 and bot.LOCK == 0.04 and bot.STOP == -0.15
    assert bot.FINAL_FLATTEN < bot.RACE_END


if __name__ == "__main__":
    test_momentum_sign()
    test_floor_to_increment()
    test_close_chunk_math()
    test_gross_multiple()
    test_universe_and_constants()
    print("all tests passed")
