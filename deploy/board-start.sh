#!/bin/sh
# Configures a virtual board from BOARD_CODE, then starts Lightning-rod.
set -e

# Inside Docker the tunnel server has its own host name.
SERVICE_MANAGER=$(ls /usr/local/lib/python3*/site-packages/iotronic_lightningrod/modules/service_manager.py)
sed -i 's|self\.wstun_ip *= .*|self.wstun_ip = "iotronic-wstun"|' "$SERVICE_MANAGER"

# Comment out IPv6 listeners, which stop nginx on machines without IPv6.
for file in $(grep -rlF 'listen [::]' /etc/nginx || true); do
  sed -i 's|^\([[:space:]]*\)listen \[::\]|\1# listen [::]|' "$file"
done

# A registered board has a uuid in its settings. Leave those settings alone.
if ! grep -q '"uuid"' /etc/iotronic/settings.json; then
  printf '{"iotronic":{"board":{"code":"%s"},"wamp":{"registration-agent":{"url":"wss://crossbar:8181/","realm":"s4t"}}}}' "$BOARD_CODE" > /etc/iotronic/settings.json
fi

exec startLR
