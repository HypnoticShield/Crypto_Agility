#!/usr/bin/env bash
# Creates the lab-only TLS Secret mounted by every workload (run after generate_certs.sh).
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
kubectl -n crypto-testbed create secret generic lab-tls \
  --from-file=ca.crt="$DIR/certs/ca.crt" \
  --from-file=server.crt="$DIR/certs/server.crt" \
  --from-file=server.key="$DIR/certs/server.key" \
  --dry-run=client -o yaml | kubectl apply -f -
