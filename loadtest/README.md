# Load test

A [Locust](https://locust.io) test of the chat path against a copy you run yourself, with a stub model server in
place of the AI provider, so a run costs nothing and shows CA Mode's own limits: the model queue
(`MODEL_CONCURRENCY_*`, `MODEL_QUEUE_SECONDS`), the answer time budget (`CHAT_DEADLINE_SECONDS`), memory and CPU.
Results and the recommended settings are in [docs/hosting.md](../docs/hosting.md#capacity-load-test).

- `stub_model.py`: an OpenAI-compatible server (standard library only). The request router's call gets a
  `general_finance` tool call after `--router-delay` seconds; every other call gets a short answer, streamed over
  `--delay` seconds with `usage`, as OpenRouter and OpenAI send it. `GET /v1/stats` shows the most calls it had in
  flight at once, which must never exceed the app's `MODEL_CONCURRENCY_*`.
- `locustfile.py`: each simulated person creates a local profile, signs out, signs in with the PIN, unlocks,
  accepts the privacy notice, opens a Finance Agent chat, then asks one streamed question at a time with a 2 to 6
  second pause. `chat answer` is the whole answer; its failures are named by the error event (`modelBusy`,
  `chatDeadline`) or the HTTP refusal.
- `summarise.py`: groups the per-answer log by user step.

Never point it at the hosted copy: it creates profiles and, with a real provider, spends credits.

## Run

Locust is not in `requirements-dev.txt`; install it in its own virtual environment (Python 3.12 or 3.13).

```bash
python3.13 -m venv .venv-load
.venv-load/bin/pip install locust
```

Start the stub (all interfaces, so the container can reach it):

```bash
python loadtest/stub_model.py --host 0.0.0.0 --port 9100 --delay 4
```

Build the image and run it with production's memory limit, a fresh data folder inside the container, a generated
master key and no real keys. The env file is only for this test; never pass the project's `.env`.

```bash
docker build -t ca-mode-load:test .
cat > /tmp/ca-mode-load.env <<EOF
AI_PROVIDER=openrouter
OPENROUTER_API_KEY=stub-not-a-real-key
OPENROUTER_BASE_URL=http://host.docker.internal:9100/v1
OPENROUTER_MODEL=stub
OPENROUTER_ROUTER_MODEL=stub
AI_FALLBACK_PROVIDER=
REQUEST_ROUTER=model
APP_ORIGIN=http://localhost:8090
APP_MASTER_KEY=$(python3 -c "import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())")
SNAPSHOT_SCHEDULER_ENABLED=false
MF_DATA_ENABLED=false
LOGOS_ENABLED=false
LOG_LEVEL=WARNING
EOF
docker run -d --name ca-mode-load --memory=1g --memory-swap=1g --cpus=1 -p 127.0.0.1:8090:8080 --env-file /tmp/ca-mode-load.env ca-mode-load:test
```

Step the users up, two minutes each, and summarise; watch memory alongside with `docker stats ca-mode-load`:

```bash
LOAD_STEPS=5,10,20,30,40 LOAD_STEP_SECONDS=120 LOAD_LOG=answers.jsonl .venv-load/bin/locust -f loadtest/locustfile.py --host http://127.0.0.1:8090 --headless --only-summary
python loadtest/summarise.py answers.jsonl --settle 40
curl -s localhost:9100/v1/stats
```

Without `LOAD_STEPS`, Locust's own `-u`, `-r` and `-t` apply. `LOAD_QUESTION`, `LOAD_PIN`, `LOAD_THINK_MIN` and
`LOAD_THINK_MAX` change the question, the PIN and the pause. Leave `RATE_LIMITS_ENABLED` off for the test: every
simulated person comes from one address. Remove the container afterwards (`docker rm -f ca-mode-load`); its
profiles go with it.
