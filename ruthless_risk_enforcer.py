#!/usr/bin/env python3
"""
Ruthless Risk Enforcer
======================

A command-line *discipline* tool for cryptocurrency traders.

Philosophy
----------
This tool exists to enforce **low-frequency, high-accuracy** trading. It does so
by making over-trading and greed structurally difficult within a single calendar
month:

  * A hard cap of THREE trades per month.
  * A monthly profit-target band of 7%-10%. Once the lower bound (7%) is reached,
    the month is locked and the tool tells you to step away from the charts.

The rules are intentionally hard-coded constants (see the CONFIGURATION block
below). They are *not* exposed as runtime flags -- being able to quietly raise
your own limits in a moment of weakness would defeat the entire purpose of a
discipline tool.

Storage
-------
Trades are persisted to a local JSON file (``data.json`` by default) so progress
is tracked across sessions. The path can be overridden with the ``--data`` flag
or the ``RRE_DATA_FILE`` environment variable.

Standard library only -- no third-party dependencies.

License: MIT.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict, dataclass, field
from datetime import date as date_cls
from datetime import datetime

# --------------------------------------------------------------------------- #
# CONFIGURATION  (the "ruthless" rules -- intentionally hard-coded)
#
# These constants are the single source of truth for the enforcement logic.
# They are deliberately NOT user-configurable at runtime: letting a trader bump
# their own limits mid-session is exactly the emotional behaviour this tool is
# built to prevent.
# --------------------------------------------------------------------------- #

#: Maximum number of trades a user may log in a single calendar month.
MAX_TRADES_PER_MONTH: int = 3

#: Lower bound of the monthly profit-target band, in percent. Reaching this locks
#: the month: you have hit your goal, so step away.
PROFIT_TARGET_MIN: float = 7.0

#: Upper bound of the monthly profit-target band, in percent. Going beyond this
#: is treated as greed and earns an extra warning.
PROFIT_TARGET_MAX: float = 10.0

#: Default name of the local data file (relative to the current directory).
DEFAULT_DATA_FILE: str = "data.json"

#: Environment variable that can override the data-file location.
DATA_FILE_ENV_VAR: str = "RRE_DATA_FILE"

#: Canonical date format for trade dates (ISO 8601, e.g. 2026-06-14).
DATE_FORMAT: str = "%Y-%m-%d"

#: Format for the "YYYY-MM" month bucket used to group trades.
MONTH_FORMAT: str = "%Y-%m"

#: Valid trade outcomes.
VALID_RESULTS: tuple[str, ...] = ("WIN", "LOSS")


# --------------------------------------------------------------------------- #
# Terminal colour helpers (stdlib only)
# --------------------------------------------------------------------------- #
class Colour:
    """ANSI colour helpers with a graceful, dependency-free fallback.

    Colour is automatically disabled when output is not a TTY, when the
    ``NO_COLOR`` environment variable is present (https://no-color.org), or when
    the user passes ``--no-color``. When disabled, every helper returns its input
    unchanged, so the tool prints cleanly in pipes, logs, and dumb terminals.
    """

    _enabled: bool = True

    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    RED = "\033[31m"
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    CYAN = "\033[36m"

    @classmethod
    def configure(cls, force_disable: bool = False) -> None:
        """Decide once, at start-up, whether colour output should be active."""
        cls._enabled = not (
            force_disable
            or os.environ.get("NO_COLOR") is not None
            or not sys.stdout.isatty()
        )

    @classmethod
    def paint(cls, text: str, *codes: str) -> str:
        """Wrap ``text`` in one or more ANSI codes, resetting once at the end.

        Using a single trailing RESET means multiple codes (e.g. CYAN + BOLD)
        compose correctly, unlike naive nesting of single-style helpers.
        """
        if not cls._enabled or not codes:
            return text
        return "".join(codes) + text + cls.RESET

    # Convenience single-style wrappers.
    @classmethod
    def red(cls, t: str) -> str:
        return cls.paint(t, cls.RED)

    @classmethod
    def green(cls, t: str) -> str:
        return cls.paint(t, cls.GREEN)

    @classmethod
    def yellow(cls, t: str) -> str:
        return cls.paint(t, cls.YELLOW)

    @classmethod
    def cyan(cls, t: str) -> str:
        return cls.paint(t, cls.CYAN)

    @classmethod
    def bold(cls, t: str) -> str:
        return cls.paint(t, cls.BOLD)

    @classmethod
    def dim(cls, t: str) -> str:
        return cls.paint(t, cls.DIM)


# --------------------------------------------------------------------------- #
# Domain model
# --------------------------------------------------------------------------- #
@dataclass
class Trade:
    """A single logged trade.

    Attributes:
        date:        ISO date string, e.g. "2026-06-14".
        pair:        Traded instrument, e.g. "BTC/USDT".
        result:      "WIN" or "LOSS".
        pnl_percent: Signed profit/loss for the trade, in percent.
        logged_at:   ISO timestamp of when the entry was recorded (audit trail).
    """

    date: str
    pair: str
    result: str
    pnl_percent: float
    logged_at: str = field(
        default_factory=lambda: datetime.now().isoformat(timespec="seconds")
    )

    @property
    def month_key(self) -> str:
        """Return the 'YYYY-MM' bucket this trade belongs to."""
        return self.date[:7]

    def to_dict(self) -> dict:
        """Serialise to a plain dict for JSON storage."""
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict) -> "Trade":
        """Build a Trade from a stored dict, tolerating a missing timestamp.

        Raises:
            KeyError / ValueError / TypeError: if a required field is absent or
            cannot be coerced. Callers are expected to catch these and skip the
            offending record rather than crash on a hand-edited file.
        """
        return cls(
            date=str(raw["date"]),
            pair=str(raw["pair"]),
            result=str(raw["result"]).upper(),
            pnl_percent=float(raw["pnl_percent"]),
            logged_at=str(raw.get("logged_at", "")),
        )


@dataclass
class MonthStatus:
    """The computed discipline status for one month.

    This is a plain value object produced by :class:`RiskEnforcer`. The CLI layer
    reads it to render dashboards and lock messages.
    """

    month_key: str
    trades_used: int
    trades_remaining: int
    cumulative_pnl: float
    trade_limit_reached: bool
    profit_target_reached: bool
    profit_ceiling_exceeded: bool

    @property
    def is_locked(self) -> bool:
        """A month is locked if EITHER enforcement rule has been triggered."""
        return self.trade_limit_reached or self.profit_target_reached


# --------------------------------------------------------------------------- #
# Persistence layer
# --------------------------------------------------------------------------- #
class TradeStore:
    """Loads and persists trades to a JSON file.

    The on-disk format is intentionally simple and human-readable::

        {
          "trades": [
            {"date": "2026-06-14", "pair": "BTC/USDT", "result": "WIN",
             "pnl_percent": 3.5, "logged_at": "2026-06-14T10:30:00"}
          ]
        }
    """

    def __init__(self, path: str) -> None:
        self.path = path
        self._trades: list[Trade] = []
        self.load()

    # -- reading ------------------------------------------------------------ #
    def load(self) -> None:
        """Load trades from disk.

        A missing file simply means "no trades yet". A corrupt or unreadable file
        is reported but never crashes the program -- we fail safe to an empty log
        and individual malformed records are skipped, so one bad row can't wipe
        out the rest of a trader's history.
        """
        if not os.path.exists(self.path):
            self._trades = []
            return

        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                payload = json.load(fh)
        except (json.JSONDecodeError, OSError) as exc:
            print(
                Colour.yellow(
                    f"! Could not read '{self.path}' ({exc}). "
                    "Starting with an empty log."
                )
            )
            self._trades = []
            return

        raw_trades = payload.get("trades", []) if isinstance(payload, dict) else []
        trades: list[Trade] = []
        for raw in raw_trades:
            try:
                trades.append(Trade.from_dict(raw))
            except (KeyError, ValueError, TypeError):
                # Skip individual malformed records rather than losing the file.
                continue
        self._trades = trades

    # -- writing ------------------------------------------------------------ #
    def save(self) -> None:
        """Persist trades atomically.

        We write to a temporary file and then ``os.replace`` it over the target.
        On the same filesystem this swap is atomic, so a crash mid-write can never
        leave a half-written, corrupted ``data.json`` behind.
        """
        payload = {"trades": [t.to_dict() for t in self._trades]}

        # Make sure the parent directory exists (supports custom --data paths).
        parent = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(parent, exist_ok=True)

        tmp_path = f"{self.path}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
            fh.write("\n")
        os.replace(tmp_path, self.path)

    # -- queries ------------------------------------------------------------ #
    def add_trade(self, trade: Trade) -> None:
        """Append a trade to the in-memory log (call :meth:`save` to persist)."""
        self._trades.append(trade)

    def all_trades(self) -> list[Trade]:
        """Return a copy of every stored trade."""
        return list(self._trades)

    def trades_for_month(self, month_key: str) -> list[Trade]:
        """Return all trades whose date falls in the given 'YYYY-MM' month."""
        return [t for t in self._trades if t.month_key == month_key]


# --------------------------------------------------------------------------- #
# Rule enforcement (pure logic -- no I/O, trivially unit-testable)
# --------------------------------------------------------------------------- #
class RiskEnforcer:
    """Evaluates the discipline rules against a set of trades.

    Enforcement is keyed on the **calendar month of each trade's date**, so the
    rules apply consistently whether you are logging today's trade or correcting
    last week's. This class performs no input/output, which keeps the core logic
    pure and easy to test.
    """

    def __init__(
        self,
        max_trades: int = MAX_TRADES_PER_MONTH,
        target_min: float = PROFIT_TARGET_MIN,
        target_max: float = PROFIT_TARGET_MAX,
    ) -> None:
        self.max_trades = max_trades
        self.target_min = target_min
        self.target_max = target_max

    def evaluate(self, month_key: str, trades_in_month: list[Trade]) -> MonthStatus:
        """Compute the :class:`MonthStatus` for one month.

        The monthly P/L is the **simple sum** of each trade's percentage. This
        mirrors how most traders mentally track a monthly target and keeps the
        tool transparent. (Swap this for a compounding product if you prefer.)
        """
        used = len(trades_in_month)
        cumulative = round(sum(t.pnl_percent for t in trades_in_month), 4)
        remaining = max(0, self.max_trades - used)

        return MonthStatus(
            month_key=month_key,
            trades_used=used,
            trades_remaining=remaining,
            cumulative_pnl=cumulative,
            # Rule 1: you are allowed exactly `max_trades`; the next one is blocked.
            trade_limit_reached=used >= self.max_trades,
            # Rule 2: hitting the lower band (>= 7%) means the goal is achieved.
            profit_target_reached=cumulative >= self.target_min,
            # Greed flag: strictly above the upper band (> 10%).
            profit_ceiling_exceeded=cumulative > self.target_max,
        )


# --------------------------------------------------------------------------- #
# Input helpers (validated, with retry loops)
# --------------------------------------------------------------------------- #
def prompt_nonempty(label: str) -> str:
    """Prompt until the user enters a non-blank value. `label` is the full text."""
    while True:
        value = input(label).strip()
        if value:
            return value
        print(Colour.red("  Please enter a value."))


def prompt_date(label: str) -> str:
    """Prompt for an ISO date.

    Blank input defaults to today. Future dates are rejected -- you cannot have a
    result for a trade that has not happened yet (and back/forward-dating would be
    an easy way to dodge the monthly limits).
    """
    today = date_cls.today()
    today_str = today.strftime(DATE_FORMAT)
    while True:
        raw = input(f"{label} [{today_str}]: ").strip()
        if not raw:
            return today_str
        try:
            parsed = datetime.strptime(raw, DATE_FORMAT).date()
        except ValueError:
            print(Colour.red(f"  Invalid date. Use {DATE_FORMAT}, e.g. {today_str}."))
            continue
        if parsed > today:
            print(Colour.red("  Trade date cannot be in the future."))
            continue
        return parsed.strftime(DATE_FORMAT)


def prompt_choice(label: str, choices: tuple[str, ...]) -> str:
    """Prompt until the user picks one of `choices` (case-insensitive)."""
    options = "/".join(choices)
    upper_choices = tuple(c.upper() for c in choices)
    while True:
        raw = input(f"{label} ({options}): ").strip().upper()
        if raw in upper_choices:
            return raw
        print(Colour.red(f"  Please enter one of: {options}."))


def prompt_float(label: str) -> float:
    """Prompt until the user enters a valid number. A trailing '%' is allowed."""
    while True:
        raw = input(label).strip().replace("%", "")
        try:
            return float(raw)
        except ValueError:
            print(Colour.red("  Please enter a number (e.g. 3.5 or -1.2)."))


def prompt_yes_no(label: str, default_yes: bool = False) -> bool:
    """Prompt for a yes/no answer; blank input uses `default_yes`."""
    suffix = "[Y/n]" if default_yes else "[y/N]"
    while True:
        raw = input(f"{label} {suffix}: ").strip().lower()
        if not raw:
            return default_yes
        if raw in ("y", "yes"):
            return True
        if raw in ("n", "no"):
            return False
        print(Colour.red("  Please answer y or n."))


# --------------------------------------------------------------------------- #
# Presentation helpers
# --------------------------------------------------------------------------- #
def month_label(month_key: str) -> str:
    """Turn '2026-06' into 'June 2026' for friendlier output."""
    try:
        return datetime.strptime(month_key, MONTH_FORMAT).strftime("%B %Y")
    except ValueError:
        return month_key


def progress_bar(value: float, target: float, width: int = 20) -> str:
    """A simple text progress bar towards `target`, clamped to [0, target]."""
    if target <= 0:
        return ""
    ratio = max(0.0, min(value / target, 1.0))
    filled = int(round(ratio * width))
    return "[" + "#" * filled + "-" * (width - filled) + "]"


def print_banner() -> None:
    """Print the application header."""
    line = "=" * 56
    print(Colour.cyan(line))
    print(Colour.paint("            RUTHLESS RISK ENFORCER", Colour.CYAN, Colour.BOLD))
    print(Colour.dim("     Low-frequency.  High-accuracy.  Zero emotion."))
    print(Colour.cyan(line))


def show_dashboard(store: TradeStore, enforcer: RiskEnforcer, month_key: str) -> None:
    """Render the at-a-glance status panel for a single month."""
    status = enforcer.evaluate(month_key, store.trades_for_month(month_key))

    print()
    print(Colour.bold(f"  Status for {month_label(month_key)}"))
    print("  " + "-" * 40)

    # Trade allowance.
    print(
        f"  Trades used      : {status.trades_used} / {enforcer.max_trades}"
        f"   ({status.trades_remaining} remaining)"
    )

    # Monthly P/L, coloured by sign, with a progress bar toward the lower target.
    pnl = status.cumulative_pnl
    pnl_str = f"{pnl:+.2f}%"
    pnl_coloured = Colour.green(pnl_str) if pnl >= 0 else Colour.red(pnl_str)
    bar = progress_bar(pnl, enforcer.target_min)
    print(
        f"  Monthly P/L      : {pnl_coloured}  {Colour.dim(bar)}"
        f"  (target {enforcer.target_min:.0f}-{enforcer.target_max:.0f}%)"
    )

    # Lock state.
    if status.is_locked:
        reasons = []
        if status.trade_limit_reached:
            reasons.append("trade limit reached")
        if status.profit_target_reached:
            reasons.append("profit target reached")
        locked = Colour.paint("LOCKED", Colour.RED, Colour.BOLD)
        print(f"  Status           : {locked} ({', '.join(reasons)})")
    else:
        print(f"  Status           : {Colour.green('OPEN')}")
    print()


def show_lock_message(status: MonthStatus, enforcer: RiskEnforcer) -> None:
    """Print the appropriate strict warning(s) for a locked month."""
    border = Colour.red("!" * 56)
    print()
    print(border)

    # Rule 1 -- the trade-count lock.
    if status.trade_limit_reached:
        print(
            Colour.paint(
                "  DISCIPLINE LOCK - MONTHLY TRADE LIMIT REACHED",
                Colour.RED,
                Colour.BOLD,
            )
        )
        print()
        print(
            f"  You have used all {enforcer.max_trades} of your trades for "
            f"{month_label(status.month_key)}."
        )
        print("  Over-trading is how disciplined accounts bleed out. The")
        print("  market will still be here next month. Walk away.")

    # Rule 2 -- the profit-target lock.
    if status.profit_target_reached:
        if status.trade_limit_reached:
            print()  # visually separate the two blocks when both fire
        print(
            Colour.paint(
                "  TARGET ACHIEVED - STEP AWAY FROM THE CHARTS",
                Colour.GREEN,
                Colour.BOLD,
            )
        )
        print()
        print(
            f"  Monthly P/L is {status.cumulative_pnl:+.2f}% "
            f"(your goal was {enforcer.target_min:.0f}-{enforcer.target_max:.0f}%)."
        )
        print("  You have done your job for the month. Protect your gains")
        print("  and your mental capital - close the terminal.")
        if status.profit_ceiling_exceeded:
            print()
            print(
                Colour.yellow(
                    f"  NOTE: you are above the {enforcer.target_max:.0f}% ceiling. "
                    "Do not get greedy."
                )
            )

    print(border)
    print()


# --------------------------------------------------------------------------- #
# Actions
# --------------------------------------------------------------------------- #
def log_trade(store: TradeStore, enforcer: RiskEnforcer) -> None:
    """Interactive flow for recording one trade, with rule enforcement."""
    print()
    print(Colour.bold("  Log a new trade"))
    print("  " + "-" * 40)

    # 1) Ask for the date first: its month determines which rules apply.
    trade_date = prompt_date("  Trade date (YYYY-MM-DD)")
    month_key = trade_date[:7]

    # 2) Enforce BEFORE collecting the rest of the trade. If the month is already
    #    locked, refuse the entry and explain why.
    status = enforcer.evaluate(month_key, store.trades_for_month(month_key))
    if status.is_locked:
        show_lock_message(status, enforcer)
        return

    # 3) Collect the remaining fields.
    pair = prompt_nonempty("  Trading pair (e.g. BTC/USDT): ").upper()
    result = prompt_choice("  Result", VALID_RESULTS)
    pnl = prompt_float("  Profit/Loss %: ")

    # 4) Gentle consistency check between the WIN/LOSS label and the P/L sign.
    inconsistent = (result == "WIN" and pnl < 0) or (result == "LOSS" and pnl > 0)
    if inconsistent:
        print(
            Colour.yellow(
                f"  Heads up: you marked {result} but entered {pnl:+.2f}%."
            )
        )
        if not prompt_yes_no("  Log it anyway?", default_yes=False):
            print(Colour.dim("  Trade discarded."))
            return

    # 5) Persist immediately so progress survives the session.
    trade = Trade(date=trade_date, pair=pair, result=result, pnl_percent=pnl)
    store.add_trade(trade)
    store.save()
    print(Colour.green(f"\n  Logged: {trade_date}  {pair}  {result}  {pnl:+.2f}%"))

    # 6) Re-evaluate: did THIS trade just trip a lock? If so, warn now.
    new_status = enforcer.evaluate(month_key, store.trades_for_month(month_key))
    print(
        Colour.dim(
            f"  {new_status.trades_remaining} trade(s) left this month "
            f"| month P/L {new_status.cumulative_pnl:+.2f}%"
        )
    )
    if new_status.is_locked:
        show_lock_message(new_status, enforcer)


def show_history(store: TradeStore, enforcer: RiskEnforcer) -> None:
    """Print every logged trade, grouped by month (most recent first)."""
    trades = store.all_trades()
    print()
    print(Colour.bold("  Trade history"))
    print("  " + "-" * 40)

    if not trades:
        print(Colour.dim("  No trades logged yet."))
        print()
        return

    months = sorted({t.month_key for t in trades}, reverse=True)
    for mk in months:
        month_trades = sorted(store.trades_for_month(mk), key=lambda t: t.date)
        status = enforcer.evaluate(mk, month_trades)
        print()
        print(
            Colour.cyan(
                f"  {month_label(mk)}  "
                f"({status.trades_used}/{enforcer.max_trades} trades, "
                f"{status.cumulative_pnl:+.2f}%)"
            )
        )
        for t in month_trades:
            colour = Colour.green if t.result == "WIN" else Colour.red
            tag = colour(t.result.ljust(4))
            print(f"    {t.date}  {tag}  {t.pnl_percent:+6.2f}%   {t.pair}")
    print()


# --------------------------------------------------------------------------- #
# Menu / main loop
# --------------------------------------------------------------------------- #
def main_menu() -> str:
    """Render the menu and return the user's raw selection."""
    print(Colour.bold("  What would you like to do?"))
    print("    1) Log a new trade")
    print("    2) View this month's status")
    print("    3) View full history")
    print("    4) Exit")
    return input("  Select an option [1-4]: ").strip()


def run(data_file: str) -> None:
    """Top-level interactive loop."""
    store = TradeStore(data_file)
    enforcer = RiskEnforcer()

    print_banner()
    print(Colour.dim(f"  Data file: {os.path.abspath(data_file)}"))

    # Show where the trader stands the moment the tool opens.
    show_dashboard(store, enforcer, date_cls.today().strftime(MONTH_FORMAT))

    while True:
        choice = main_menu()
        if choice == "1":
            log_trade(store, enforcer)
        elif choice == "2":
            # Recompute "today" each loop in case the session spans a month end.
            show_dashboard(store, enforcer, date_cls.today().strftime(MONTH_FORMAT))
        elif choice == "3":
            show_history(store, enforcer)
        elif choice == "4":
            print(Colour.dim("\n  Stay disciplined. Goodbye.\n"))
            return
        else:
            print(Colour.red("  Invalid option. Please choose 1-4.\n"))


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #
def parse_args(argv: list | None = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        prog="ruthless-risk-enforcer",
        description=(
            "A CLI discipline tool that enforces low-frequency, high-accuracy "
            "crypto trading (max 3 trades/month, 7-10% monthly target)."
        ),
    )
    parser.add_argument(
        "--data",
        default=os.environ.get(DATA_FILE_ENV_VAR, DEFAULT_DATA_FILE),
        help=(
            f"Path to the JSON data file "
            f"(default: {DEFAULT_DATA_FILE}, or ${DATA_FILE_ENV_VAR} if set)."
        ),
    )
    parser.add_argument(
        "--no-color",
        "--no-colour",
        action="store_true",
        dest="no_color",
        help="Disable coloured output.",
    )
    return parser.parse_args(argv)


def main(argv: list | None = None) -> int:
    """Program entry point. Returns a POSIX-style exit code."""
    args = parse_args(argv)
    Colour.configure(force_disable=args.no_color)
    try:
        run(args.data)
    except (KeyboardInterrupt, EOFError):
        # Ctrl-C / Ctrl-D: exit cleanly, no ugly traceback.
        print(Colour.dim("\n\n  Interrupted. Stay disciplined.\n"))
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
