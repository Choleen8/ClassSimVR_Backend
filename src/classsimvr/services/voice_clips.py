"""Protocol 1 headset clips. Only receipts and eligible assessment events are persisted."""
import asyncio
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import logging
import struct
from threading import Lock
from types import SimpleNamespace
from uuid import UUID

import numpy as np
from fastapi import HTTPException, Request
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from ..models import VoiceClipReceipt
from .transcript_assessment import add_microphone_events, lock_session, utc, utc_now

logger = logging.getLogger(__name__)
RATE = 16_000
MAX_FRAMES = 12 * RATE
MAX_BYTES = MAX_FRAMES * 2 + 4096
PROCESSING_LEASE = timedelta(seconds=60)


def reject(status, code):
    return HTTPException(status_code=status, detail={"code": code})


@dataclass(frozen=True)
class ClipHeaders:
    request_id: str
    sequence: int
    first: datetime
    last: datetime
    lecture: bool = False

    @classmethod
    def parse(cls, headers):
        normalized = {key.lower(): value for key, value in headers.items()}

        def timestamp(name):
            value = datetime.fromisoformat(normalized[name])
            if value.tzinfo is None:
                raise ValueError
            return value.astimezone(timezone.utc)

        try:
            sequence = normalized["x-clip-sequence"]
            if not sequence.isascii() or not sequence.isdecimal() or not 1 <= int(sequence) < 2**31:
                raise ValueError
            return cls(str(UUID(normalized["x-request-id"])), int(sequence),
                       timestamp("x-capture-started-at"), timestamp("x-capture-ended-at"),
                       normalized.get("x-clip-mode", "").strip().lower() == "lecture")
        except (ValueError, KeyError, OverflowError) as error:
            raise reject(422, "invalid_clip_headers") from error


async def read_wav(request: Request):
    if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "audio/wav":
        raise reject(415, "expected_audio_wav")
    length = request.headers.get("content-length")
    if length is not None:
        if not length.isascii() or not length.isdecimal() or len(length) > 20:
            raise reject(422, "invalid_content_length")
        if int(length) > MAX_BYTES:
            raise reject(413, "clip_too_large")
    data = bytearray()
    try:
        async with asyncio.timeout(15):
            async for chunk in request.stream():
                if len(chunk) > MAX_BYTES - len(data):
                    raise reject(413, "clip_too_large")
                data.extend(chunk)
    except TimeoutError as error:
        raise reject(408, "clip_upload_timeout") from error
    if length is not None and len(data) != int(length):
        raise reject(422, "invalid_content_length")
    return data


