#!/usr/bin/env python3
"""SpendLens month-end report CLI.

Writes a markdown summary for one month to ``data/reports/``
(git-ignored), or prints it with ``--stdout``.

Usage:
    python report.py                    # last complete month
    python report.py --month 2026-05
    python report.py --month 2026-05 --stdout
    python report.py --out-dir ~/reports
"""

import os
import sys

if sys.version_info < (3, 11):
    print(
        f"SpendLens needs Python 3.11 or newer (you have "
        f"{sys.version_info.major}.{sys.version_info.minor}). "
        "Create the venv with a newer python3, e.g. `python3.11 -m venv venv`, "
        "then `pip install -r requirements.txt`."
    )
    sys.exit(1)

# Load .env (best-effort) so DB_PATH / REPORTS_FOLDER match the backend.
try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

# Make `backend` importable whether run from repo root or elsewhere.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from backend.report import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
