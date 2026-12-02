# syntax=docker/dockerfile:1
FROM python:3.12-slim

# Optional broker client libraries, e.g. --build-arg EXTRAS="paho-mqtt kafka-python pulsar-client"
ARG EXTRAS=""
# uid/gid of the unprivileged user owning /data (match a host user when bind-mounting a directory)
ARG SIM_UID=10001
ARG SIM_GID=10001

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    SIM_HOST=0.0.0.0 \
    SIM_PORT=8000 \
    SIM_SCENARIO=scenario_a_basic_line \
    SIM_DATA_DIR=/data

WORKDIR /app

RUN pip install "fastapi>=0.110" "uvicorn[standard]>=0.29" \
    && if [ -n "$EXTRAS" ]; then pip install $EXTRAS; fi

# /app is read-only application code; built-in scenarios in /app/scenarios are seeded into
# /data/scenarios at startup (never overwriting files already in the volume).
COPY simulator/ ./simulator/
COPY scenarios/ ./scenarios/
COPY web/ ./web/

# All persistent state (scenarios, checkpoints, runs) lives in /data, owned by the runtime user so a
# fresh named volume is initialised with the right ownership.
RUN groupadd --system --gid "$SIM_GID" sim \
    && useradd --system --uid "$SIM_UID" --gid "$SIM_GID" --home-dir /app sim \
    && mkdir -p /data/scenarios /data/checkpoints /data/runs \
    && chown -R sim:sim /data && chmod -R u+rwX,g+rwX /data
USER sim

VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
    CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"SIM_PORT\"]}/api/sim', timeout=2)" || exit 1

CMD ["python", "-m", "simulator"]
