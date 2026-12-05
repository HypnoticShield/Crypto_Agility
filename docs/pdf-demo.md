# PDF Encryption Migration Demo

Shows the migration idea on one file: a PDF whose protection moves from legacy to post-quantum, without ever locking out a reader who still needs it.

```bash
python -m crypto_agility.pdf_demo --out pdf_demo_output                 # sample PDF
python -m crypto_agility.pdf_demo --input report.pdf --reveal-passwords  # your own PDF
```

Also available as `POST /api/pdf-demo/run` and in the dashboard's **PDF Demo** tab (upload a PDF or use the sample, then download each version). A sample run is committed in `examples/pdf_demo/`.

## Two layers change

| Profile | PDF encryption (inside the file) | Key envelope (who can get the password) |
|---|---|---|
| LEGACY | RC4 128-bit, PDF `/V 2 /R 3` | RSA-2048-OAEP wrap per reader |
| HYBRID_CAPABLE | AES-256, PDF `/V 5 /R 6` | RSA wrap **and** X25519+ML-KEM-768 wrap per reader |
| MIGRATED | AES-256, PDF `/V 5 /R 6` | X25519+ML-KEM-768 wrap only |

Each version gets a fresh random document password. The PDF is encrypted with it (standard PDF security handler, by pypdf). The password is then wrapped for each reader and stored in `*.envelope.json` next to the PDF; it is never stored in clear.

Hybrid wrap: an ephemeral X25519 key exchange and an ML-KEM-768 encapsulation each give a shared secret; HKDF-SHA256 combines both into a 256-bit key that encrypts the password with AES-256-GCM. An attacker must break both X25519 and ML-KEM to recover it. ML-KEM-768 public keys are 1184 bytes and ciphertexts 1088 bytes, which is why the envelope grows from about 1.5 KB to about 5.5 KB.

## Same safety rule as the services

A reader is treated as a caller of the document (reader = client, document = server), so the Compatibility Engine decides whether a migration is safe:

| Reader software | Accepts | LEGACY doc | HYBRID doc | MIGRATED doc |
|---|---|---|---|---|
| LEGACY | RSA wrap | opens | opens | locked out |
| HYBRID_CAPABLE | RSA or hybrid (prefers hybrid) | opens | opens | opens |
| MIGRATED | hybrid only (refuses RSA) | locked out | opens | opens |

These outcomes come from real decryption attempts, and a test checks that they always match the compatibility matrix.

## Demo script

1. Protect the PDF with LEGACY crypto for Alice (LEGACY viewer) and Bob (HYBRID viewer). Both open it.
2. Try LEGACY → MIGRATED directly: **blocked**, because Alice's viewer would be locked out.
3. Migrate to HYBRID_CAPABLE: the PDF becomes AES-256 and both wraps are present. Both still open it.
4. Alice upgrades her viewer to a MIGRATED one. Migrate to MIGRATED: AES-256 with only the post-quantum wrap.
5. Alice's old LEGACY viewer can no longer open the final document.

The migration service (the "custodian", a HYBRID reader) opens the current version with its own key and re-protects it. All keys are generated in memory for the run and never written to disk.

## Honest limits

- RC4 is used only to represent "legacy". It is broken and must not be used for real documents.
- PDF viewers do not understand the envelope; with `--reveal-passwords` the demo prints each version's password so it can be opened in any viewer during a presentation.
- The PDF cipher itself (AES-256) is symmetric and already considered quantum-resistant; the post-quantum change is in how the key is distributed.