def pcm_samples(data):
    """Validate RIFF boundaries and PCM layout before exposing samples to Whisper."""
    if (data[:4] != b"RIFF" or data[8:12] != b"WAVE"
            or int.from_bytes(data[4:8], "little") != len(data) - 8):
        raise reject(422, "invalid_wav")
    offset, formatted, samples = 12, False, None
    while offset < len(data):
        if offset + 8 > len(data):
            raise reject(422, "invalid_wav")
        tag, size = struct.unpack_from("<4sI", data, offset)
        start = offset + 8
        offset = start + size + size % 2
        if offset > len(data):
            raise reject(422, "invalid_wav")
        if tag == b"fmt ":
            if (formatted or size < 16 or struct.unpack_from("<HHIIHH", data, start)
                    != (1, 1, RATE, RATE * 2, 2, 16)):
                raise reject(422, "expected_mono_pcm16_16000")
            formatted = True
        elif tag == b"data":
            if not formatted or samples is not None or not size or size % 2:
                raise reject(422, "invalid_wav")
            if size > MAX_FRAMES * 2:
                raise reject(413, "clip_too_large")
            samples = np.frombuffer(data, dtype="<i2", count=size // 2, offset=start)
    if samples is None:
        raise reject(422, "invalid_wav")
    return samples


def next_sequence(db, key):
    latest = db.execute(select(VoiceClipReceipt.sequence, VoiceClipReceipt.status)
                        .where(VoiceClipReceipt.session_id == key)
                        .order_by(VoiceClipReceipt.sequence.desc()).limit(1)).first()
    if latest is None:
        return 1
    return latest.sequence + (latest.status in {"complete", "ready", "delivered"})


def clip_fingerprint(data, clip):
    digest = sha256(data)
    digest.update(f"{clip.first.isoformat()}|{clip.last.isoformat()}".encode())
    return digest.hexdigest()


def incomplete_status(db, key):
    return db.scalar(select(VoiceClipReceipt.status).where(
        VoiceClipReceipt.session_id == key,
        VoiceClipReceipt.status.in_(("processing", "stt_retry", "route_retry", "failed")),
    ).limit(1))


def fetch_ready_responses(db, key, limit, *, drain):
    rows = db.scalars(
        select(VoiceClipReceipt)
        .where(VoiceClipReceipt.session_id == key, VoiceClipReceipt.status == "ready")
        .order_by(VoiceClipReceipt.sequence)
        .limit(limit)
    ).all()
    from ..routes.microphone import MicrophoneStopResponse
    from .tts_media import TTSMedia

    items = []
    media = TTSMedia.from_env()
    for receipt in rows:
        if not receipt.response_json:
            continue
        item = MicrophoneStopResponse.model_validate(json.loads(receipt.response_json))
        # Touch queued media before claiming the outbox item as delivered. This
        # closes the cleanup race between delivery-state commit and serialization.
        for response in item.responses:
            if response.audio_url:
                response.audio_url = media.refresh_queued_url(response.audio_url)
        if drain:
            claimed = db.execute(update(VoiceClipReceipt).where(
                VoiceClipReceipt.session_id == key,
                VoiceClipReceipt.sequence == receipt.sequence,
                VoiceClipReceipt.status == "ready",
            ).values(status="delivered", updated_at=utc_now()))
            if claimed.rowcount != 1:
                continue
        items.append(item)
    if drain and items:
        db.commit()
    return items


def response_from_receipt(receipt):
    if not receipt.response_json:
        return None
    from ..routes.microphone import MicrophoneStopResponse

    return MicrophoneStopResponse.model_validate(json.loads(receipt.response_json))


def in_window(session, clip):
    return (session.assessment_status == "gradable" and session.assessment_started_at is not None
            and session.assessment_ended_at is not None
            and utc(session.assessment_started_at) <= clip.first <= clip.last < utc(session.assessment_ended_at))


class VoiceClipIngestion:
    def __init__(self):
        self._lock = Lock()
        self._active = None

    @contextmanager
    def slot(self, key):
        # Reserve before reading the body. The model and command router are shared.
        with self._lock:
            if self._active == key:
                raise reject(409, "clip_in_flight")
            if self._active is not None:
                raise reject(429, "voice_busy")
            self._active = key
        try:
            yield
        finally:
            with self._lock:
                self._active = None

    async def process(self, db, key, owner, context, clip, data, manager):
        """Process one clip and return its transcript."""
        session = lock_session(db, key)
        if session is None or session.trainee_id != owner:
            raise reject(404, "session_not_found")
        fingerprint = clip_fingerprint(data, clip)
        receipt = db.get(VoiceClipReceipt, (key, clip.sequence))
        is_finished_receipt = False
        if receipt is not None:
            if receipt.request_id != clip.request_id or receipt.fingerprint != fingerprint:
                raise reject(409, "clip_conflict")
            if receipt.status in {"complete", "ready", "delivered"}:
                is_finished_receipt = True
            elif receipt.status not in {"processing", "stt_retry", "route_retry", "failed"}:
                raise reject(409, "clip_in_flight")
            elif receipt.status == "processing" and utc_now() - utc(receipt.updated_at) < PROCESSING_LEASE:
                raise reject(409, "clip_in_flight")
        elif clip.sequence != next_sequence(db, key) or db.scalar(select(VoiceClipReceipt.sequence).where(
                VoiceClipReceipt.session_id == key, VoiceClipReceipt.request_id == clip.request_id)) is not None:
            raise reject(409, "clip_conflict")

        samples = pcm_samples(data)
        seconds = (clip.last - clip.first).total_seconds()
        # The Unreal sender serializes capture times at millisecond precision.
        if seconds <= 0 or abs(seconds - len(samples) / RATE) > 0.002 or clip.last > utc_now():
            raise reject(422, "invalid_capture_interval")
        assessment = context.session_mode == "assessment"
        if assessment and not in_window(session, clip):
            raise reject(409, "outside_assessment_window")
        if session.status != "running" and not (
            session.status == "ending" and receipt is not None and assessment and in_window(session, clip)
        ):
            raise reject(409, "session_not_running")
        if is_finished_receipt:
            return receipt.transcript or ""
        if receipt is None:
            receipt = VoiceClipReceipt(session_id=key, sequence=clip.sequence, request_id=clip.request_id,
                                       fingerprint=fingerprint, status="processing",
                                       processing_stage="transcription", updated_at=utc_now())
            db.add(receipt)
        else:
            receipt.status = "processing"
            receipt.updated_at = utc_now()
        try:
            db.commit()  # Assessment finalization can see accepted in-flight work.
        except IntegrityError as error:
            db.rollback()
            raise reject(409, "clip_conflict") from error

        failure_status = "stt_retry" if receipt.processing_stage == "transcription" else "route_retry"
        try:
            if receipt.processing_stage == "transcription":
                audio = (samples.astype(np.float32) / 32768).tobytes()
                try:
                    receipt.transcript = (await asyncio.to_thread(
                        manager.listener.transcribe_clip, audio, RATE
                    )).strip()
                except Exception as error:
                    if not clip.lecture:
                        raise
                    # Finish the clip as "not saved": retrying would end the teacher's microphone session.
                    logger.warning("Lecture clip transcription failed (%s)", type(error).__name__)
                    receipt.transcript = ""
                receipt.processing_stage = "routing"
                receipt.updated_at = utc_now()
                failure_status = "route_retry"
                session = lock_session(db, key)
                if session is None or session.trainee_id != owner:
                    raise reject(404, "session_not_found")
                if assessment and receipt.transcript:
                    add_microphone_events(db, session, clip.first, clip.last, transcript=receipt.transcript)
                db.commit()

            transcript = receipt.transcript or ""
            session = lock_session(db, key)
            if session is None or session.trainee_id != owner:
                raise reject(404, "session_not_found")
            if receipt.processing_stage == "routing":
                if clip.lecture:
                    # Students only listen: no name matching, command, AI reply or audio.
                    if self._can_route(session, clip, assessment):
                        manager.router.record_lecture(f"db:{key}", transcript)
                    result = SimpleNamespace(target="none", responses=[])
                elif transcript and self._can_route(session, clip, assessment):
                    result = await asyncio.to_thread(
                        manager.router.handle, transcript, session_id=f"db:{key}", classroom_context=context,
                        selected_grade_level=context.grade,
                    )
                else:
                    result = SimpleNamespace(target="none", responses=[])
                from ..routes.microphone import MicrophoneStopResponse
                response = MicrophoneStopResponse(
                    transcript=transcript, target=result.target, responses=result.responses
                )
                receipt.response_json = json.dumps(
                    response.model_dump(mode="json"), ensure_ascii=False, separators=(",", ":")
                )
                receipt.processing_stage = "publishing"
                receipt.updated_at = utc_now()
                db.commit()  # A retry after a crash never reruns the student command router.

            session = lock_session(db, key)
            if session is None or session.trainee_id != owner:
                raise reject(404, "session_not_found")
            response = response_from_receipt(receipt)
            if response is None:
                raise RuntimeError("voice response was not persisted before publishing")
            manager.publish_clip(
                db, receipt, session, clip, response.transcript,
                SimpleNamespace(target=response.target, responses=response.responses),
            )
        except Exception as error:
            db.rollback()
            try:
                retry_receipt = db.get(VoiceClipReceipt, (key, clip.sequence))
                if retry_receipt is not None and retry_receipt.status == "processing":
                    retry_receipt.status = failure_status
                    retry_receipt.updated_at = utc_now()
                    db.commit()
            except SQLAlchemyError:
                db.rollback()
                logger.exception("Unable to persist voice clip retry state")
            logger.warning("Voice clip processing failed (%s)", type(error).__name__)
            raise reject(503, "voice_processing_failed") from error
        return transcript

    @staticmethod
    def _can_route(session, clip, assessment):
        return session.status in {"running", "ending"} and (not assessment or in_window(session, clip))
