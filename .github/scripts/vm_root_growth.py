"""Use the same ext4 resize policy during builds and retained image repairs."""

GROW_ROOT = r'''#!/bin/sh
set -eu
# Resolve the mounted root instead of assuming a SCSI bus or partition number.
root=$(readlink -f "$(findmnt -n -o SOURCE /)")
case "$root" in /dev/*) ;; *) echo 'Root is not a block device' >&2; exit 1;; esac
[ "$(findmnt -n -o FSTYPE /)" = ext4 ] || { echo 'Expected an ext4 root' >&2; exit 1; }
[ "$(lsblk -dn -o TYPE "$root")" = part ] || { echo 'Expected a plain root partition' >&2; exit 1; }
parent=$(lsblk -dn -o PKNAME "$root")
part=$(cat "/sys/class/block/${root##*/}/partition")
case "$parent" in ''|*/*|*[!a-zA-Z0-9_.-]*) echo 'Invalid root disk' >&2; exit 1;; esac
case "$part" in ''|*[!0-9]*) echo 'Invalid root partition number' >&2; exit 1;; esac
[ "$part" -gt 0 ]
if output=$(growpart "/dev/$parent" "$part" 2>&1); then
  printf '%s\n' "$output"
else
  status=$?
  printf '%s\n' "$output"
  # growpart uses exit 1 for the normal case on subsequent boots.
  if [ "$status" -ne 1 ] || ! printf '%s\n' "$output" | grep -q '^NOCHANGE:'; then
    exit "$status"
  fi
fi
resize2fs "$root"
'''

GROW_UNIT = '''[Unit]
Description=Grow the mounted ext4 root partition
After=local-fs.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/image-grow-root

[Install]
WantedBy=multi-user.target
'''
