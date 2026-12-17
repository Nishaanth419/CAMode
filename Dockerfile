# Pinned by digest: the image changes only when this line does (refresh it with
# `docker buildx imagetools inspect python:3.12-slim`, take the index digest, and re-run CI).
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# The app runs as this user. On a server, the mounted data, key and backup directories must belong to it:
#   sudo chown -R 10001:10001 /srv/ca-mode/data /srv/ca-mode/key /srv/ca-mode/backups   (docs/hosting.md)
RUN groupadd --system --gid 10001 camode \
    && useradd --system --uid 10001 --gid camode --home-dir /app --no-create-home --shell /usr/sbin/nologin camode \
    && mkdir -p /app/.data /run/ca-mode /backups \
    && chown camode:camode /app/.data /run/ca-mode /backups \
    && chmod 700 /app/.data /run/ca-mode /backups

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY frontend ./frontend
# Operator commands (python -m scripts.plans / backup / page_views) run inside the container.
COPY scripts ./scripts

# The commit this image was built from, served as /revision.txt, so the smoke test (scripts/smoke.py) can wait
# until a server runs the image it is meant to check. The "Publish image" workflow and the e2e job pass it.
# Not part of index.html or the service worker's shell, so no cache-buster changes with it.
ARG REVISION=unknown
RUN printf '%s\n' "$REVISION" > frontend/revision.txt

# Numeric so a runtime (Kubernetes runAsNonRoot, docker --user checks) can tell it is not root.
USER 10001:10001

EXPOSE 8080
# One worker, always: unlocked keys, rate limits and private chats live in process memory
# (app.db.claim_single_process() refuses a second process). On a deploy, requests in flight get
# --timeout-graceful-shutdown seconds to finish; Compose's stop_grace_period is a little longer.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080} --workers 1 --timeout-graceful-shutdown ${GRACEFUL_SHUTDOWN_SECONDS:-90}"]
