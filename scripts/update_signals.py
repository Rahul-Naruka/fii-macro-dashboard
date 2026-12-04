import os
import json
import datetime
import urllib.request
import csv
import io

DATA_FILE = "data/macro_history.json"
LIVE_SIGNAL_FILE = "data/latest_signal.json"


def fetch_yahoo_close(symbol_encoded, yf_symbol=None):
    """Fetch latest daily close from Yahoo Finance via yfinance or direct HTTP chart API."""
    if yf_symbol:
        try:
            import yfinance as yf
            hist = yf.Ticker(yf_symbol).history(period="5d")
            if not hist.empty:
                val = float(hist["Close"].dropna().iloc[-1])
                return round(val, 2)
        except Exception as e:
            print(f"yfinance fallback for {yf_symbol}: {e}")

    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol_encoded}?interval=1d&range=5d"
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=12) as response:
            data = json.loads(response.read().decode())
            closes = data["chart"]["result"][0]["indicators"]["quote"][0]["close"]
            valid_closes = [c for c in closes if c is not None]
            if valid_closes:
                return round(float(valid_closes[-1]), 2)
    except Exception as e:
        print(f"Direct Yahoo API failed for {symbol_encoded}: {e}")
    return None


def fetch_us_yoy_cpi(fallback=3.7):
    """Fetch latest US YoY Headline CPI (%) from FRED public CSV (CPIAUCSL)."""
    url = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=CPIAUCSL"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=12) as response:
            text = response.read().decode("utf-8")
            reader = csv.reader(io.StringIO(text))
            next(reader, None)
            rows = []
            for row in reader:
                if len(row) >= 2 and row[1] not in ("", "."):
                    try:
                        rows.append((row[0], float(row[1])))
                    except ValueError:
                        continue
            if len(rows) >= 13:
                latest_val = rows[-1][1]
                prev_year_val = rows[-13][1]
                if prev_year_val > 0:
                    yoy = ((latest_val - prev_year_val) / prev_year_val) * 100.0
                    return round(yoy, 1)
    except Exception as e:
        print(f"FRED CPI fetch fallback: {e}")
    return fallback


def fetch_nifty_valuation(nifty_close, fallback_pe=20.2, fallback_eps_growth=9.1):
    """Fetch Nifty 50 Forward P/E & EPS Growth dynamically."""
    fwd_pe = None
    eps_growth = None

    try:
        import yfinance as yf
        info = yf.Ticker("NIFTYBEES.NS").info or {}
        if info.get("forwardPE"):
            fwd_pe = round(float(info["forwardPE"]), 1)
        elif info.get("trailingPE"):
            fwd_pe = round(float(info["trailingPE"]) / (1 + fallback_eps_growth / 100.0), 1)
        if info.get("earningsGrowth"):
            eps_growth = round(float(info["earningsGrowth"]) * 100.0, 1)
    except Exception as e:
        print(f"Nifty valuation yfinance fallback: {e}")

    if fwd_pe is None:
        fwd_pe = round(nifty_close / 1210.4, 1) if (nifty_close and nifty_close > 0) else fallback_pe

    if eps_growth is None:
        eps_growth = fallback_eps_growth

    return fwd_pe, eps_growth


def load_previous_metrics():
    for path in [LIVE_SIGNAL_FILE, os.path.join("docs", LIVE_SIGNAL_FILE)]:
        if os.path.exists(path):
            try:
                with open(path, "r") as f:
                    return json.load(f).get("metrics", {})
            except Exception:
                pass
    return {}


def fetch_macro_and_valuation_metrics():
    prev = load_previous_metrics()

    us10y = fetch_yahoo_close("%5ETNX", "^TNX") or prev.get("us10y", 4.28)
    dxy = fetch_yahoo_close("DX-Y.NYB", "DX-Y.NYB") or prev.get("dxy", 102.40)
    brent = fetch_yahoo_close("BZ%3DF", "BZ=F") or prev.get("brent", 81.20)
    usdinr = fetch_yahoo_close("INR%3DX", "INR=X") or prev.get("usdinr", 88.65)
    nifty_close = fetch_yahoo_close("%5ENSEI", "^NSEI") or prev.get("nifty", 24450.0)

    us_cpi_yoy = fetch_us_yoy_cpi(fallback=prev.get("us_cpi_yoy", 3.7))
    nifty_fwd_pe, nifty_eps_growth = fetch_nifty_valuation(
        nifty_close,
        fallback_pe=prev.get("nifty_fwd_pe", 20.2),
        fallback_eps_growth=prev.get("nifty_eps_growth", 9.1),
    )

    now_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    return {
        "us10y": round(float(us10y), 2),
        "dxy": round(float(dxy), 2),
        "brent": round(float(brent), 2),
        "usdinr": round(float(usdinr), 2),
        "nifty": round(float(nifty_close), 2),
        "nifty_fwd_pe": round(float(nifty_fwd_pe), 1),
        "nifty_eps_growth": round(float(nifty_eps_growth), 1),
        "us_cpi_yoy": round(float(us_cpi_yoy), 1),
        "timestamp": now_utc
    }


