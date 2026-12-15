from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import sys
import threading
import time
import uuid
from contextlib import nullcontext
from collections.abc import AsyncIterator
from pathlib import Path

import edge_tts
from aiohttp import ClientError
from edge_tts.exceptions import NoAudioReceived
from dotenv import load_dotenv

from .tts_media import TTSMedia
from .tts_stream import TTSStreamToken

logger = logging.getLogger(__name__)


DEFAULT_VOICE_BY_PERSONA = {
    "maria-sandoval": "fil-PH-BlessicaNeural",
    "berto": "fil-PH-AngeloNeural",
    "berto-eco": "fil-PH-AngeloNeural",
    "robert": "fil-PH-AngeloNeural",
    "robert-eco": "fil-PH-AngeloNeural",
    "andrea-guinto": "en-US-JennyNeural",
    "judy-castillo": "en-US-AriaNeural",
    "francis-reyes": "en-US-GuyNeural",
    "dave-santos": "en-US-AndrewNeural",
    "juan-cruz": "en-US-BrianNeural",
    "eva-mendoza": "en-US-EmmaNeural",
    "ara-villanueva": "en-US-AvaNeural",
    "kate-navarro": "en-US-MichelleNeural",
    "ayesha-ramirez": "en-PH-RosaNeural",
    "maelyn-garcia": "en-GB-SoniaNeural",
    "amira-salazar": "en-US-AnaNeural",
    "justin-mercado": "en-PH-JamesNeural",
}


class TTSConfigurationError(RuntimeError):
    """Raised when the text-to-speech service is not configured."""


