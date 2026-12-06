#!/bin/sh
# probe.sh HOST CLIENT_PROFILE_OR_GROUP [N]
# Performs N real TLS handshakes from this container to HOST:4433 and prints timings.
# Process start-up cost is measured separately (BASE_NS) so it can be subtracted.
host=$1; prof=$2; n=${3:-5}
case "$prof" in
  LEGACY)         a="-tls1_2 -groups X25519:P-256" ;;
  HYBRID_CAPABLE) a="-groups X25519MLKEM768:X25519:P-256" ;;
  MIGRATED)       a="-tls1_3 -groups X25519MLKEM768:MLKEM768" ;;
  *)              a="-tls1_3 -groups $prof" ;;
esac
b0=$(date +%s%N); for i in $(seq "$n"); do openssl version >/dev/null; done; b1=$(date +%s%N)
ok=0; out=""
t0=$(date +%s%N)
for i in $(seq "$n"); do
  if out=$(echo | timeout 5 openssl s_client -connect "$host:4433" $a -brief 2>&1); then ok=$((ok+1)); fi
done
t1=$(date +%s%N)
echo "BASE_NS=$(( (b1-b0)/n ))"
echo "TOTAL_NS=$(( (t1-t0)/n ))"
echo "OK=$ok/$n"
echo "$out"
