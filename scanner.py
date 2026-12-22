"""TradingLab cloud scanner: runs on GitHub Actions every ~10 minutes, even when your laptop is off.
Same maths as the TradingView panel's short-term signal: live 1-minute prices → volatility range + momentum →
STRONG BUY/SELL only when momentum is firm AND the likely move beats fees. Sends phone alerts via ntfy.
It only READS public prices. It has no broker access and never trades. Standard library only."""
import json
import math
import os
import time
import urllib.request

CFG = json.load(open("config.json"))
STATE_FILE = "state.json"
Z70 = 1.036
TOPIC = os.environ.get("NTFY_TOPIC", "").strip()


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "TradingLab-cloud/1.0"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())


# ---------------------------------------------------------------- prices (1-minute candles, oldest first)
def crypto_candles(base):
    try:   # Coinbase (works from GitHub's US servers; Binance does not)
        k = get(f"https://api.exchange.coinbase.com/products/{base}-USD/candles?granularity=60")
        if k:
            return "Coinbase", [{"t": r[0] * 1000, "l": r[1], "h": r[2], "o": r[3], "c": r[4], "v": r[5]} for r in reversed(k)]
    except Exception:
        pass
    try:   # Kraken fallback
        pair = "XBT" if base == "BTC" else base
        j = get(f"https://api.kraken.com/0/public/OHLC?pair={pair}USD&interval=1")
        rows = next(v for k2, v in j["result"].items() if k2 != "last")
        return "Kraken", [{"t": int(r[0]) * 1000, "o": float(r[1]), "h": float(r[2]), "l": float(r[3]), "c": float(r[4]), "v": float(r[6])} for r in rows[-400:]]
    except Exception:
        return None, []


def stock_candles(sym):
    try:
        j = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval=1m&range=1d")
        res = j["chart"]["result"][0]; q = res["indicators"]["quote"][0]
        out = [{"t": ts * 1000, "o": q["open"][i], "h": q["high"][i], "l": q["low"][i], "c": q["close"][i], "v": q["volume"][i] or 0}
               for i, ts in enumerate(res["timestamp"]) if q["close"][i] is not None and q["high"][i] is not None]
        return "Yahoo", out
    except Exception:
        return None, []


# ---------------------------------------------------------------- analysis (same as the panel)
def mean(a): return sum(a) / max(len(a), 1)


def ema(a, n):
    k, e = 2 / (n + 1), a[0]
    for x in a: e = x * k + e * (1 - k)
    return e


