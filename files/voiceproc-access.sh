#!/bin/bash
#
# MIC VOICE PROCESSOR - Service-Zugang (SSH) ohne Raspberry Pi Imager.
# Übernommen vom SHACK-SERVER-Image.
#
# A text file  voiceproc-access.txt  on the boot partition (bootfs):
#
#     user=admin
#     password=MySecret123
#
# At every boot: the user is created (or gets the new password), sudo,
# SSH switched on - then the file is deleted (the password does not
# stay on the card). The service user "voiceproc" is never touched.
# Without the file nothing happens.
#

set -u

log() {
    echo "voiceproc-access: $*"
    for d in /boot/firmware /boot; do
        if [ -d "$d" ] && [ -w "$d" ]; then
            echo "$(date '+%Y-%m-%d %H:%M:%S') Zugang: $*" >>"$d/voiceproc-log.txt" 2>/dev/null
            break
        fi
    done
}

FILE=""
for candidate in /boot/firmware/voiceproc-access.txt /boot/voiceproc-access.txt; do
    [ -f "$candidate" ] && FILE="$candidate" && break
done
[ -z "$FILE" ] && exit 0

# Windows editors: CRLF, BOM
content="$(sed -e 's/\r$//' -e '1s/^\xEF\xBB\xBF//' "$FILE")"
user="$(printf '%s\n' "$content" | sed -n 's/^[[:space:]]*user[[:space:]]*=[[:space:]]*//p' | head -1 | tr -d '[:space:]')"
password="$(printf '%s\n' "$content" | sed -n 's/^[[:space:]]*password[[:space:]]*=[[:space:]]*//p' | head -1)"
password="${password%"${password##*[![:space:]]}"}"   # trailing blanks off

# the file goes in any case (password not left on the card)
shred -u "$FILE" 2>/dev/null || rm -f "$FILE"

user="${user:-admin}"

if ! [[ "$user" =~ ^[a-z][a-z0-9_-]{0,30}$ ]] || [ "$user" = "voiceproc" ] || [ "$user" = "root" ]; then
    log "ungültiger Benutzername '$user' (klein, mit Buchstabe beginnen, nicht voiceproc/root)"
    exit 0
fi

if [ ${#password} -lt 6 ]; then
    log "Passwort zu kurz (mindestens 6 Zeichen)"
    exit 0
fi

if ! id "$user" >/dev/null 2>&1; then
    useradd --create-home --shell /bin/bash --comment "VOICEPROC service access" "$user"
    log "Benutzer $user angelegt"
fi

for group in sudo adm dialout audio video plugdev netdev; do
    getent group "$group" >/dev/null && usermod -aG "$group" "$user"
done

printf '%s:%s\n' "$user" "$password" | chpasswd
log "Passwort von $user gesetzt"

# --no-block: diese Unit läuft "Before=ssh.service" - ein blockierendes
# "enable --now" würde auf ssh warten und ssh auf uns (Verklemmung)
systemctl enable ssh >/dev/null 2>&1 || systemctl enable sshd >/dev/null 2>&1 || true
systemctl start --no-block ssh >/dev/null 2>&1 || systemctl start --no-block sshd >/dev/null 2>&1 || true
log "SSH on - ssh $user@voiceproc.local"
