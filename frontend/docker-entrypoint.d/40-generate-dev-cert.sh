#!/bin/sh
set -eu

CERT_DIR=/etc/nginx/certs
CERT_FILE="$CERT_DIR/dev.crt"
KEY_FILE="$CERT_DIR/dev.key"

mkdir -p "$CERT_DIR"

if [ ! -s "$CERT_FILE" ] || [ ! -s "$KEY_FILE" ]; then
  SAN_ENTRIES="DNS:localhost"
  IFS=','
  for host in ${FRONTEND_CERT_IPS:-127.0.0.1,192.168.100.2}; do
    host=$(echo "$host" | xargs)
    if [ -n "$host" ]; then
      SAN_ENTRIES="${SAN_ENTRIES},IP:${host}"
    fi
  done
  unset IFS

  openssl req \
    -x509 \
    -nodes \
    -newkey rsa:2048 \
    -days "${FRONTEND_CERT_DAYS:-3650}" \
    -keyout "$KEY_FILE" \
    -out "$CERT_FILE" \
    -subj "/CN=localhost" \
    -addext "subjectAltName=${SAN_ENTRIES}"
fi
