# Ruthless Risk Enforcer

A command-line **discipline tool** for cryptocurrency traders, built around one
idea: most accounts don't blow up from a lack of strategy — they blow up from
over-trading and greed. This tool makes both structurally difficult.

It enforces **low-frequency, high-accuracy** trading by hard-capping your
activity and locking you out the moment you've done your job for the month.

> **Disclaimer:** This is a behavioural discipline aid, **not** financial,
> investment, or trading advice. It does not connect to any exchange, place
> orders, or move funds. You alone are responsible for your trading decisions.

---

## The Rules

These are intentionally **hard-coded** (they live as constants at the top of
`ruthless_risk_enforcer.py`) and are *not* adjustable at runtime. Being able to
quietly raise your own limits in a weak moment is exactly the behaviour this tool
is meant to prevent.

| Rule | Limit | What happens when you hit it |
|------|-------|------------------------------|
| **Max trades / month** | `3` | The month **locks**. No new trades can be logged. |
| **Monthly profit target** | `7%`–`10%` | Reaching `7%` **locks** the month and tells you to step away from the charts. Going over `10%` adds a greed warning. |

Enforcement is keyed on the **calendar month of each trade's date**, so the
rules apply consistently whether you're logging today's trade or correcting an
earlier one.

---

## Features

- **Rule enforcement** — the two limits above, applied automatically before every entry.
- **The Discipline Lock** — once a limit is hit, the tool blocks further entries for that month and prints a strict, purpose-built warning.
- **Trade logger** — a guided terminal prompt for date, pair, win/loss, and P/L %, with input validation (no future dates, sensible defaults, WIN/LOSS sanity check).
- **Persistent storage** — every trade is saved to a local `data.json` so progress survives across sessions. Writes are atomic, so a crash can't corrupt your history.
- **Status dashboard & history** — see your remaining trades, monthly P/L, and lock status at a glance, plus a full month-by-month history.
- **Zero dependencies** — standard library only. Coloured output degrades gracefully (and respects `NO_COLOR`).

---

## Requirements

- Python **3.8+**
- No third-party packages.

---

## Installation

```bash
git clone https://github.com/<your-username>/ruthless-risk-enforcer.git
cd ruthless-risk-enforcer
```

That's it — there's nothing to install.

---

## Usage

```bash
python ruthless_risk_enforcer.py
```

You'll get a menu:

```
  What would you like to do?
    1) Log a new trade
    2) View this month's status
    3) View full history
    4) Exit
```

### Example: the lock in action

```
  Logged: 2026-05-03  ETH/USDT  WIN  +1.00%
  0 trade(s) left this month | month P/L +3.00%

!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!
  DISCIPLINE LOCK - MONTHLY TRADE LIMIT REACHED

  You have used all 3 of your trades for May 2026.
  Over-trading is how disciplined accounts bleed out. The
  market will still be here next month. Walk away.
!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!
```

### Options

| Flag / variable | Effect |
|-----------------|--------|
| `--data PATH` | Use a custom data-file location. |
| `RRE_DATA_FILE` (env var) | Same as `--data`, via the environment. |
| `--no-color` | Disable coloured output. |

```bash
python ruthless_risk_enforcer.py --data ~/trading/journal.json
```

---

## Data file

Trades are stored as plain, human-readable JSON:

```json
{
  "trades": [
    {
      "date": "2026-06-14",
      "pair": "BTC/USDT",
      "result": "WIN",
      "pnl_percent": 3.5,
      "logged_at": "2026-06-14T10:30:00"
    }
  ]
}
```

`data.json` is git-ignored by default — your trading history is yours and won't
be committed.

---

## How the numbers work

Monthly P/L is the **simple sum** of each trade's percentage. This keeps the tool
transparent and matches how most traders mentally track a monthly goal. If you'd
rather compound returns, change the one-line calculation in
`RiskEnforcer.evaluate`.

---

## Project structure

```
ruthless-risk-enforcer/
├── ruthless_risk_enforcer.py   # the whole application (run this)
├── tests/
│   └── test_enforcer.py        # unit tests for the core logic
├── README.md
├── LICENSE
├── .gitignore
└── requirements.txt
```

The code is split into clear layers within the single file:

- **`Trade` / `MonthStatus`** — domain model (plain data).
- **`TradeStore`** — JSON persistence (all I/O lives here).
- **`RiskEnforcer`** — the pure rule logic (no I/O, so it's trivial to test).
- **CLI functions** — prompts, dashboard, and the main loop.

---

## Running the tests

```bash
python -m unittest discover -s tests
```

The suite covers both lock conditions (trade count and profit target), the
inclusive/exclusive boundaries, losing months, and the persistence layer
(round-trips, corrupt files, and malformed records).

---

## Contributing

Issues and pull requests are welcome. Because the project's whole point is
*strictness*, please keep the core limits hard-coded — feature work should make
the discipline easier to keep, not easier to bypass.

---

## License

[MIT](LICENSE)
