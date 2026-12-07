"""Remove expired private TTS files while preserving queued voice responses."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import select

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))
load_dotenv(PROJECT_ROOT / ".env")

from classsimvr.database import SessionLocal  # noqa: E402
from classsimvr.models import VoiceClipReceipt  # noqa: E402
from classsimvr.services.tts_media import TTSMedia  # noqa: E402

def queued_media_filenames(db, media: TTSMedia) -> set[str]:
    protected: set[str] = set()
    rows = db.execute(
        select(VoiceClipReceipt.response_json).where(
            VoiceClipReceipt.status.in_(("ready", "processing", "route_retry")),
            VoiceClipReceipt.response_json.is_not(None),
        )
    ).scalars()
    for response_json in rows:
        try:
            response = json.loads(response_json)
        except (TypeError, json.JSONDecodeError):
            raise RuntimeError("Cannot safely scan malformed pending voice response; cleanup aborted")
        if not isinstance(response, dict) or not isinstance(response.get("responses", []), list):
            raise RuntimeError("Cannot safely scan malformed pending voice response; cleanup aborted")
        for item in response.get("responses", []):
            if not isinstance(item, dict):
                raise RuntimeError("Cannot safely scan malformed pending voice response; cleanup aborted")
            url = item.get("audio_url")
            if isinstance(url, str) and (filename := media.filename_from_url(url)):
                protected.add(filename)
    return protected


def main() -> None:
    media = TTSMedia.from_env()
    with SessionLocal() as db:
        protected = queued_media_filenames(db, media)
    removed = media.cleanup_expired(protected_filenames=protected)
    print(f"Removed {removed} expired private TTS file(s); protected {len(protected)} queued file(s).")


if __name__ == "__main__":
    main()
