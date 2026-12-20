"""Sector-adaptive, educational stock fair-value estimator.

Quotes and fundamentals: Yahoo Finance through the unofficial `yfinance` library.
Rates, valuation weights, and convergence assumptions are *model assumptions*,
not investment recommendations or empirically fitted targets.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import re
from typing import Any

import fmp_provider

import numpy as np
import pandas as pd
import yfinance as yf


MARKETS = {
    "NSE": {"suffix": ".NS", "currency": "INR", "rf": 0.065, "erp": 0.060, "g": 0.040, "tax": 0.25},
    "S&P 500": {"suffix": "", "currency": "USD", "rf": 0.042, "erp": 0.045, "g": 0.025, "tax": 0.25},
    "NASDAQ": {"suffix": "", "currency": "USD", "rf": 0.042, "erp": 0.045, "g": 0.025, "tax": 0.25},
    "DAX": {"suffix": ".DE", "currency": "EUR", "rf": 0.025, "erp": 0.055, "g": 0.020, "tax": 0.30},
}

# Illustrative, not statistically optimized. Missing methods have weights re-normalized.
WEIGHTS = {
    "Technology": {"DCF": .50, "P/E": .25, "EV/EBITDA": .25},
    "Bank": {"Residual income": .50, "Justified P/B": .15, "Peer P/B": .15, "P/E": .20},
    "Lender": {"Residual income": .50, "Justified P/B": .15, "Peer P/B": .15, "P/E": .20},
    "Insurer": {"Residual income": .45, "Justified P/B": .15, "Peer P/B": .20, "P/E": .20},
    "Fintech": {"DCF": .50, "EV/Sales": .20, "EV/EBITDA": .20, "P/E": .10},
    "Conglomerate": {"DCF": .70, "EV/EBITDA": .20, "P/E": .10},
    "Cyclical": {"DCF": .50, "EV/EBITDA": .35, "P/E": .15},
    "Healthcare": {"DCF": .50, "P/E": .30, "EV/EBITDA": .20},
    "Consumer": {"DCF": .40, "P/E": .40, "EV/EBITDA": .20},
    "Utility": {"DCF": .60, "EV/EBITDA": .25, "P/E": .15},
    "General": {"DCF": .50, "EV/EBITDA": .30, "P/E": .20},
}

# Curated candidates. Each candidate is screened again for *exact Yahoo industry*
# and financial currency; arbitrary same-sector firms are NOT pooled together.
PEER_CANDIDATES = {
    "NSE": {
        "Bank": ["HDFCBANK", "ICICIBANK", "AXISBANK", "SBIN", "KOTAKBANK", "FEDERALBNK", "INDUSINDBK"],
        "Lender": ["BAJFINANCE", "CHOLAFIN", "SHRIRAMFIN", "MUTHOOTFIN", "MANAPPURAM"],
        "Insurer": ["SBILIFE", "HDFCLIFE", "ICICIPRULI", "LICI", "ICICIGI"],
        "Technology": ["TCS", "INFY", "HCLTECH", "WIPRO", "TECHM", "PERSISTENT", "COFORGE", "LTIM"],
        "Cyclical": ["IOC", "BPCL", "HINDPETRO", "ONGC", "OIL", "TATASTEEL", "JSWSTEEL", "HINDALCO", "VEDL"],
        "Consumer": ["HINDUNILVR", "ITC", "DABUR", "MARICO", "BRITANNIA", "GODREJCP"],
        "Healthcare": ["SUNPHARMA", "CIPLA", "DRREDDY", "LUPIN", "AUROPHARMA", "ZYDUSLIFE"],
        "Utility": ["NTPC", "POWERGRID", "TATAPOWER", "NHPC", "SJVN"],
        "Fintech": ["PAYTM", "INFIBEAM", "FSL", "PINELABS"],
    },
    "USA": {
        "Bank": ["JPM", "BAC", "WFC", "C", "USB", "PNC", "TFC"],
        "Lender": ["AXP", "COF", "SYF", "ALLY", "SLM"],
        "Insurer": ["MET", "PRU", "AFL", "ALL", "TRV", "CB", "PGR"],
        "Technology": ["MSFT", "ORCL", "ADBE", "CRM", "NOW", "INTU", "NVDA", "AMD", "AVGO", "QCOM", "INTC", "MU"],
        "Cyclical": ["XOM", "CVX", "COP", "MPC", "VLO", "PSX", "SLB", "FCX", "NUE"],
        "Consumer": ["PG", "KO", "PEP", "CL", "KMB", "MDLZ", "GIS"],
        "Healthcare": ["JNJ", "PFE", "MRK", "ABBV", "BMY", "LLY", "AMGN", "GILD"],
        "Utility": ["NEE", "DUK", "SO", "D", "AEP", "EXC"],
        "Fintech": ["V", "MA", "PYPL", "FI", "FIS", "GPN", "FOUR"],
    },
    "DAX": {
        "Bank": ["DBK", "CBK"],
        "Insurer": ["ALV", "MUV2", "HNR1"],
        "Technology": ["SAP", "IFX", "SIE", "SRT3", "NEM"],
        "Cyclical": ["BAS", "BAYN", "RWE", "1COV", "MBG", "BMW", "VOW3", "PAH3"],
        "Healthcare": ["BAYN", "FRE", "FME", "SHL"],
        "Consumer": ["BEI", "HEN3", "ADS", "PUM"],
        "Utility": ["RWE", "EOAN"],
    },
}

FINANCIAL_TYPES = {"Bank", "Lender", "Insurer"}


@dataclass
class Snapshot:
    symbol: str
    name: str
    category: str
    sector: str
    industry: str
    price: float
    price_date: str
    currency: str
    shares: float
    info: dict[str, Any]
    annual_income: pd.DataFrame
    annual_balance: pd.DataFrame
    latest_income: pd.DataFrame
    latest_balance: pd.DataFrame
    warnings: list[str] = field(default_factory=list)
    data_source: str = "Yahoo Finance via yfinance"


def n(value: Any) -> float | None:
    try:
        result = float(value)
        return result if np.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def normalized(name: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def row(statement: pd.DataFrame, *aliases: str) -> pd.Series:
    if statement is None or statement.empty:
        return pd.Series(dtype=float)
    mapping = {normalized(v): v for v in statement.index}
    for alias in aliases:
        item = mapping.get(normalized(alias))
        if item is not None:
            result = statement.loc[item]
            if isinstance(result, pd.DataFrame):
                result = result.iloc[0]
            return pd.to_numeric(result, errors="coerce").sort_index(ascending=False)
    return pd.Series(dtype=float)


def newest(statement: pd.DataFrame, *aliases: str) -> float | None:
    series = row(statement, *aliases).dropna()
    return n(series.iloc[0]) if len(series) else None


def first(*values: Any) -> float | None:
    for value in values:
        if n(value) is not None:
            return float(value)
    return None


def get_statement(stock, method: str, freq: str) -> pd.DataFrame:
    try:
        value = getattr(stock, method)(freq=freq, pretty=True)
        return value if isinstance(value, pd.DataFrame) else pd.DataFrame()
    except Exception:
        return pd.DataFrame()


def resolve_symbol(market: str, ticker: str) -> str:
    if market not in MARKETS:
        raise ValueError("Unknown market selected.")
    ticker = ticker.strip().upper()
    if not ticker or len(ticker) > 30 or not re.fullmatch(r"[A-Z0-9.\-^]+", ticker):
        raise ValueError("Enter a valid stock ticker, such as RELIANCE, MSFT or SAP.")
    if market in {"NSE", "DAX"}:
        suffix = MARKETS[market]["suffix"]
        if ticker.endswith(suffix):
            return ticker
        if ticker.endswith((".NS", ".BO", ".DE")):
            raise ValueError("Ticker suffix does not match the selected market.")
        return ticker + suffix
    if ticker.endswith((".NS", ".BO", ".DE")):
        raise ValueError("Select the matching market for this ticker.")
    return ticker.replace(".", "-")


def category_from(info: dict, symbol: str) -> str:
    name = str(info.get("longName", "")).lower()
    sector = str(info.get("sector", "")).lower()
    industry = str(info.get("industry", "")).lower()
    combined = " ".join((name, sector, industry))
    if "reit" in combined or "real estate investment trust" in combined:
        return "REIT"
    if symbol.startswith(("RELIANCE.", "BRK-")) or "conglomerate" in industry:
        return "Conglomerate"
    if any(word in combined for word in ("pine labs", "paypal", "visa inc", "mastercard", "payment", "fintech")):
        return "Fintech"
    if "bank" in industry:
        return "Bank"
    if "insurance" in industry:
        return "Insurer"
    if any(x in industry for x in ("credit services", "consumer finance", "mortgage finance")):
        return "Lender"
    if any(x in combined for x in ("oil & gas", "oil and gas", "metals", "mining", "steel", "coal", "aluminum", "aluminium", "refining", "copper")):
        return "Cyclical"
    if any(x in combined for x in ("software", "semiconductor", "information technology", "internet", "technology")):
        return "Technology"
    if any(x in combined for x in ("pharmaceutical", "biotechnology", "healthcare", "drug manufacturer")):
        return "Healthcare"
    if any(x in combined for x in ("beverage", "packaged food", "household", "consumer defensive", "consumer staples")):
        return "Consumer"
    if any(x in combined for x in ("utilities", "electric utility", "water utility")):
        return "Utility"
    return "General"


def fetch_snapshot(market: str, ticker: str) -> Snapshot:
    config = MARKETS[market]
    symbol = resolve_symbol(market, ticker)

    # Use a licensed fundamental-data API when configured; Yahoo is a fallback.
    provider_error = None
    if fmp_provider.configured():
        try:
            return fmp_provider.load(market, symbol, config, Snapshot, category_from)
        except Exception as exc:
            provider_error = str(exc)

    stock = yf.Ticker(symbol)
    warnings = []
    try:
        info = stock.get_info() or {}
    except Exception:
        info = {}
        warnings.append("Yahoo company profile unavailable; attempting share price and financial statements independently.")

    if info.get("quoteType") and info["quoteType"] != "EQUITY":
        raise ValueError("Ticker is not an individual listed share.")

    try:
        prices = stock.history(period="1mo", interval="1d", auto_adjust=False)
    except Exception:
        prices = pd.DataFrame()
    if prices.empty or "Close" not in prices or prices["Close"].dropna().empty:
        provider_note = f" Backup API: {provider_error}" if provider_error else ""
        raise ValueError(
            "Yahoo Finance is blocking price data from this Streamlit Cloud server, "
            "or the ticker is not covered. For reliable cloud access configure "
            "an authorised FMP_API_KEY in Streamlit App Secrets; FMP free plans "
            "may only cover US stocks." + provider_note
        )
    close = prices["Close"].dropna()
    if n(close.iloc[-1]) is None or float(close.iloc[-1]) <= 0:
        raise ValueError("No usable closing price.")
    price = float(close.iloc[-1])
    price_date = str(pd.Timestamp(close.index[-1]).date())
    age = (datetime.now(timezone.utc).date() - pd.Timestamp(close.index[-1]).date()).days
    if age > 10:
        raise ValueError("The most recent available closing price is stale (>10 days).")

    def fast(key):
        try:
            return stock.fast_info.get(key)
        except Exception:
            return None

    currency = info.get("currency") or fast("currency")
    financial_currency = info.get("financialCurrency")
    if currency is not None and currency != config["currency"]:
        raise ValueError("Stock price currency does not match selected market.")
    if financial_currency and currency and financial_currency != currency:
        raise ValueError("Financial statements and stock price use different currencies.")
    if currency is None:
        currency = config["currency"]
        warnings.append("Currency inferred from selected market; not independently confirmed.")

    shares = first(info.get("sharesOutstanding"), fast("shares"))
    cap = first(info.get("marketCap"), fast("market_cap"))
    if not shares or shares <= 0:
        if cap and cap > 0:
            shares = cap / price
            warnings.append("Share count inferred from market capitalization and price.")
        else:
            raise ValueError(
                "Yahoo blocked share count and market cap. A licensed provider is required "
                "for valuation. No unsupported price is produced."
            )
    if cap and cap > 0 and abs(shares * price / cap - 1) > .20:
        raise ValueError("Share price and market capitalization disagree.")
    if info.get("beta") is None:
        warnings.append("Beta unavailable: assumed 1.0 for the cost-of-capital calculation.")
    if market in {"S&P 500", "DAX"}:
        warnings.append("Index membership is not verified; ticker lookup only.")
    if market == "NASDAQ" and info.get("exchange"):
        exch = str(info["exchange"]).upper()
        if exch not in {"NMS", "NGM", "NCM", "NASDAQ", "NAS"}:
            warnings.append("NASDAQ exchange listing could not be independently verified.")

    annual_income = get_statement(stock, "get_income_stmt", "yearly")
    annual_balance = get_statement(stock, "get_balance_sheet", "yearly")
    trailing_income = get_statement(stock, "get_income_stmt", "trailing")
    quarterly_balance = get_statement(stock, "get_balance_sheet", "quarterly")
    if annual_income.empty and trailing_income.empty:
        provider_note = f" Backup API: {provider_error}" if provider_error else ""
        raise ValueError(
            "Yahoo returned a price but blocked the financial statements. "
            "Fair value requires verified fundamentals from a compatible provider."
            + provider_note
        )
    if not annual_income.empty:
        newest_date = pd.to_datetime(annual_income.columns).max()
        if (pd.Timestamp.now() - newest_date).days > 650:
            raise ValueError("Annual financial statements are too old for an automated valuation.")
    if not info:
        warnings.append("Company industry classification is unavailable, so any classification is provisional.")
    return Snapshot(
        symbol=symbol,
        name=str(info.get("longName") or info.get("shortName") or symbol),
        category=category_from(info, symbol),
        sector=str(info.get("sector") or "Unavailable"),
        industry=str(info.get("industry") or "Unavailable"),
        price=price, price_date=price_date, currency=currency, shares=shares,
        info=info, annual_income=annual_income, annual_balance=annual_balance,
        latest_income=trailing_income if not trailing_income.empty else annual_income,
        latest_balance=quarterly_balance if not quarterly_balance.empty else annual_balance,
        warnings=warnings,
    )


def metrics_from(s: Snapshot, tax: float) -> dict:
    inc, bal = s.annual_income, s.annual_balance
    rv = row(inc, "Total Revenue", "Operating Revenue").dropna()
    ev = row(inc, "Operating Income", "EBIT")
    earnings = row(inc, "Net Income Common Stockholders", "Net Income")
    equity = row(bal, "Common Stock Equity", "Stockholders Equity")
    debt = row(bal, "Total Debt")
    cash = row(bal, "Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents")
    minority = row(bal, "Minority Interest")
    preferred = row(bal, "Preferred Stock")

    growth = []
    margins, roes, roics, capital_turns = [], [], [], []
    sorted_rev = rv.sort_index()
    for date, prev_date in zip(sorted_rev.index[1:], sorted_rev.index[:-1]):
        now, before = n(sorted_rev[date]), n(sorted_rev[prev_date])
        day_gap = abs((pd.Timestamp(date) - pd.Timestamp(prev_date)).days)
        if now and before and before > 0 and 290 <= day_gap <= 440:
            growth.append(now / before - 1)
    for date in rv.index:
        revenue = n(rv.get(date)); ebit = n(ev.get(date)); ni = n(earnings.get(date))
        eq = n(equity.get(date)); d = n(debt.get(date)); c = n(cash.get(date))
        if revenue and revenue > 0 and ebit is not None:
            margins.append(ebit / revenue)
        if eq and eq > 0 and ni is not None:
            roes.append(ni / eq)
        if revenue and revenue > 0 and eq is not None and d is not None and c is not None:
            invested = eq + d + (n(minority.get(date)) or 0) + (n(preferred.get(date)) or 0) - c
            if invested > 0:
                capital_turns.append(revenue / invested)
                if ebit is not None:
                    roics.append(ebit * (1 - tax) / invested)

    def med(xs):
        return float(np.median(xs)) if xs else None

    return {"growth": med(growth), "margin": med(margins), "roe": med(roes),
            "roic": med(roics), "sales_capital": med(capital_turns),
            "earnings": med([v for v in map(n, earnings.tolist()) if v is not None]),
            "ebitda": med([v for v in map(n, row(inc, "EBITDA").tolist()) if v is not None])}


def financials_from(s: Snapshot) -> dict:
    inc, bal, info = s.latest_income, s.latest_balance, s.info
    book_fallback = n(info.get("bookValue"))
    return {
        "revenue": first(newest(inc, "Total Revenue", "Operating Revenue"), info.get("totalRevenue")),
        "ebit": newest(inc, "Operating Income", "EBIT"),
        "ebitda": first(newest(inc, "EBITDA"), info.get("ebitda")),
        "earnings": first(newest(inc, "Net Income Common Stockholders", "Net Income"), info.get("netIncomeToCommon")),
        "debt": first(newest(bal, "Total Debt"), info.get("totalDebt")),
        "cash": first(newest(bal, "Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents"), info.get("totalCash")),
        "book": first(newest(bal, "Common Stock Equity", "Stockholders Equity"), book_fallback * s.shares if book_fallback is not None else None),
        "minority": newest(bal, "Minority Interest"),
        "preferred": newest(bal, "Preferred Stock"),
        "interest": newest(s.annual_income, "Interest Expense"),
    }


def cost_of_capital(s: Snapshot, f: dict, c: dict) -> tuple[float, float, dict]:
    raw_beta = n(s.info.get("beta"))
    beta = float(np.clip(raw_beta if raw_beta is not None else 1.0, .5, 2.5))
    ke = c["rf"] + beta * c["erp"]
    debt = f.get("debt")
    equity = s.shares * s.price
    if debt is None:
        kd = c["rf"] + .02
        wacc = ke
        s.warnings.append("Debt data unavailable; WACC assumes debt-free capital structure.")
    elif debt <= 0:
        kd = c["rf"] + .02
        wacc = ke
    else:
        actual_kd = (f["interest"] / debt) if f.get("interest") is not None and f["interest"] > 0 else None
        kd = float(np.clip(actual_kd, c["rf"] + .005, c["rf"] + .08)) if actual_kd is not None else c["rf"] + .02
        wacc = equity / (equity + debt) * ke + debt / (equity + debt) * kd * (1 - c["tax"])
    return ke, wacc, {"beta": beta, "cost_of_equity": ke, "cost_of_debt": kd, "wacc": wacc}


def bridge_to_equity(enterprise_value: float, s: Snapshot, f: dict) -> float | None:
    if f["debt"] is None or f["cash"] is None:
        return None
    return max(0.0, (enterprise_value + f["cash"] - f["debt"] - (f["minority"] or 0) - (f["preferred"] or 0)) / s.shares)


def dcf_value(s: Snapshot, f: dict, m: dict, c: dict, wacc: float) -> tuple[float | None, dict]:
    if not all(f.get(k) is not None for k in ("revenue", "ebit", "cash", "debt")):
        return None, {}
    if f["revenue"] <= 0 or m["growth"] is None or m["margin"] is None or m["roic"] is None or m["sales_capital"] is None:
        return None, {}
    if m["margin"] <= 0 or m["roic"] <= 0 or m["sales_capital"] <= 0:
        return None, {}
    target_margin = min(m["margin"], .80)
    current_margin = f["ebit"] / f["revenue"]
    growth0 = float(np.clip(m["growth"], -.10, .25))
    terminal_roic = float(np.clip(m["roic"], .01, .35))
    terminal_g = min(c["g"], wacc - .02, terminal_roic * .7)
    if terminal_g < 0 or terminal_roic <= terminal_g or wacc <= terminal_g:
        return None, {}
    sales_capital = float(np.clip(m["sales_capital"], .2, 10))
    r = f["revenue"]
    pv = 0.0
    forecast = []
    for year in range(1, 11):
        t = year / 10
        growth = growth0 * (1 - t) + terminal_g * t
        margin = current_margin * (1 - t) + target_margin * t
        next_r = r * (1 + growth)
        ebit = next_r * margin
        nopat = ebit - max(ebit, 0) * c["tax"]
        invest = max(0, next_r - r) / sales_capital
        fcff = nopat - invest
        pv += fcff / (1 + wacc) ** year
        forecast.append({"Year": year, "Revenue": next_r, "Revenue growth": growth, "EBIT margin": margin, "FCFF": fcff})
        r = next_r
    terminal_nopat = r * (1 + terminal_g) * target_margin * (1 - c["tax"])
    terminal_fcff = terminal_nopat * (1 - terminal_g / terminal_roic)
    terminal_pv = terminal_fcff / (wacc - terminal_g) / (1 + wacc) ** 10
    ev = pv + terminal_pv
    return bridge_to_equity(ev, s, f), {"Revenue growth": growth0, "Normalized EBIT margin": target_margin,
                                           "Sales / invested capital": sales_capital, "Terminal ROIC": terminal_roic,
                                           "Terminal growth": terminal_g, "Terminal value contribution": terminal_pv / ev if ev > 0 else None,
                                           "Forecast": forecast}


def residual_income_value(s: Snapshot, f: dict, m: dict, c: dict, ke: float) -> float | None:
    book, earnings, roe = f.get("book"), f.get("earnings"), m.get("roe")
    if not book or book <= 0 or earnings is None or roe is None or roe <= 0:
        return None
    terminal_roe = float(np.clip(roe, .001, .30))
    current_roe = float(np.clip(earnings / book, -.30, .50))
    g = min(c["g"], ke - .02, terminal_roe * .65)
    if g <= 0 or ke <= g:
        return None
    payout = n(s.info.get("payoutRatio"))
    payout = float(np.clip(.35 if payout is None else payout, 0, 1))
    b, pv = book, 0.0
    for year in range(1, 11):
        t = year / 10
        roe_t = current_roe * (1 - t) + terminal_roe * t
        ni = roe_t * b
        pv += (ni - b * ke) / (1 + ke) ** year
        b += ni * (1 - payout) if ni >= 0 else ni
        if b <= 0:
            return None
    # Steady-state residual income grows with book value at g.
    ri_next = b * (1 + g) * (terminal_roe - ke)
    terminal_pv = (ri_next / (ke - g)) / (1 + ke) ** 10
    return max(0.0, (book + pv + terminal_pv) / s.shares)


def justified_pb_value(s: Snapshot, f: dict, m: dict, c: dict, ke: float) -> float | None:
    book, roe = f.get("book"), m.get("roe")
    if book is None or book <= 0 or roe is None or roe <= 0:
        return None
    normalized_roe = min(roe, .30)
    g = min(c["g"], ke - .02, normalized_roe * .65)
    if g < 0 or ke <= g:
        return None
    return max(0.0, ((normalized_roe - g) / (ke - g)) * book / s.shares)


def get_peer_multiples(s: Snapshot, market: str) -> tuple[dict, int]:
    if s.data_source != "Yahoo Finance via yfinance" or s.industry == "Unavailable":
        return {}, 0
    if s.category == "Conglomerate":
        s.warnings.append("SOTP for conglomerates is unavailable; no unrelated segment peers are blended into the value.")
        return {}, 0
    region = "USA" if market in {"S&P 500", "NASDAQ"} else market
    candidates = PEER_CANDIDATES.get(region, {}).get(s.category, [])
    suffix = MARKETS[market]["suffix"]
    candidates = [t + suffix for t in candidates if (t + suffix).upper() != s.symbol.upper()]
    candidates = candidates[:14]
    multiples: dict[str, list[float]] = {"P/E": [], "Peer P/B": [], "EV/EBITDA": [], "EV/Sales": []}
    qualified = 0
    for ticker in candidates:
        try:
            info = yf.Ticker(ticker).get_info()
        except Exception:
            continue
        if str(info.get("industry", "")).lower() != s.industry.lower():
            continue
        if info.get("currency") != s.currency or (info.get("financialCurrency") not in (None, s.currency)):
            continue
        qualified += 1
        for key, raw, lo, hi in (
            ("P/E", "trailingPE", 1, 100),
            ("Peer P/B", "priceToBook", .1, 20),
            ("EV/EBITDA", "enterpriseToEbitda", 1, 60),
            ("EV/Sales", "enterpriseToRevenue", .1, 30),
        ):
            val = n(info.get(raw))
            if val is not None and lo <= val <= hi:
                multiples[key].append(val)
    # Each specific multiple needs 3 companies. Fallback lists are not
    # silently broadened to incomparable industry groups.
    return ({k: float(np.median(v)) for k, v in multiples.items() if len(v) >= 3}, qualified)


def relative_values(s: Snapshot, f: dict, m: dict, multiples: dict) -> dict:
    result = {}
    earnings = f["earnings"]
    ebitda = f["ebitda"]
    if s.category == "Cyclical":
        if m["earnings"] is not None and m["earnings"] > 0:
            earnings = m["earnings"]
        if m["ebitda"] is not None and m["ebitda"] > 0:
            ebitda = m["ebitda"]
    if earnings is not None and earnings > 0 and "P/E" in multiples:
        result["P/E"] = earnings / s.shares * multiples["P/E"]
    if f["book"] is not None and f["book"] > 0 and "Peer P/B" in multiples:
        result["Peer P/B"] = f["book"] / s.shares * multiples["Peer P/B"]
    if ebitda is not None and ebitda > 0 and "EV/EBITDA" in multiples:
        result["EV/EBITDA"] = bridge_to_equity(ebitda * multiples["EV/EBITDA"], s, f)
    if f["revenue"] is not None and f["revenue"] > 0 and "EV/Sales" in multiples:
        result["EV/Sales"] = bridge_to_equity(f["revenue"] * multiples["EV/Sales"], s, f)
    return result


def combine(s: Snapshot, methods: dict[str, float | None]) -> tuple[float, list[dict], float]:
    weights = WEIGHTS[s.category]
    valid = {k: (n(methods.get(k)), weight) for k, weight in weights.items() if n(methods.get(k)) is not None and n(methods[k]) >= 0}
    if not valid and s.category == "Fintech" and n(methods.get("EV/Sales")) is not None:
        valid = {"EV/Sales": (methods["EV/Sales"], 1.0)}
    if not valid:
        raise ValueError("Insufficient trustworthy financial data for an automatic fair-price estimate. No price has been invented.")
    coverage = sum(weight for _, weight in valid.values())
    breakdown = [{"Method": key, "Fair value": price, "Applied weight": weight / coverage}
                 for key, (price, weight) in valid.items()]
    weighted = sum(item["Fair value"] * item["Applied weight"] for item in breakdown)
    if coverage < .75:
        s.warnings.append(f"Only {coverage:.0%} of the intended method weights were available; missing weights were redistributed.")
    if len(valid) == 1:
        s.warnings.append("Only one valuation method was available: low confidence in the point estimate.")
    return weighted, breakdown, coverage


def calculate(market: str, ticker: str) -> dict:
    """Perform live retrieval and return a serializable report for Streamlit."""
    if market not in MARKETS:
        raise ValueError("Choose a valid market.")
    s = fetch_snapshot(market, ticker)
    if s.category == "REIT":
        raise ValueError("This stock is a REIT. Reliable AFFO/NAV valuation is not available from the free source; a dividend-only guess is deliberately not returned.")
    c = MARKETS[market]
    f = financials_from(s)
    m = metrics_from(s, c["tax"])
    ke, wacc, capital = cost_of_capital(s, f, c)
    methods: dict[str, float | None] = {}
    details = {}
    if s.category in FINANCIAL_TYPES:
        methods["Residual income"] = residual_income_value(s, f, m, c, ke)
        methods["Justified P/B"] = justified_pb_value(s, f, m, c, ke)
    else:
        methods["DCF"], details = dcf_value(s, f, m, c, wacc)
    peer_multiples, peer_count = get_peer_multiples(s, market)
    if peer_multiples:
        methods.update(relative_values(s, f, m, peer_multiples))
    else:
        s.warnings.append("Comparable-company multiples unavailable or fewer than three valid same-industry peers.")
    fair, breakdown, coverage = combine(s, methods)
    if details.get("Terminal value contribution") is not None and details["Terminal value contribution"] > .80:
        s.warnings.append("DCF depends on terminal value for over 80% of enterprise value; very assumption-sensitive.")
    s.warnings.append("Fixed country risk-free rates, risk premiums, tax rates and sector weights are illustrative, not live estimates.")
    s.warnings.append("Future share dilution, segment SOTP and non-operating asset adjustments are not fully modeled.")
    if f.get("minority") is None or f.get("preferred") is None:
        s.warnings.append("Unreported preferred/minority equity has been assumed to be zero.")
    return {"name": s.name, "ticker": s.symbol, "market": market,
            "category": s.category, "industry": s.industry, "sector": s.sector,
            "currency": s.currency, "latest_close": s.price, "price_date": s.price_date,
            "fair_value": fair, "upside_pct": (fair / s.price - 1) * 100,
            "breakdown": breakdown, "coverage_pct": coverage * 100,
            "cost_of_equity_pct": ke * 100, "wacc_pct": wacc * 100,
            "peer_count": peer_count, "assumptions": {k: v for k, v in details.items() if k != "Forecast"},
            "forecast": details.get("Forecast", []), "warnings": list(dict.fromkeys(s.warnings)),
            "asof_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "data_source": s.data_source}