import os
import json
import time
from datetime import datetime, timezone
import requests
import yfinance as yf

DATA_DIRS = ["data", "docs/data"]
PRIMARY_OUTPUT_FILE = os.path.join("data", "daily-fii-macro.json")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/reports/fii-dii",
    "Connection": "keep-alive",
}


def get_nse_session():
    """Establishes an authenticated session with NSE to capture session cookies."""
    session = requests.Session()
    session.headers.update(HEADERS)
    for warmup_url in ("https://www.nseindia.com", "https://www.nseindia.com/reports/fii-dii"):
        try:
            session.get(warmup_url, timeout=12)
            time.sleep(1.5)
        except Exception as e:
            print(f"Warning: Failed to pre-warm NSE cookies at {warmup_url}: {e}")
    return session


def fetch_nse_fii_dii(session, retries=3):
    """Fetches latest FII and DII cash segment provisional data from NSE."""
    url = "https://www.nseindia.com/api/fiidiiTradeReact"
    for attempt in range(1, retries + 1):
        try:
            res = session.get(url, timeout=12)
            if res.status_code == 200:
                data = res.json()
                parsed = {}
                for item in data:
                    cat_raw = item.get("category", "").upper()
                    cat = "FII" if "FII" in cat_raw or "FPI" in cat_raw else "DII"
                    parsed[cat] = {
                        "buyValue": round(float(str(item.get("buyValue", 0)).replace(",", "")), 2),
                        "sellValue": round(float(str(item.get("sellValue", 0)).replace(",", "")), 2),
                        "netValue": round(float(str(item.get("netValue", 0)).replace(",", "")), 2),
                        "date": item.get("date", datetime.now(timezone.utc).strftime("%d-%b-%Y")),
                    }
                if parsed:
                    return parsed
            else:
                print(f"Attempt {attempt}: NSE API returned HTTP {res.status_code}")
        except Exception as e:
            print(f"Attempt {attempt}: Error scraping FII/DII from NSE: {e}")

        if attempt < retries:
            time.sleep(2 * attempt)
            session = get_nse_session()

    return None


def fetch_macro_indicators():
    """Pulls 5+ years of daily OHLC history for Benchmark Indices & Macro via Yahoo Finance."""
    tickers = {
        "nifty50": {"symbol": "^NSEI", "name": "NIFTY 50", "category": "Equity Index"},
        "niftyBank": {"symbol": "^NSEBANK", "name": "NIFTY Bank", "category": "Sector Index"},
        "niftyMidcap": {"symbol": "NIFTYMIDCAP150.NS", "name": "NIFTY Midcap 150", "category": "Equity Index"},
        "goldBees": {"symbol": "GOLDBEES.NS", "name": "Gold ETF (Nippon GoldBeES)", "category": "Precious Metals"},
        "usdinr": {"symbol": "USDINR=X", "name": "USD / INR Exchange Rate", "category": "Currency Macro"},
        "us10yYield": {"symbol": "^TNX", "name": "US 10Y Treasury Yield", "category": "Global Macro"},
    }

    macro_data = {}
    for key, meta in tickers.items():
        try:
            ticker = yf.Ticker(meta["symbol"])
            hist = ticker.history(period="5y")
            if not hist.empty:
                hist = hist.dropna(subset=["Close"]).reset_index()
                records = []
                for _, row in hist.iterrows():
                    d_str = row["Date"].strftime("%Y-%m-%d")
                    records.append({"date": d_str, "value": round(float(row["Close"]), 2)})
                if records:
                    macro_data[key] = {
                        "name": meta["name"],
                        "category": meta["category"],
                        "symbol": meta["symbol"],
                        "history": records,
                    }
        except Exception as e:
            print(f"Failed fetching macro ticker {meta['symbol']}: {e}")
    return macro_data


def fetch_mfapi_nav(scheme_code, label, category):
    """Pulls 5+ years of historical NAV sequence from MFAPI.in."""
    url = f"https://api.mfapi.in/mf/{scheme_code}"
    try:
        r = requests.get(url, timeout=15)
        if r.status_code == 200:
            raw = r.json()
            history = []
            # Keep last ~1850 trading days (~5.5 years) sorted oldest to newest for 5Y CAGR
            for item in reversed(raw.get("data", [])[:1850]):
                try:
                    dt = datetime.strptime(item["date"], "%d-%m-%Y").strftime("%Y-%m-%d")
                    history.append({"date": dt, "value": round(float(item["nav"]), 4)})
                except Exception:
                    continue
            if history:
                return {
                    "name": label or raw.get("meta", {}).get("scheme_name", f"Scheme {scheme_code}"),
                    "category": category,
                    "schemeCode": scheme_code,
                    "history": history,
                }
    except Exception as e:
        print(f"Error fetching MF {scheme_code}: {e}")
    return None


