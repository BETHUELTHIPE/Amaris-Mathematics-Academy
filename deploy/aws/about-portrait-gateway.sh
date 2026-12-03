#!/usr/bin/env bash
set -euo pipefail
base=/opt/amaris-staging/nginx
config="$base/default.conf"
mapping="$base/00-amaris-founder-photo.conf"
origin=https://16.171.164.5
exec 9>/run/amaris-alb-gateway.lock
flock -x 9

curl -fsS --resolve 16.171.164.5:443:127.0.0.1 --max-time 10 "$origin/founder-bethuel-moukangwe.jpg" |
  python3 -c 'import sys; photo=sys.stdin.buffer.read(); assert photo.startswith(b"\xff\xd8\xff") and len(photo)>10000'
grep -Fq 'X-Amaris-Network public-alb' "$config"

if ! grep -qF 'if ($amaris_founder_source != "")' "$config"; then
  [[ ! -e "$mapping" ]]
  backup="$(mktemp)"
  cp -p "$config" "$backup"
  rollback() {
    cp -p "$backup" "$config"
    rm -f "$mapping" "$backup"
    docker exec amaris-gateway nginx -t && docker exec amaris-gateway nginx -s reload
  }
  trap rollback ERR
  cat > "$mapping" <<'NGINX'
# Only the About page's local founder portrait bypasses image optimization.
map "$uri:$arg_url" $amaris_founder_source {
    default "";
    "~*^/_next/image:(?:/|%2f)founder-bethuel-moukangwe\.jpg$" /founder-bethuel-moukangwe.jpg;
}
NGINX
  python3 - "$config" <<'PY'
import sys
from pathlib import Path

config = Path(sys.argv[1])
source = config.read_text()
anchor = "listen 443 ssl default_server;"
assert source.count(anchor) == 1
addition = '\n    if ($amaris_founder_source != "") { return 302 $amaris_founder_source; }'
config.write_text(source.replace(anchor, anchor + addition))
PY
  docker exec amaris-gateway nginx -t
  docker exec amaris-gateway nginx -s reload
  attempt=0
  while ! curl -fsSL --resolve 16.171.164.5:443:127.0.0.1 --max-time 6 \
      "$origin/_next/image?url=%2Ffounder-bethuel-moukangwe.jpg&w=640&q=75" |
      python3 -c 'import sys; photo=sys.stdin.buffer.read(); assert photo.startswith(b"\xff\xd8\xff") and len(photo)>10000'; do
    attempt=$((attempt + 1))
    [[ "$attempt" -lt 5 ]]
    sleep 2
  done
  curl -fsS --resolve 16.171.164.5:443:127.0.0.1 --max-time 10 "$origin/health/ready" >/dev/null
  trap - ERR
  rm -f "$backup"
fi
echo 'PASS: the live HTTPS gateway serves the founder portrait while the site stays ready.'
