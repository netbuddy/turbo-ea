#!/usr/bin/env bash
# 生成 CAS-1 自签名证书；仅用于仿真器，不提交私钥。
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/certs"
mkdir -p "$DIR"
# 通过 IP 直连浏览器时，传 SIM_CERT_EXTRA_SAN=",IP:192.168.213.11"。
EXTRA_SAN="${SIM_CERT_EXTRA_SAN:-}"
openssl req -x509 -newkey rsa:2048 -nodes -days 365 \
  -keyout "$DIR/key.pem" \
  -out "$DIR/cert.pem" \
  -subj "/CN=localhost" \
  -addext "subjectAltName=DNS:localhost,IP:127.0.0.1,DNS:cas-sim${EXTRA_SAN}"
echo "wrote $DIR/cert.pem and $DIR/key.pem"
