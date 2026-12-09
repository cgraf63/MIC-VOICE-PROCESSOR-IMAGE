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
    echo "voiceproc-access: invalid user name '$user'"
    exit 0
fi

if [ ${#password} -lt 6 ]; then
    echo "voiceproc-access: password too short (at least 6 characters)"
    exit 0
fi

if ! id "$user" >/dev/null 2>&1; then
    useradd --create-home --shell /bin/bash --comment "VOICEPROC service access" "$user"
    echo "voiceproc-access: user $user created"
fi

for group in sudo adm dialout audio video plugdev netdev; do
    getent group "$group" >/dev/null && usermod -aG "$group" "$user"
done

printf '%s:%s\n' "$user" "$password" | chpasswd
echo "voiceproc-access: password of $user set"

systemctl enable --now ssh >/dev/null 2>&1 || systemctl enable --now sshd >/dev/null 2>&1 || true
echo "voiceproc-access: SSH on - ssh $user@voiceproc.local"
