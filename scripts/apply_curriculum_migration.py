"""Apply the additive session curriculum migration and verify preserved records."""

from __future__ import annotations

from pathlib import Path
import sys

from dotenv import load_dotenv
from sqlalchemy import inspect, text


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))
load_dotenv(PROJECT_ROOT / ".env")

from classsimvr.database import engine  # noqa: E402


def main() -> None:
    migration = PROJECT_ROOT / "migrations" / "versions" / "005_session_curriculum_fields.sql"
    with engine.begin() as connection:
        before = connection.execute(text("SELECT COUNT(*) FROM session")).scalar_one()
        connection.exec_driver_sql(migration.read_text(encoding="utf-8"))
        inspector = inspect(connection)
        columns = {column["name"] for column in inspector.get_columns("session")}
        indexes = {index["name"] for index in inspector.get_indexes("session")}
        after = connection.execute(text("SELECT COUNT(*) FROM session")).scalar_one()
        if not {"education_level", "strand"}.issubset(columns):
            raise RuntimeError("Curriculum migration did not add the expected session columns")
        if "ix_session_education_level_grade_strand" not in indexes:
            raise RuntimeError("Curriculum migration did not create its lookup index")
        if before != after:
            raise RuntimeError("Session count changed while applying the non-destructive migration")
    print(f"Curriculum migration 005 applied and verified; preserved {after} session rows.")


if __name__ == "__main__":
    main()
