import glob
import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime

import pandas as pd
import requests

# ── Constants ────────────────────────────────────────────────────────────────

COLUMNS = {
    '取引日時': 'datetime',
    '取引種別': 'type',
    '取引形態': 'form',
    '通貨ペア': 'pair',
    '増加通貨名': 'inc_cur',
    '増加数量': 'inc_qty',
    '減少通貨名': 'dec_cur',
    '減少数量': 'dec_qty',
    '約定代金': 'amount',
    '約定価格': 'unit_price',
    '手数料通貨': 'fee_cur',
    '手数料数量': 'fee_qty',
    '備考': 'notes',
}

T_BUY = '購入'
T_SELL = '売却'
T_EXCHANGE = '交換'
T_RECEIVE = '受取'
T_DEPOSIT = '入金'
T_WITHDRAW = '出金'
T_HARDFORK = 'ハードフォーク'
T_OTHER = 'その他'

TAXABLE_DISPOSALS = {T_SELL, T_EXCHANGE}
ACQUISITIONS = {T_BUY, T_EXCHANGE, T_RECEIVE, T_HARDFORK}

# CryptoCompare uses the same ticker symbols as Coincheck — no mapping needed.
# Tickers not found on CryptoCompare will produce a warning and use 0 as price.

CACHE_FILE = 'price_cache.json'
DATA_DIR = 'data'
OUTPUT_DIR = 'output'


# ── Data loading ─────────────────────────────────────────────────────────────

def load_transactions(data_dir: str) -> pd.DataFrame:
    frames = []
    for path in sorted(glob.glob(os.path.join(data_dir, '*.csv'))):
        df = pd.read_csv(path, encoding='utf-8-sig')
        # 2023+ CSV uses '約定価格/数量' and '単価' instead of '約定代金' and '約定価格'
        df = df.rename(columns={'約定価格/数量': '約定代金', '単価': '約定価格'})
        df = df.rename(columns={k: v for k, v in COLUMNS.items() if k in df.columns})
        frames.append(df)
    if not frames:
        raise FileNotFoundError(f'No CSV files found in {data_dir}/')
    combined = pd.concat(frames, ignore_index=True)
    combined['datetime'] = pd.to_datetime(combined['datetime'], format='%Y/%m/%d %H:%M:%S')
    for col in ('inc_qty', 'dec_qty', 'amount', 'unit_price', 'fee_qty'):
        if col in combined.columns:
            combined[col] = pd.to_numeric(combined[col], errors='coerce')
    return combined.sort_values('datetime').reset_index(drop=True)


# ── Price fetching ────────────────────────────────────────────────────────────

def load_cache() -> dict:
    if os.path.exists(CACHE_FILE):
        with open(CACHE_FILE) as f:
            return json.load(f)
    return {}


def save_cache(cache: dict) -> None:
    with open(CACHE_FILE, 'w') as f:
        json.dump(cache, f, indent=2)


