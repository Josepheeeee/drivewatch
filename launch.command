#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
# A dedicated profile keeps the original benchmark's ledger, clock and reviews untouched.
unset DRIVEWATCH_MONITOR_DIR
export DRIVEWATCH_LEDGER_DIR="$PWD/data/large-ledger"
export DRIVEWATCH_REFERRALS="$PWD/data/large-referrals.csv"
export PROCESS_DB="${PROCESS_DB:-$PWD/.runtime/shift.sqlite3}"
exec bash start.command
