FROM python:3.12-slim-bookworm

RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates ripgrep \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir claude-agent-sdk==0.2.134 \
    && mkdir -p /work /etc/claude-code \
    && groupadd --gid 10001 claude \
    && useradd --uid 10001 --gid 10001 --home-dir /tmp/claude-home --no-create-home claude

ENV HOME=/tmp/claude-home PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_ATTR_NOSYSTEM=1

COPY claude_docker /opt/claude-docker/claude_docker
COPY managed-settings.json /etc/claude-code/managed-settings.json
WORKDIR /opt/claude-docker
USER 10001:10001
ENTRYPOINT ["timeout", "--signal=TERM", "--kill-after=3s"]
CMD ["30s", "python", "-m", "claude_docker.container"]