def get_jpy_price(currency: str, date: datetime, cache: dict) -> float | None:
    """Fetch historical JPY price via CryptoCompare (free, no API key required)."""
    if currency == 'JPY':
        return 1.0
    date_str = date.strftime('%d-%m-%Y')
    key = f'{currency}_{date_str}'
    if key in cache:
        return cache[key]
    unix_ts = int(date.timestamp())
    url = 'https://min-api.cryptocompare.com/data/pricehistorical'
    try:
        resp = requests.get(url, params={'fsym': currency, 'tsyms': 'JPY', 'ts': unix_ts}, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        price = data.get(currency, {}).get('JPY')
        if price is None or price == 0:
            print(f'  WARNING: No JPY price for {currency} on {date_str}')
            price = None
        else:
            print(f'  {currency}/JPY on {date_str}: {price:,.2f}')
        if price is not None:
            cache[key] = price
        time.sleep(0.2)
        return price
    except Exception as exc:
        print(f'  WARNING: CryptoCompare error for {currency} on {date_str}: {exc}')
        return None


def enrich_prices(df: pd.DataFrame, cache: dict) -> pd.DataFrame:
    """Add jpy_value: the JPY amount representing each transaction's value."""
    jpy_values = []
    for _, row in df.iterrows():
        t = row['type']
        if t in (T_BUY, T_SELL):
            jpy_values.append(row['amount'])
        elif t == T_EXCHANGE:
            # 約定代金 is denominated in inc_cur, not JPY — convert via spot price
            price = get_jpy_price(row['inc_cur'], row['datetime'], cache)
            jpy_values.append(row['inc_qty'] * price if price is not None else None)
        elif t == T_RECEIVE:
            price = get_jpy_price(row['inc_cur'], row['datetime'], cache)
            jpy_values.append(row['inc_qty'] * price if price is not None else None)
        elif t in (T_HARDFORK, T_OTHER):
            jpy_values.append(0.0)
        else:
            jpy_values.append(float('nan'))
    df = df.copy()
    df['jpy_value'] = jpy_values
    return df


# ── Tax calculation (総平均法) ────────────────────────────────────────────────

@dataclass
class DisposalRecord:
    datetime: datetime
    type: str
    currency: str
    qty: float
    proceeds_jpy: float
    cost_basis_jpy: float
    gain_jpy: float
    notes: str = ''


@dataclass
class CurrencyYearResult:
    currency: str
    year: int
    qty_start: float = 0.0
    cost_start: float = 0.0
    qty_acquired: float = 0.0
    cost_acquired: float = 0.0
    avg_unit_cost: float = 0.0
    qty_disposed: float = 0.0
    total_proceeds: float = 0.0
    total_cost_basis: float = 0.0
    capital_gain: float = 0.0
    qty_end: float = 0.0
    cost_end: float = 0.0
    disposals: list = field(default_factory=list)
    staking_income: float = 0.0


def calculate_taxes(df: pd.DataFrame) -> dict:
    currencies = set()
    for col in ('inc_cur', 'dec_cur'):
        currencies.update(df[col].dropna().unique())
    currencies -= {'JPY', ''}

    years = sorted(df['datetime'].dt.year.unique())
    inventory: dict[str, tuple[float, float]] = {c: (0.0, 0.0) for c in currencies}
    results = {}

    for year in years:
        year_df = df[df['datetime'].dt.year == year]
        year_results = {}

        for currency in currencies:
            qty_start, cost_start = inventory.get(currency, (0.0, 0.0))

            # Pass 1: compute annual weighted average (総平均法)
            qty_acq = 0.0
            cost_acq = 0.0
            for _, row in year_df.iterrows():
                t = row['type']
                if pd.notna(row.get('inc_cur')) and row['inc_cur'] == currency:
                    qty = row['inc_qty'] if pd.notna(row['inc_qty']) else 0.0
                    jpy = row['jpy_value'] if pd.notna(row.get('jpy_value')) else 0.0
                    if t in (T_BUY, T_EXCHANGE, T_RECEIVE):
                        qty_acq += qty
                        cost_acq += float(jpy)
                    elif t == T_HARDFORK:
                        qty_acq += qty
                        # NTA guidance: hard fork tokens acquired at 0 cost

            total_qty = qty_start + qty_acq
            total_cost = cost_start + cost_acq
            avg_unit_cost = (total_cost / total_qty) if total_qty > 0 else 0.0

            # Pass 2: compute gain/loss on each disposal
            disposals = []
            total_disposed = 0.0
            total_proceeds = 0.0
            staking_income = 0.0

            for _, row in year_df.iterrows():
                t = row['type']

                if t == T_RECEIVE and pd.notna(row.get('inc_cur')) and row['inc_cur'] == currency:
                    jpy = row['jpy_value'] if pd.notna(row.get('jpy_value')) else 0.0
                    staking_income += float(jpy)

                if pd.notna(row.get('dec_cur')) and row['dec_cur'] == currency:
                    qty = row['dec_qty'] if pd.notna(row['dec_qty']) else 0.0
                    jpy = row['jpy_value'] if pd.notna(row.get('jpy_value')) else 0.0
                    jpy = float(jpy)

                    if t in TAXABLE_DISPOSALS:
                        cost_basis = avg_unit_cost * qty
                        disposals.append(DisposalRecord(
                            datetime=row['datetime'], type=t, currency=currency,
                            qty=qty, proceeds_jpy=jpy, cost_basis_jpy=cost_basis,
                            gain_jpy=jpy - cost_basis, notes=str(row.get('notes', '')),
                        ))
                        total_disposed += qty
                        total_proceeds += jpy

                    elif t == T_OTHER:
                        # Non-taxable inventory adjustment (e.g. hard-fork system fee)
                        total_disposed += qty

            capital_gain = sum(d.gain_jpy for d in disposals)
            raw_qty_end = total_qty - total_disposed
            if raw_qty_end < -1e-9:
                print(f'  WARNING: {currency} {year}: inventory went negative ({raw_qty_end:.8f}); check for untracked deposits')
            qty_end = max(raw_qty_end, 0.0)
            cost_end = avg_unit_cost * qty_end

            had_activity = qty_acq > 0 or total_disposed > 0 or qty_start > 1e-12
            if had_activity:
                year_results[currency] = CurrencyYearResult(
                    currency=currency, year=year,
                    qty_start=qty_start, cost_start=cost_start,
                    qty_acquired=qty_acq, cost_acquired=cost_acq,
                    avg_unit_cost=avg_unit_cost,
                    qty_disposed=total_disposed, total_proceeds=total_proceeds,
                    total_cost_basis=avg_unit_cost * total_disposed,
                    capital_gain=capital_gain,
                    qty_end=qty_end, cost_end=cost_end,
                    disposals=disposals, staking_income=staking_income,
                )

            inventory[currency] = (qty_end, cost_end)

        results[year] = {
            'currencies': year_results,
            'total_proceeds': sum(r.total_proceeds for r in year_results.values()),
            'total_cost_basis': sum(r.total_cost_basis for r in year_results.values()),
            'capital_gains': sum(r.capital_gain for r in year_results.values()),
            'staking_income': sum(r.staking_income for r in year_results.values()),
        }

    return results


# ── Report output ─────────────────────────────────────────────────────────────

def print_report(results: dict) -> None:
    SEP = '=' * 72
    print(f'\n{SEP}')
    print('  Crypto Tax Report  /  暗号資産損益計算 (総平均法)')
    print(SEP)

    for year, data in sorted(results.items()):
        print(f'\n── {year} ' + '─' * 60)
        cur_data = data['currencies']

        active = {c: r for c, r in cur_data.items() if r.qty_disposed > 0}
        if active:
            print(f'\n  {"Currency":<6}  {"Avg Cost JPY":>14}  {"Qty Disposed":>16}  '
                  f'{"Proceeds JPY":>12}  {"Cost Basis JPY":>14}  {"Gain/Loss JPY":>13}')
            print('  ' + '-' * 84)
            for cur, r in sorted(active.items()):
                print(f'  {cur:<6}  {r.avg_unit_cost:>14,.2f}  {r.qty_disposed:>16.8f}  '
                      f'{r.total_proceeds:>12,.0f}  {r.total_cost_basis:>14,.0f}  '
                      f'{r.capital_gain:>+13,.0f}')

        total = data['capital_gains'] + data['staking_income']
        print(f'\n  Capital gains / 譲渡益:    {data["capital_gains"]:>12,.0f} JPY')
        print(f'  Staking & airdrop income:  {data["staking_income"]:>12,.0f} JPY')
        print(f'  Total 雑所得:              {total:>12,.0f} JPY')

        if total != 0:
            jpy_in  = data['total_proceeds'] + data['staking_income']
            jpy_exp = data['total_cost_basis']
            print(f'\n  e-Tax  雑所得 → その他:')
            print(f'    収入金額:  {jpy_in:>12,.0f} JPY  (sales {data["total_proceeds"]:,.0f} + staking {data["staking_income"]:,.0f})')
            print(f'    必要経費:  {jpy_exp:>12,.0f} JPY')
            print(f'    所得金額:  {total:>12,.0f} JPY')

        holdings = {c: r for c, r in cur_data.items() if r.qty_end > 1e-12}
        if holdings:
            print(f'\n  Holdings at {year}-12-31:')
            print(f'  {"Currency":<6}  {"Qty":>18}  {"Total Cost JPY":>16}  {"Avg Cost JPY":>14}')
            print('  ' + '-' * 62)
            for cur, r in sorted(holdings.items()):
                print(f'  {cur:<6}  {r.qty_end:>18.8f}  {r.cost_end:>16,.0f}  {r.avg_unit_cost:>14,.2f}')

    print(f'\n{SEP}')
    print('  GRAND TOTALS / 合計')
    print(SEP)
    total_cap = sum(d['capital_gains'] for d in results.values())
    total_stak = sum(d['staking_income'] for d in results.values())
    print(f'  Capital gains (all years):    {total_cap:>12,.0f} JPY')
    print(f'  Staking/airdrop (all years):  {total_stak:>12,.0f} JPY')
    print(f'  Total 雑所得 (all years):     {total_cap + total_stak:>12,.0f} JPY')
    print(SEP)


def write_csv_output(results: dict, output_dir: str) -> None:
    os.makedirs(output_dir, exist_ok=True)

    summary = []
    for year, data in sorted(results.items()):
        total = data['capital_gains'] + data['staking_income']
        summary.append({
            'year': year,
            'capital_gains_jpy': round(data['capital_gains']),
            'staking_income_jpy': round(data['staking_income']),
            'total_miscellaneous_income_jpy': round(total),
        })
    pd.DataFrame(summary).to_csv(os.path.join(output_dir, 'summary.csv'), index=False)

    for year, data in sorted(results.items()):
        tx_rows = []
        for cur, r in sorted(data['currencies'].items()):
            for d in r.disposals:
                tx_rows.append({
                    'datetime': d.datetime,
                    'type': d.type,
                    'currency': d.currency,
                    'qty_disposed': d.qty,
                    'proceeds_jpy': round(d.proceeds_jpy, 2),
                    'avg_cost_per_unit_jpy': round(r.avg_unit_cost, 4),
                    'cost_basis_jpy': round(d.cost_basis_jpy, 2),
                    'gain_loss_jpy': round(d.gain_jpy, 2),
                    'notes': d.notes,
                })
        if tx_rows:
            pd.DataFrame(tx_rows).to_csv(
                os.path.join(output_dir, f'{year}_transactions.csv'), index=False)

        inv_rows = []
        for cur, r in sorted(data['currencies'].items()):
            if r.qty_end > 1e-12:
                inv_rows.append({
                    'currency': cur,
                    'qty_end_of_year': r.qty_end,
                    'total_cost_jpy': round(r.cost_end, 2),
                    'avg_unit_cost_jpy': round(r.avg_unit_cost, 4),
                })
        if inv_rows:
            pd.DataFrame(inv_rows).to_csv(
                os.path.join(output_dir, f'{year}_inventory.csv'), index=False)

    print(f'CSV files written to {output_dir}/')


# ── Entry point ───────────────────────────────────────────────────────────────

def main():
    print('Loading transactions...')
    df = load_transactions(DATA_DIR)
    print(f'Loaded {len(df)} transactions ({df["datetime"].dt.year.nunique()} years)')

    print('\nFetching missing JPY prices from CryptoCompare...')
    cache = load_cache()
    df = enrich_prices(df, cache)
    save_cache(cache)

    print('\nCalculating taxes (総平均法)...')
    results = calculate_taxes(df)

    print_report(results)
    write_csv_output(results, OUTPUT_DIR)


if __name__ == '__main__':
    main()
