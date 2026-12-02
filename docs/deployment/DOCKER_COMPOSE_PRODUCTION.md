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
5. Build and start the stack:

```powershell
docker compose up -d --build
```

The backend waits for PostgreSQL, creates the SQLAlchemy baseline schema, applies the numbered SQL migrations, and then starts Uvicorn on port 8000.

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

## Persistent data

- PostgreSQL data is stored in the `postgres_data` named volume.
- Generated and uploaded audio is stored in the `audio_data` named volume.
- Recreating containers does not remove either volume.
- `docker compose down` stops and removes containers but keeps volumes.
- `docker compose down -v` deletes the database and audio volumes and must only be used when data destruction is intended.

## Production responsibilities

This is a self-hosted production-style deployment, not a complete public-internet setup. Put TLS and authentication-aware reverse proxying in front of it before exposing it publicly. Back up PostgreSQL and audio data, rotate secrets, restrict port 8000 to trusted networks, and follow the project’s privacy, consent, retention, and deletion requirements.

The default container uses CPU inference. GPU speech inference requires a separate NVIDIA-enabled deployment and is intentionally not enabled by this Compose file.

## Stop and update

```powershell
docker compose down
docker compose up -d --build
```

Do not remove volumes during a normal update.
