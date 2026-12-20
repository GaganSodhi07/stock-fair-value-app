"""Optional licensed FMP fallback for cloud servers where Yahoo Finance is blocked.

Set FMP_API_KEY using Streamlit app Secrets. A suitable licence is required
for public display/redistribution; FMP's free plan covers US equities only.
"""
import os
from datetime import datetime, timezone
import pandas as pd
import requests

ROOT = "https://financialmodelingprep.com/stable"


def configured():
    return bool(os.environ.get("FMP_API_KEY", "").strip())


def api(endpoint, symbol):
    token = os.environ.get("FMP_API_KEY", "").strip()
    if not token:
        raise ValueError("FMP_API_KEY not configured.")
    try:
        r = requests.get(
            f"{ROOT}/{endpoint}",
            params={"symbol": symbol, "apikey": token},
            timeout=16,
            headers={"User-Agent": "StockFairValue/1.0"},
        )
        r.raise_for_status()
        body = r.json()
    except requests.HTTPError as e:
        raise ValueError(f"FMP returned HTTP {e.response.status_code}.") from e
    except (requests.RequestException, ValueError) as e:
        raise ValueError(f"FMP retrieval failed: {type(e).__name__}.") from e
    if isinstance(body, dict):
        message = body.get("Error Message") or body.get("error") or body.get("message")
        raise ValueError(f"FMP: {str(message or 'Unexpected response')[:120]}")
    if not isinstance(body, list) or not body:
        raise ValueError(f"FMP returned no {endpoint} records for {symbol}. Check plan and coverage.")
    return body


def number(record, *keys):
    for key in keys:
        try:
            result = float(record[key])
            if pd.notna(result):
                return result
        except (TypeError, ValueError, KeyError):
            pass
    return None


def statement(records, mapping):
    cols = {}
    for record in records:
        date = pd.to_datetime(record.get("date"), errors="coerce")
        if pd.notna(date):
            cols[date] = {name: number(record, *keys) for name, keys in mapping.items()}
    return pd.DataFrame(cols).sort_index(axis=1, ascending=False) if cols else pd.DataFrame()


def load(market, ticker, market_cfg, Snapshot, classify):
    profile = api("profile", ticker)[0]
    quote = api("quote", ticker)[0]
    incomes = api("income-statement", ticker)
    balances = api("balance-sheet-statement", ticker)

    currency = profile.get("currency") or quote.get("currency")
    if currency != market_cfg["currency"]:
        raise ValueError(f"FMP quote currency {currency!r} differs from {market_cfg['currency']}.")
    if incomes[0].get("reportedCurrency") not in (None, currency):
        raise ValueError("FMP financial statements use a different currency.")
    price = number(quote, "price")
    if not price or price <= 0:
        raise ValueError("FMP did not return a valid share price.")
    cap = number(quote, "marketCap", "marketCapitalization")
    if cap is None:
        cap = number(profile, "marketCap", "mktCap")
    shares = number(quote, "sharesOutstanding")
    notices = [
        "FMP data access depends on your API plan and display licence.",
        "FMP quote may be intraday or delayed; it may not equal the official daily close."
    ]
    if not shares or shares <= 0:
        if cap and cap > 0:
            shares = cap / price
            notices.append("Share count inferred from provider market cap / quoted price.")
        else:
            shares = number(incomes[0], "weightedAverageShsOutDil", "weightedAverageShsOut")
            notices.append("Share count approximated using weighted-average diluted shares.")
    if not shares or shares <= 0:
        raise ValueError("FMP has no valid share count.")
    if cap and cap > 0 and abs(price * shares / cap - 1) > .25:
        raise ValueError("FMP share price and market capitalization disagree.")

    income = statement(incomes, {
        "Total Revenue": ("revenue",),
        "Operating Income": ("operatingIncome", "ebit"),
        "EBIT": ("ebit", "operatingIncome"),
        "EBITDA": ("ebitda",),
        "Net Income Common Stockholders": ("netIncome",),
        "Interest Expense": ("interestExpense",)
    })
    balance = statement(balances, {
        "Common Stock Equity": ("totalStockholdersEquity", "totalEquity"),
        "Stockholders Equity": ("totalStockholdersEquity", "totalEquity"),
        "Total Debt": ("totalDebt",),
        "Cash Cash Equivalents And Short Term Investments": ("cashAndShortTermInvestments", "cashAndCashEquivalents"),
        "Cash And Cash Equivalents": ("cashAndCashEquivalents",),
        "Minority Interest": ("minorityInterest",),
        "Preferred Stock": ("preferredStock",)
    })
    if income.empty or balance.empty:
        raise ValueError("FMP financial statements are incomplete.")

    date = datetime.now(timezone.utc).date()
    timestamp = number(quote, "timestamp")
    if timestamp and timestamp > 0:
        date = datetime.fromtimestamp(timestamp, tz=timezone.utc).date()
    if (datetime.now(timezone.utc).date() - date).days > 10:
        raise ValueError("FMP quote is over ten days old.")

    info = {
        "longName": profile.get("companyName") or ticker,
        "sector": profile.get("sector") or "Unavailable",
        "industry": profile.get("industry") or "Unavailable",
        "beta": profile.get("beta"),
        "currency": currency,
        "financialCurrency": currency,
        "sharesOutstanding": shares,
        "marketCap": cap,
        "quoteType": "EQUITY",
    }
    return Snapshot(
        symbol=ticker, name=info["longName"], category=classify(info, ticker),
        sector=info["sector"], industry=info["industry"],
        price=price, price_date=str(date), currency=currency, shares=shares,
        info=info, annual_income=income, annual_balance=balance,
        latest_income=income, latest_balance=balance,
        warnings=notices, data_source="Financial Modeling Prep API"
    )
