#!/bin/bash
# Tests roles/controlclaw/tasks/console-private.yml and caddy-pages.yml: a console with nothing
# public's CAs and settings are used on the box container image only, decided from
# /etc/controlclaw/base-image and never from a var; a CA not limited to its one name, or a setting of
# another shape, stops the run with nothing written; neither CA goes in the system's store; a pages
# certificate is for .localhost names only, with its key, written once; the Caddyfiles serve it with
# no ACME and frame noVNC in the console the owner opens; a VM's Caddyfiles are byte-identical to
# main's.
#
#   bash tests/console-private.test.sh          runs itself in a throwaway container (needs docker)
#   bash tests/console-private.test.sh --here   runs on this machine, as root. ONLY in that container.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
if [ "${1:-}" != "--here" ]; then
  docker build --platform linux/amd64 -q -t cc-rust-runtime-test "$HERE/rust-runtime" >/dev/null || exit 1
  # main's templates, for the VM comparison.
  MAIN="$(mktemp -d)"; trap 'rm -rf "$MAIN"' EXIT
  git -C "$REPO" archive origin/main roles/controlclaw/templates | tar -x -C "$MAIN"
  # NET_ADMIN: a second interface, for a relay reached by another one than the default route's.
  exec docker run --platform linux/amd64 --rm --cap-add NET_ADMIN -v "$REPO:/repo:ro" -v "$MAIN:/main:ro" cc-rust-runtime-test bash /repo/tests/console-private.test.sh --here
fi
[ -f /.dockerenv ] || { echo "run without --here: this writes /etc/controlclaw and /etc/caddy"; exit 2; }

fails=0
pass() { echo "ok    $1"; }
fail() { echo "FAIL  $1"; fails=$((fails + 1)); tail -25 /tmp/play.log | sed 's/^/      /'; }
getent group caddy >/dev/null || groupadd caddy
D=/repo/tests/console-private
j() { python3 -c 'import json,sys;print(json.dumps(open(sys.argv[1]).read()))' "$1"; }
CA="$(cat $D/ca.pem)"
fresh() { rm -rf /etc/controlclaw /etc/caddy/cc-pages.* /usr/local/share/ca-certificates/controlclaw-console.crt /tmp/decided /tmp/Caddyfile*; mkdir -p /etc/controlclaw /etc/caddy; update-ca-certificates --fresh >/dev/null 2>&1; }
container() { printf 'ANSIBLE_COMMIT=abc\nRELEASE=1.59.0\nIMAGE=container\n' > /etc/controlclaw/base-image; }
play() { (cd $D && ansible-playbook -i localhost, play.yml "$@" > /tmp/play.log 2>&1); }
vars() { # role [callback-ca-file] [pages-ca-file] [extra json]
  printf '{"box_role":"%s","cc_console_ca_pem":%s,"cc_console_pages_ca_pem":%s,"cc_console_relay_ip":"172.30.17.253","cc_console_browser_origin":"http://localhost:3000","cc_tls_cert_pem":"CERT-1","cc_tls_key_pem":"KEY-1"%s}' \
    "$1" "$(j "${2:-$D/ca.pem}")" "$(j "${3:-$D/pages-ca.pem}")" "${4:-}"; }
nothing_written() { [ ! -e /etc/controlclaw/console-ca.pem ] && [ ! -e /etc/controlclaw/console-pages-ca.pem ] && [ ! -e /etc/caddy/cc-pages.key ] && [ ! -e /etc/caddy/cc-pages.crt ]; }
main_render() { # a VM's Caddyfiles from main's templates, with the same vars
  (cd $D && ansible-playbook -i localhost, play.yml -e "templates_from=/main/roles/controlclaw/templates" -e '{"box_role":"openclaw"}' > /tmp/play-main.log 2>&1) || return 1
  for f in Caddyfile Caddyfile-mitm Caddyfile-gbrain; do cp /tmp/$f /tmp/main-$f; done; }

