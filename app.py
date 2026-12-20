"""Streamlit frontend: two inputs only (market and ticker)."""

import pandas as pd
import streamlit as st
from valuation import MARKETS, calculate

st.set_page_config(page_title="Fair Value | Stock Valuation", page_icon="📈", layout="centered")

st.markdown("""
<style>
.block-container {max-width: 950px; padding-top: 2.2rem; padding-bottom: 2rem;}
[data-testid="stAppViewContainer"] {background: #fcfcfd;}
h1, h2, h3 {letter-spacing: -.035em;}
.hero {border: 1px solid #e4e4e7; border-radius: 16px; padding: 1.3rem 1.5rem; background: white; margin: 1rem 0;}
.muted {color: #71717a; font-size: .94rem;}
.footer {color: #92929d; font-size: .78rem; text-align: right; margin-top: 3rem;}
</style>
""", unsafe_allow_html=True)

st.title("Stock Fair Value")
st.caption("Sector-adaptive valuation · 10-year DCF, residual income and same-industry comparisons")

@st.cache_data(ttl=3600, show_spinner=False)
def cached_calculation(market: str, ticker: str) -> dict:
    return calculate(market, ticker)

with st.form("valuation", border=True):
    market = st.selectbox("1 · Select market", list(MARKETS), index=0)
    ticker = st.text_input("2 · Enter stock ticker", placeholder="e.g. RELIANCE, MSFT, NVDA, SAP")
    submitted = st.form_submit_button("Calculate fair value", type="primary", use_container_width=True)

if submitted:
    if not ticker.strip():
        st.warning("Enter a stock ticker to continue.")
    else:
        try:
            with st.spinner("Retrieving financial statements and estimating fair value…"):
                st.session_state["result"] = cached_calculation(market, ticker.strip().upper())
            st.session_state["selected"] = (market, ticker.strip().upper())
        except Exception as exc:
            st.session_state.pop("result", None)
            st.error(f"Valuation unavailable: {exc}")
            st.info("Yahoo Finance often blocks shared cloud IP addresses. For reliable access, set an authorised FMP_API_KEY in Streamlit App Secrets (the FMP free tier typically covers US stocks only). No fair price is fabricated when data is unavailable.")

if "result" in st.session_state:
    r = st.session_state["result"]
    code = {"INR": "₹", "USD": "$", "EUR": "€"}.get(r["currency"], r["currency"] + " ")
    st.markdown(f"### {r['name']}")
    st.caption(f"{r['ticker']}  ·  {r['category']}  ·  {r['industry']}")

    st.markdown("**VALUATION RESULT · PRICE PER SHARE**")
    a, b = st.columns(2)
    a.metric("Estimated fair value", f"{code}{r['fair_value']:,.2f}", help="Model-based estimate, not a guaranteed market price.")
    b.metric("Latest available share price", f"{code}{r['latest_close']:,.2f}", help=f"Price dated {r['price_date']}; quote delay depends on provider.")
    st.metric("Fair value vs latest close", f"{r['upside_pct']:+.1f}%", help="Fair value divided by closing price, minus 1. Not a return forecast.")
    st.caption(f"Price date: {r['price_date']} · Financial data: {r['data_source']} · Calculated {r['asof_utc']}")

    with st.expander("How the fair value was calculated", expanded=True):
        st.write("The model values the business using methods applicable to its industry, then combines the usable estimates using predefined sector weights.")
        frame = pd.DataFrame(r["breakdown"])
        frame["Fair value"] = frame["Fair value"].map(lambda x: f"{code}{x:,.2f}")
        frame["Applied weight"] = frame["Applied weight"].map(lambda x: f"{x:.0%}")
        st.dataframe(frame, hide_index=True, use_container_width=True)
        st.caption(f"Original method-weight coverage before redistribution: {r['coverage_pct']:.0f}% · Qualified same-industry peer count: {r['peer_count']}")
        st.caption(f"Discount rates — WACC: {r['wacc_pct']:.2f}% · Cost of equity: {r['cost_of_equity_pct']:.2f}%")
        if r["assumptions"]:
            st.markdown("**DCF assumptions**")
            display_assumptions = {}
            for key, value in r["assumptions"].items():
                if value is None:
                    continue
                if key in {"Revenue growth", "Normalized EBIT margin", "Terminal ROIC", "Terminal growth", "Terminal value contribution"}:
                    display_assumptions[key] = f"{value:.2%}"
                else:
                    display_assumptions[key] = f"{value:.2f}"
            st.table(pd.DataFrame(list(display_assumptions.items()), columns=["Assumption", "Value"]))

    with st.expander("Data quality and important limitations", expanded=False):
        for warning in r["warnings"]:
            st.write("• " + warning)
        st.write("Intrinsically calculated estimates and peer-relative values are not interchangeable. Sector weights are heuristic and have not been backtested.")
        st.write("A conglomerate needs proper segment-level SOTP for a rigorous valuation; a financial firm requires careful regulatory and capital analysis.")
        st.write("Yahoo Finance data can be delayed, incomplete or blocked by Streamlit Cloud. A separate licensed API may be required. The model does not place trades or provide personalized investment advice.")

st.markdown("<div class='footer'>Research prototype · No investment recommendation</div>", unsafe_allow_html=True)