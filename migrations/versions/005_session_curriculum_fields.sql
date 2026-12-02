-- Add curriculum identity to sessions without rewriting historical grades, subjects, or reports.
ALTER TABLE session ADD COLUMN IF NOT EXISTS education_level VARCHAR(32) NULL;
ALTER TABLE session ADD COLUMN IF NOT EXISTS strand VARCHAR(32) NULL;

-- Existing numbered elementary sessions remain identifiable; other historical rows are retained as-is.
UPDATE session
SET education_level = 'elementary'
WHERE education_level IS NULL
  AND grade IN ('Grade 1', 'Grade 2', 'Grade 3', 'Grade 4', 'Grade 5', 'Grade 6');

CREATE INDEX IF NOT EXISTS ix_session_education_level_grade_strand
    ON session (education_level, grade, strand);