# A VM: no marker. The vars are ignored, nothing is written, and that is said.
fresh
if play -e "$(vars mitm)" && grep -q "private=False container=False pages=False" /tmp/decided && nothing_written \
  && grep -q "this box ignores it" /tmp/play.log && grep -q "email " /tmp/Caddyfile-mitm && ! grep -q "cc-pages" /tmp/Caddyfile*; then
  pass "a VM ignores the private console's vars"
else fail "a VM ignores the private console's vars"; fi

# A VM renders the Caddyfiles byte for byte as main does.
fresh
if main_render && play -e '{"box_role":"openclaw"}' && cmp -s /tmp/Caddyfile /tmp/main-Caddyfile && cmp -s /tmp/Caddyfile-mitm /tmp/main-Caddyfile-mitm && cmp -s /tmp/Caddyfile-gbrain /tmp/main-Caddyfile-gbrain; then
  pass "a VM's Caddyfiles are main's, byte for byte"
else fail "a VM's Caddyfiles are main's, byte for byte"; diff /tmp/main-Caddyfile /tmp/Caddyfile | head -5; fi

# The gate cannot be overridden by a var (review of PR 44, finding 1): the three ways.
fresh
if ! play -e "$(vars mitm)" -e cc_box_container_image=true && nothing_written && grep -q "decided from that file only" /tmp/play.log; then
  pass "-e cc_box_container_image=true on a VM: refused, nothing written"
else fail "-e cc_box_container_image=true on a VM: refused, nothing written"; fi
fresh
if play -e "$(vars mitm)" -e cc_console_private=true -e "{\"cc_console_ca\":$(j $D/ca.pem)}" && nothing_written && ! grep -q "cc-pages" /tmp/Caddyfile-mitm \
  && [ ! -e /usr/local/share/ca-certificates/controlclaw-console.crt ]; then
  pass "-e cc_console_private=true -e cc_console_ca=… on a VM: nothing written"
else fail "-e cc_console_private=true -e cc_console_ca=… on a VM: nothing written"; fi
fresh
if ! play -e "$(vars mitm)" -e "{\"cc_base_image_marker\":{\"content\":\"$(printf 'IMAGE=container' | base64)\"}}" && nothing_written; then
  pass "-e cc_base_image_marker=… on a VM: refused, nothing written"
else fail "-e cc_base_image_marker=… on a VM: refused, nothing written"; fi
fresh
if play -e "$(vars mitm)" -e cc_pages_tls=true && ! grep -q "cc-pages" /tmp/Caddyfile-mitm /tmp/Caddyfile; then
  pass "-e cc_pages_tls=true on a VM: the Caddyfiles keep ACME"
else fail "-e cc_pages_tls=true on a VM: the Caddyfiles keep ACME"; fi

# The box container image: the CAs written by name, never in the system's store; the pages key
# root:caddy 0640 and the certificate written once; the Caddyfiles with no ACME, the frame's parent.
fresh; container
printf '{"vm_id":"v","cc_tls_key_pem":"KEY-1","cc_tls_cert_pem":"CERT-1"}' > /root/cc-ansible-vars.json; chmod 600 /root/cc-ansible-vars.json
mkdir -p /usr/local/share/ca-certificates; cp $D/ca.pem /usr/local/share/ca-certificates/controlclaw-console.crt; update-ca-certificates >/dev/null 2>&1
if play -e "$(vars mitm)" && grep -q "private=True container=True pages=True" /tmp/decided \
  && cmp -s <(printf '%s\n' "$CA") /etc/controlclaw/console-ca.pem && [ -s /etc/controlclaw/console-pages-ca.pem ] \
  && [ ! -e /usr/local/share/ca-certificates/controlclaw-console.crt ] && [ ! -e /etc/ssl/certs/controlclaw-console.pem ] \
  && ! grep -q "test callback CA" /etc/ssl/certs/ca-certificates.crt; then
  pass "the container image: the CAs by name, out of the system's store (an earlier entry removed)"
