import pandas as pd
import numpy as np
from datetime import datetime, timedelta

# ─── НАСТРОЙКИ ────────────────────────────────────────────────────────────────
FRACTAL_LOOKBACK = 60
SYMBOLS = ['NQ', 'ES']

# ─── ГЕНЕРАЦИЯ СИНТЕТИЧЕСКИХ 1-МИНУТНЫХ ДАННЫХ ───────────────────────────────
def generate_futures(name, start_price, tick_size, volatility_pct, days=7, seed=42):
    np.random.seed(seed)
    bars = []
    base = datetime(2026, 5, 19, 9, 30)
    for d in range(days):
        day = base + timedelta(days=d)
        if day.weekday() >= 5:
            continue
        for m in range(390):
            bars.append(day + timedelta(minutes=m))

    n = len(bars)
    sigma = volatility_pct / 100 / np.sqrt(252 * 390)
    returns = np.random.normal(0, sigma, n)

    for i in range(n):
        minute = i % 390
        if minute < 30 or minute > 360:
            returns[i] *= 1.8

    closes = start_price * np.exp(np.cumsum(returns))

    intrabar = np.abs(np.random.normal(0, sigma * 0.6, n)) * start_price
    highs  = closes + intrabar
    lows   = closes - intrabar
    opens  = np.roll(closes, 1)
    opens[0] = start_price

    df = pd.DataFrame({
        'open':   opens,
        'high':   highs,
        'low':    lows,
        'close':  closes,
        'volume': np.random.randint(500, 5000, n),
    }, index=pd.DatetimeIndex(bars))

    for col in ['open', 'high', 'low', 'close']:
        df[col] = (df[col] / tick_size).round() * tick_size

    return df

PARAMS = {
    'NQ': dict(start_price=21500, tick_size=0.25, volatility_pct=18, seed=1),
    'ES': dict(start_price=5850,  tick_size=0.25, volatility_pct=14, seed=2),
}

print("Генерирую синтетические данные (7 торговых дней, 1-мин)...")
dfs = {}
for name in SYMBOLS:
    df = generate_futures(name, **PARAMS[name])
    dfs[name] = df
    print(f"{name}: {len(df)} баров | {df.index[0].strftime('%Y-%m-%d')} → {df.index[-1].strftime('%Y-%m-%d')}")

# ─── ЛОГИКА БОТА ──────────────────────────────────────────────────────────────
class Fractal:
    def __init__(self, price, direction, bar_idx):
        self.price     = price
        self.direction = direction
        self.bar_idx   = bar_idx
        self.alerted   = False

def run_bot(df, instrument_name):
    signals  = []
    fractals = []
    last_alert_bar = -1

    H = df['high'].values
    L = df['low'].values
    C = df['close'].values
    N = len(df)

    for i in range(2, N):
        if H[i-1] > H[i] and H[i-1] > H[i-2]:
            p = H[i-1]
            if not any(abs(f.price - p) < 0.01 and f.direction == 'HIGH' for f in fractals):
                fractals.append(Fractal(p, 'HIGH', i-1))

        if L[i-1] < L[i] and L[i-1] < L[i-2]:
            p = L[i-1]
            if not any(abs(f.price - p) < 0.01 and f.direction == 'LOW' for f in fractals):
                fractals.append(Fractal(p, 'LOW', i-1))

        fractals = [f for f in fractals if (i - f.bar_idx) <= FRACTAL_LOOKBACK]
        fractals = [f for f in fractals
                    if not (f.direction == 'HIGH' and C[i] > f.price and not f.alerted)]
        fractals = [f for f in fractals
                    if not (f.direction == 'LOW'  and C[i] < f.price and not f.alerted)]

        if last_alert_bar == i:
            continue

        best_high = best_low = None
        for f in fractals:
            if f.alerted or (i - 1 - f.bar_idx) < 1:
                continue
            if f.direction == 'HIGH' and H[i-1] > f.price and C[i-1] < f.price:
                if best_high is None or f.bar_idx < best_high.bar_idx:
                    best_high = f
            if f.direction == 'LOW' and L[i-1] < f.price and C[i-1] > f.price:
                if best_low is None or f.bar_idx < best_low.bar_idx:
                    best_low = f

        if best_high and best_low:
            winner = best_high if best_high.bar_idx < best_low.bar_idx else best_low
        else:
            winner = best_high or best_low

        if winner is None:
            continue

        for f in fractals:
            if f.direction == 'HIGH' and H[i-1] > f.price and C[i-1] < f.price:
                f.alerted = True
            if f.direction == 'LOW'  and L[i-1] < f.price and C[i-1] > f.price:
                f.alerted = True

        last_alert_bar = i

        signals.append({
            'time':       df.index[i],
            'instrument': instrument_name,
            'type':       'SWEEP HIGH' if winner.direction == 'HIGH' else 'SWEEP LOW',
            'direction':  winner.direction,
            'level':      float(round(winner.price, 2)),
            'entry':      float(round(C[i-1], 2)),
            'bar_idx':    i,
        })

    return signals

