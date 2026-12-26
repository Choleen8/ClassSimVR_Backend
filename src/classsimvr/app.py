import os
from threading import Thread

from fastapi import FastAPI

from .routes.behavior import router as behavior_router
from .routes.health import router as health_router
from .routes.personas import router as persona_router
from .routes.sessions import router as session_router
from .routes.recordings import router as recording_router
from .routes.assessment import router as assessment_router
from .routes.auth import oauth_router, router as auth_router
from .routes.turns import router as turn_router
from .routes.microphone import microphone_manager, router as microphone_router
from .routes.students import router as student_registry_router
from .routes.websocket import router as websocket_router
from .routes.curriculum import router as curriculum_router
from .routes.tts_media import install_tts_media
from .routes.tts import router as tts_router
from .services.tts_media import TTSMedia

app = FastAPI(title="ClassSim VR API")
install_tts_media(app, TTSMedia.from_env())
app.include_router(behavior_router)
app.include_router(health_router)
app.include_router(persona_router)
app.include_router(session_router)
app.include_router(recording_router)
app.include_router(assessment_router)
app.include_router(auth_router)
app.include_router(turn_router)
app.include_router(microphone_router)
app.include_router(student_registry_router)
app.include_router(websocket_router)
app.include_router(curriculum_router)
app.include_router(tts_router)
app.include_router(oauth_router)


@app.on_event("startup")
def warm_up_transcriber() -> None:
    """Load Whisper before the first classroom clip without delaying server readiness."""
    if os.getenv("WHISPER_WARMUP", "false").strip().casefold() == "true":
        Thread(target=microphone_manager.listener.warmup_transcriber, name="whisper-warmup", daemon=True).start()


@app.on_event("shutdown")
def release_microphone() -> None:
    microphone_manager.shutdown()