else fail "the container image: the CAs by name, out of the system's store (an earlier entry removed)"; fi
if [ "$(stat -c '%U:%G %a' /etc/caddy/cc-pages.key)" = "root:caddy 640" ] && [ "$(stat -c '%U:%G %a' /etc/caddy/cc-pages.crt)" = "root:caddy 644" ] \
  && grep -qx KEY-1 /etc/caddy/cc-pages.key && grep -qx CERT-1 /etc/caddy/cc-pages.crt; then
  pass "the pages key root:caddy 0640, the certificate 0644"
else fail "the pages key root:caddy 0640, the certificate 0644"; ls -la /etc/caddy; fi
if ! grep -q cc_tls_key_pem /root/cc-ansible-vars.json && grep -q '"vm_id": "v"' /root/cc-ansible-vars.json && [ "$(stat -c %a /root/cc-ansible-vars.json)" = 600 ]; then
  pass "the pages key is taken out of the first boot's vars file, which stays 0600"
else fail "the pages key is taken out of the first boot's vars file, which stays 0600"; cat /root/cc-ansible-vars.json; fi
if grep -q "tls /etc/caddy/cc-pages.crt /etc/caddy/cc-pages.key" /tmp/Caddyfile-mitm && grep -q "auto_https disable_certs" /tmp/Caddyfile-mitm \
  && ! grep -q "cert_issuer" /tmp/Caddyfile-mitm && [ "$(grep -c 'tls /etc/caddy/cc-pages.crt' /tmp/Caddyfile)" = 2 ] \
  && grep -q "tls /etc/caddy/cc-pages.crt" /tmp/Caddyfile-gbrain && ! grep -q "cert_issuer" /tmp/Caddyfile-gbrain; then
  pass "the Caddyfiles (agent, firewall, brain) serve the console's certificate, with no ACME"
else fail "the Caddyfiles (agent, firewall, brain) serve the console's certificate, with no ACME"; fi
if grep -q "frame-ancestors 'self' http://localhost:3000\"" /tmp/Caddyfile; then
  pass "noVNC is framed by the console the owner opens"
else fail "noVNC is framed by the console the owner opens"; fi
if play -e "$(vars openclaw "" "" ',"cc_tls_cert_pem":"CERT-2","cc_tls_key_pem":"KEY-2"')" && grep -qx CERT-1 /etc/caddy/cc-pages.crt && grep -qx KEY-1 /etc/caddy/cc-pages.key; then
  pass "the pages certificate is written once: the console renews it in place"
else fail "the pages certificate is written once: the console renews it in place"; fi

# An update: no PEM in the vars; the files kept.
if play -e '{"box_role":"openclaw","cc_console_relay_ip":"172.30.17.253","cc_console_browser_origin":"http://localhost:3000"}' \
  && grep -q "private=True" /tmp/decided && cmp -s <(printf '%s\n' "$CA") /etc/controlclaw/console-ca.pem && [ -s /etc/controlclaw/console-pages-ca.pem ]; then
  pass "an update keeps the console's CAs"
else fail "an update keeps the console's CAs"; fi

# The CAs the console itself makes (apps/saas/app/(vm)/lib/docker/console-ca.ts, @peculiar/x509): taken.
fresh; container
if play -e "$(vars mitm $D/console-made-callback-ca.pem $D/console-made-pages-ca.pem)" && grep -q "private=True" /tmp/decided \
  && [ "$(cat $D/console-made-callback-ca.pem)" = "$(cat /etc/controlclaw/console-ca.pem)" ]; then
  pass "the CAs the console makes: taken"
else fail "the CAs the console makes: taken"; fi

# CAs not limited to their one name, and settings of another shape (finding 2, 3): refused.
for bad in wide-ca two-names-ca no-ip-exclusion-ca pages-ca crafted-name-ca; do
  fresh; container
  if ! play -e "$(vars mitm $D/$bad.pem)" && nothing_written && grep -q "is refused" /tmp/play.log; then
    pass "callback CA $bad: refused, nothing written"
  else fail "callback CA $bad: refused, nothing written"; fi
done
fresh; container
if ! play -e "$(vars mitm $D/ca.pem $D/ca.pem)" && nothing_written; then
  pass "a pages CA not limited to localhost: refused"