class TextToSpeechService:
    """Generate local MP3 files with Microsoft Edge's hosted TTS voices."""

    _CACHEABLE_TEXTS = {
        "Yes, Ma'am.",
        "Yes po, Ma'am.",
        "Opo, Ma'am.",
        "Yes, Ma'am?",
        "Yes, Ma'am!",
        "Ano po, Ma'am?",
        "Sorry, I did not understand. Could you please repeat that?",
        "Pasensya na po, hindi ko naintindihan. Maaari mo bang ulitin?",
        "Sorry po, hindi ko naintindihan. Could you please repeat that?",
    }

    def __init__(
        self,
        *,
        output_dir: Path | None = None,
        public_base_url: str | None = None,
        media: TTSMedia | None = None,
        voice_by_persona: dict[str, str] | None = None,
        default_voice: str | None = None,
    ) -> None:
        load_dotenv()
        self.media = media or TTSMedia.from_env(public_base_url=public_base_url)
        self.output_dir = output_dir or self.media.output_dir
        self.public_base_url = self.media.base_url
        self.voice_by_persona = {
            key.strip().lower(): value
            for key, value in (voice_by_persona or DEFAULT_VOICE_BY_PERSONA).items()
        }
        self.default_voice = default_voice or os.getenv(
            "EDGE_TTS_DEFAULT_VOICE", "fil-PH-BlessicaNeural"
        )
        self._cached_phrases: set[str] = set()
        self._render_locks = [threading.Lock() for _ in range(32)]
        self._cache_lock = threading.RLock()
        self._cache_hits = 0
        self._last_generation_ms: float | None = None

    def _voice_for_persona(
        self, persona_id: str | None, persona_name: str | None = None, voice: str | None = None
    ) -> str:
        if voice and voice.strip():
            return voice.strip()
        candidates = (
            (persona_id or "").strip().lower(),
            (persona_name or "").strip().lower().replace(" ", "-"),
        )
        for candidate in candidates:
            if candidate in self.voice_by_persona:
                return self.voice_by_persona[candidate]
        return self.voice_by_persona.get(
            (persona_id or "").strip().lower(), self.default_voice
        )

    async def _save_audio(self, text: str, voice: str, path: Path, speaking_rate: float = 1.0) -> None:
        for attempt in range(2):
            try:
                if speaking_rate == 1.0:
                    communicator = edge_tts.Communicate(text, voice)
                else:
                    rate_percent = round((speaking_rate - 1.0) * 100)
                    communicator = edge_tts.Communicate(
                        text,
                        voice,
                        rate=f"{rate_percent:+d}%",
                    )
                await communicator.save(str(path))
                return
            except (NoAudioReceived, ClientError, TimeoutError) as error:
                path.unlink(missing_ok=True)
                logger.warning(
                    "Edge TTS transient failure voice=%s attempt=%s/2 error=%s",
                    voice, attempt + 1, type(error).__name__,
                )
                if attempt == 1:
                    raise

    async def stream_audio(
        self,
        text: str,
        *,
        persona_id: str | None = None,
        persona_name: str | None = None,
        voice: str | None = None,
        speaking_rate: float = 1.0,
    ) -> AsyncIterator[bytes]:
        """Yield MP3 frames from Edge TTS without creating a persistent file."""
        if not text.strip():
            raise ValueError("TTS text must not be blank")

        selected_voice = self._voice_for_persona(persona_id, persona_name, voice)
        selected_rate = min(max(float(speaking_rate), 0.25), 2.0)
        if selected_rate == 1.0:
            communicator = edge_tts.Communicate(text, selected_voice)
        else:
            rate_percent = round((selected_rate - 1.0) * 100)
            communicator = edge_tts.Communicate(
                text,
                selected_voice,
                rate=f"{rate_percent:+d}%",
            )

        logger.info(
            "Starting streaming TTS voice=%s speaking_rate=%.2f text_length=%d",
            selected_voice,
            selected_rate,
            len(text),
        )
        audio_bytes = 0
        async for message in communicator.stream():
            if message.get("type") != "audio":
                continue
            data = message.get("data", b"")
            if not data:
                continue
            audio_bytes += len(data)
            yield data
        if audio_bytes == 0:
            raise ValueError("Edge TTS returned empty audio stream")
        logger.info("Streaming TTS completed voice=%s bytes=%d", selected_voice, audio_bytes)

    @staticmethod
    def _run_async(coroutine) -> None:
        # On Windows/Python 3.13, creating the default Proactor loop can block
        # in restricted desktop environments while opening its self-pipe. The
        # selector loop is sufficient for Edge TTS HTTP streaming and avoids
        # that startup stall without changing the synchronous route contract.
        if sys.platform == "win32":
            with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
                runner.run(coroutine)
            return
        asyncio.run(coroutine)

    def synthesize(
        self,
        text: str,
        file_stem: str,
        *,
        persona_id: str | None = None,
        persona_name: str | None = None,
        voice: str | None = None,
        speaking_rate: float = 1.0,
    ) -> str:
        if not text.strip():
            raise ValueError("TTS text must not be blank")

        safe_stem = re.sub(r"[^a-zA-Z0-9_-]", "_", file_stem).strip("_") or "turn"
        media_id = uuid.uuid4().hex
        filename = f"{media_id}.mp3" if self.media.signer else f"{safe_stem}-{media_id}.mp3"
        self.output_dir.mkdir(parents=True, exist_ok=True)
        voice = self._voice_for_persona(persona_id, persona_name, voice)
        speaking_rate = min(max(float(speaking_rate), 0.25), 2.0)
        started = time.perf_counter()
        cacheable = text.strip() in self._CACHEABLE_TEXTS
        render_lock = nullcontext()
        if cacheable:
            text = text.strip()
            digest = hashlib.sha256(f"edge-mp3-v1|{voice}|{text}".encode()).hexdigest()
            filename = f"ack-{digest}.mp3"
            render_lock = self._render_locks[int(digest[:2], 16) % len(self._render_locks)]
        output_path = self.output_dir / filename
        with render_lock:
            cached = cacheable and output_path.is_file() and output_path.stat().st_size > 0
            if not cached:
                temporary = output_path.with_suffix(f".{uuid.uuid4().hex}.part")
                try:
                    if speaking_rate == 1.0:
                        self._run_async(self._save_audio(text, voice, temporary))
                    else:
                        self._run_async(self._save_audio(text, voice, temporary, speaking_rate))
                    if temporary.stat().st_size == 0:
                        raise ValueError("Edge TTS returned empty audio")
                    temporary.replace(output_path)
                finally:
                    temporary.unlink(missing_ok=True)
            with self._cache_lock:
                if cacheable:
                    self._cached_phrases.add(filename)
                self._cache_hits += int(cached)
                self._last_generation_ms = round((time.perf_counter() - started) * 1000, 2)
            # A cache hit can return a long-lived acknowledgement file. Renew its
            # retention age so cleanup cannot remove audio just reissued to a user.
            os.utime(output_path, None)
        return self.media.playback_url(filename)

    def stream_url(self, text: str, *, persona_id: str, speaking_rate: float = 1.0) -> str:
        if not text.strip():
            raise ValueError("TTS text must not be blank")
        persona_id = persona_id.strip()
        if not persona_id:
            raise ValueError("TTS stream URL requires a persona_id")
        speaking_rate = min(max(float(speaking_rate), 0.25), 2.0)
        token = TTSStreamToken.from_env().issue(
            character_id=persona_id,
            text=text,
            speaking_rate=speaking_rate,
        )
        return f"{self.media.base_url}/tts/stream/{token}"

    def diagnostics(self) -> dict:
        return {
            "last_generation_ms": self._last_generation_ms,
            "cache_hits": self._cache_hits,
            "cached_phrases": len(self._cached_phrases),
        }

