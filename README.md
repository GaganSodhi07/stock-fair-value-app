# Stock Fair Value — Streamlit

A Streamlit frontend that calls the **original user's Colab `valuation_engine()` directly**. Its financial models, sector weights and fair-value formulas have not been replaced.

## Why every ticker showed `YFRateLimitError`

Yahoo Finance frequently returns HTTP 429 (Too Many Requests) from shared cloud hosting addresses. This failure is upstream of valuation and cannot be reliably fixed with extra retries, delays, spoofed browser headers, or ticker changes.

## Reliable hosted deployment — API key

## IndianAPI (NSE / BSE): FREE key setup

IndianAPI is used **first** for NSE/BSE when an `INDIANAPI_KEY` secret is present.
In Streamlit Community Cloud, open **Manage app → Settings → Secrets** and add:

```toml
INDIANAPI_KEY = "PASTE_YOUR_INDIANAPI_KEY_HERE"
```

Free and Hobby plans normally use `https://stock.indianapi.in` automatically.
For Developer, Growth Analyst or Pro plans, also add the host that matches
your subscription:

```toml
INDIANAPI_BASE_URL = "https://dev.indianapi.in"
```

Your FMP key can stay for US stocks, and does not need to be deleted.
Never reveal either secret in GitHub or chat.

IndianAPI stock statements may only contain one annual fiscal period for some
companies. If the original valuation requires more years than the API provides,
the app will stop with an explicit missing-history error instead of fabricating
years or calling the output a reliable fair value. Quote values may be delayed.
We have not yet verified access to live IndianAPI responses with your private key.

## Other provider: FMP

The app now supports [Financial Modeling Prep](https://site.financialmodelingprep.com/developer/docs/quickstart) (FMP) as a licensed data provider. Configure an appropriate subscription with market coverage for **your exchange and financial statements**. FMP free access is generally for US listings; **NSE/BSE support may require an eligible paid international plan**. Verify coverage and public-display licensing before purchasing.

1. Obtain an FMP API key.
2. Open the deployed app in Streamlit Community Cloud.
3. Open **Manage app → Settings → Secrets**.
4. Paste this line, substituting your secret:
   ```toml
   FMP_API_KEY = "YOUR_ACTUAL_KEY_HERE"
   ```
5. Save and reboot the app, then try a ticker supported by the subscription.

**Do not commit secrets into your public GitHub repository**; the API key is read using `st.secrets`.

If no key is configured, the app continues to try Yahoo Finance. If Yahoo blocks the server, it reports the access error rather than producing an invented fair value.

### Accuracy and model limitations

- The existing Colab code determines markets (NSE, BSE, US), sector, DCF, residual income, P/E, P/B, EV multiples and the original model weights.
- The FMP adapter maps its official income-statement, balance-sheet, quote and profile endpoints to the same financial fields expected by the original engine. Calculated values **can differ from Colab** if the providers return different fiscal periods, statements or share counts.
- When FMP is selected, Yahoo-based peer discovery is disabled, rather than fetching data from a source known to be blocked. The original weight-reallocation method then applies to the valuation methods that remain available. The result may rely on only one method; treat it as lower-confidence.
- Missing cash, debt, share count or sufficient financial years cause a transparent error.
- Assumed discount rates, terminal growth rates, tax rates and valuation weights are not dynamically calibrated or backtested.
- This application is a research tool and does not provide personal investment advice.

Data-provider: [FMP](https://site.financialmodelingprep.com/developer/docs/quickstart). Secrets instructions: [Streamlit](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/secrets-management).

Prepared by Gagan Sodhi, HTW Berlin, Germany.