def load_existing_payload():
    """Loads existing payload from data/ or docs/data/ to preserve history on partial failures."""
    for target_dir in DATA_DIRS:
        candidate = os.path.join(target_dir, "daily-fii-macro.json")
        if os.path.exists(candidate):
            try:
                with open(candidate, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                print(f"Warning: Could not read {candidate}: {e}")
    return {}


def main():
    for d in DATA_DIRS:
        os.makedirs(d, exist_ok=True)

    existing_payload = load_existing_payload()
    session = get_nse_session()

    print("1. Fetching FII / DII Daily Activity...")
    fii_dii_latest = fetch_nse_fii_dii(session)

    print("2. Fetching Macro & Index Historical Closes...")
    macro_trends = fetch_macro_indicators()

    print("3. Fetching Benchmark Mutual Funds via MFAPI...")
    mf_schemes = [
        (122639, "Parag Parikh Flexi Cap Fund (Direct)", "Flexi Cap Equity"),
        (118778, "Nippon India Large Cap Fund (Direct)", "Large Cap Equity"),
        (127042, "Motilal Oswal Midcap Fund (Direct)", "Mid Cap Equity"),
        (125497, "Nippon India Small Cap Fund (Direct)", "Small Cap Equity"),
        (120503, "ICICI Pru Balanced Advantage Fund (Direct)", "Dynamic Asset Allocation"),
        (119598, "HDFC Corporate Bond Fund (Direct)", "Corporate Debt"),
    ]
    benchmarks = {}
    for code, label, cat in mf_schemes:
        res = fetch_mfapi_nav(code, label, cat)
        if res:
            benchmarks[f"mf_{code}"] = res

    # Merge any missing indices/funds from previous payload so partial API blips don't wipe data
    merged_indices = {**existing_payload.get("indices", {}), **macro_trends}
    merged_funds = {**existing_payload.get("funds", {}), **benchmarks}

    fii_history = list(existing_payload.get("fiiDiiHistory", []))
    if fii_dii_latest and "FII" in fii_dii_latest:
        today_date = fii_dii_latest["FII"]["date"]
        new_entry = {
            "date": today_date,
            "fiiBuyCr": fii_dii_latest["FII"]["buyValue"],
            "fiiSellCr": fii_dii_latest["FII"]["sellValue"],
            "fiiNetCr": fii_dii_latest["FII"]["netValue"],
            "diiNetCr": fii_dii_latest.get("DII", {}).get("netValue", 0.0),
        }
        existing_idx = next((i for i, entry in enumerate(fii_history) if entry.get("date") == today_date), None)
        if existing_idx is not None:
            fii_history[existing_idx] = new_entry
        else:
            fii_history.append(new_entry)

    # Calculate 22-trading-day (~1 month) cumulative FII/DII flow for tactical MoM signal
    trailing_22 = fii_history[-22:] if fii_history else []
    mom_fii_net_cr = round(sum(x.get("fiiNetCr", 0) for x in trailing_22), 2)
    mom_dii_net_cr = round(sum(x.get("diiNetCr", 0) for x in trailing_22), 2)

    if mom_fii_net_cr < -15000:
        fii_regime = "Heavy FII Selling / Defensive Tilt"
        tactical_shift = -5
    elif mom_fii_net_cr > 10000:
        fii_regime = "Strong FII Inflows / Risk-On Momentum"
        tactical_shift = 5
    else:
        fii_regime = "Neutral Consolidation / Balanced Stance"
        tactical_shift = 0

    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    output_payload = {
        "lastUpdated": now_utc,
        "macroRegime": {
            "trailingMonthlyFiiNetCr": mom_fii_net_cr,
            "trailingMonthlyDiiNetCr": mom_dii_net_cr,
            "regimeStatus": fii_regime,
            "tacticalEquityTiltPct": tactical_shift,
        },
        "latestFiiDii": fii_dii_latest or existing_payload.get("latestFiiDii", {}),
        "fiiDiiHistory": fii_history[-90:],
        "indices": merged_indices,
        "funds": merged_funds,
    }

    for target_dir in DATA_DIRS:
        out_path = os.path.join(target_dir, "daily-fii-macro.json")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(output_payload, f, indent=2)
        print(f"Successfully updated {out_path}")


if __name__ == "__main__":
    main()