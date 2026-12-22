# AI CLI Hub

A self-hosted Docker workstation and web/desktop UI for running **Claude Code**, **OpenAI Codex CLI**, and **Antigravity CLI (`agy`)** together on your own server (Unraid, Linux, NAS) — accessible from any browser, phone, tablet, macOS, or Windows.

## Features

- **Unified Chat-Agent (Claude & ChatGPT-inspired UI):**
  - Switch freely between **Claude**, **Codex (GPT)**, and **Antigravity (`agy`)** — including **all models and reasoning effort levels** — even mid-task in the same conversation (native `--resume` / `--conversation` within the same provider, automatic handover context when switching providers).
  - Live SSE streaming Markdown, code blocks with 1-click copy, collapsible tool-call & thinking panels, and Stop button.
  - **Image & file upload** up to 50 MB via `Ctrl+V` / `Cmd+V` paste, Drag & Drop, or file picker, with thumbnails and fullscreen lightbox.
  - Voice dictation (Web Speech API) and collapsible sidebars (`Ctrl+B` / `Cmd+B`).
- **Desktop-style layout:** One sidebar with Chat, Terminal and Machines, projects with their conversations below, and a composer where you pick agent, model, effort and folder. The previous look is still available under Settings (**Klassisk**).
- **Unified Conversation History & Live Auto-Sync:**
  - Automatically indexes conversations across Claude, Codex, and Antigravity and syncs live changes from disk so your web UI is never behind.
- **Live Subscription & Quota Overview:**
  - Real-time 5-hour and 7-day/weekly quota bars with reset countdowns across your accounts, plus a recommended next-provider banner.
- **Shared Skills System:**
  - Create and manage skills in the UI, invoke them with `/slug` slash-commands in chat, and automatically sync them as `SKILL.md` to `~/.claude/skills`, `~/.codex/skills`, and `~/.gemini/config/skills`.
- **Persistent Web Terminal (`xterm.js` + `tmux`):**
  - Launch and reattach persistent CLI sessions from mobile or desktop without losing state.
- **Account Login & OAuth Callback Bridge:**
  - Built-in localhost OAuth callback relay so you can authenticate headless CLI tools from any remote browser/phone without VNC.
- **1-Click CLI Updates & Remote Control Manager:**
  - Keep `claude`, `codex`, and `agy` updated on persistent storage and manage background remote-control processes with live logs.
- **Desktop App (macOS & Windows) + PWA:**
  - Includes an Electron wrapper in `desktop/` for macOS (`arm64` + `x64`) and Windows (`x64`), plus PWA support for iOS/Android.

## Quick Start (Docker Compose)

```bash
git clone https://github.com/MRDonnii/ai-cli-hub.git
cd ai-cli-hub
cp .env.example .env
# Edit .env and set your initial username & password
docker compose up -d --build
```

Open `http://localhost:8560` in your browser and log in with the credentials from `.env`.

Inside the container (via **Terminal** or `docker exec`), install whichever CLIs you use into `~/.local/bin` (persistent via `./home:/home/aihub`), then authenticate them in **Accounts & Login**.

## Machines & Docker

List your servers in `/data/machines.json` and the hub shows their status, their Docker containers, logs, start/stop/restart and a terminal. Every agent gets the same list as a shared skill.

```json
[{"id": "server", "name": "Server", "ssh": "root@192.0.2.10", "docker": true, "appdata": "/mnt/appdata"}]
```

Access uses the SSH key in the hub's home folder. The host key must already be in `known_hosts`.

## Reverse Proxy & SSO

> **Security fix in 4.7.0:** earlier versions trusted `X-Forwarded-For` from anyone, so a client on the same network could bypass login. Update, and do not start uvicorn with `--forwarded-allow-ips '*'`. The proxy secret is now required for proxy login. Set `AI_HUB_TAILSCALE_ALLOW` to the Tailscale logins that may sign in automatically, or `AI_HUB_TAILSCALE_SSO=false` to turn that off.


AI CLI Hub supports trusted reverse-proxy authentication (e.g. Caddy, Authelia, Authentik, Nginx) via:
- `AI_HUB_TRUSTED_PROXY_HEADER` (e.g. `X-Remote-User`)
- `AI_HUB_TRUSTED_PROXY_SECRET` (sent in `X-AI-Hub-Proxy-Secret`)

## Building the Desktop App (macOS & Windows)

```bash
cd desktop
npm install
npm run build:all
```

Packaged `.zip` builds appear in `desktop/dist/`.

## License

MIT