def median(a):
    s = sorted(a); return s[len(s) // 2] if s else 0


def analyse(cs, h, fee_pct):
    cs = cs[-400:]
    c = [x["c"] for x in cs]; n = len(c); P = c[-1]
    r = [math.log(c[i] / c[i - 1]) for i in range(1, n)]
    v = r[0] ** 2
    for x in r: v = 0.94 * v + 0.06 * x * x
    roll = mean([x * x for x in r[-60:]])
    s1 = math.sqrt(0.5 * v + 0.5 * roll) or 1e-6
    lb = max(10, min(30, h))
    z = math.log(P / c[n - 1 - lb]) / (s1 * math.sqrt(lb))
    ema_side = 1 if ema(c[-60:], 9) > ema(c[-60:], 21) else -1
    last60 = cs[-60:]; vol60 = sum(x["v"] for x in last60)
    vwap = sum((x["h"] + x["l"] + x["c"]) / 3 * x["v"] for x in last60) / vol60 if vol60 > 0 else None
    vwap_side = (1 if P > vwap else -1) if vwap else 0
    score = max(-2, min(2, z)) + ema_side + vwap_side
    half = math.exp(Z70 * s1 * math.sqrt(h)) - 1
    tgt, cost = 0.6 * half, 2 * fee_pct / 100
    strong = abs(score) >= 3 and tgt >= 1.5 * cost
    d = (1 if score > 0 else -1) if strong else 0
    rv15 = math.sqrt(mean([x * x for x in r[-15:]]))
    wins = [math.sqrt(mean([x * x for x in r[i - 15:i]])) for i in range(max(15, len(r) - 360), len(r) - 14, 15)]
    hot = median(wins) and rv15 / median(wins) > 1.8
    return {"price": P, "t": cs[-1]["t"], "score": score, "dir": d, "tgt": tgt, "strength": min(1, abs(score) / 4),
            "target": P * (1 + d * tgt), "stop": P * (1 - d * tgt), "hot": bool(hot),
            "stale": time.time() * 1000 - cs[-1]["t"] > 10 * 60 * 1000}


# ---------------------------------------------------------------- track record + alerts
def send(title, message, priority, tags, click):
    if not TOPIC:
        print("  (no NTFY_TOPIC secret set; would send:)", title); return
    app = "https://www.tradingview.com/chart/"   # TradingView's app opens for chart links without a symbol
    body = json.dumps({"topic": TOPIC, "title": title, "message": message, "priority": priority, "tags": tags, "click": click,
                       "actions": [{"action": "view", "label": "📈 Open this chart", "url": click},
                                   {"action": "view", "label": "📱 TradingView app", "url": app}]}).encode()
    req = urllib.request.Request("https://ntfy.sh", data=body, headers={"Content-Type": "application/json"}, method="POST")
    urllib.request.urlopen(req, timeout=15).read()
    print("  📱", title)


def fmt(p):
    return f"{p:,.0f}" if p >= 1000 else f"{p:,.2f}" if p >= 1 else f"{p:.6f}"


def main():
    st = json.load(open(STATE_FILE)) if os.path.exists(STATE_FILE) else {}
    st.setdefault("forecasts", []); st.setdefault("last_alert", {})
    fee = CFG["fee_pct_per_side"]
    markets = [("crypto", b) for b in CFG["crypto"]] + [("stock", s) for s in CFG["stocks"]]
    candidates, now = [], time.time() * 1000
    for kind, sym in markets:
        src, cs = crypto_candles(sym) if kind == "crypto" else stock_candles(sym)
        if len(cs) < 80:
            continue
        key = f"{kind}:{sym}"
        # score earlier forecasts for this market
        for f in st["forecasts"]:
            if f["key"] == key and "pnl" not in f:
                due = f["t0"] + f["h"] * 60000
                after = next((x for x in cs if x["t"] >= due), None)
                # 2026-12-17 fix: only score with a price from (about) the right time. After a long gap between runs the
                # first candle can be hours late; that would score a 15-min call with a much later price.
                if after and after["t"] - due <= max(5, f["h"] * 0.25) * 60000:
                    f["pnl"] = f["dir"] * (after["c"] / f["p0"] - 1) - 2 * fee / 100
                elif after or (cs and cs[0]["t"] > due):
                    f["pnl"], f["expired"] = None, True         # missed: not scored, not counted
        for h in CFG["horizons_min"]:
            a = analyse(cs, h, fee)
            if a["stale"] or not a["dir"]:
                continue
            st["forecasts"].append({"key": key, "h": h, "t0": a["t"], "p0": a["price"], "dir": a["dir"]})
            candidates.append((a["strength"], kind, sym, h, a))
    st["forecasts"] = [f for f in st["forecasts"] if now - f["t0"] < 30 * 86400000][-5000:]

    def record(h):
        done = [f for f in st["forecasts"] if f["h"] == h and f.get("pnl") is not None]
        if len(done) < 10:
            return f"Track record ({h}m): building ({len(done)} scored so far)."
        w = sum(f["pnl"] > 0 for f in done) / len(done); avg = mean([f["pnl"] for f in done])
        warn = " ⚠️ losing after fees: don't trade these for real." if avg < 0 and len(done) >= 30 else ""
        return f"Track record ({h}m): won {w:.0%} of {len(done)}, avg {avg * 100:+.2f}% after fees.{warn}"

    # one alert per market per run: keep its strongest timeframe, mention the others that agree
    best = {}
    for c in sorted(candidates, key=lambda x: (-x[0], x[3])):
        k = (c[1], c[2])
        if k not in best:
            best[k] = (c, [])
        elif c[4]["dir"] == best[k][0][4]["dir"]:
            best[k][1].append(c[3])
    sent = 0
    # LIMITS (his request 2026-12-04: fewer buy/sell pings): only 30/60-min signals, 1 per run, the same market at
    # most once per cooldown (any timeframe/direction), a daily cap, and nothing overnight (UK time).
    day = time.strftime("%Y-%m-%d", time.gmtime())
    if st.get("day") != day:
        st["day"], st["sent_today"] = day, 0
    try:
        from zoneinfo import ZoneInfo
        uk_hour = __import__("datetime").datetime.now(ZoneInfo("Europe/London")).hour
    except Exception:
        uk_hour = time.gmtime().tm_hour
    q0, q1 = CFG.get("quiet_hours_uk", [23, 7])
    quiet = uk_hour >= q0 or uk_hour < q1
    alert_h = set(CFG.get("alert_horizons_min", CFG["horizons_min"]))
    best = {k: v for k, v in best.items() if v[0][3] in alert_h}
    for (strength, kind, sym, h, a), also in sorted(best.values(), key=lambda x: -x[0][0]):
        if quiet or sent >= CFG["max_alerts_per_run"] or st["sent_today"] >= CFG.get("max_alerts_per_day", 99):
            break
        k = f"{kind}:{sym}:{h}"
        mk = f"{kind}:{sym}"
        last = st["last_alert"].get(mk)
        if last and now - last["t"] < CFG["cooldown_min"] * 60000:
            continue
        side = "BUY" if a["dir"] > 0 else "SELL"
        label = f"{sym}/USD" if kind == "crypto" else sym
        name = CFG.get("names", {}).get(sym, sym)
        tv = f"COINBASE:{sym}USD" if kind == "crypto" else sym
        click = f"https://www.tradingview.com/chart/?symbol={tv}"
        msg = (f"Now {fmt(a['price'])} → take profit {fmt(a['target'])} · stop {fmt(a['stop'])} "
               f"({a['tgt'] * 100:.2f}% each way). Exit after {h} min anyway.\n"
               f"Strength {a['strength']:.0%}." + (f" Also agrees on {', '.join(str(x) + 'm' for x in sorted(also))}." if also else "") +
               (" Volatile right now." if a["hot"] else "") + "\n" + record(h) +
               ("\nSELL = sell if you hold it." if side == "SELL" else "") +
               f"\nTradingView symbol: {tv}. Tap to open this chart.\nExperimental short-term signal, not advice.")
        try:
            send(f"⚡ {side} {name} ({label}) now · next {h} min", msg, 4, ["zap", "chart_with_upwards_trend" if side == "BUY" else "chart_with_downwards_trend"], click)
            st["last_alert"][k] = st["last_alert"][mk] = {"t": now, "dir": a["dir"]}; sent += 1; st["sent_today"] += 1
        except Exception as e:
            print("  ! ntfy failed:", e)
    st["last_run"] = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
    json.dump(st, open(STATE_FILE, "w"), separators=(",", ":"))
    print(f"Scanned {len(markets)} markets · {len(candidates)} strong signals · {sent} alerts sent")


if __name__ == "__main__":
    main()
