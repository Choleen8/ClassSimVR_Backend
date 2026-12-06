# Docker Compose deployment

This deployment runs the ClassSimVR FastAPI backend and PostgreSQL together on one host. It preserves the existing `/api/v1` HTTP API and WebSocket endpoint paths.

## Requirements

- Docker Desktop with Compose v2
- At least 8 GB RAM for the CPU speech/AI dependencies
- A host machine reachable by the Unreal client over the local network
- A production `.env` file kept outside version control

## First setup

1. Copy `.env.example` to `.env`.
2. Replace `POSTGRES_PASSWORD`, `APP_SESSION_SECRET`, and `JWT_SECRET` with long random values.
3. Set `OPENAI_API_KEY` if live AI learner behavior or assessment is enabled.
4. Set the exact HTTPS Google OAuth callback in `GOOGLE_REDIRECT_URI` when OAuth is used.
5. Set `PUBLIC_BASE_URL` to the backend's client-facing HTTPS origin, such as `https://classroom.example`. Configure the reverse proxy to forward playback requests to the backend.
6. Build and start the stack:

```powershell
docker compose up -d --build
```

The backend waits for PostgreSQL, creates the SQLAlchemy baseline schema, applies the numbered SQL migrations, and then starts Uvicorn on port 8000.
The supplied entrypoint requires `WEB_CONCURRENCY=1`, starts exactly one Uvicorn worker, and disables Uvicorn access logs so time-limited TTS URL tokens in request paths are not written there. Do not replace this entrypoint with a command that enables access logs.

## Verify the deployment

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
docker compose ps
docker compose logs --tail=100 backend
```

The health response should contain `status: ok` and `api_version: v1`. The backend and database should both report healthy or running.

## Unreal connection

On the same machine, use:

```text
http://127.0.0.1:8000
```

From another machine on the same network, use the Docker host’s LAN IPv4 address:

```text
http://<backend-host-ip>:8000
```

Allow inbound TCP port 8000 in the host firewall if the Unreal machine cannot connect.

## TTS playback on Railway and production Compose

Railway and `APP_ENV=production` use signed HTTPS playback. On Railway, the backend derives its origin from `RAILWAY_PUBLIC_DOMAIN`. Set `PUBLIC_BASE_URL` to select a custom HTTPS origin. For production Compose, set it explicitly. Configure a random `TTS_MEDIA_SECRET` of at least 32 characters, or use the existing `JWT_SECRET` fallback. All instances serving the same audio need the same key and access to the same private files. Rotating the signing key invalidates previously issued links. Application logs do not intentionally emit media URLs; ensure Railway proxy/edge access logs also omit or redact paths under `/api/v1/media/tts/`, because the path token is a temporary credential.

Unreal can open the returned `audio_url` directly for five minutes. GET, HEAD and byte-range requests work without a login header. Polling the microphone response queue issues a fresh five-minute link for each signed reply. Expired links and unsigned filenames return 404. The production app serves no files under `/audio`. Forward media requests to the app and keep both audio directories out of public static hosting. Treat the full URL as a temporary credential and omit it from client, proxy and access logs.

Private TTS files use a seven-day default retention (`TTS_MEDIA_RETENTION_SECONDS=604800`, accepted range one hour to one year). Run `python scripts/cleanup_private_tts.py` periodically as a maintenance task using the same database and private media volume. It removes only expired MP3 files and protects signed audio still attached to unclaimed `ready`/in-progress voice receipts; queue URL refreshes also renew the file retention timestamp. Raw microphone audio is never written by this cleanup. Do not run a cleanup task against a different volume from the API instance.

The voice coordinator, student persona memory, and response queues are process-local except for the database-backed uploaded-clip receipt/outbox path. The supported deployment is one API worker and one application instance/replica until all remaining coordination state is shared. The entrypoint rejects `WEB_CONCURRENCY` values other than `1`; it cannot enforce Railway's replica count. No Railway deployment manifest or live deployment settings were available during this review, so confirm the Railway service is configured for one replica before deployment. This task did not inspect or modify live Railway.

For local development outside Railway, use `APP_ENV=development`. The backend serves existing and newly generated MP3s under `/audio`, with `http://127.0.0.1:8000` as the default origin.

## Persistent data

- PostgreSQL data is stored in the `postgres_data` named volume.
- Production TTS writes generated MP3s to `private_tts_data` at `/app/private_tts`. The separate `audio_data` volume preserves legacy local audio.
- Recreating containers preserves these volumes.
- `docker compose down` stops and removes containers but keeps volumes.
- `docker compose down -v` deletes the database and audio volumes and must only be used when data destruction is intended.

## Production responsibilities

This is a self-hosted production-style deployment, not a complete public-internet setup. Put TLS and authentication-aware reverse proxying in front of it before exposing it publicly. Back up PostgreSQL and audio data, rotate secrets, restrict port 8000 to trusted networks, and follow the project’s privacy, consent, retention, and deletion requirements.

The default container uses CPU inference. GPU speech inference requires a separate NVIDIA-enabled deployment and is intentionally not enabled by this Compose file.

## Voice clip schema rollout

The voice receipt table is introduced by migration `006_voice_clip_receipts.sql`; `007_voice_clip_recovery_and_outbox.sql` adds retry-stage and durable response fields using additive `ADD COLUMN IF NOT EXISTS` statements. The Docker entrypoint applies sorted numbered SQL migrations at startup, so deploy only after a verified backup and planned startup window, and confirm migration 006 precedes 007 in the image. Do not separately apply the same scripts when using this entrypoint. Neither migration was applied as part of this change.

## Stop and update

```powershell
docker compose down
docker compose up -d --build
```

Do not remove volumes during a normal update.
