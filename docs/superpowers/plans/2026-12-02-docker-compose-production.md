# Docker Compose Production Deployment Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a production-oriented Docker Compose deployment for the ClassSimVR FastAPI backend and PostgreSQL database without changing the existing HTTP or WebSocket API.

**Architecture:** Build the backend in a Python 3.12 image, run it as a non-root user with Uvicorn, and connect it to PostgreSQL through `DATABASE_URL`. Use Compose for the backend and database, persist PostgreSQL data and backend audio files in named volumes, and keep all secrets in an uncommitted `.env` file.

**Tech Stack:** Docker, Docker Compose, Python 3.12, FastAPI, Uvicorn, PostgreSQL 16, SQLAlchemy, existing SQL migrations.

**Spec:** Existing backend deployment requirements in `README.md`, `AGENTS.md`, and the approved option-2 deployment decision.

## Global Constraints

- Preserve all existing `/api/v1` HTTP routes and WebSocket routes.
- Do not copy `.env`, credentials, `.venv`, caches, tests, or Git metadata into the image.
- Keep PostgreSQL data and uploaded/generated audio outside the container filesystem.
- Run the application as a non-root user.
- Keep migration execution explicit and compatible with the existing migration scripts.
- Do not expose secrets in Dockerfile, Compose YAML, image layers, or logs.
- Keep CPU deployment as the default; GPU support remains optional.

## Review Focus

- A fresh deployment must wait for PostgreSQL health before starting the backend.
- The backend must retain access to persistent `/app/audio` storage after container recreation.
- A missing or invalid required environment variable must be visible without leaking secret values.
- The container must start with the same FastAPI import path used locally.
- The API health endpoint must be reachable through the published host port.

### Task 1: Add production container files

**Files:**
- Create: `Dockerfile`
- Create: `.dockerignore`
- Create: `docker-compose.yml`
- Create: `.env.example`
- Create: `docker/entrypoint.sh`
- Create: `docker/healthcheck.py`

**Interfaces:**
- Container command: `uvicorn classsimvr.app:app --host 0.0.0.0 --port 8000`
- Backend health URL: `/api/v1/health`
- Database service: `postgres:16-alpine`
- Persistent mounts: PostgreSQL data and `/app/audio`

- [ ] Build a multi-layer Python 3.12 backend image with dependencies installed from `requirements.txt`, source copied from `src`, and a non-root runtime user.
- [ ] Exclude secrets, local environments, caches, tests, Git files, and development artifacts through `.dockerignore`.
- [ ] Define Compose services for `db` and `backend`, including PostgreSQL health checks, restart policy, environment wiring, named volumes, and port publishing.
- [ ] Add an entrypoint that applies the existing migrations before launching Uvicorn, failing clearly if migration setup fails.
- [ ] Add a container health check that probes the local API without embedding credentials.
- [ ] Add a safe `.env.example` containing non-secret production configuration placeholders and the Compose database URL.

### Task 2: Add deployment documentation

**Files:**
- Modify: `README.md`
- Modify: `AGENTS.md`
- Create: `docs/deployment/DOCKER_COMPOSE_PRODUCTION.md`

- [ ] Document required environment variables, secret handling, startup, health verification, logs, shutdown, backup considerations, and Unreal connection settings.
- [ ] Document that the Compose stack is a production-like self-hosted deployment and that production data backups and TLS/reverse proxy remain operational responsibilities.
- [ ] Document the published API port and how another machine should reach the backend over the host machine’s LAN IPv4 address.

### Task 3: Verify the deployment

**Files:**
- No additional source files.

- [ ] Run the existing test suite with `pytest`.
- [ ] Build the image with `docker compose build`.
- [ ] Start the stack with `docker compose up -d` using a temporary test environment that does not overwrite the user’s `.env`.
- [ ] Verify `GET /api/v1/health` through the published port and verify both services report healthy/running.
- [ ] Inspect logs for startup errors and confirm no secret values are printed.
- [ ] Stop the stack with `docker compose down` while preserving named volumes.
