CREATE TABLE IF NOT EXISTS voice_clip_receipt (
    session_id INTEGER NOT NULL REFERENCES session(session_id) ON DELETE CASCADE,
    sequence INTEGER NOT NULL,
    request_id VARCHAR(36) NOT NULL,
    fingerprint VARCHAR(64) NOT NULL,
    status VARCHAR(16) NOT NULL,
    PRIMARY KEY (session_id, sequence),
    UNIQUE (session_id, request_id)
);
