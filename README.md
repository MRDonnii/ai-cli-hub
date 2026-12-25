# AI CLI Hub

A self-hosted Docker workstation and web/desktop UI for running **Claude Code**, **OpenAI Codex CLI**, and **Antigravity CLI (`agy`)** together on your own server (Unraid, Linux, NAS) — accessible from any browser, phone, tablet, macOS, or Windows.

> **Language:** The web interface and desktop app are currently in Danish.

## Features

- **Unified Chat-Agent (Claude & ChatGPT-inspired UI):**
  - Switch freely between **Claude**, **Codex (GPT)**, and **Antigravity (`agy`)** — including **all models and reasoning effort levels** — even mid-task in the same conversation (native `--resume` / `--conversation` within the same provider, automatic handover context when switching providers).
  - Live SSE streaming Markdown, code blocks with 1-click copy, collapsible tool-call & thinking panels, and Stop button.
  - **Image & file upload** up to 50 MB via `Ctrl+V` / `Cmd+V` paste, Drag & Drop, or file picker, with thumbnails and fullscreen lightbox.
  - **Voice dictation & speech:** Audio is recorded in the browser and transcribed by the hub itself (local Whisper via `faster-whisper`, using a GPU when available) or by Google (Gemini) / OpenAI with your own API key under **Indstillinger → Stemme**. Optional Danish read-aloud is downloaded on demand.
  - **Advisor (*Rådgiver*):** Before sending a message, a small model from your chosen provider can evaluate the task and suggest a better or cheaper model, agent, or effort with a countdown (default 30 seconds; configurable to 15/30/60 s or off under **Indstillinger → Rådgiver**). If you do not respond, the message is sent as originally chosen.
- **Desktop-style layout:** One sidebar with Chat, Terminal and Machines, projects with their conversations below, and a composer where you pick agent, model, effort and folder (`Ctrl+B` / `Cmd+B` collapses the sidebar). The previous look is still available under Settings (**Klassisk**).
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
- **Desktop App (macOS & Windows) + Computer Control:**
  - Download the native Mac (Apple Silicon & Intel) and Windows app directly from the hub under **Indstillinger → Om** (built from `desktop-tauri/`). It keeps itself up to date in the background and asks before restarting.
  - With the desktop app connected, agents can ask for permission to view your screen and control the computer (mouse, keyboard, commands) one conversation at a time, with an instant Stop button in both the app and the hub (**Indstillinger → Styr din computer**).
  - **USB from your own computer:** plug an ESP32, a serial dongle or a USB drive into the Mac or PC you sit at, approve it in the desktop app, and the agent can flash it, read from it or move files with the `usb` command.
- **Browser Extension (Chrome & Edge):**
  - Download the extension zip from **Indstillinger → Browser** and load it unpacked in Chrome, Edge, or Brave. It shows your conversations in a side panel next to the page you are on, pairs with a confirmation code, and lets an agent view or control the browser only after you approve inside the browser itself.
- **Guest Access (*Gæsteadgang*):**
  - Let others borrow the hub for a limited time (1–72 hours, or until revoked) without sharing your login. Guests request access at `/gaest`; you approve either isolated chat-only access (no server files or commands) or help in existing conversations, and you can extend or end access at any time. Guest conversations can never control your computer or browser.
- **Test Machines:**
  - Create and view Windows 11 and Ubuntu test machines directly from **Maskiner** (either inside the hub container with `/dev/kvm` or in separate Docker containers).
- **Phone Notifications & Microphone (HTTPS required):**
  - Browser microphone recording and push notifications on your phone require opening the hub over **HTTPS** (for example via the built-in Tailscale integration or a reverse proxy). On iPhone, push notifications also require adding the hub to the Home Screen (iOS 16.4 or newer).

## Quick Start (Docker Compose)

Prebuilt `linux/amd64` images are published to GitHub Container Registry at `ghcr.io/mrdonnii/ai-cli-hub` for every `v*` release (including beta tags such as `v4.30.0-beta.1`), and the latest release is also tagged `latest`.

```bash
git clone https://github.com/MRDonnii/ai-cli-hub.git
cd ai-cli-hub
cp .env.example .env
# Edit .env and set your initial username & password
docker compose up -d
```

To build the image locally instead (for example on `arm64`, or with your own changes), comment out `image:` and uncomment `build: .` in `docker-compose.yml`, then run `docker compose up -d --build`.

**Folder permissions on Linux:** The hub runs as UID/GID `1000` (`aihub`). On a Linux server, Docker creates missing `./data`, `./home`, and `./workspace` folders owned by `root`. Current images automatically hand each non-writable mount folder (not its contents) to UID `1000` at startup. If you prefer to create them beforehand, or run an older image:

```bash
mkdir -p data home workspace && sudo chown 1000:1000 data home workspace
```

Open `http://localhost:8560` in your browser and log in with the credentials from `.env`.

Then open **Accounts & Login** to sign in to the CLIs you use. If a CLI is missing, install it into `~/.local/bin` from **Terminal** (it is kept in `./home`).

**Update:** press **Opdater** on the update page in the hub. The new version starts next to the old one, is tested, and then takes over. Agents, terminals and answers keep running, and the hub returns to the old version by itself if the new one fails. No access to the Docker host is needed.

A few releases also change the container itself. The hub tells you when that is the case, and you then run `docker compose pull && docker compose up -d` (or `git pull && docker compose up -d --build` if you build locally) on the server. The same command is needed once when you come from a version before 4.11.

If you run a version before 4.29 without Compose, or have your own changes in the image, `bash install/opgrader.sh [container]` on the server moves it to the new container. It keeps your folders, ports, settings and own tools, takes a backup and goes back by itself if the new version does not answer. If the server has `/dev/kvm`, it also turns on test machines inside the hub.

### Without Compose (e.g. Unraid)

```bash
mkdir -p data home workspace && sudo chown 1000:1000 data home workspace
docker run -d --name ai-cli-hub --hostname ai-cli-hub \
  --restart unless-stopped --stop-timeout 100 \
  --env-file .env -p 8560:8560 -p 4400:4400 \
  -v "$PWD/data:/data" -v "$PWD/home:/home/aihub" -v "$PWD/workspace:/mnt/ai-workspace" \
  ghcr.io/mrdonnii/ai-cli-hub:latest
```

To build locally instead of pulling from `ghcr.io`, run `docker build -t ai-cli-hub .` and use `ai-cli-hub` as the image name.

Keep `--stop-timeout 100` (Unraid: put it in **Extra Parameters**). Docker otherwise kills the container after 10 seconds, before the agents have signed off, and Claude may then refuse to start them again for a while. Test machines inside the hub also need the time to turn off. Without them the hub still stops in seconds. `--init` is not needed: the image has its own `tini`.

### Memory

The hub itself needs about 0.5 GB, and each open agent a few hundred MB more. What the agents start (tests, builds, data jobs) can use any amount. The hub watches this: it cleans up when memory gets tight, holds back new tasks, and stops a program that is about to use up the server's memory. The agent is told why. See **Settings → Memory** (*Hukommelse*).

Speech recognition runs as its own program. It starts when you press the microphone and closes after 10 minutes without speech, which frees about 0.7 GB (and 2 GB on a graphics card). Change the time with `AI_HUB_VOICE_IDLE_MIN` in `.env`.

Set a hard limit too, so nothing else on the server can be hit: `--memory 8g --memory-swap 8g` with `docker run` (Unraid: in **Extra Parameters**), or `mem_limit` in `docker-compose.yml`. 8 GB suits a server with 32 GB. Test machines count, so add their memory. On a running hub, without a restart: `docker update --memory 8g --memory-swap 8g ai-cli-hub`. If you cannot set a limit on the container, put `AI_HUB_MEMORY_GB=8` in `.env`, and the hub keeps to it on its own.

## Images and diagrams

Under each answer you get small previews of everything visual: image files, images made by ChatGPT or Gemini, Mermaid diagrams, SVG drawings, HTML pages and PDF files. Click one to see it full screen, step through them, view the code or download it. HTML pages run in a sandbox that cannot reach the hub or send anything out.

## Machines & Docker

Open **Machines** (*Maskiner*) and add a computer with its address, user and password. The hub creates its own SSH key, puts it on the machine and then no longer needs the password. You then see status, Docker containers and logs, and get a terminal. Every agent in the hub can use the machines you add, so only add those they may control.

**Unraid with an API key.** Choose *Unraid: adresse og nøgle* to connect an Unraid server without SSH. Create the key in Unraid under **Settings → Management Access → API Keys**. You see status, containers and logs and can start, stop and restart containers, and your agents can use it through the `maskine` command. A key with read-only rights is enough if nothing should be changed. The key is stored only in the hub's data folder and is never shown again. Plain `http` is accepted only on a private network.

**This server and test machines.** From the same page you can create Windows and Linux test machines and see their screen. They need a Linux server with Docker and hardware virtualization (`/dev/kvm`). Press **Installer** next to Windows 11 or Ubuntu and the hub picks the server, disk and size. An agent that needs one asks you first and then installs it itself. It runs either inside the hub (next section) or in its own container next to it. It starts when it is used and turns itself off again: after 30 minutes without use, or 10 minutes when only agents used it.

Either add the server over SSH as above, or give the hub access to its own server:

```bash
echo 'AI_HUB_DOCKER_SOCK=/var/run/docker.sock' >> .env && docker compose up -d
```