else fail "a pages CA not limited to localhost: refused"; fi
fresh; container
if ! play -e "$(vars mitm $D/ca.pem $D/pages-ca.pem)" -e "{\"cc_console_ca_pem\":$(python3 -c 'import json,sys;print(json.dumps(open(sys.argv[1]).read()+open(sys.argv[1]).read()))' $D/ca.pem)}" && nothing_written; then
  pass "two certificates in the callback CA: refused"
else fail "two certificates in the callback CA: refused"; fi
# Second review of PR 909 (Rust): a block of another label is a certificate to OpenSSL's reader
# (Python's cadata, cc-doctor-trust), so any second BEGIN is refused, whatever its label.
for label in "TRUSTED CERTIFICATE" "X509 CERTIFICATE"; do
  fresh; container
  extra=$(sed -e "s/BEGIN CERTIFICATE/BEGIN $label/" -e "s/END CERTIFICATE/END $label/" $D/wide-ca.pem)
  if ! play -e "$(vars mitm $D/ca.pem $D/pages-ca.pem)" -e "{\"cc_console_ca_pem\":$(python3 -c 'import json,sys;print(json.dumps(open(sys.argv[1]).read()+sys.argv[2]+"\n"))' $D/ca.pem "$extra")}" && nothing_written; then
    pass "a $label block after the callback CA: refused"
  else fail "a $label block after the callback CA: refused"; fi
done
fresh; container
if ! play -e "$(vars mitm $D/ca.pem $D/pages-ca.pem)" -e "{\"cc_console_ca_pem\":$(python3 -c 'import json,sys;print(json.dumps("a note\n"+open(sys.argv[1]).read()))' $D/ca.pem)}" && nothing_written; then
  pass "text before the callback CA's block: refused"
else fail "text before the callback CA's block: refused"; fi
# Text after the block: refused too (one block, nothing before or after it).
fresh; container
if ! play -e "$(vars mitm $D/ca.pem $D/pages-ca.pem)" -e "{\"cc_console_ca_pem\":$(python3 -c 'import json,sys;print(json.dumps(open(sys.argv[1]).read()+"trailing text\n"))' $D/ca.pem)}" && nothing_written; then
  pass "text after the callback CA's block: refused"
else fail "text after the callback CA's block: refused"; fi
# Second review of Ansible PR 44, finding 1. crafted-name-ca.pem's one permitted DNS name is
# "console.controlclaw.internal", newlines, the two Excluded lines openssl prints, and wide-ca.pem
# whole: openssl prints text the old regex took, and the old copy wrote the inner, unconstrained CA.
# It is refused above (the loop). Here: what is written is openssl's own output of the checked
# certificate, and a registered var given as an extra var (which beats `register`) changes nothing.
fresh; container
crafted=$(python3 -c 'import json,sys;t=open(sys.argv[1]).read().strip();print(json.dumps({"stdout":"X509v3 Basic Constraints: critical\n    CA:TRUE\nX509v3 Name Constraints: critical\n    Permitted:\n      DNS:console.controlclaw.internal\n    Excluded:\n      IP:0.0.0.0/0.0.0.0\n      IP:0:0:0:0:0:0:0:0/0:0:0:0:0:0:0:0\n"+t,"stdout_lines":["written"],"rc":0,"failed":False}))' $D/wide-ca.pem)
if play -e "$(vars mitm $D/ca.pem $D/pages-ca.pem)" -e "{\"cc_console_ca_ext\":$crafted,\"cc_console_pages_ca_ext\":$crafted,\"cc_console_ca_write\":$crafted}" \
  && cmp -s <(openssl x509 -in $D/ca.pem) /etc/controlclaw/console-ca.pem && cmp -s <(openssl x509 -in $D/pages-ca.pem) /etc/controlclaw/console-pages-ca.pem \
  && ! grep -q "$(sed -n 2p $D/wide-ca.pem)" /etc/controlclaw/console-*.pem; then
  pass "registered vars given as extra vars: the files are openssl's output of the checked CAs"