def calculate_signal(metrics):
    scores = []
    breakdown = {}

    # 1. US 10Y Yield
    y = metrics["us10y"]
    if y < 3.50:
        scores.append(1)
        breakdown["us10y"] = {"status": "Green", "value": y, "label": "US 10Y Yield", "assessment": "Dovish (<3.50%)"}
    elif 3.50 <= y <= 4.25:
        scores.append(0)
        breakdown["us10y"] = {"status": "Yellow", "value": y, "label": "US 10Y Yield", "assessment": "Balanced (3.50%-4.25%)"}
    else:
        scores.append(-1)
        breakdown["us10y"] = {"status": "Red", "value": y, "label": "US 10Y Yield", "assessment": "Elevated Yield Drag (>4.25%)"}

    # 2. US YoY CPI
    cpi = metrics["us_cpi_yoy"]
    if cpi < 2.5:
        scores.append(1)
        breakdown["us_cpi_yoy"] = {"status": "Green", "value": cpi, "label": "US YoY CPI", "assessment": "Disinflationary (<2.5% Fed Pivot)"}
    elif 2.5 <= cpi < 3.5:
        scores.append(0)
        breakdown["us_cpi_yoy"] = {"status": "Yellow", "value": cpi, "label": "US YoY CPI", "assessment": "Sticky (2.5%-3.4%)"}
    else:
        scores.append(-1)
        breakdown["us_cpi_yoy"] = {"status": "Red", "value": cpi, "label": "US YoY CPI", "assessment": "Elevated Inflation (>=3.5%, Hawkish Fed)"}

    # 3. Dollar Index (DXY)
    d = metrics["dxy"]
    if d < 95.0:
        scores.append(1)
        breakdown["dxy"] = {"status": "Green", "value": d, "label": "US Dollar Index (DXY)", "assessment": "Soft USD (<95, Inflow Tailwind)"}
    elif 95.0 <= d <= 101.5:
        scores.append(0)
        breakdown["dxy"] = {"status": "Yellow", "value": d, "label": "US Dollar Index (DXY)", "assessment": "Rangebound (95-101.5)"}
    else:
        scores.append(-1)
        breakdown["dxy"] = {"status": "Red", "value": d, "label": "US Dollar Index (DXY)", "assessment": "Strong USD (>101.5, Capital Flight Headwind)"}

    # 4. Brent Crude
    b = metrics["brent"]
    if b < 75.0:
        scores.append(1)
        breakdown["brent"] = {"status": "Green", "value": b, "label": "Brent Crude ($/bbl)", "assessment": "Low Import Bill (<$75)"}
    elif 75.0 <= b <= 85.0:
        scores.append(0)
        breakdown["brent"] = {"status": "Yellow", "value": b, "label": "Brent Crude ($/bbl)", "assessment": "Moderate ($75-$85)"}
    else:
        scores.append(-1)
        breakdown["brent"] = {"status": "Red", "value": b, "label": "Brent Crude ($/bbl)", "assessment": "Inflation Drag (>$85)"}

    # 5. USD/INR
    fx = metrics["usdinr"]
    if fx < 84.0:
        scores.append(1)
        breakdown["usdinr"] = {"status": "Green", "value": fx, "label": "USD/INR Exchange Rate", "assessment": "Appreciating / Stable"}
    elif 84.0 <= fx <= 88.0:
        scores.append(0)
        breakdown["usdinr"] = {"status": "Yellow", "value": fx, "label": "USD/INR Exchange Rate", "assessment": "Gradual Depreciation"}
    else:
        scores.append(-1)
        breakdown["usdinr"] = {"status": "Red", "value": fx, "label": "USD/INR Exchange Rate", "assessment": "Sharp Depreciation (>₹88)"}

    # 6. Nifty Forward P/E
    pe = metrics["nifty_fwd_pe"]
    if pe < 19.0:
        scores.append(1)
        breakdown["nifty_fwd_pe"] = {"status": "Green", "value": pe, "label": "Nifty Forward P/E", "assessment": "Fair/Attractive (<19x)"}
    elif 19.0 <= pe <= 21.0:
        scores.append(0)
        breakdown["nifty_fwd_pe"] = {"status": "Yellow", "value": pe, "label": "Nifty Forward P/E", "assessment": "Balanced Valuation (19x-21x)"}
    else:
        scores.append(-1)
        breakdown["nifty_fwd_pe"] = {"status": "Red", "value": pe, "label": "Nifty Forward P/E", "assessment": "Stretched Premium (>21.5x)"}

    # 7. Nifty EPS Growth
    eps = metrics["nifty_eps_growth"]
    if eps >= 12.0:
        scores.append(1)
        breakdown["nifty_eps_growth"] = {"status": "Green", "value": eps, "label": "EPS Growth (%)", "assessment": "Robust (>12%)"}
    elif 8.0 <= eps < 12.0:
        scores.append(0)
        breakdown["nifty_eps_growth"] = {"status": "Yellow", "value": eps, "label": "EPS Growth (%)", "assessment": "Steady (8%-12%)"}
    else:
        scores.append(-1)
        breakdown["nifty_eps_growth"] = {"status": "Red", "value": eps, "label": "EPS Growth (%)", "assessment": "Subdued (<8%)"}

    avg_score = sum(scores) / len(scores)

    # Preserve existing profiles block from latest_signal.json while updating signal/scores
    existing_allocation = {}
    if os.path.exists(LIVE_SIGNAL_FILE):
        try:
            with open(LIVE_SIGNAL_FILE, "r") as f:
                existing_allocation = json.load(f).get("allocation", {})
        except Exception:
            pass

    if avg_score >= 0.30:
        signal, color, badge = "FAVOURABLE", "#10b981", "GREEN"
        summary = "Favourable macro transmission setup. Global disinflation and risk-on liquidity drive steady foreign capital inflows."
        eq, debt = 75, 25
        strategy = "Risk-On / Aggressive Wealth Accumulation. Overweight Equities (Large & Flexi-cap funds) while keeping 25% in high-quality short/medium-duration Debt for liquidity."
    elif avg_score <= -0.20:
        signal, color, badge = "UNFAVOURABLE", "#ef4444", "RED"
        summary = "Unfavourable macro transmission. High US CPI & yields keep USD firm, inducing FII selling absorbed by domestic DII SIPs."
        eq, debt = 35, 65
        strategy = "Capital Preservation / Defensive Rebalance. Overweight Debt & Arbitrage funds (65%). Maintain disciplined equity SIPs (35%) to stagger into valuation corrections."
    else:
        signal, color, badge = "NEUTRAL", "#f59e0b", "YELLOW"
        summary = "Balanced macro conditions. Cross-currents across US inflation, crude, and valuations result in selective institutional allocation."
        eq, debt = 50, 50
        strategy = "Balanced / Hybrid Posture. 50:50 Asset Allocation via Balanced Advantage or Multi-Asset Allocation funds. Utilize STPs from liquid/short duration debt into equities."

    return {
        "signal": signal,
        "color": color,
        "badge": badge,
        "score": round(avg_score, 2),
        "summary": summary,
        "allocation": {
            "equity": eq,
            "debt": debt,
            "strategy": strategy,
            "profiles": existing_allocation.get("profiles", {})
        },
        "breakdown": breakdown,
        "metrics": metrics,
        "last_updated": metrics["timestamp"]
    }


