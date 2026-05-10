# Coincheck Tax Calculator

Calculates Japanese crypto tax (雑所得) from Coincheck transaction exports, using the **総平均法** (Total Average Cost) method as recommended by the NTA.

## Requirements

- Python 3.10+
- `pandas`, `requests` (see `requirements.txt`)

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Usage

1. Export your transaction history from Coincheck and place the CSV files in the `data/` folder (one file per year is fine, any naming works).
2. Run the script:

```bash
python main.py
```

The script prints a tax summary to the console and writes detailed CSV files to `output/`.

## Output

| File | Contents |
|------|----------|
| `output/summary.csv` | Annual totals: capital gains, staking/airdrop income, total 雑所得 |
| `output/{year}_transactions.csv` | Every disposal event with proceeds, cost basis, and gain/loss |
| `output/{year}_inventory.csv` | Year-end holdings and average cost per currency |

## How it works

### Cost-basis method: 総平均法

For each currency and each fiscal year, the script computes a single weighted average acquisition cost using all holdings at the start of the year plus all purchases made during the year. That average is applied uniformly to every sale or exchange during the year.

### Taxable events

| Transaction type | Treatment |
|-----------------|-----------|
| 購入 (buy with JPY) | Adds to cost basis — not taxable |
| 売却 (sell for JPY) | Taxable gain/loss |
| 交換 (crypto-to-crypto swap) | Taxable on the disposed side; acquired crypto takes FMV as new cost basis |
| 受取 (staking reward / airdrop) | Taxable income at FMV at time of receipt; FMV also becomes cost basis |
| ハードフォーク (hard fork) | Acquired at 0 cost per NTA guidance |
| 入金 / 出金 (JPY deposit/withdrawal) | Not taxable |

### Historical prices

For transactions without a JPY value in the export (staking rewards, airdrops, crypto-to-crypto exchanges), the script fetches the historical JPY price from the [CryptoCompare](https://www.cryptocompare.com/) API. Prices are cached locally in `price_cache.json` to avoid redundant API calls on subsequent runs.

## Notes

- The `data/` folder and all CSV files are gitignored — your transaction data stays local.
- If a historical price cannot be fetched (e.g. a newly listed token), the script prints a warning and uses 0 as the price. Check the warnings and adjust manually if needed.
- This tool is provided for informational purposes. For official tax filings, verify results with a licensed tax accountant (税理士).
