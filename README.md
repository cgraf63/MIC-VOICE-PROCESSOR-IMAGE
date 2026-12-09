# MIC VOICE PROCESSOR – Image

Baut das fertige SD-Karten-Image für den [MIC VOICE PROCESSOR](https://github.com/cgraf63/MIC-VOICE-PROCESSOR) (Raspberry Pi Zero 2 W, 3, 4, 5, 64 Bit). Dieses Repo ist privat. Der Code des Voice-Prozessors liegt im öffentlichen Repo und wird beim Bau von dort geklont.

## Image bauen

GitHub: **Actions → Image bauen → Run workflow**.
- **Version**: optional, z. B. `0.2.0`. Leer lassen ergibt das Datum.
- **Branch**: der Branch von MIC-VOICE-PROCESSOR, normalerweise `main`.

Nach etwa 1–2 Stunden (x86-Runner mit qemu-Emulation) liegt das Image im Release **v&lt;version&gt;** dieses Repos, zusammen mit einer `.sha256`- und einer `.info.txt`-Datei.

Lokal unter Linux (root; auf x86 zusätzlich `qemu-user-static`):

```bash
sudo ./build.sh --version 0.2.0
sudo ./build.sh --app /pfad/zu/MIC-VOICE-PROCESSOR   # lokale Arbeitskopie statt GitHub
```

## Was im Image steckt

| Datei | Zweck |
|---|---|
| `build.sh` | Basis-Image (Raspberry Pi OS Lite) laden, vergrössern, im chroot anpassen, verkleinern, mit xz packen |
| `files/customize.sh` | läuft im Image: ruft `deploy/install.sh --image` des Voice-Prozessors auf, Probelauf, WLAN-Einrichtung, Service-Zugang, Hostname |
| `files/wifi-setup.py` | Hotspot **VOICEPROC-Setup** und Captive Portal für die WLAN-Wahl, Wächter bei WLAN-Verlust, WPA2-Fallback, Protokoll `voiceproc-log.txt` auf der Boot-Partition |
| `files/wifi-powersave-off.conf` | WLAN-Stromsparen aus (wichtig beim Zero 2 W) |
| `files/voiceproc-access.sh` | Service-Zugang über `voiceproc-access.txt` auf der Boot-Partition |

`/opt/voiceproc` ist im Image eine Git-Kopie von MIC-VOICE-PROCESSOR. Updates kommen deshalb später direkt über **SYSTEM → Software-Update** in der Oberfläche. Ein neues Image braucht es nur für Änderungen am System selbst (WLAN-Einrichtung, Basis-OS).

## Erster Start

1. Das Image mit dem **Raspberry Pi Imager** schreiben (*Eigenes Image verwenden*), ohne Anpassungen.
2. Pi einschalten. Ohne Netzwerkkabel erscheint nach etwa 1,5 Minuten das WLAN **VOICEPROC-Setup**. Mit dem Handy verbinden und dein WLAN wählen. Der Zero 2 W kann nur 2,4 GHz.
3. Im Browser **http://voiceproc.local:8080/** öffnen.

Service-Zugang (SSH): auf der Boot-Partition eine Datei `voiceproc-access.txt` anlegen:

```
user=admin
password=MeinGeheimnis123
```

Das Image-System ist vom SHACK-SERVER-Image übernommen.