# ─── ЗАПУСК ───────────────────────────────────────────────────────────────────
all_signals = []
for name, df in dfs.items():
    print(f"\n{'='*52}")
    print(f"  {name} — запускаю бота")
    print(f"{'='*52}")
    sigs = run_bot(df, name)
    all_signals.extend(sigs)
    print(f"  Итого сигналов {name}: {len(sigs)}")

# ─── ОЦЕНКА КАЧЕСТВА СИГНАЛОВ ─────────────────────────────────────────────────
CHECK_BARS = [5, 15, 30]

rows = []
for s in all_signals:
    df    = dfs[s['instrument']]
    C     = df['close'].values
    idx   = s['bar_idx']
    entry = s['entry']
    is_high = s['direction'] == 'HIGH'   # HIGH → ожидаем падение

    row = {
        'time':       s['time'],
        'instrument': s['instrument'],
        'type':       s['type'],
        'level':      s['level'],
        'entry':      entry,
    }
    for nb in CHECK_BARS:
        fi = idx + nb
        if fi < len(C):
            exit_p = float(C[fi])
            # для HIGH: продаём → прибыль если цена упала
            pnl = (entry - exit_p) if is_high else (exit_p - entry)
            row[f'pnl_{nb}m']  = round(pnl, 2)
            row[f'win_{nb}m']  = 1 if pnl > 0 else 0
        else:
            row[f'pnl_{nb}m']  = None
            row[f'win_{nb}m']  = None
    rows.append(row)

results = pd.DataFrame(rows)

# ─── СВОДКА ───────────────────────────────────────────────────────────────────
print(f"\n{'='*52}")
print(f"  ИТОГО сигналов: {len(all_signals)}")
print(f"  NQ: {sum(1 for s in all_signals if s['instrument']=='NQ')}")
print(f"  ES: {sum(1 for s in all_signals if s['instrument']=='ES')}")
print(f"  SWEEP HIGH: {sum(1 for s in all_signals if s['direction']=='HIGH')}")
print(f"  SWEEP LOW:  {sum(1 for s in all_signals if s['direction']=='LOW')}")

print(f"\n{'─'*52}")
print("  WIN RATE по горизонтам (цена пошла в ожидаемую сторону):")
for nb in CHECK_BARS:
    wcol = f'win_{nb}m'
    pcol = f'pnl_{nb}m'
    valid_w = results[wcol].dropna().astype(int)
    valid_p = results[pcol].dropna().astype(float)
    if len(valid_w):
        wr  = valid_w.mean() * 100
        avg = valid_p.mean()
        print(f"    {nb:2d} мин → Win Rate {wr:5.1f}%  | avg pnl = {avg:+.2f} pts  | N={len(valid_w)}")

print(f"\n  Win Rate по инструментам (15 мин):")
for inst in ['NQ', 'ES']:
    sub_w = results.loc[results['instrument'] == inst, 'win_15m'].dropna().astype(int)
    sub_p = results.loc[results['instrument'] == inst, 'pnl_15m'].dropna().astype(float)
    if len(sub_w):
        print(f"    {inst}: WR={sub_w.mean()*100:.1f}%  avg={sub_p.mean():+.2f}pts  ({len(sub_w)} сигн.)")

print(f"\n  Win Rate по типу свипа (15 мин):")
for t in ['SWEEP HIGH', 'SWEEP LOW']:
    sub_w = results.loc[results['type'] == t, 'win_15m'].dropna().astype(int)
    sub_p = results.loc[results['type'] == t, 'pnl_15m'].dropna().astype(float)
    if len(sub_w):
        print(f"    {t}: WR={sub_w.mean()*100:.1f}%  avg={sub_p.mean():+.2f}pts  ({len(sub_w)} сигн.)")

results['date'] = pd.to_datetime(results['time']).dt.date
print(f"\n  Сигналов по дням (WR за 15 мин):")
for date, grp in results.groupby('date'):
    cnt = len(grp)
    wr  = grp['win_15m'].dropna().astype(int).mean() * 100
    avg = grp['pnl_15m'].dropna().astype(float).mean()
    print(f"    {date}  {cnt:3d} сигн.  WR={wr:.0f}%  avg={avg:+.1f}pts")

# ─── СОХРАНЕНИЕ ───────────────────────────────────────────────────────────────
results.to_csv('sweep_signals_week.csv', index=False)
print(f"\n  Сохранено: sweep_signals_week.csv  ({len(results)} строк)")
