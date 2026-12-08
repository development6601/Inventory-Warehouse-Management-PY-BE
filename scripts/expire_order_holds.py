#!/usr/bin/env python3
"""Cancel unpaid orders whose stock holds have expired (TTL job).

Run on a schedule (e.g. every 5 minutes on Render cron):
  python scripts/expire_order_holds.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from app.database.connection import SessionLocal
from app.services.order_service import expire_unpaid_orders


def main() -> int:
    db = SessionLocal()
    try:
        count = expire_unpaid_orders(db)
        print(f"Expired {count} unpaid order(s).")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
