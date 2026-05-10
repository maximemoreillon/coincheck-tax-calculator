# Selling checklist

Steps to follow when selling and filing 確定申告.

## 1. Run the calculator

Export the full-year transaction history from Coincheck, drop the CSV in `data/`, and run:

```bash
source .venv/bin/activate
python main.py
```

Check `output/summary.csv` for the year's 雑所得 total. If it exceeds **200,000 JPY**, you must file.

## 2. What to enter in e-Tax

Under **雑所得 → その他**:

| Field | Value |
|-------|-------|
| 収入金額 | Total proceeds from all sales (JPY received) |
| 必要経費 | Total cost basis (`output/{year}_inventory.csv` → `total_cost_jpy` for sold currencies) |
| 所得金額 | 収入金額 − 必要経費 |

The script prints the e-Tax fields directly in the console output. Example:

```
  Capital gains / 譲渡益:       550,000 JPY
  Staking & airdrop income:      50,000 JPY
  Total 雑所得:                 600,000 JPY

  e-Tax  雑所得 → その他:
    収入金額:     1,500,000 JPY  (sales 1,450,000 + staking 50,000)
    必要経費:       900,000 JPY
    所得金額:       600,000 JPY
```

Copy the three values under `e-Tax` directly into the corresponding fields in e-Tax. Staking rewards are added to **収入金額** (not 必要経費) because they are income, not a cost.
