#!/bin/sh
# Runs an OpenSSL TLS server whose settings follow the crypto profile in /profile.
# Change profile: write LEGACY | HYBRID_CAPABLE | MIGRATED to /profile and kill the server pid.
set -u
mkdir -p /pki && cd /pki
openssl req -x509 -newkey rsa:2048 -nodes -keyout rsa.key -out rsa.crt -days 30 -subj "/CN=$(hostname)" 2>/dev/null
if ! openssl req -x509 -newkey mldsa65 -nodes -keyout mldsa.key -out mldsa.crt -days 30 -subj "/CN=$(hostname)" 2>/dev/null; then
  cp rsa.key mldsa.key; cp rsa.crt mldsa.crt
fi
[ -f /profile ] || echo "${PROFILE:-LEGACY}" > /profile
while true; do
  case "$(cat /profile)" in
    LEGACY)         args="-tls1_2 -groups X25519:P-256 -cert rsa.crt -key rsa.key" ;;
    HYBRID_CAPABLE) args="-groups X25519MLKEM768:X25519:P-256 -cert rsa.crt -key rsa.key" ;;
    MIGRATED)       args="-tls1_3 -groups X25519MLKEM768:MLKEM768 -cert mldsa.crt -key mldsa.key" ;;
    BENCH)          args="-tls1_3 -groups X25519MLKEM768:SecP384r1MLKEM1024:MLKEM768:MLKEM1024:X25519:P-256 -cert rsa.crt -key rsa.key" ;;
    *)              args="-tls1_2 -groups X25519:P-256 -cert rsa.crt -key rsa.key" ;;
  esac
  openssl s_server -accept 4433 -www -quiet $args &
  echo $! > /server.pid
  wait $!
  sleep 0.2
done
