"""IndianAPI NSE/BSE adapter for the *original* stock valuation engine.

The /stock endpoint returns financials[].stockFinancialMap.INC/BAL/CAS in
INR crore; marketCap is INR crore and price is INR/share. Consequently,
shares must be in crore for financials / shares to produce INR/share.

No financial figure is guessed: unavailable essential fields fail closed.
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import requests


HOSTS = {
    "https://stock.indianapi.in",
    "https://dev.indianapi.in",
    "https://analyst.indianapi.in",
    "https://pro.indianapi.in",
}


def configured():
    return bool(os.environ.get("INDIANAPI_KEY", "").strip())


def numeric(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(str(value).replace(",", "").strip())
        return number if np.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def clean_name(value):
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def stock_lookup(symbol):
    key = os.environ.get("INDIANAPI_KEY", "").strip()
    if not key:
        raise ValueError("INDIANAPI_KEY is missing from Streamlit Secrets.")
    host = os.environ.get("INDIANAPI_BASE_URL", "https://stock.indianapi.in").rstrip("/")
    if host not in HOSTS:
        raise ValueError("INDIANAPI_BASE_URL must be an official IndianAPI host.")
    ticker = symbol.removesuffix(".NS").removesuffix(".BO")
    try:
        response = requests.get(
            host + "/stock",
            params={"symbol": ticker},
            headers={"X-Api-Key": key, "Accept": "application/json"},
            timeout=28,
        )
    except requests.RequestException as exc:
        raise ValueError("IndianAPI is not reachable from the app server.") from exc
    if not response.ok:
        detail = (response.text or "")[:140]
        raise ValueError(
            f"IndianAPI HTTP {response.status_code}: {detail}. "
            "Check the API key, subscription, host and quota."
        )
    try:
        data = response.json()
    except ValueError as exc:
        raise ValueError("IndianAPI returned a non-JSON response.") from exc
    if not isinstance(data, dict):
        raise ValueError("IndianAPI returned an unexpected payload.")
    if data.get("error"):
        raise ValueError("IndianAPI: " + str(data["error"])[:160])
    return data


def find(record, *keys):
    """Exact normalized field lookup; never match similarly named metrics."""
    if not isinstance(record, dict):
        return None
    lookup = {clean_name(k): v for k, v in record.items()}
    for key in keys:
        value = numeric(lookup.get(clean_name(key)))
        if value is not None:
            return value
    return None


def entries(items):
    if not isinstance(items, list):
        return {}
    result = {}
    for item in items:
        if isinstance(item, dict) and item.get("key"):
            k = clean_name(item["key"])
            v = numeric(item.get("value"))
            if v is not None:
                result[k] = v
    return result


def get(statement, *aliases):
    for key in aliases:
        value = statement.get(clean_name(key))
        if value is not None:
            return value
    return None


def statements(payload):
    records = payload.get("financials")
    if not isinstance(records, list) or not records:
        records = payload.get("stockFinancialData")
    if not isinstance(records, list):
        raise ValueError("IndianAPI has not supplied historical company statements.")

    income_by_date = {}
    balance_by_date = {}
    for period in records:
        if not isinstance(period, dict) or str(period.get("Type", "")).lower() != "annual":
            continue
        date = pd.to_datetime(period.get("EndDate"), errors="coerce")
        financial = period.get("stockFinancialMap")
        if pd.isna(date) or not isinstance(financial, dict):
            continue
        inc = entries(financial.get("INC"))
        bal = entries(financial.get("BAL"))
        cas = entries(financial.get("CAS"))

        revenue = get(inc, "TotalRevenue", "Revenue")
        ebit = get(inc, "OperatingIncome")
        income = get(inc, "NetIncome", "NetIncomeAvailableToCommon")
        interest = get(inc, "InterestExpense", "InterestExpenses")
        depreciation = get(inc, "Depreciation/Amortization", "Depreciation/Depletion")
        if depreciation is None:
            depreciation = get(cas, "Depreciation/Depletion")

        ebitda = get(inc, "EBITDA")
        if ebitda is None and ebit is not None and depreciation is not None:
            ebitda = ebit + depreciation

        cash = get(bal, "CashandShortTermInvestments")
        if cash is None:
            cash_base = get(bal, "Cash")
            short_inv = get(bal, "ShortTermInvestments")
            if cash_base is not None and short_inv is not None:
                cash = cash_base + short_inv

        debt = get(bal, "TotalDebt")
        if debt is None:
            long_debt = get(bal, "TotalLongTermDebt", "LongTermDebt")
            current_debt = get(bal, "CurrentPortofLTDebt/CapitalLeases",
                               "CurrentPortionOfLongTermDebt")
            if long_debt is not None and current_debt is not None:
                debt = long_debt + current_debt

        equity = get(bal, "TotalEquity", "TotalStockholdersEquity", "ShareholdersEquity")
        minority = get(bal, "MinorityInterest")
        preferred = get(bal, "PreferredStock")

        income_by_date[date] = {
            "Total Revenue": revenue,
            "Operating Income": ebit,
            "EBIT": ebit,
            "EBITDA": ebitda,
            "Net Income": income,
            "Net Income Common Stockholders": income,
            "Interest Expense": interest,
        }
        balance_by_date[date] = {
            "Common Stock Equity": equity,
            "Stockholders Equity": equity,
            "Total Debt": debt,
            "Cash Cash Equivalents And Short Term Investments": cash,
            "Cash And Cash Equivalents": cash,
            "Minority Interest": minority,
            "Preferred Stock": preferred,
        }

    if len(income_by_date) < 3 or len(balance_by_date) < 3:
        raise ValueError(
            "IndianAPI provided fewer than 3 usable annual financial statements. "
            "The original valuation model requires several reporting years."
        )

    income = pd.DataFrame(income_by_date).sort_index(axis=1, ascending=False)
    balance = pd.DataFrame(balance_by_date).sort_index(axis=1, ascending=False)
    latest = income.columns[0]
    if pd.Timestamp.now() - latest > pd.Timedelta(days=650):
        raise ValueError("IndianAPI annual financial statements are too old.")
    return income, balance


def curated_peers(payload, company_name):
    profile = payload.get("companyProfile") or {}
    peer_list = profile.get("peerCompanyList") or []
    if not isinstance(peer_list, list):
        return {}
    pe_values, pb_values = [], []
    for p in peer_list:
        if not isinstance(p, dict):
            continue
        if clean_name(p.get("companyName")) == clean_name(company_name):
            continue
        pe = numeric(p.get("priceToEarningsValueRatio"))
        pb = numeric(p.get("priceToBookValueRatio"))
        if pe is not None and 1 <= pe <= 100:
            pe_values.append(pe)
        if pb is not None and 0.1 <= pb <= 20:
            pb_values.append(pb)
    return {
        **({"PE": float(np.median(pe_values))} if len(pe_values) >= 3 else {}),
        **({"PB": float(np.median(pb_values))} if len(pb_values) >= 3 else {}),
    }


def load_original_engine(symbol, config):
    """Supply the original engine's load_company() dictionary without altering maths."""
    if config.get("region") != "in":
        raise ValueError("IndianAPI supports NSE and BSE stocks only.")
    payload = stock_lookup(symbol)
    profile = payload.get("companyProfile") or {}
    ticker = symbol.rsplit(".", 1)[0].upper()
    nse_code = str(profile.get("exchangeCodeNse") or "").strip().upper()
    bse_code = str(profile.get("exchangeCodeBse") or "").strip().upper()
    # The vendor's stock endpoint is a fuzzy search: reject wrong-company matches.
    if ticker not in {nse_code, bse_code}:
        raise ValueError(
            f"IndianAPI resolved {ticker} to NSE={nse_code or '?'} / "
            f"BSE={bse_code or '?'}. Refusing to value the wrong stock."
        )
    prices = payload.get("currentPrice") or {}
    exchange = "BSE" if symbol.endswith(".BO") else "NSE"
    price = numeric(prices.get(exchange))
    if price is None or price <= 0:
        raise ValueError(f"IndianAPI did not return a positive {exchange} price.")
    income, balance = statements(payload)

    reuse = payload.get("stockDetailsReusableData") or {}
    cap = find(reuse, "marketCap")
    peers = profile.get("peerCompanyList") or []
    if cap is None:
        for p in peers:
            if isinstance(p, dict) and clean_name(p.get("companyName")) == clean_name(payload.get("companyName")):
                cap = numeric(p.get("marketCap"))
                break
    # The /stock response sometimes omits stockDetailsReusableData, but the
    # annual BAL statement provides TotalCommonSharesOutstanding (crore shares).
    # Use the latest such figure when it is available; do not infer a missing
    # market cap from unrelated peer-company records.
    annual_shares = None
    financials = payload.get("financials") or []
    for period in sorted(
        (v for v in financials if isinstance(v, dict) and str(v.get("Type", "")).lower() == "annual"),
        key=lambda item: str(item.get("EndDate") or ""),
        reverse=True,
    ):
        annual_shares = get(
            entries((period.get("stockFinancialMap") or {}).get("BAL")),
            "TotalCommonSharesOutstanding",
        )
        if annual_shares is not None and annual_shares > 0:
            break

    if annual_shares is not None and annual_shares > 0:
        shares = annual_shares
    elif cap is not None and cap > 0:
        shares = cap / price  # Crore shares; market cap is INR crore.
    else:
        raise ValueError(
            "IndianAPI provided neither a usable total common share count "
            "nor a company market capitalization. Cannot price a share safely."
        )
    if shares <= 0 or not np.isfinite(shares):
        raise ValueError("Invalid reported share count.")
    if cap is None:
        cap = shares * price
    elif abs(cap / (shares * price) - 1) > 0.25:
        raise ValueError(
            "IndianAPI company market capitalization and reported common shares disagree "
            "by over 25%; possible corporate actions or stale fundamentals."
        )
    # Integrity check against independently reported share counts when available.
    for peer in peers:
        if isinstance(peer, dict) and clean_name(peer.get("companyName")) == clean_name(payload.get("companyName")):
            reported_shares = numeric(peer.get("totalSharesOutstanding"))
            if reported_shares and abs(reported_shares / shares - 1) > .15:
                raise ValueError(
                    "Share count disagrees with provider's market capitalization. "
                    "Refusing ambiguous ₹ crore/share units."
                )
            break

    name = str(payload.get("companyName") or ticker)
    industry = str(payload.get("industry") or profile.get("mgIndustry") or "Unknown")
    sector = str(profile.get("mgSector") or "Unknown")
    info = {
        "longName": name, "sector": sector, "industry": industry,
        "sharesOutstanding": shares, "marketCap": cap,
    }
    from intelligent_stock_valuation_engine import classify_company, latest, first_valid
    return {
        "stock": None, "info": info,
        "symbol": symbol, "name": name, "sector": sector, "industry": industry,
        "category": classify_company(info, symbol),
        "price": price, "shares": shares, "market_cap": cap,
        "revenue": latest(income, "Total Revenue"),
        "ebit": latest(income, "Operating Income"),
        "ebitda": latest(income, "EBITDA"),
        "net_income": latest(income, "Net Income"),
        "debt": latest(balance, "Total Debt"),
        "cash": latest(balance, "Cash Cash Equivalents And Short Term Investments"),
        "preferred": first_valid(latest(balance, "Preferred Stock"), 0),
        "minority": first_valid(latest(balance, "Minority Interest"), 0),
        "book_equity": latest(balance, "Common Stock Equity"),
        "annual_income": income, "annual_balance": balance,
        "__indian_api_peer_multiples": curated_peers(payload, name),
        "__data_source": "IndianAPI /stock (INR crore statements)",
    }
