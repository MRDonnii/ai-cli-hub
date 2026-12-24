#!/bin/bash
# Løfter en ældre AI CLI Hub (før 4.29) til den nye udgave, når det ikke kan gøres med knappen i hubben.
# Den gamle containers mapper, porte, indstillinger og egne værktøjer beholdes. Går noget galt, startes den gamle igen.
#   bash opgrader.sh [containernavn]
# VENT=1: spørger ikke, men venter, til ingen agenter har arbejdet i ROLIG_MIN minutter (højst VENT_TIMER timer).
set -euo pipefail
umask 077

NAVN=${1:-ai-cli-hub}
VERSION=${AI_HUB_VERSION:-v4.29.0-beta.1}
KILDE=ghcr.io/mrdonnii/ai-cli-hub:$VERSION
NYT=ai-cli-hub:opgraderet-${VERSION#v}
GAMMEL=$NAVN-gammel
GRUND=2  # tallet i filen BASE. Har hubben det allerede, klarer knappen resten
STEMPEL=$(date +%Y%m%d-%H%M%S)

sig() { printf '\n\033[1m%s\033[0m\n' "$*"; }
stop() { printf '\n\033[31m%s\033[0m\n' "$*" >&2; exit 1; }
felt() { docker inspect -f "$1" "$2"; }

command -v docker >/dev/null || stop "Kør kommandoen i terminalen på selve serveren, ikke inde i hubben."
docker inspect "$NAVN" >/dev/null 2>&1 || stop "Der er ingen container, der hedder $NAVN."
docker inspect "$GAMMEL" >/dev/null 2>&1 && stop "Containeren $GAMMEL findes allerede fra et tidligere forsøg. Slet den først, hvis den ikke skal bruges."
[ "$(felt '{{.State.Running}}' "$NAVN")" = true ] || stop "$NAVN kører ikke. Start den først."
DATA=$(felt '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Source}}{{end}}{{end}}' "$NAVN")
[ -n "$DATA" ] && [ -d "$DATA" ] || stop "Kan ikke finde hubbens datamappe. Der er ikke ændret noget."
IMAGE=$(felt '{{.Image}}' "$NAVN")
BRUGER=$(felt '{{.Config.User}}' "$NAVN")
[ -n "$BRUGER" ] || BRUGER=root
FOER=$(docker exec "$NAVN" curl -fsS http://127.0.0.1:8560/api/health | sed -n 's/.*"version":"\([^"]*\)".*/\1/p')
HAR=$(docker exec "$NAVN" cat /opt/ai-cli-hub/BASE 2>/dev/null | tr -dc 0-9 || true)
if [ "${HAR:-0}" -ge "$GRUND" ]; then
  stop "Hubben ($FOER) kan allerede opdatere sig selv. Brug knappen Opdatér i hubben."
fi

PLADS=$(df --output=avail -BG "$(docker info -f '{{.DockerRootDir}}')" | tail -1 | tr -dc 0-9)
[ "$PLADS" -ge 15 ] || stop "Docker har kun $PLADS GB ledig plads. Der skal bruges 15 GB. Der er ikke ændret noget."

# Antal agenter i gang: hubbens egne svar og samtaler, der er skrevet i for nylig (også fra Remote Control).
i_gang() {
  docker exec "$NAVN" sh -c '
    a=$(ps -eo args | grep -E "(claude|codex|agy) .*(stream-json|--print| -p | exec )" | grep -v -e sdk-url -e grep | wc -l)
    b=$(find "$HOME"/.claude*/projects "$HOME"/.codex*/sessions -name "*.json*" -mmin -'"${ROLIG_MIN:-5}"' 2>/dev/null | wc -l)
    echo $((a + b))' 2>/dev/null || echo 1
}

# Testmaskiner kan køre inde i hubben, når serveren har /dev/kvm. Ellers ændres der ikke noget.
VMS=
if [ -c /dev/kvm ] && [ "$(uname -m)" = x86_64 ]; then
  # Har hubben allerede testmaskiner på serveren, bruges deres mappe, så de kan flytte ind.
  for M in $(docker ps -aq --filter name=^/aihub-vm-); do
    [ -n "$VMS" ] || VMS=$(dirname "$(felt '{{range .Mounts}}{{if eq .Destination "/storage"}}{{.Source}}{{end}}{{end}}' "$M")")
    # Mappen skifter ejer til hubben, så roden af et drev dur ikke.
    case "$VMS" in /?*) ! mountpoint -q "$VMS" || VMS= ;; *) VMS= ;; esac
  done
  [ -n "$VMS" ] || VMS=$DATA/testmaskiner
fi