else fail "registered vars given as extra vars: the files are openssl's output of the checked CAs"; fi
fresh; container
if ! play -e "$(vars mitm $D/ca.pem $D/pages-ca.pem)" -e "{\"cc_console_ca\":$(j $D/wide-ca.pem)}" && nothing_written; then
  pass "-e cc_console_ca=<an unconstrained CA> with a good cc_console_ca_pem: refused, nothing written"
else fail "-e cc_console_ca=<an unconstrained CA> with a good cc_console_ca_pem: refused, nothing written"; fi
# Finding 2 of the same review: a trailing newline is another shape too (\Z, not $).
for kv in 'cc_console_relay_ip=172.30.17.253;touch /tmp/x' 'cc_console_relay_ip=300.1.1.1' "cc_console_browser_origin=http://localhost:3000/x" '{"cc_console_browser_origin":"http://a b"}' \
  '{"cc_console_relay_ip":"172.30.17.253\n"}' '{"cc_console_browser_origin":"http://localhost:3000\n"}'; do
  fresh; container
  if ! play -e "$(vars mitm)" -e "$kv" && nothing_written && [ ! -e /tmp/x ]; then pass "refused: $kv"; else fail "refused: $kv"; fi
done

# A pages certificate only for .localhost names, and with its key (finding 5).
fresh; container
if ! play -e "$(vars openclaw)" -e vm_hostname=atlas.example.com && [ ! -e /etc/caddy/cc-pages.crt ]; then
  pass "a pages certificate for a public name: refused"
else fail "a pages certificate for a public name: refused"; fi
fresh; container
if ! play -e "$(vars openclaw "" "" ',"cc_tls_key_pem":""')" && [ ! -e /etc/caddy/cc-pages.crt ]; then
  pass "a pages certificate without its key: refused"
else fail "a pages certificate without its key: refused"; fi

fresh; container
if ! play -e "$(vars openclaw)" -e '{"vm_hostname":"atlas.localhost\n"}' && [ ! -e /etc/caddy/cc-pages.crt ]; then
  pass "a pages certificate for a name with a trailing newline: refused"
else fail "a pages certificate for a name with a trailing newline: refused"; fi

# No CA at all on the container image: a console with a public address. Nothing of this.
fresh; container
if play -e '{"box_role":"openclaw"}' && grep -q "private=False container=True pages=False" /tmp/decided && nothing_written \
  && grep -q "frame-ancestors 'self' https://console.controlclaw.internal\"" /tmp/Caddyfile; then
  pass "a container box of a public console is as before"
else fail "a container box of a public console is as before"; fi

# A public callback with .localhost pages: no callback CA, the pages CA, the certificate.
fresh; container
if play -e "{\"box_role\":\"openclaw\",\"cc_console_pages_ca_pem\":$(j $D/pages-ca.pem),\"cc_tls_cert_pem\":\"CERT-1\",\"cc_tls_key_pem\":\"KEY-1\"}" \
  && grep -q "private=False container=True pages=True" /tmp/decided && [ ! -e /etc/controlclaw/console-ca.pem ] && [ -s /etc/controlclaw/console-pages-ca.pem ]; then
  pass "public callback with .localhost pages: the pages CA alone"
else fail "public callback with .localhost pages: the pages CA alone"; fi

# The relay must be reached by the firewall's default route's interface, its outside network (review of
# PR 909, finding 5). Here the default route is the container's eth0; a second interface stands for
# the agents' network.
fresh; container
if play -e "$(vars mitm)" && grep -q "private=True" /tmp/decided; then
  pass "a relay reached by the default route's interface: taken"
else fail "a relay reached by the default route's interface: taken"; fi
ip link add ccagents type dummy 2>/dev/null; ip addr add 10.99.0.1/24 dev ccagents 2>/dev/null; ip link set ccagents up
fresh; container
if ! play -e "$(vars mitm)" -e cc_console_relay_ip=10.99.0.253 && grep -q "never the agents' network" /tmp/play.log; then
  pass "a relay reached by another interface (the agents' network): refused"
else fail "a relay reached by another interface (the agents' network): refused"; fi
ip link del ccagents 2>/dev/null

[ "$fails" = 0 ] && echo "all passed" || { echo "$fails failed"; exit 1; }
