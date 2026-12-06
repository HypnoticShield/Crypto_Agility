# Real post-quantum TLS lab node: OpenSSL 3.5 has ML-KEM (FIPS 203) and ML-DSA (FIPS 204) built in,
# including the hybrid X25519MLKEM768 TLS 1.3 group, so no oqs-provider is needed.
FROM alpine:3.22
RUN apk add --no-cache openssl coreutils
COPY entrypoint.sh probe.sh /
RUN sed -i 's/\r$//' /entrypoint.sh /probe.sh && chmod +x /entrypoint.sh /probe.sh
EXPOSE 4433
CMD ["/entrypoint.sh"]
