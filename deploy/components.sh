#!/usr/bin/env bash
# Run only through the manually dispatched component workflow.
set -euo pipefail
export LC_ALL=C DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l
mode=${1:?missing operation}
case "$mode" in
  inventory|plugins|docker|caddy|system|verify) ;;
  *) exit 2 ;;
esac
. /etc/os-release
echo "System: $PRETTY_NAME"
role=${2:?missing host role}
case "$role:$mode" in
  app1:caddy|app2:caddy|proxy:docker|proxy:plugins) exit 2 ;;
  app1:*|app2:*|proxy:*) ;;
  *) exit 2 ;;
esac
state=/var/lib/andrablicken-maintenance
install -d -m 0700 "$state"

check_containers() {
  local id status
  while read -r id; do
    [[ -n "$id" ]] || continue
    status=$(docker inspect --format '{{.State.Status}}' "$id")
    if [[ "$status" == exited ]]; then docker start "$id" >/dev/null; fi
  done < "$state/running"
  for attempt in {1..45}; do
    docker ps --no-trunc -q | sort > "$state/current"
    if [[ -z $(comm -23 "$state/running" "$state/current") ]]; then
      echo 'All previous containers running'
      return
    fi
    sleep 2
  done
  echo 'Some previously running containers have not returned'
  return 1
}

refresh_key() {
  local file=/usr/share/keyrings/caddy-stable-archive-keyring.gpg
  local base=https://dl.cloudsmith.io/public/caddy/stable
  local fingerprint=65760C51EDEA2017CEA2CA15155B6D79CA56EA34
  [[ -f "$file" && ! -L "$file" ]]
  grep -Fq "signed-by=$file] $base/deb/debian" /etc/apt/sources.list.d/caddy-stable.list
  tmp=$(mktemp -d)
  trap 'rm -f "$tmp"/{key.asc,key.gpg,InRelease,pubring.kbx,trustdb.gpg}; rmdir "$tmp" || true' EXIT
  curl --proto '=https' --proto-redir '=https' -fsSL --max-time 60 "$base/gpg.155B6D79CA56EA34.key" -o "$tmp/key.asc"
  gpg --homedir "$tmp" --batch --dearmor -o "$tmp/key.gpg" "$tmp/key.asc"
  for key in "$file" "$tmp/key.gpg"; do
    primary=$(gpg --homedir "$tmp" --batch --with-colons --show-keys "$key" |
      awk -F: '$1=="pub"{p=1} p && $1=="fpr"{print $10;p=0}')
    [[ "$primary" == "$fingerprint" ]] || { echo 'Unexpected Caddy key'; exit 1; }
  done
  curl --proto '=https' --proto-redir '=https' -fsSL --max-time 60 "$base/deb/debian/dists/any-version/InRelease" -o "$tmp/InRelease"
  gpgv --keyring "$tmp/key.gpg" "$tmp/InRelease"
  if ! cmp -s "$file" "$tmp/key.gpg"; then
    cp -p "$file" "$state/caddy-previous.gpg"
    install -m 0644 "$tmp/key.gpg" "$file"
    if ! apt-get -qq update --error-on=any </dev/null; then
      cp -p "$state/caddy-previous.gpg" "$file"
      exit 1
    fi
    echo 'Caddy key refreshed'
  fi
}

echo "Kernel: $(uname -r)"
echo "Failed units: $(systemctl --failed --no-legend | wc -l)"
if [[ "$role" == proxy ]]; then
  candidates=(caddy)
  caddy validate --config /etc/caddy/Caddyfile >/dev/null 2>&1
  systemctl is-active --quiet caddy
  caddy version
  if [[ "$mode" == caddy ]]; then refresh_key; fi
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
  if [[ "$mode" == verify ]]; then check_containers; fi
  echo "Running containers: $(docker ps -q | wc -l)"
  echo "Unhealthy containers: $(docker ps -q --filter health=unhealthy | wc -l)"
  if docker ps --format '{{.Label "com.docker.compose.project"}}' | grep -vx andrablicken >/dev/null; then
    echo 'Other workloads: yes'
  else
    echo 'Other workloads: no'
  fi
fi

if [[ "$role" == app1 ]]; then
  curl -fsS --retry 8 --retry-all-errors --retry-delay 3 http://127.0.0.1:8091/health
  echo
fi
if [[ -f /run/reboot-required ]]; then echo 'Reboot required'; fi
if [[ "$mode" == verify ]]; then exit 0; fi
apt-get -qq update --error-on=any </dev/null
echo "Available updates: $(apt-get -s --with-new-pkgs upgrade | grep -c '^Inst ' || true)"
echo "Held packages: $(apt-mark showhold | wc -l)"
df -h --output=avail / /boot | tail -n +2 | awk '{print "Free: " $1}'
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
if [[ "$mode" == inventory ]]; then exit 0; fi
if [[ "$mode" == system ]]; then
  [[ "$ID" == ubuntu && "$VERSION_ID" == 24.04 ]]
  [[ $(df -Pk / | awk 'NR==2 {print $4}') -gt 2097152 ]]
  [[ $(df -Pk /boot | awk 'NR==2 {print $4}') -gt 262144 ]]
  audit=$(dpkg --audit)
  [[ -z "$audit" ]]
  apt-get -s --no-remove --with-new-pkgs upgrade >/dev/null
  action=(--with-new-pkgs upgrade)
elif (( ${#packages[@]} == 0 )); then
  exit 0
else
  # Refuse removal or upgrades to packages outside the selected set.
  plan=$(apt-get -s --no-remove --only-upgrade install "${packages[@]}")
  while read -r pkg; do
    [[ " ${candidates[*]} " == *" $pkg "* ]] || { echo 'Unexpected additional dependency'; exit 1; }
  done < <(awk '/^Inst / {print $2}' <<<"$plan")
  action=(--only-upgrade install "${packages[@]}")
fi
if [[ "$role" != proxy ]]; then docker ps --no-trunc -q | sort > "$state/running"; fi
if ! apt-get -y --no-remove -o Dpkg::Options::=--force-confold "${action[@]}" </dev/null > "$state/apt.log" 2>&1; then
  echo 'Package upgrade failed. See maintenance log on server.'
  tail -n 25 "$state/apt.log" | grep -E '^E: |^dpkg: error' || true
  exit 1
fi
grep -E '^[0-9]+ upgraded,' "$state/apt.log" || true

if [[ "$role" == proxy ]]; then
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
  check_containers
  if [[ "$role" == app1 ]]; then
    curl -fsS --retry 8 --retry-all-errors --retry-delay 3 http://127.0.0.1:8091/health
    echo
  fi
fi
if [[ "$mode" == system && -f /run/reboot-required ]]; then
  sshd -t
  if [[ "$role" == proxy ]]; then systemctl is-enabled --quiet caddy; else systemctl is-enabled --quiet docker; fi
  echo 'Reboot scheduled'
  systemd-run --on-active=5s systemctl reboot
fi
