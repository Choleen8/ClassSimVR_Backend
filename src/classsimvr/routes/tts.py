from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, model_validator

from ..services.auth import get_current_account
from ..services.tts import TextToSpeechService
from ..services.tts_stream import TTSStreamToken

router = APIRouter()


class TtsSynthesizeRequest(BaseModel):
    character_id: str = Field(min_length=1, max_length=128)
    text: str | None = Field(default=None, max_length=12000)
    ssml: str | None = Field(default=None, max_length=16000)
    text_type: Literal["text", "ssml"] = "text"
    language_code: str = Field(default="en-US", min_length=2, max_length=20)
    speaking_rate: float = Field(default=1.0, ge=0.25, le=2.0)

    @model_validator(mode="after")
    def validate_content(self) -> "TtsSynthesizeRequest":
        content = self.ssml if self.text_type == "ssml" else self.text
        if not content or not content.strip():
            field = "ssml" if self.text_type == "ssml" else "text"
            raise ValueError(f"{field} must not be blank")
        if self.text_type == "ssml":
            raise ValueError("SSML is not supported by the current Edge TTS backend")
        self.character_id = self.character_id.strip()
        self.text = self.text.strip() if self.text else None
        self.language_code = self.language_code.strip()
        return self


class TtsSynthesizeResponse(BaseModel):
    audio_url: str


class TtsStreamResponse(BaseModel):
    stream_url: str


def get_tts_service() -> TextToSpeechService:
    return TextToSpeechService()


@router.post("/tts/synthesize", response_model=TtsSynthesizeResponse)
def synthesize_tts(
    body: TtsSynthesizeRequest,
    _account=Depends(get_current_account),
    tts: TextToSpeechService = Depends(get_tts_service),
) -> TtsSynthesizeResponse:
    try:
        audio_url = tts.synthesize(
            body.text or "",
            f"direct-{body.character_id}",
            persona_id=body.character_id,
            speaking_rate=body.speaking_rate,
        )
    except Exception as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="TTS synthesis is temporarily unavailable",
        ) from error
    return TtsSynthesizeResponse(audio_url=audio_url)


@router.post("/tts/stream", response_class=StreamingResponse)
async def stream_tts(
    body: TtsSynthesizeRequest,
    _account=Depends(get_current_account),
    tts: TextToSpeechService = Depends(get_tts_service),
) -> StreamingResponse:
    """Stream MP3 data as it is produced; no temporary media URL is created."""
    if body.text_type == "ssml":
        # TtsSynthesizeRequest currently rejects SSML, but keep this guard if
        # the request model gains another construction path later.
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="SSML is not supported")

    return StreamingResponse(
        tts.stream_audio(
            body.text or "",
            persona_id=body.character_id,
            speaking_rate=body.speaking_rate,
        ),
        media_type="audio/mpeg",
        headers={
            "Cache-Control": "no-store",
            "X-TTS-Streaming": "edge-mp3",
        },
    )


@router.post("/tts/stream-url", response_model=TtsStreamResponse)
def create_tts_stream_url(
    body: TtsSynthesizeRequest,
    _account=Depends(get_current_account),
    tts: TextToSpeechService = Depends(get_tts_service),
) -> TtsStreamResponse:
    token = TTSStreamToken.from_env().issue(
        character_id=body.character_id,
        text=body.text or "",
        speaking_rate=body.speaking_rate,
    )
    return TtsStreamResponse(stream_url=f"{tts.media.base_url}/tts/stream/{token}")


@router.get("/tts/stream/{token}", response_class=StreamingResponse)
async def play_tts_stream(
    token: str,
    tts: TextToSpeechService = Depends(get_tts_service),
) -> StreamingResponse:
    claims = TTSStreamToken.from_env().read(token)
    if claims is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="TTS stream expired or invalid")
    return StreamingResponse(
        tts.stream_audio(
            str(claims["text"]),
            persona_id=str(claims["character_id"]),
            speaking_rate=float(claims.get("speaking_rate", 1.0)),
        ),
        media_type="audio/mpeg",
        headers={"Cache-Control": "no-store", "X-TTS-Streaming": "edge-mp3"},
    )
