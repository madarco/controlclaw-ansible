#!/bin/bash
# Tests roles/controlclaw/tasks/console-private.yml: a console with nothing public's CA and settings
# are used on the box container image only (/etc/controlclaw/base-image says IMAGE=container), never
# on a VM whatever its vars say, and are kept across an update; the Caddyfiles serve the console's
# certificate with no ACME, and frame the noVNC page in the console the owner opens.
#
#   bash tests/console-private.test.sh          runs itself in a throwaway container (needs docker)
#   bash tests/console-private.test.sh --here   runs on this machine, as root. ONLY in that container.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
if [ "${1:-}" != "--here" ]; then
  docker build --platform linux/amd64 -q -t cc-rust-runtime-test "$HERE/rust-runtime" >/dev/null || exit 1
  exec docker run --platform linux/amd64 --rm -v "$REPO:/repo:ro" cc-rust-runtime-test bash /repo/tests/console-private.test.sh --here
fi
[ -f /.dockerenv ] || { echo "run without --here: this writes /etc/controlclaw"; exit 2; }

fails=0
pass() { echo "ok    $1"; }
fail() { echo "FAIL  $1"; fails=$((fails + 1)); }
CA="$(cat /repo/tests/console-private/ca.pem)"
fresh() { rm -rf /etc/controlclaw /usr/local/share/ca-certificates/controlclaw-console.crt /tmp/decided /tmp/Caddyfile*; mkdir -p /etc/controlclaw; }
play() { (cd /repo/tests/console-private && ansible-playbook -i localhost, play.yml "$@" > /tmp/play.log 2>&1); }
vars() { printf '{"box_role":"%s","cc_console_ca_pem":%s,"cc_console_pages_ca_pem":%s,"cc_console_relay_ip":"172.30.17.253","cc_console_browser_origin":"http://localhost:3000","cc_tls_cert_pem":"x","cc_tls_key_pem":"y"}' \
  "$1" "$(printf '%s' "$CA" | python3 -c 'import json,sys;print(json.dumps(sys.stdin.read()))')" "$(printf '%s' "$CA" | python3 -c 'import json,sys;print(json.dumps(sys.stdin.read()))')"; }

# A VM: no marker. The vars are ignored, nothing is written, and that is said.
fresh
if play -e "$(vars mitm)" && grep -q "private=False container=False" /tmp/decided && [ ! -e /etc/controlclaw/console-ca.pem ] \
  && [ ! -e /usr/local/share/ca-certificates/controlclaw-console.crt ] && grep -q "this box ignores it" /tmp/play.log \
  && grep -q "email " /tmp/Caddyfile-mitm && ! grep -q "cc-pages.crt" /tmp/Caddyfile-mitm; then
  pass "a VM ignores the private console's vars"
else fail "a VM ignores the private console's vars"; tail -30 /tmp/play.log; fi

# A marker that says something else (the VM base image's): the same.
fresh; printf 'ANSIBLE_COMMIT=abc\nIMAGE=base\n' > /etc/controlclaw/base-image
if play -e "$(vars mitm)" && grep -q "private=False" /tmp/decided && [ ! -e /etc/controlclaw/console-ca.pem ]; then
  pass "another image's marker ignores them too"
else fail "another image's marker ignores them too"; fi

# The box container image: the CAs written, the system's store updated, the Caddyfiles with the
# console's certificate and the console's browser origin as the frame's parent.
fresh; printf 'ANSIBLE_COMMIT=abc\nRELEASE=1.59.0\nIMAGE=container\n' > /etc/controlclaw/base-image
if play -e "$(vars mitm)" && grep -q "private=True container=True" /tmp/decided \
  && cmp -s <(printf '%s\n' "$CA") /etc/controlclaw/console-ca.pem && [ -s /etc/controlclaw/console-pages-ca.pem ] \
  && [ -s /usr/local/share/ca-certificates/controlclaw-console.crt ] && [ -e /etc/ssl/certs/controlclaw-console.pem ]; then
  pass "the container image: the CAs and the system's store"
else fail "the container image: the CAs and the system's store"; tail -30 /tmp/play.log; fi
if grep -q "tls /etc/caddy/cc-pages.crt /etc/caddy/cc-pages.key" /tmp/Caddyfile-mitm && grep -q "auto_https disable_certs" /tmp/Caddyfile-mitm \
  && ! grep -q "cert_issuer" /tmp/Caddyfile-mitm && [ "$(grep -c 'tls /etc/caddy/cc-pages.crt' /tmp/Caddyfile)" = 2 ]; then
  pass "the Caddyfiles serve the console's certificate, with no ACME"
else fail "the Caddyfiles serve the console's certificate, with no ACME"; fi
if grep -q "frame-ancestors 'self' http://localhost:3000\"" /tmp/Caddyfile; then
  pass "noVNC is framed by the console the owner opens"
else fail "noVNC is framed by the console the owner opens"; grep -n "frame-ancestors 'self'" /tmp/Caddyfile; fi

# An update: no PEM in the vars (cc-reprovision rebuilds them from update.conf); the files kept.
if play -e '{"box_role":"openclaw","cc_console_relay_ip":"172.30.17.253","cc_console_browser_origin":"http://localhost:3000"}' \
  && grep -q "private=True" /tmp/decided && cmp -s <(printf '%s\n' "$CA") /etc/controlclaw/console-ca.pem && [ -s /etc/controlclaw/console-pages-ca.pem ]; then
  pass "an update keeps the console's CA"
else fail "an update keeps the console's CA"; tail -20 /tmp/play.log; fi

# No CA at all on the container image: a console with a public address. Nothing of this.
fresh; printf 'IMAGE=container\n' > /etc/controlclaw/base-image
if play -e '{"box_role":"openclaw"}' && grep -q "private=False container=True" /tmp/decided && [ ! -e /etc/controlclaw/console-ca.pem ] \
  && grep -q "frame-ancestors 'self' https://console.controlclaw.internal\"" /tmp/Caddyfile; then
  pass "a container box of a public console is as before"
else fail "a container box of a public console is as before"; tail -20 /tmp/play.log; fi

# A console with a public address and .localhost pages: no callback CA, but the pages CA.
fresh; printf 'IMAGE=container\n' > /etc/controlclaw/base-image
if play -e "{\"box_role\":\"openclaw\",\"cc_console_pages_ca_pem\":$(printf '%s' "$CA" | python3 -c 'import json,sys;print(json.dumps(sys.stdin.read()))')}" \
  && grep -q "private=False container=True" /tmp/decided && [ ! -e /etc/controlclaw/console-ca.pem ] && [ -s /etc/controlclaw/console-pages-ca.pem ]; then
  pass "public callback with .localhost pages: the pages CA alone"
else fail "public callback with .localhost pages: the pages CA alone"; tail -20 /tmp/play.log; fi

[ "$fails" = 0 ] && echo "all passed" || { echo "$fails failed"; exit 1; }
