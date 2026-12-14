#!/usr/bin/env bash
# Run only through the manually dispatched component workflow.
set -euo pipefail
export LC_ALL=C DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l
mode=${1:?missing operation}
case "$mode" in
  inventory|plugins|docker|caddy) ;;
  *) exit 2 ;;
esac
. /etc/os-release
echo "System: $PRETTY_NAME"
if [[ "${2:-}" == proxy ]]; then
  candidates=(caddy)
  caddy validate --config /etc/caddy/Caddyfile >/dev/null 2>&1
  systemctl is-active --quiet caddy
  caddy version
  if find /etc/caddy/sites -type f ! -name andrablicken.caddy -print -quit | grep -q .; then echo "Other site files: yes"; fi
else
  candidates=(docker-compose-plugin docker-buildx-plugin docker-compose-v2 docker-buildx)
  if [[ "$mode" != plugins ]]; then
    candidates+=(docker-ce docker-ce-cli containerd.io docker.io containerd runc)
  fi
  docker version --format 'Docker client {{.Client.Version}} server {{.Server.Version}}'
  docker compose version
  docker buildx version
  docker info --format 'Live restore: {{.LiveRestoreEnabled}}'
  running=$(docker ps --quiet)
  if docker ps --format '{{.Label "com.docker.compose.project"}}' | grep -vx andrablicken >/dev/null; then
    echo 'Other workloads: yes'
  else
    echo 'Other workloads: no'
  fi
fi

apt-get -qq update --error-on=any </dev/null
packages=()
for pkg in "${candidates[@]}"; do
  if [[ $(dpkg-query -W -f='${db:Status-Status}' "$pkg" 2>/dev/null || true) != installed ]]; then continue; fi
  installed=$(dpkg-query -W -f='${Version}' "$pkg")
  candidate=$(apt-cache policy "$pkg" | awk '/Candidate:/ {print $2}')
  echo "Package: $pkg $installed -> $candidate"
  if [[ "$candidate" != '(none)' ]] && dpkg --compare-versions "$candidate" gt "$installed"; then
    packages+=("$pkg=$candidate")
  fi
done
if [[ "$mode" == inventory ]] || (( ${#packages[@]} == 0 )); then exit 0; fi

# Refuse removal or upgrades to packages outside the selected set.
plan=$(apt-get -s --no-remove --only-upgrade install "${packages[@]}")
while read -r pkg; do
  [[ " ${candidates[*]} " == *" $pkg "* ]] || { echo 'Unexpected additional dependency'; exit 1; }
done < <(awk '/^Inst / {print $2}' <<<"$plan")
apt-get -y --no-remove --only-upgrade -o Dpkg::Options::=--force-confold install "${packages[@]}" </dev/null

if [[ "$mode" == caddy ]]; then
  caddy validate --config /etc/caddy/Caddyfile >/dev/null 2>&1
  if ! cmp -s /proc/"$(systemctl show -p MainPID --value caddy)"/exe "$(command -v caddy)"; then
    systemctl restart caddy
  fi
  systemctl is-active --quiet caddy
  caddy version
else
  systemctl is-active --quiet docker
  docker version --format 'Docker client {{.Client.Version}} server {{.Server.Version}}'
  docker compose version
  docker buildx version
  for attempt in {1..30}; do
    if [[ -z $(comm -23 <(echo "$running" | sort) <(docker ps -q | sort)) ]]; then break; fi
    if (( attempt == 30 )); then echo 'Some previously running containers have not returned'; exit 1; fi
    sleep 2
  done
  curl -fsS --retry 8 --retry-all-errors --retry-delay 3 http://127.0.0.1:8091/health
fi
