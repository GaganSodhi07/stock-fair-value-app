"""Streamlit interface for the user's ORIGINAL Colab valuation engine.

No valuation formula, sector weighting or peer-selection method is reimplemented
here. The source of truth is intelligent_stock_valuation_engine.py.
"""
import os
import pandas as pd
import streamlit as st
from intelligent_stock_valuation_engine import MARKET_CONFIG, valuation_engine

st.set_page_config(page_title="Stock Fair Value", page_icon="📈", layout="centered")
st.markdown("""
<style>
.block-container {max-width: 900px; padding-top: 2rem;}
h1 {letter-spacing: -.04em; font-weight: 750;}
.fine {color: #71717a; font-size: .83rem; margin-top: 2rem; text-align: right;}
</style>
""", unsafe_allow_html=True)

try:
    _api_key = st.secrets.get("FMP_API_KEY", "")
except Exception:
    _api_key = ""
if _api_key:
    os.environ["FMP_API_KEY"] = str(_api_key)

try:
    _indian_key = st.secrets.get("INDIANAPI_KEY", "")
except Exception:
    _indian_key = ""
if _indian_key:
    os.environ["INDIANAPI_KEY"] = str(_indian_key)

try:
    _indian_base = st.secrets.get("INDIANAPI_BASE_URL", "")
except Exception:
    _indian_base = ""
if _indian_base:
    os.environ["INDIANAPI_BASE_URL"] = str(_indian_base)

st.title("Stock Fair Value")
st.caption("Original Intelligent Stock Valuation Engine · Sector-adaptive, 10-year valuation model")

@st.cache_data(ttl=1800, show_spinner=False)
def compute(market: str, ticker: str) -> dict:
    # Runs exactly the same calculation function as the supplied notebook.
    return valuation_engine(market, ticker)

with st.form("fair_value_form"):
    market = st.selectbox("1 · Select market", list(MARKET_CONFIG.keys()))
    ticker = st.text_input("2 · Enter stock ticker", placeholder="RELIANCE, HINDCOPPER, NVDA")
    submitted = st.form_submit_button("Calculate fair value", type="primary", use_container_width=True)

if submitted:
    if not ticker.strip():
        st.warning("Enter a stock ticker.")
    else:
        with st.spinner("Fetching financial data and calculating fair value…"):
            try:
                result = compute(market, ticker.strip().upper())
            except Exception as exc:
                st.session_state.pop("valuation_result", None)
                st.error("Could not calculate fair value.")
                message = str(exc)
                if "IndianAPI" in message:
                    st.info(
                        "IndianAPI did not provide the required verified data. "
                        "Check the IndianAPI plan host, key permissions, ticker match "
                        "and whether annual statements are available. No fair value is "
                        "generated from partial or mismatched data."
                    )
                elif "FMP_PLAN_RESTRICTED" in message or "HTTP 402" in message:
                    st.info(
                        "Your FMP API key is configured, but your subscription does not "
                        "include this stock or financial-data endpoint (HTTP 402: Payment Required). "
                        "This is a provider plan restriction, not a Python calculation error. "
                        "Verify the coverage of the requested exchange and the income-statement, "
                        "balance-sheet, profile and quote endpoints before upgrading. "
                        "The FMP free tier typically does not cover NSE/BSE equities."
                    )
                elif "FMP_AUTH_ERROR" in message:
                    st.info("FMP rejected API authorization. Check the Streamlit Secrets key and provider account.")
                elif "FMP_RATE_LIMIT" in message:
                    st.info("FMP request quota has been reached. Check your FMP dashboard usage.")
                elif "YFRateLimitError" in message or "Too Many Requests" in message:
                    st.info(
                        "Yahoo Finance blocked this Streamlit Cloud server (HTTP 429). "
                        "A financial-data provider with appropriate API access is required. "
                        "Repeated retries cannot reliably remove a server-wide block."
                    )
                else:
                    st.info("Financial data could not be retrieved or validated; no fair price was invented.")
                st.caption(f"Technical detail: {type(exc).__name__}: {str(exc)[:350]}")
            else:
                st.session_state["valuation_result"] = result

if "valuation_result" in st.session_state:
    r = st.session_state["valuation_result"]
    currency = r["currency"]
    name = r["company"]
    fair = float(r["fair_value"])
    price = float(r["current_price"])
    st.subheader(name)
    st.caption(f"{r['ticker']} · {r['category']}")
    st.caption("Financial data: " + r.get("data_source", "External provider"))
    left, right = st.columns(2)
    left.metric("Estimated fair value", f"{currency}{fair:,.2f}")
    right.metric("Provider's current price", f"{currency}{price:,.2f}")
    if price > 0:
        st.metric("Fair value vs provider's price", f"{(fair / price - 1) * 100:+.2f}%")
    with st.expander("Valuation method breakdown", expanded=True):
        methods = r["methods"]
        rows = []
        for method, item in methods.items():
            rows.append({
                "Method": method.replace("_", " "),
                "Fair price": f"{currency}{item['value']:,.2f}",
                "Applied weight": f"{item['weight']:.0%}",
            })
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
        st.caption(f"WACC: {r['wacc']:.2%} · Cost of equity: {r['cost_of_equity']:.2%}")
    st.warning(
        "Research estimate only. The original notebook uses fixed risk-free rates, "
        "risk premiums, assumptions and heuristic weights. Values depend heavily on "
        "available Yahoo Finance data and have not been validated against a "
        "point-in-time historical backtest."
    )

st.markdown("<div class='fine'>PREPARE BY Gagan Sodhi, HTW Berlin, Germany</div>", unsafe_allow_html=True)
