"""
Hilega-Milega + 9/15 EMA -> Telegram alerts for XAU/USD DAILY (TradingView NY-17:00 candles)

BUY  : EMA3(RSI9) crosses ABOVE WMA21(RSI9) AND close > EMA9 AND close > EMA15
EXIT : EMA3(RSI9) crosses BELOW WMA21(RSI9) (only if a BUY is open)

Secrets needed: TWELVEDATA_KEY, TELEGRAM_TOKEN, TELEGRAM_CHAT_ID
"""

import os
import sys
import json
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import requests
from ny_bars import fetch_hourly, build_bars

SYMBOL = "XAU/USD"
BAR_HOURS = 24
BAR = timedelta(hours=BAR_HOURS)
RSI_LEN = 9
CANDLES = 500
STATE_FILE = "hm_state_1d_ny.json"
SEND_EXIT_ALERTS = True
MAX_AGE_MIN = 180   # ignore signals older than this

TD_KEY = os.getenv("TWELVEDATA_KEY", "")
TG_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
TG_CHAT = os.getenv("TELEGRAM_CHAT_ID", "")


def fetch_candles() -> pd.DataFrame:
    # TradingView-style candles: rebuilt from 1H data, anchored at 17:00 New York
    return build_bars(fetch_hourly(5000), BAR_HOURS)


def pine_rsi(s, n):
    d = s.diff()
    g = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    l = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + g / l)


def pine_wma(s, n):
    w = np.arange(1, n + 1)
    return s.rolling(n).apply(lambda x: np.dot(x, w) / w.sum(), raw=True)


def pine_ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def add_signals(df):
    rsi = pine_rsi(df["close"], RSI_LEN)
    wma21 = pine_wma(rsi, 21)
    ema3 = pine_ema(rsi, 3)
    ema9 = pine_ema(df["close"], 9)
    ema15 = pine_ema(df["close"], 15)
    up = (ema3 > wma21) & (ema3.shift(1) <= wma21.shift(1))
    dn = (ema3 < wma21) & (ema3.shift(1) >= wma21.shift(1))
    df["buy"] = up & (df["close"] > ema9) & (df["close"] > ema15)
    df["exit"] = dn
    return df


def send_telegram(text):
    r = requests.post(
        f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
        json={"chat_id": TG_CHAT, "text": text, "parse_mode": "HTML"},
        timeout=30,
    )
    if not r.ok:
        raise RuntimeError(f"Telegram error: {r.text}")


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE) as f:
            return json.load(f)
    return {"last_candle": None}


def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f)


def main():
    if "--test" in sys.argv:
        send_telegram("✅ Test alert: your XAUUSD DAILY Hilega-Milega bot is connected (GitHub).")
        print("Test message sent.")
        return

    df = add_signals(fetch_candles())
    last = df.iloc[-1]
    print(f"Last closed 1D candle {last['datetime'].isoformat()} | close {last['close']:.2f} | "
          f"buy={bool(last['buy'])} exit={bool(last['exit'])}")

    if "--check" in sys.argv:
        return

    # Replay the strategy over history to list every BUY/EXIT event in order
    in_pos = False
    events = []
    for i in range(len(df)):
        row = df.iloc[i]
        if row["buy"] and not in_pos:
            in_pos = True
            events.append(("BUY", row))
        elif row["exit"] and in_pos:
            in_pos = False
            events.append(("EXIT", row))

    state = load_state()
    last_done = pd.Timestamp(state["last_candle"]) if state["last_candle"] else None
    if "alerted" in state:
        alerted = set(state["alerted"])
    else:  # first run of this version: treat everything up to the last processed candle as already handled
        alerted = {f"{k}@{r['datetime'].isoformat()}" for k, r in events
                   if last_done is not None and r["datetime"] <= last_done}
    now = datetime.now(timezone.utc)
    sent = 0

    for kind, row in events:
        key = f"{kind}@{row['datetime'].isoformat()}"
        if key in alerted:
            continue  # this exact signal was already alerted
        closed_at = row["datetime"] + BAR
        if (now - closed_at).total_seconds() / 60 > MAX_AGE_MIN:
            continue  # too old
        when = closed_at.strftime("%d %b %H:%M UTC")
        if kind == "BUY":
            send_telegram(
                f"🟢 <b>BUY SIGNAL - XAUUSD 1D</b>\n"
                f"Price: <b>{row['close']:.2f}</b>\n"
                f"Candle closed: {when}\n"
                f"HM green crossed above red, price above EMA 9 & 15"
            )
            sent += 1
            alerted.add(key)
        elif SEND_EXIT_ALERTS:
            send_telegram(
                f"🔴 <b>SELL (EXIT) SIGNAL - XAUUSD 1D</b>\n"
                f"Price: <b>{row['close']:.2f}</b>\n"
                f"Candle closed: {when}\n"
                f"HM green crossed below red"
            )
            sent += 1
            alerted.add(key)

    print(f"Alerts sent this run: {sent}")
    state["alerted"] = sorted(alerted)[-40:]
    state["last_candle"] = last["datetime"].isoformat()
    save_state(state)


if __name__ == "__main__":
    main()