sig "1/5  Henter og bygger $VERSION oven på din nuværende udgave ($FOER). Hubben kører imens."
ARB=$(mktemp -d); trap 'rm -rf "$ARB"' EXIT
docker tag "$IMAGE" "ai-cli-hub:foer-$STEMPEL"
cat > "$ARB/Dockerfile" <<DOCKER
FROM $KILDE AS ny
FROM ai-cli-hub:foer-$STEMPEL
USER root
RUN mkdir -p /etc/apt/keyrings \\
 && curl -fsSL https://pkgs.tailscale.com/stable/ubuntu/noble.noarmor.gpg -o /usr/share/keyrings/tailscale-archive-keyring.gpg \\
 && echo "deb [signed-by=/usr/share/keyrings/tailscale-archive-keyring.gpg] https://pkgs.tailscale.com/stable/ubuntu noble main" > /etc/apt/sources.list.d/tailscale.list \\
 && rm -f /etc/apt/sources.list.d/docker*.list /etc/apt/sources.list.d/docker*.sources \\
 && curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc \\
 && echo "deb [arch=\$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu noble stable" > /etc/apt/sources.list.d/docker.list \\
 && apt-get update && apt-get install -y --no-install-recommends tailscale docker-ce-cli sshpass tini \\
 && rm -rf /var/lib/apt/lists/* /opt/ai-cli-hub
COPY --from=ny /usr/local/lib/aihub-vmnet.s[o] /usr/local/lib/
RUN set -e; if [ -e /usr/local/lib/aihub-vmnet.so ]; then apt-get update; \\
 apt-get install -y --no-install-recommends qemu-system-x86 qemu-utils ovmf genisoimage wimtools cabextract; rm -rf /var/lib/apt/lists/*; fi
COPY --from=ny --chown=$BRUGER /opt/ai-cli-hub /opt/ai-cli-hub
COPY --from=ny /usr/local/bin/maskine /usr/local/bin/testmaskine /usr/local/bin/proeveru[m] /usr/local/bin/
RUN install -d -m 700 -o $BRUGER /run/ai-hub && install -d -o $BRUGER /var/run/tailscale \\
 && /opt/ai-cli-hub/venv/bin/python -c "import fastapi, uvicorn, httpx"
LABEL dk.aihub.tailscale=builtin
USER $BRUGER
WORKDIR /opt/ai-cli-hub
CMD []
ENTRYPOINT ["/usr/bin/tini", "-s", "--", "/bin/sh", "-c", "[ ! -d /vms ] || [ -w /vms ] || sudo -n chown \$(id -u):\$(id -g) /vms; exec /opt/ai-cli-hub/venv/bin/python -P /opt/ai-cli-hub/supervisor.py"]
DOCKER
docker build -t "$NYT" "$ARB" || stop "Den nye udgave kunne ikke bygges. Der er ikke ændret noget, og hubben kører videre."

# Opretter den nye container med præcis de samme indstillinger som den gamle.
cat > "$ARB/opret.py" <<'PY'
import http.client, json, socket, sys
old_name, name, image, vms = sys.argv[1:]
def api(method, path, body=None):
    c = http.client.HTTPConnection("localhost"); c.sock = socket.socket(socket.AF_UNIX); c.sock.connect("/var/run/docker.sock")
    c.request(method, path, json.dumps(body) if body is not None else None, {"Content-Type": "application/json"})
    r = c.getresponse(); raw = r.read()
    if r.status >= 300: sys.exit(f"Docker svarede {r.status}: {raw.decode()[:400]}")
    return json.loads(raw or b"{}")
old = api("GET", f"/containers/{old_name}/json")
was = api("GET", f"/images/{old['Image']}/json").get("Config") or {}
new = api("GET", f"/images/{image}/json").get("Config") or {}
cfg, host = old["Config"], old["HostConfig"]
keep = {k: cfg.get(k) for k in ("Hostname", "Domainname", "Tty", "OpenStdin", "ExposedPorts") if cfg.get(k)}
if keep.get("Hostname") == old["Id"][:12]: keep.pop("Hostname")
own = [e for e in cfg.get("Env") or [] if e not in (was.get("Env") or [])]
if vms:  # testmaskiner inde i hubben: adgang til /dev/kvm og en mappe til deres diske. Er de der allerede, røres de ikke
    if not any(d.get("PathInContainer") == "/dev/kvm" for d in host.get("Devices") or []):
        host["Devices"] = [*(host.get("Devices") or []), {"PathOnHost": "/dev/kvm", "PathInContainer": "/dev/kvm", "CgroupPermissions": "rwm"}]
    there = next((m.get("Source") for m in old.get("Mounts") or [] if m.get("Destination") == "/vms"), None)
    if there is None:
        host["Binds"] = [*(host.get("Binds") or []), f"{vms}:/vms"]
    if there is None or not any(e.startswith("AI_HUB_VMS_HOST=") for e in own):
        own = [e for e in own if not e.startswith("AI_HUB_VMS_HOST=")] + [f"AI_HUB_VMS_HOST={there or vms}"]
labels = {k: v for k, v in (cfg.get("Labels") or {}).items() if (was.get("Labels") or {}).get(k) != v}
body = {**keep, "Image": image, "Env": own, "Labels": labels, "StopTimeout": max(100, cfg.get("StopTimeout") or 0), "HostConfig": host}
if cfg.get("User") and cfg["User"] != was.get("User"): body["User"] = cfg["User"]
mode = host.get("NetworkMode", "default")
nets = (old.get("NetworkSettings") or {}).get("Networks") or {}
if mode not in ("default", "bridge", "host", "none") and not mode.startswith("container:"):
    body["NetworkingConfig"] = {"EndpointsConfig": {n: {"IPAMConfig": v.get("IPAMConfig"), "Aliases": [a for a in v.get("Aliases") or [] if a != old["Id"][:12]]} for n, v in list(nets.items())[:1]}}
api("POST", f"/containers/create?name={name}", body)
for n in list(nets)[1:] if "NetworkingConfig" in body else []:
    api("POST", f"/networks/{n}/connect", {"Container": name})
print("Oprettet:", name)
PY

sig "2/5  Klar til at skifte. Hubben er væk i et par minutter."
if [ "${VENT:-}" = 1 ]; then
  SLUT=$((SECONDS + ${VENT_TIMER:-24} * 3600)); SIDST=
  while N=$(i_gang); [ "$N" != 0 ]; do
    [ "$SECONDS" -lt "$SLUT" ] || stop "Agenterne arbejdede hele tiden. Der er ikke skiftet, og hubben kører videre som før."
    [ "$(date +%H)" = "$SIDST" ] || { SIDST=$(date +%H); echo "$(date +%H:%M)  Venter: agenterne arbejder."; }
    sleep 20
  done
  echo "$(date +%H:%M)  Ingen agenter arbejder. Skifter nu."
elif [ "${JA:-}" != 1 ]; then
  [ "$(i_gang)" = 0 ] || echo "OBS: Der er agenter i gang. De bliver afbrudt."
  read -r -p "Skriv ja for at skifte nu: " SVAR < /dev/tty || SVAR=
  [ "${SVAR,,}" = ja ] || { echo "Stoppet. Hubben kører videre som før. Kør kommandoen igen, når du er klar."; exit 0; }
fi

BACKUP=$(dirname "$DATA")/$(basename "$DATA")-backup-$STEMPEL.tgz
GENSTART=$(felt '{{.HostConfig.RestartPolicy.Name}}' "$NAVN"); [ -n "$GENSTART" ] || GENSTART=no
SKIFTET=0
tilbage() {
  trap - ERR INT TERM
  set +e
  sig "Noget gik galt. Går tilbage til $FOER."
  if [ "$SKIFTET" = 1 ]; then
    docker logs --tail 40 "$NAVN" 2>&1 | sed 's/^/   | /'
    docker stop -t 100 "$NAVN" >/dev/null 2>&1; docker rm "$NAVN" >/dev/null 2>&1
    [ -s "$BACKUP" ] && tar xzf "$BACKUP" -C "$DATA"
  fi
  docker inspect "$GAMMEL" >/dev/null 2>&1 && docker rename "$GAMMEL" "$NAVN"
  docker update --restart="$GENSTART" "$NAVN" >/dev/null; docker start "$NAVN" >/dev/null && echo "Den gamle hub kører igen."
  exit 1
}
trap tilbage ERR INT TERM

sig "3/5  Lukker agenterne pænt og tager en sikkerhedskopi af hubbens data."
docker stop -t 30 "$NAVN" >/dev/null
docker cp "$NAVN:/opt/ai-cli-hub/app" - 2>/dev/null | gzip > "$(dirname "$DATA")/gammel-hub-kode-$STEMPEL.tgz" || true
# --ignore-failed-read: låse og sokler uden indhold må ikke stoppe kopien.
tar czf "$BACKUP" --ignore-failed-read --exclude=./releases --exclude=./downloads --exclude=./whisper-models --exclude=./testmaskiner -C "$DATA" .
echo "Sikkerhedskopi: $BACKUP"

sig "4/5  Starter den nye udgave."
docker update --restart=no "$NAVN" >/dev/null
docker rename "$NAVN" "$GAMMEL"
SKIFTET=1
docker run --rm -i --user root --entrypoint /opt/ai-cli-hub/venv/bin/python -v /var/run/docker.sock:/var/run/docker.sock "$NYT" - "$GAMMEL" "$NAVN" "$NYT" "$VMS" < "$ARB/opret.py"
# Den gamle politik blev sat til "no" lige før, så den rigtige sættes her.
docker update --restart="$GENSTART" "$NAVN" >/dev/null
docker start "$NAVN" >/dev/null

sig "5/5  Kontrollerer, at den nye udgave svarer."
OK=0; EFTER=
for _ in $(seq 60); do
  EFTER=$(docker exec "$NAVN" curl -fsS -m 4 http://127.0.0.1:8560/api/health 2>/dev/null | sed -n 's/.*"version":"\([^"]*\)".*/\1/p' || true)
  if [ -n "$EFTER" ]; then OK=$((OK + 1)); else OK=0; fi
  [ "$OK" -ge 8 ] && break
  sleep 3
done
[ "$OK" -ge 8 ] || tilbage
trap - ERR INT TERM

sig "Færdig. Hubben er løftet fra $FOER til $EFTER."
echo "Næste gang kan du opdatere med knappen i hubben."
echo "Den gamle hub ligger stoppet som $GAMMEL. Når alt virker, kan den slettes med: docker rm $GAMMEL"
