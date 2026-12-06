from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
import time

from itsdangerous import BadSignature, TimestampSigner


MEDIA_PATH = "/api/v1/media/tts/"
_MEDIA_ID = re.compile(r"(?:[0-9a-f]{32}|ack-[0-9a-f]{64})")
_PLAYBACK_SECONDS = 300
_DEFAULT_RETENTION_SECONDS = 7 * 24 * 60 * 60
_MIN_RETENTION_SECONDS = 60 * 60
_MAX_RETENTION_SECONDS = 365 * 24 * 60 * 60


@dataclass(frozen=True)
class TTSMedia:
    output_dir: Path
    base_url: str
    signer: TimestampSigner | None
    retention_seconds: int = _DEFAULT_RETENTION_SECONDS

    @classmethod
    def from_env(
        cls, *, root: Path | None = None, public_base_url: str | None = None
    ) -> TTSMedia:
        root = root or Path(__file__).resolve().parents[3]
        retention_raw = os.getenv("TTS_MEDIA_RETENTION_SECONDS", str(_DEFAULT_RETENTION_SECONDS)).strip()
        try:
            retention_seconds = int(retention_raw)
        except ValueError as error:
            raise ValueError("TTS_MEDIA_RETENTION_SECONDS must be an integer") from error
        if not _MIN_RETENTION_SECONDS <= retention_seconds <= _MAX_RETENTION_SECONDS:
            raise ValueError("TTS_MEDIA_RETENTION_SECONDS must be between 3600 and 31536000")
        base_url = (public_base_url or os.getenv("PUBLIC_BASE_URL") or "").strip().rstrip("/")
        railway_domain = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip()
        railway = railway_domain or os.getenv("RAILWAY_ENVIRONMENT_ID") or os.getenv("RAILWAY_PROJECT_ID")
        if not railway and os.getenv("APP_ENV", "").strip().lower() not in {"prod", "production"}:
            return cls(root / "audio", base_url or "http://127.0.0.1:8000", None, retention_seconds)

        base_url = base_url or (f"https://{railway_domain}" if railway_domain else "")
        origin = urlsplit(base_url)
        if (origin.scheme != "https" or not origin.hostname or origin.username is not None
                or origin.path or origin.query or origin.fragment):
            raise ValueError("TTS playback requires an HTTPS origin in PUBLIC_BASE_URL or RAILWAY_PUBLIC_DOMAIN")
        secret = os.getenv("TTS_MEDIA_SECRET", "").strip() or os.getenv("JWT_SECRET", "").strip()
        if len(secret) < 32 or secret.startswith("replace-with-"):
            raise ValueError("TTS signing secret must be a random key of at least 32 characters")
        signer = TimestampSigner(secret, salt="classsimvr.tts.playback.v1", digest_method=hashlib.sha256)
        return cls(root / "private_tts", base_url, signer, retention_seconds)

    def playback_url(self, filename: str) -> str:
        if self.signer is None:
            return f"{self.base_url}/audio/{filename}"
        media_id = filename.removesuffix(".mp3")
        if not _MEDIA_ID.fullmatch(media_id):
            raise ValueError("Invalid TTS media ID")
        token = self.signer.sign(media_id).decode("ascii")
        return f"{self.base_url}{MEDIA_PATH}{token}.mp3"

    def _filename(self, token: str, *, max_age: int | None) -> str | None:
        if self.signer is None or not token.endswith(".mp3"):
            return None
        try:
            media_id = self.signer.unsign(token[:-4], max_age=max_age).decode("ascii")
        except (BadSignature, UnicodeError):
            return None
        return f"{media_id}.mp3" if _MEDIA_ID.fullmatch(media_id) else None

    def playback_file(self, token: str) -> Path | None:
        filename = self._filename(token, max_age=_PLAYBACK_SECONDS)
        if filename is None:
            return None
        path = self.output_dir / filename
        return path if not path.is_symlink() and path.is_file() else None

    def refresh_queued_url(self, url: str) -> str | None:
        """Only server-held queue entries can receive a new playback window."""
        prefix = self.base_url + MEDIA_PATH
        if self.signer is None or not url.startswith(prefix):
            return url
        filename = self._filename(url[len(prefix):], max_age=None)
        if filename is None:
            return None
        path = self.output_dir / filename
        # A refreshed queue link means this file is still needed for playback.
        # The serializer may use a fresh media config whose root differs from a
        # test or a secondary worker; renew mtime only when this instance owns it.
        if not path.is_symlink() and path.is_file():
            os.utime(path, None)
        return self.playback_url(filename)

    def filename_from_url(self, url: str) -> str | None:
        """Return a signed private media filename for retention protection."""
        prefix = self.base_url + MEDIA_PATH
        if self.signer is None or not url.startswith(prefix):
            return None
        return self._filename(url[len(prefix):], max_age=None)

    def cleanup_expired(
        self, *, protected_filenames: set[str] | frozenset[str] = frozenset(), now: float | None = None
    ) -> int:
        """Remove old private MP3s, leaving queued audio and local public files untouched."""
        if self.signer is None or not self.output_dir.is_dir():
            return 0
        current = time.time() if now is None else now
        cutoff = current - self.retention_seconds
        deleted = 0
        for path in self.output_dir.glob("*.mp3"):
            if path.name in protected_filenames or path.is_symlink():
                continue
            try:
                if path.is_file() and path.stat().st_mtime < cutoff:
                    path.unlink()
                    deleted += 1
            except OSError:
                # Active playback, filesystem races, or permissions must not stop cleanup.
                continue
        return deleted
