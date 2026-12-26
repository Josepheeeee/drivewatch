#!/usr/bin/env bash
# Disposable Ubuntu CI runner only. Never read deployment credentials.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
docker compose version >/dev/null
secret_dir="$(mktemp -d)"
export DRIVEWATCH_SECRETS_DIR="$secret_dir"
project="dw-ci-$(python -c 'import uuid; print(uuid.uuid4().hex)')"
compose=(docker compose -p "$project" -f deploy/compose.yaml)
cleanup() {
  local status=$?
  "${compose[@]}" down --volumes --timeout 10 || status=1
  rm -rf -- "$secret_dir"
  exit "$status"
}
trap cleanup EXIT

# Redirect the one-time credentials. Neither argv nor CI logs receive the passwords.
PYTHONPATH=src python -m processlab.access --out "$secret_dir/drivewatch.json" > "$secret_dir/issued"
for role in viewer reviewer operator; do
  awk -v role="$role" '$1 == role {print "user = \"" $1 ":" $2 "\""}' "$secret_dir/issued" > "$secret_dir/$role.conf"
  test -s "$secret_dir/$role.conf"
done
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=drivewatch.test' \
  -addext 'subjectAltName=DNS:drivewatch.test' -out "$secret_dir/fullchain.pem" \
  -keyout "$secret_dir/privkey.pem" 2>/dev/null
chmod 0444 "$secret_dir/fullchain.pem"
chmod 0400 "$secret_dir/privkey.pem"
sudo chown 10001:10001 "$secret_dir/drivewatch.json"
sudo chown 10002:10002 "$secret_dir/privkey.pem"
"${compose[@]}" config --quiet
"${compose[@]}" up --build --detach --wait --wait-timeout 120
base=https://drivewatch.test:8443
client=(curl -q --silent --show-error --max-time 12 --noproxy '*' --resolve drivewatch.test:8443:127.0.0.1 --cacert "$secret_dir/fullchain.pem")
"${client[@]}" --retry 8 --retry-connrefused --retry-delay 1 --fail "$base/health/ready" >/dev/null

expect_status() {
  local expected="$1" path="$2" actual
  shift 2
  actual=$("${client[@]}" --output /dev/null --write-out '%{http_code}' "$@" "$base$path")
  if [[ "$actual" != "$expected" ]]; then
    printf 'Expected %s on %s but received %s\n' "$expected" "$path" "$actual" >&2
    exit 1
  fi
}
expect_status 200 /health/live
expect_status 401 /
expect_status 401 /api/dashboard -H 'X-Forwarded-Proto: https'
expect_status 421 /health/live -H 'Host: unexpected.test'
expect_status 200 / -K "$secret_dir/viewer.conf"
expect_status 200 /api/dashboard -K "$secret_dir/viewer.conf"
expect_status 403 /metrics -K "$secret_dir/reviewer.conf"
expect_status 200 /metrics -K "$secret_dir/operator.conf"
expect_status 403 /api/advance -X POST -K "$secret_dir/viewer.conf" -H "Origin: $base"
expect_status 403 /api/advance -X POST -K "$secret_dir/operator.conf" -H 'Origin: https://unexpected.test'
expect_status 200 /api/advance -X POST -K "$secret_dir/operator.conf" -H "Origin: $base" -H 'X-Forwarded-Proto: http'
printf 'TLS, Host, same-origin write, static page and role checks passed.\n'
