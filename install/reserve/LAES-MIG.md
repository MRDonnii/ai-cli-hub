# Reserve til hubben

En anden Linux-maskine med Docker, rsync og ssh holder en kopi klar og tager over, når hovedserveren er væk.

1. Læg `aihub-reserve.py` som `/usr/local/sbin/aihub-reserve` og `aihub-reserve.service` i `/etc/systemd/system/`.
2. Lav `/etc/aihub-reserve.json` (kun læsbar for root) med mindst `main_ssh`, `ssh_key`, `known_hosts`, `main_url`, `main_base`, `gateway`, `own_url` og en lang, tilfældig `token`. De øvrige valg står i `DEFAULTS`.
3. Læg `{"url": "<own_url>", "token": "<samme token>", "name": "<navn>"}` som `reserve.json` i hubbens datamappe på hovedserveren.
4. `systemctl enable --now aihub-reserve`. Se, hvordan det går, med `aihub-reserve status`.

Kommandoer: `status`, `overtag` (skift nu, hovedserverens hub lukkes pænt først), `tilbage` og `synk`.
Kun én hub må køre ad gangen, for de har samme logins og samme adresse. Start derfor aldrig reservens container selv.