def sync_macro_history(metrics, signal_data):
    current_year = datetime.datetime.now(datetime.timezone.utc).year
    if not os.path.exists(DATA_FILE):
        return
    with open(DATA_FILE, "r") as f:
        history = json.load(f)

    for row in history:
        if row.get("Year") == current_year:
            row["US_10Y_Yield"] = round(metrics["us10y"] / 100.0, 4)
            row["US_YoY_CPI"] = metrics["us_cpi_yoy"]
            row["US_DXY"] = metrics["dxy"]
            row["Brent_Crude"] = metrics["brent"]
            row["USD_INR"] = metrics["usdinr"]
            row["Signal"] = signal_data["signal"].title()
            break

    for d in ["data", "docs/data"]:
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "macro_history.json"), "w") as f:
            json.dump(history, f, indent=2)


def main():
    metrics = fetch_macro_and_valuation_metrics()
    signal_data = calculate_signal(metrics)

    for d in ["data", "docs/data"]:
        os.makedirs(d, exist_ok=True)
        filepath = os.path.join(d, "latest_signal.json")
        with open(filepath, "w") as f:
            json.dump(signal_data, f, indent=2)
        print(f"Updated: {filepath}")

    sync_macro_history(metrics, signal_data)
    print(f"Updated live signal: {signal_data['signal']} (Score: {signal_data['score']}) at {signal_data['last_updated']}")


if __name__ == "__main__":
    main()