With `docker run`, add `-v /var/run/docker.sock:/var/run/docker.sock`. This gives the hub, and the agents in it, full control of that server.

### Test machines inside the hub

On an x86 server with `/dev/kvm` the test machines can run inside the hub's own container, so nothing extra shows up in the server's list of containers. This is optional: without the device the hub works as before. An arm64 image does not include it.

With Compose, put the folder for their disks in `.env` (full path, plenty of space, preferably an SSD), and create `docker-compose.override.yml` next to `docker-compose.yml`, so `git pull` never touches it:

```bash
echo 'AI_HUB_VMS_HOST=/srv/ai-cli-hub/testmachines' >> .env
cat > docker-compose.override.yml <<'YML'
services:
  ai-cli-hub:
    devices:
      - /dev/kvm:/dev/kvm
    volumes:
      - ${AI_HUB_VMS_HOST:?Set AI_HUB_VMS_HOST in .env}:/vms
YML
docker compose up -d
```

The same lines are in `docker-compose.yml` with a `#` in front. With `docker run`, or in **Extra Parameters** on Unraid, add:

```bash
--device /dev/kvm -v /srv/ai-cli-hub/testmachines:/vms -e AI_HUB_VMS_HOST=/srv/ai-cli-hub/testmachines --stop-timeout 100
```

- Use the same folder on both sides. If you already have test machines in their own containers, choose the folder that holds theirs, and they can be moved in from the page.
- The hub turns the machines off properly when its container stops or is replaced. An ordinary update with **Opdater** leaves them running.
- USB devices cannot be connected to a machine inside the hub.

## Tailscale

Tailscale is built into the hub; no second container is needed. Turn it on under **Settings** (*Indstillinger*) and follow the link. The hub then gets its own HTTPS address in your tailnet, and you are signed in automatically from your own devices. Other people must be added on the same page.

To connect without clicking, set these in `.env`:

| Variable | Meaning |
| --- | --- |
| `TS_AUTHKEY` | Auth key from the Tailscale admin console |
| `TS_HOSTNAME` | Name in the tailnet (default `ai-cli-hub`) |
| `TS_EXTRA_ARGS` | Extra arguments for `tailscale up` |
| `AI_HUB_TAILSCALE_ALLOW` | Tailscale logins that are signed in automatically |
| `AI_HUB_TAILSCALE_SSO=false` | Always ask for a password |

If you previously used Unraid's own Tailscale switch on the container, turn it off, so only one of them runs.

## Ollama

Connect your own Ollama under **Accounts & Login** (or set `AI_HUB_OLLAMA_URL`). Its models can then be chosen in chat, and models that support tools can also work as agents. For agents, the hub creates a `<model>-aihub` variant with a longer context in your Ollama. It shares the model's files, and *Disconnect* removes it again.

## Reverse Proxy & SSO

> Do not start uvicorn with `--forwarded-allow-ips '*'`: a client on the same network could then bypass login. The proxy secret is required for proxy login.

AI CLI Hub supports trusted reverse-proxy authentication (e.g. Caddy, Authelia, Authentik, Nginx) via:
- `AI_HUB_TRUSTED_PROXY_HEADER` (e.g. `X-Remote-User`)
- `AI_HUB_TRUSTED_PROXY_SECRET` (sent in `X-AI-Hub-Proxy-Secret`)

## Desktop App (`desktop-tauri/`)

The easiest way to install the desktop app is to download it directly inside the hub under **Indstillinger → Om** (macOS Apple Silicon, macOS Intel, or Windows). Apps from before self-update was added must be replaced by hand once, and the hub says so inside the app.

`.github/workflows/release.yml` builds the native app for every `v*` tag. When all packages are on the release it adds `latest.json`, which installed apps read shortly after start and every four hours. An update is only installed if it is signed with the key whose public half is in `tauri.conf.json`. Versions are compared as `X.Y.Z`, so raise that number for every release: `4.23.0-beta.2` is not offered to someone who has `4.23.0-beta.1`.

| Repository secret | Used for |
| --- | --- |
| `TAURI_SIGNING_PRIVATE_KEY`, `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` | Signing updates. Without them the app is built, but no `latest.json` is published. **If the key is lost, installed apps can never update themselves again.** |
| `MAC_CERT_P12` (base64), `MAC_CERT_PASSWORD` | Self-signed macOS code signing certificate. Gives every version the same identity, so macOS keeps the microphone permission. Without them the app is signed ad hoc. |

To build the app yourself (requires Rust and Node.js 22), run `npx @tauri-apps/cli build` inside `desktop-tauri/`. If you fork this, make your own key with `npx @tauri-apps/cli signer generate` and change `pubkey` and `endpoints`.

## License

MIT
