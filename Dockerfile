FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN groupadd --system classsimvr \
    && useradd --system --gid classsimvr --home-dir /app --shell /usr/sbin/nologin classsimvr

RUN apt-get update \
    && apt-get install --no-install-recommends -y libportaudio2 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN python -m pip install --upgrade pip \
    && python -m pip install --no-cache-dir -r requirements.txt

COPY src ./src
COPY migrations ./migrations
COPY scripts ./scripts
COPY docker/entrypoint.sh ./docker/entrypoint.sh
COPY docker/healthcheck.py ./docker/healthcheck.py

RUN mkdir -p /app/audio /app/private_tts \
    && chmod +x /app/docker/entrypoint.sh \
    && chown -R classsimvr:classsimvr /app

USER classsimvr
EXPOSE 8000

ENTRYPOINT ["/app/docker/entrypoint.sh"]
