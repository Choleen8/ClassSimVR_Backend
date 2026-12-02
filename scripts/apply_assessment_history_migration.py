"""Apply only the additive report-history soft-hide migration."""

from __future__ import annotations

from pathlib import Path
import sys

from dotenv import load_dotenv
from sqlalchemy import text


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))
load_dotenv(PROJECT_ROOT / ".env")

from classsimvr.database import engine  # noqa: E402


def main() -> None:
    migration = PROJECT_ROOT / "migrations" / "versions" / "004_soft_delete_assessment_reports.sql"
    with engine.begin() as connection:
        connection.exec_driver_sql(migration.read_text(encoding="utf-8"))
        has_column = connection.execute(text(
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
            "WHERE table_name = 'report' AND column_name = 'deleted_at')"
        )).scalar_one()
        if not has_column:
            raise RuntimeError("Migration completed without creating report.deleted_at")
    print("Assessment History migration 004 applied and verified; report data was retained.")


if __name__ == "__main__":
    main()
