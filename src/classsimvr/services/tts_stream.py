from __future__ import annotations

import os

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer


class TTSStreamToken:
    """Short-lived signed claims for unauthenticated MediaPlayer GET requests."""

    def __init__(self, secret: str, *, max_age: int = 120) -> None:
        if len(secret) < 32 or secret.startswith("replace-with-"):
            raise ValueError("TTS stream signing secret must be a random key of at least 32 characters")
        self._serializer = URLSafeTimedSerializer(secret, salt="classsimvr.tts.stream.v1")
        self.max_age = max_age

    @classmethod
    def from_env(cls) -> "TTSStreamToken":
        return cls(os.getenv("TTS_MEDIA_SECRET", "").strip() or os.getenv("JWT_SECRET", "").strip())

    def issue(self, *, character_id: str, text: str, speaking_rate: float) -> str:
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
