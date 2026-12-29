FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=en_US.UTF-8 \
    LC_ALL=en_US.UTF-8 \
    TZ=UTC

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    wget \
    gnupg \
    git \
    tmux \
    jq \
    ripgrep \
    openssh-client \
    python3 \
    python3-pip \
    python3-venv \
    build-essential \
    locales \
    tzdata \
    sudo \
    procps \
    iputils-ping \
    dnsutils \
    unzip \
    zip \
    nano \
    vim-tiny \
    htop \
    less \
    file \
    socat \
    bsdutils \
    && locale-gen en_US.UTF-8 \
    && rm -rf /var/lib/apt/lists/*

# Node.js 22 LTS
RUN mkdir -p /etc/apt/keyrings \
    && curl -fsSL https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key | gpg --dearmor -o /etc/apt/keyrings/nodesource.gpg \
    && echo "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://deb.nodesource.com/node_22.x nodistro main" > /etc/apt/sources.list.d/nodesource.list \
    && apt-get update && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

# Tailscale (remote access) and the Docker client (Machines) are part of the hub. Neither runs until you turn it on.
# tini reaps dead processes, so a stopped agent can always start again.
RUN curl -fsSL https://pkgs.tailscale.com/stable/ubuntu/noble.noarmor.gpg -o /usr/share/keyrings/tailscale-archive-keyring.gpg \
    && echo "deb [signed-by=/usr/share/keyrings/tailscale-archive-keyring.gpg] https://pkgs.tailscale.com/stable/ubuntu noble main" > /etc/apt/sources.list.d/tailscale.list \
    && curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc \
    && echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu noble stable" > /etc/apt/sources.list.d/docker.list \
    && apt-get update && apt-get install -y --no-install-recommends tailscale docker-ce-cli sshpass tini \
    && install -d -m 700 -o 1000 -g 1000 /var/run/tailscale \
    && rm -rf /var/lib/apt/lists/*

# uv (Python package/MCP runner)
RUN curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin sh

# Create non-root user (UID/GID 1000)
RUN if id -u ubuntu >/dev/null 2>&1; then userdel -r ubuntu || true; fi \
    && groupadd -g 1000 aihub || true \
    && useradd -m -u 1000 -g 1000 -s /bin/bash aihub \
    && echo "aihub ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/aihub \
    && chmod 0440 /etc/sudoers.d/aihub

WORKDIR /opt/ai-cli-hub

COPY requirements.txt /opt/ai-cli-hub/requirements.txt
RUN python3 -m venv /opt/ai-cli-hub/venv \
    && /opt/ai-cli-hub/venv/bin/pip install --no-cache-dir --upgrade pip \
    && /opt/ai-cli-hub/venv/bin/pip install --no-cache-dir -r /opt/ai-cli-hub/requirements.txt

# Test machines that run inside the hub: QEMU, and what it takes to make a Windows that installs itself.
# They need /dev/kvm on an x86 server, so an arm64 image leaves them out. Without the device nothing here is used.
# vmnet.c keeps the machines away from what only listens inside the hub, and the build stops if that does not work.
# The star: some hubs copy a release into their own source folder without vmnet.c. They still build, just without test machines inside.
COPY BASE vmnet.c* /tmp/vmnet/
RUN set -e; if [ "$(dpkg --print-architecture)" = amd64 ] && [ -f /tmp/vmnet/vmnet.c ]; then \
      apt-get update; \
      apt-get install -y --no-install-recommends qemu-system-x86 qemu-utils ovmf genisoimage wimtools cabextract; \
      rm -rf /var/lib/apt/lists/*; \
      gcc -O2 -Wall -shared -fPIC -o /usr/local/lib/aihub-vmnet.so /tmp/vmnet/vmnet.c; \
      LD_PRELOAD=/usr/local/lib/aihub-vmnet.so python3 -c "import socket; s = socket.socket(); l = socket.socket(); l.bind(('127.0.0.1', 0)); l.listen(); assert s.connect_ex(l.getsockname()) == 111"; \
    fi; rm -rf /tmp/vmnet

COPY app /opt/ai-cli-hub/app
COPY --chmod=0755 bin/ /usr/local/bin/
COPY supervisor.py BASE /opt/ai-cli-hub/
RUN mkdir -p /opt/ai-cli-hub/app/static/vendor \
    && curl -fsSL https://cdn.jsdelivr.net/npm/@xterm/xterm@5.5.0/lib/xterm.js -o /opt/ai-cli-hub/app/static/vendor/xterm.js \
    && curl -fsSL https://cdn.jsdelivr.net/npm/@xterm/xterm@5.5.0/css/xterm.css -o /opt/ai-cli-hub/app/static/vendor/xterm.css \
    && curl -fsSL https://cdn.jsdelivr.net/npm/@xterm/addon-fit@0.10.0/lib/addon-fit.js -o /opt/ai-cli-hub/app/static/vendor/addon-fit.js \
    && curl -fsSL https://cdn.jsdelivr.net/npm/@xterm/addon-web-links@0.11.0/lib/addon-web-links.js -o /opt/ai-cli-hub/app/static/vendor/addon-web-links.js \
    && mkdir -p /opt/ai-cli-hub/app/static/vendor/novnc \
    && curl -fsSL https://registry.npmjs.org/@novnc/novnc/-/novnc-1.7.0.tgz | tar xz -C /opt/ai-cli-hub/app/static/vendor/novnc --strip-components=1 package/core package/vendor package/LICENSE.txt \
    && mkdir -p /data /data/logs /workspace /run/ai-hub \
    && chown -R aihub:aihub /opt/ai-cli-hub /data /workspace /run/ai-hub \
    && chmod 700 /run/ai-hub

USER aihub
ENV HOME=/home/aihub \
    USER=aihub \
    TERM=xterm-256color \
    PATH=/home/aihub/.local/bin:/home/aihub/.npm-global/bin:/usr/local/bin:/usr/bin:/bin \
    LD_LIBRARY_PATH=/opt/ai-cli-hub/venv/lib/python3.12/site-packages/nvidia/cublas/lib:/opt/ai-cli-hub/venv/lib/python3.12/site-packages/nvidia/cudnn/lib \
    AI_HUB_DATA_DIR=/data \
    AI_HUB_PORT=8560

LABEL dk.aihub.tailscale=builtin

EXPOSE 8560 4400

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8560/api/health || exit 1

# The supervisor keeps the port open and runs the hub from a slot, so a new version can take over without downtime.
# On Linux, Docker creates missing bind-mount folders as root. Hand each folder (not its contents) to the hub user when not writable.
ENTRYPOINT ["/usr/bin/tini", "-s", "--", "/bin/sh", "-c", "for d in /data \"$HOME\" /mnt/ai-workspace /workspace /vms; do [ ! -d \"$d\" ] || [ -w \"$d\" ] || sudo -n chown \"$(id -u):$(id -g)\" \"$d\" 2>/dev/null || true; done; exec /opt/ai-cli-hub/venv/bin/python -P /opt/ai-cli-hub/supervisor.py"]

# Ikonet og WebUI-linket på Unraids Docker-side
LABEL net.unraid.docker.icon="https://raw.githubusercontent.com/MRDonnii/ai-cli-hub/main/app/static/icon-512.png"
LABEL net.unraid.docker.webui="http://[IP]:[PORT:8560]/"
