"""Daily booked cash outflows from the same validated quarter as the budget."""

from datetime import date
from decimal import Decimal
import json
from pathlib import Path

import duckdb

from .ledger import Ledger, quarter

_SQL = (Path(__file__).parent / "sql" / "ledger_daily.sql").read_text(encoding="utf-8")
_FIELDS = ("day_booked", "day_other", "booked", "other", "spent")


def ledger_trend(ledger: Ledger, audit: dict) -> list[dict]:
    """Return calendar-day and cumulative CNY amounts, reconciled in whole fen."""
    day = ledger.budget["as_of"]
    start = date(day.year, quarter(day) * 3 - 2, 1)
    if audit.get("as_of", day.isoformat()) != day.isoformat():
        raise ValueError("审计报告与日累计的截至日期不符")
    params = {"as_of": day}
    for group, entries in (("booked", ledger.postings), ("other", ledger.expenses)):
        dates, amounts = [], []
        for entry in entries.values():
            when, fen = entry["date"], entry["amount_fen"]
            if not start <= when <= day or type(fen) is not int or fen < 0:
                raise ValueError(f"{group} 含跨期分录或无效金额")
            dates.append(when.isoformat())
            amounts.append(fen)
        # Bind four compact strings instead of adapting each Python value individually.
        # DuckDB casts them to typed arrays. No input is interpolated into SQL.
        params[group + "_days"] = json.dumps(dates)
        params[group + "_fen"] = json.dumps(amounts)

    # No filesystem scans, extensions, persistent catalog or temporary disk spill.
    with duckdb.connect(
        ":memory:",
        config={
            "enable_external_access": "false",
            "threads": "1",
            "temp_directory": "",
        },
    ) as db:
        rows = db.execute(_SQL, params).fetchall()

    for field, fen in zip(_FIELDS[-3:], rows[-1][-3:], strict=True):
        expected = audit.get(field)
        if (
            type(expected) not in (int, float)
            or Decimal(str(expected)) != Decimal(fen) / 100
        ):
            raise ValueError(f"日累计与审计报告的 {field} 金额不符")
    return [
        {
            "date": when.isoformat(),
            **{k: v / 100 for k, v in zip(_FIELDS, values, strict=True)},
        }
        for when, *values in rows
    ]
