#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "$0")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
PKI_DIR="$REPO_ROOT/agent-gateway/.local/pki"
umask 077
mkdir -p "$PKI_DIR"

if [[ ! -f "$PKI_DIR/ca.crt" || ! -f "$PKI_DIR/ca.key" ]]; then
	openssl req -x509 -newkey rsa:3072 -nodes \
		-keyout "$PKI_DIR/ca.key" \
		-out "$PKI_DIR/ca.crt" \
		-days 3650 \
		-subj "/CN=DevOps Agent Gateway Local CA"
	chmod 600 "$PKI_DIR/ca.key"
	chmod 644 "$PKI_DIR/ca.crt"
fi

if [[ ! -f "$PKI_DIR/server.crt" || ! -f "$PKI_DIR/server.key" ]] || \
	! openssl x509 -in "$PKI_DIR/server.crt" -noout -ext subjectAltName 2>/dev/null | \
	grep -q 'DNS:session-token-issuer'; then
	TEMP_DIR="$(mktemp -d "$PKI_DIR/server.XXXXXX")"
	cleanup() {
		rm -f "$TEMP_DIR/server.csr" "$TEMP_DIR/server.ext"
		rmdir "$TEMP_DIR"
	}
	trap cleanup EXIT
	openssl req -new -newkey rsa:2048 -nodes \
		-keyout "$PKI_DIR/server.key" \
		-out "$TEMP_DIR/server.csr" \
		-subj "/CN=localhost"
	printf '%s\n' \
		"subjectAltName=DNS:localhost,DNS:session-token-issuer,IP:127.0.0.1" \
		"extendedKeyUsage=serverAuth" > "$TEMP_DIR/server.ext"
	openssl x509 -req \
		-in "$TEMP_DIR/server.csr" \
		-CA "$PKI_DIR/ca.crt" \
		-CAkey "$PKI_DIR/ca.key" \
		-set_serial "0x$(openssl rand -hex 16)" \
		-out "$PKI_DIR/server.crt" \
		-days 365 \
		-sha256 \
		-extfile "$TEMP_DIR/server.ext"
	chmod 600 "$PKI_DIR/server.key"
	chmod 644 "$PKI_DIR/server.crt"
fi
