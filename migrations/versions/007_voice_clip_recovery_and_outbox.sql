ALTER TABLE voice_clip_receipt
    ADD COLUMN IF NOT EXISTS processing_stage VARCHAR(24) NOT NULL DEFAULT 'transcription';

ALTER TABLE voice_clip_receipt
    ADD COLUMN IF NOT EXISTS transcript TEXT;

ALTER TABLE voice_clip_receipt
    ADD COLUMN IF NOT EXISTS response_json TEXT;

ALTER TABLE voice_clip_receipt
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP;
