# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Running the calculator

```bash
source .venv/bin/activate
python main.py
```

Output is printed to stdout and CSV files are written to `output/`.

## Architecture

Everything lives in `main.py` — a single-file script with no external modules beyond `pandas`, `numpy`, and `requests`.

**Pipeline:** `load_transactions()` → `enrich_prices()` → `calculate_taxes()` → `print_report()` + `write_csv_output()`

### Key design decisions

**Cost-basis method:** 総平均法 (Total Average Cost) per fiscal year (Jan–Dec) per currency. This is a two-pass algorithm: Pass 1 computes the annual weighted average across all acquisitions; Pass 2 computes per-disposal gains using that fixed average.

**Historical prices:** Fetched from CryptoCompare (`min-api.cryptocompare.com/data/pricehistorical`) — free, no API key. Results are cached to `price_cache.json`. CoinGecko is not used (requires an API key even on the free tier).

**CSV format quirk:** The 2023 export uses `約定価格/数量` and `単価` instead of `約定代金` and `約定価格`. `load_transactions()` normalises these before concatenating all years.

**Transaction type handling:**
- `購入` / `売却` — `jpy_value = 約定代金` (already in JPY)
- `交換` — `jpy_value = inc_qty × JPY_spot_price(inc_cur)` (約定代金 is denominated in the acquired currency, not JPY)
- `受取` — FMV at receipt fetched from API; taxable income + added to cost basis
- `ハードフォーク` — 0 acquisition cost per NTA guidance
- `その他` — non-taxable inventory adjustment (e.g. hard-fork system fee); reduces quantity only

### Data files

- `data/*.csv` — Coincheck transaction exports (gitignored)
- `price_cache.json` — cached API results, keyed as `{TICKER}_{DD-MM-YYYY}`
- `output/summary.csv` — annual totals
- `output/{year}_transactions.csv` — per-disposal detail with gain/loss
- `output/{year}_inventory.csv` — year-end holdings and cost basis
