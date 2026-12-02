-- Hide one teacher-owned assessment report from History without deleting evidence or session data.
ALTER TABLE report ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ NULL;
CREATE INDEX IF NOT EXISTS ix_report_deleted_at ON report (deleted_at);
