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
        status = e.response.status_code
        if status == 402:
            raise ValueError(
                f"FMP_PLAN_RESTRICTED: The /stable/{endpoint} endpoint "
                f"for {symbol} is not included in your FMP subscription (HTTP 402). "
                "Your API key is being sent, but the requested market or endpoint "
                "is not entitled on this plan. Verify coverage in your FMP dashboard. "
                "A free plan generally does not cover Indian NSE/BSE stocks."
            ) from e
        if status in (401, 403):
            raise ValueError(
                f"FMP_AUTH_ERROR: FMP rejected credentials or authorization "
                f"for /stable/{endpoint} (HTTP {status}). Check your key and plan."
            ) from e
        if status == 429:
            raise ValueError(
                f"FMP_RATE_LIMIT: FMP rate limit reached on "
                f"/stable/{endpoint} (HTTP 429). Check your request quota."
            ) from e
        raise ValueError(
            f"FMP_DATA_ERROR: FMP returned HTTP {status} "
            f"for /stable/{endpoint}, symbol {symbol}."
        ) from e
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


def load_original_engine(symbol, config):
    """Adapter: give FMP fundamentals to the user's unchanged Colab engine.

    Changes only the data provider, not valuation formulas or weights.
    """
    from types import SimpleNamespace
    from intelligent_stock_valuation_engine import classify_company, latest, first_valid

    snap = load("", symbol, config, SimpleNamespace, classify_company)
    income, balance = snap.annual_income, snap.annual_balance
    if len(income.columns) < 3:
        raise ValueError("FMP provided fewer than 3 annual reporting periods.")

    revenue = latest(income, "Total Revenue")
    ebit = latest(income, "Operating Income", "EBIT")
    ebitda = latest(income, "EBITDA")
    earnings = latest(income, "Net Income Common Stockholders", "Net Income")
    cash = latest(balance, "Cash Cash Equivalents And Short Term Investments",
                  "Cash And Cash Equivalents")
    debt = latest(balance, "Total Debt")
    book = latest(balance, "Common Stock Equity", "Stockholders Equity")
    minority = first_valid(latest(balance, "Minority Interest"), 0)
    preferred = first_valid(latest(balance, "Preferred Stock"), 0)
    if cash is None or debt is None:
        raise ValueError("FMP cash or debt missing; cannot calculate enterprise-to-equity bridge.")

    return {
        "stock": None, "info": snap.info, "symbol": symbol, "name": snap.name,
        "sector": snap.sector, "industry": snap.industry, "category": snap.category,
        "price": snap.price, "shares": snap.shares,
        "market_cap": snap.price * snap.shares,
        "revenue": revenue, "ebit": ebit, "ebitda": ebitda,
        "net_income": earnings, "debt": debt, "cash": cash,
        "preferred": preferred, "minority": minority, "book_equity": book,
        "annual_income": income, "annual_balance": balance,
    }
