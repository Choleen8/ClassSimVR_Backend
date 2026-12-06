from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from ..services.tts_media import MEDIA_PATH, TTSMedia


def install_tts_media(app: FastAPI, media: TTSMedia) -> None:
    media.output_dir.mkdir(parents=True, exist_ok=True)
    if media.signer is None:
        app.mount("/audio", StaticFiles(directory=media.output_dir), name="audio")
        return

    @app.api_route(MEDIA_PATH + "{token}", methods=["GET", "HEAD"], include_in_schema=False)
    def play_tts(token: str) -> FileResponse:
        headers = {"Cache-Control": "private, no-store"}
        path = media.playback_file(token)
        if path is None:
            raise HTTPException(status_code=404, headers=headers)
        return FileResponse(path, media_type="audio/mpeg", headers=headers)
