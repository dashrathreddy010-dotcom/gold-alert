"""
Build TradingView-style FX candles (4H, 1D) from hourly data.

TradingView/OANDA forex & gold candles are anchored at 17:00 New York time:
  * a trading day runs 17:00 NY -> 17:00 NY, Monday..Friday
  * 4H candles start at 17:00, 21:00, 01:00, 05:00, 09:00, 13:00 NY
In UTC that is 22:00/02:00/06:00/10:00/14:00/18:00 in winter (EST) and one hour earlier in summer (EDT).
Twelve Data's own 4H/1D candles are UTC-aligned, so we rebuild them from 1H data instead.
"""
import os
from datetime import datetime, timezone

import pandas as pd
import requests

NY = "America/New_York"


def fetch_hourly(rows):
    r = requests.get(
        "https://api.twelvedata.com/time_series",
        params={"symbol": "XAU/USD", "interval": "1h", "outputsize": rows,
                "timezone": "UTC", "apikey": os.getenv("TWELVEDATA_KEY", "")},
        timeout=90,
    )
    data = r.json()
    if "values" not in data:
        raise RuntimeError(f"Data error: {data}")
    df = pd.DataFrame(data["values"])
    df["datetime"] = pd.to_datetime(df["datetime"], utc=True)
    df["close"] = df["close"].astype(float)
    return df.sort_values("datetime").reset_index(drop=True)[["datetime", "close"]]


def build_bars(h, hours, now=None):
    """Aggregate hourly rows into `hours`-hour bars anchored at 17:00 NY. Returns CLOSED bars only."""
    now = now or datetime.now(timezone.utc)
    ny = h["datetime"].dt.tz_convert(NY)
    off = pd.to_timedelta(ny.map(lambda t: t.utcoffset()))              # e.g. -5h (EST) / -4h (EDT)
    shifted = h["datetime"].dt.tz_localize(None) + off + pd.Timedelta(hours=7)   # 17:00 NY -> 00:00
    keep = shifted.dt.dayofweek < 5                                      # drop Fri 17:00 NY -> Sun 17:00 NY
    g = pd.DataFrame({"key": shifted.dt.floor(f"{hours}h"), "off": off, "close": h["close"],
                      "hour": h["datetime"]})[keep]
    bars = g.groupby("key", sort=True).agg(off_first=("off", "first"), close=("close", "last"),
                                           last_hour=("hour", "last")).reset_index()
    bars["datetime"] = (bars["key"] - pd.Timedelta(hours=7) - bars["off_first"]).dt.tz_localize("UTC")
    end = bars["datetime"] + pd.Timedelta(hours=hours)
    now_ts = pd.Timestamp(now)
    # complete = its last hourly candle (end-1h) is already published; if the market was shut for that
    # hour (daily break / holiday), accept the bar one hour after its end instead
    complete = (end <= now_ts) & ((bars["last_hour"] + pd.Timedelta(hours=1) >= end) | (now_ts >= end + pd.Timedelta(hours=1)))
    bars = bars[complete]
    return bars[["datetime", "close"]].reset_index(drop=True)
