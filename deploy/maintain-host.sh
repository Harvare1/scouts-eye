#!/usr/bin/env bash
set -euo pipefail
role=${1:?missing host role}
host=${2:?missing host}
case "$role:$OPERATION" in
  app[12]:plugins|app[12]:docker|proxy:caddy|app[12]:system|proxy:system|app[12]:inventory|proxy:inventory) ;;
  *) exit 2 ;;
esac
remote() {
  sshpass -e ssh -o StrictHostKeyChecking=accept-new -o ConnectTimeout=10 -o ServerAliveInterval=20 "root@$host" "$@"
}
echo "Checking: $role"
if [[ "$OPERATION" == system ]]; then
  before=$(remote cat /proc/sys/kernel/random/boot_id)
  if [[ "$role" == app1 ]]; then
    remote 'python3 -I -' < deploy/snapshot.py
  fi
fi
log=$(mktemp)
trap 'rm -f "$log"' EXIT
remote "bash -s -- $OPERATION $role" < deploy/components.sh | tee "$log"
if [[ "$OPERATION" == system ]]; then
  if grep -qx 'Reboot scheduled' "$log"; then
    for attempt in {1..48}; do
      sleep 10
      if after=$(remote cat /proc/sys/kernel/random/boot_id 2>/dev/null) && [[ -n "$after" && "$after" != "$before" ]]; then
        echo 'Reboot confirmed'
        break
      fi
      if (( attempt == 48 )); then echo 'Reboot unconfirmed'; exit 1; fi
    done
  fi
  for attempt in {1..10}; do
    if remote "bash -s -- verify $role" < deploy/components.sh; then exit 0; fi
    sleep 6
  done
  exit 1
fi
