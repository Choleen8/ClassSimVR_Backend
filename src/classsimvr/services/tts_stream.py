from __future__ import annotations

import os

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer


class TTSStreamToken:
    """Short-lived signed claims for unauthenticated MediaPlayer GET requests."""

    def __init__(self, secret: str, *, max_age: int = 300) -> None:
        if len(secret) < 32 or secret.startswith("replace-with-"):
            raise ValueError("TTS stream signing secret must be a random key of at least 32 characters")
        self._serializer = URLSafeTimedSerializer(secret, salt="classsimvr.tts.stream.v1")
        self.max_age = max_age

    @classmethod
    def from_env(cls) -> "TTSStreamToken":
        raw_max_age = os.getenv("TTS_STREAM_MAX_AGE_SECONDS", "300").strip()
        try:
            max_age = int(raw_max_age)
        except ValueError as error:
            raise ValueError("TTS_STREAM_MAX_AGE_SECONDS must be an integer") from error
        if not 30 <= max_age <= 900:
            raise ValueError("TTS_STREAM_MAX_AGE_SECONDS must be between 30 and 900")
        return cls(
            os.getenv("TTS_MEDIA_SECRET", "").strip() or os.getenv("JWT_SECRET", "").strip(),
            max_age=max_age,
        )

    def issue(self, *, character_id: str, text: str, speaking_rate: float) -> str:
        character_id = character_id.strip()
        text = text.strip()
        if not character_id or not text:
            raise ValueError("TTS stream claims require a character_id and non-blank text")
        return self._serializer.dumps({
            "character_id": character_id,
            "text": text,
            "speaking_rate": speaking_rate,
        })

    def read(self, token: str) -> dict[str, object] | None:
        try:
            payload = self._serializer.loads(token, max_age=self.max_age)
        except (BadSignature, SignatureExpired, TypeError, ValueError):
            return None
        if not isinstance(payload, dict):
            return None
        if not isinstance(payload.get("character_id"), str) or not isinstance(payload.get("text"), str):
            return None
        return payload
