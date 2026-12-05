"""
PDF crypto-migration demo: the same LEGACY -> HYBRID_CAPABLE -> MIGRATED ladder, applied to a file.

A protected document has two cryptographic layers, and both change as the document migrates:

  1. Document encryption (inside the PDF, standard PDF security handler, done by pypdf):
       LEGACY           RC4 128-bit    (PDF 1.4 /V 2 /R 3, broken cipher)
       HYBRID_CAPABLE   AES-256        (PDF 2.0 /V 5 /R 6)
       MIGRATED         AES-256        (PDF 2.0 /V 5 /R 6)
  2. Key envelope (who can recover the random document password; stored next to the PDF):
       LEGACY           RSA-2048-OAEP wrap per reader             (breakable by a quantum computer)
       HYBRID_CAPABLE   RSA wrap AND X25519+ML-KEM-768 wrap       (both kinds of reader can open it)
       MIGRATED         X25519+ML-KEM-768 wrap only               (post-quantum safe)

Readers play the role of callers in the dependency graph (they "depend on" the document), so the
same Compatibility Engine decides whether a migration step is safe: moving a document straight
from LEGACY to MIGRATED while a LEGACY reader still needs it is blocked, exactly like a service.

No cryptographic primitive is implemented here. Everything comes from the `cryptography`
library (RSA-OAEP, X25519, ML-KEM-768, HKDF-SHA256, AES-256-GCM) and pypdf. All keys are
generated in memory for the demo and never written to disk.

    python -m crypto_agility.pdf_demo --out pdf_demo_output [--input my.pdf]
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import secrets
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import mlkem, padding, rsa, x25519
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from pypdf import PdfReader, PdfWriter

from crypto_agility.compatibility import compatibility_engine
from crypto_agility.planning import PROFILE_LADDER, rung

PDF_ALGORITHM = {"LEGACY": "RC4-128", "HYBRID_CAPABLE": "AES-256", "MIGRATED": "AES-256"}
WRAP_RSA = "RSA-2048-OAEP-SHA256"
WRAP_HYBRID = "X25519+ML-KEM-768 / HKDF-SHA256 / AES-256-GCM"
ENVELOPE_WRAPS = {
    "LEGACY": [WRAP_RSA],
    "HYBRID_CAPABLE": [WRAP_RSA, WRAP_HYBRID],
    "MIGRATED": [WRAP_HYBRID],
}
# What each kind of reader can (or is allowed to) use to unwrap a key.
READER_ACCEPTS = {
    "LEGACY": {WRAP_RSA},
    "HYBRID_CAPABLE": {WRAP_RSA, WRAP_HYBRID},
    "MIGRATED": {WRAP_HYBRID},  # refuses quantum-vulnerable RSA even though it could compute it
}
HKDF_INFO = b"crypto-agility pdf demo v1"


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _unb64(text: str) -> bytes:
    return base64.b64decode(text)


# --- keys and readers ---------------------------------------------------------------------


@dataclass
class Reader:
    """Someone who needs to open the document, with the crypto their software supports."""

    name: str
    profile: str
    rsa_key: Optional[rsa.RSAPrivateKey] = None
    x25519_key: Optional[x25519.X25519PrivateKey] = None
    mlkem_key: Optional[mlkem.MLKEM768PrivateKey] = None

    @classmethod
    def generate(cls, name: str, profile: str) -> "Reader":
        r = cls(name=name, profile=profile)
        if WRAP_RSA in READER_ACCEPTS[profile]:
            r.rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        if WRAP_HYBRID in READER_ACCEPTS[profile]:
            r.x25519_key = x25519.X25519PrivateKey.generate()
            r.mlkem_key = mlkem.MLKEM768PrivateKey.generate()
        return r

    def public_info(self) -> Dict[str, object]:
        info: Dict[str, object] = {"name": self.name, "profile": self.profile, "accepts": sorted(READER_ACCEPTS[self.profile])}
        if self.rsa_key:
            info["rsa_public_key_bytes"] = len(self.rsa_key.public_key().public_bytes(
                serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo))
        if self.mlkem_key:
            info["mlkem_public_key_bytes"] = len(self.mlkem_key.public_key().public_bytes_raw())
        return info


def _hybrid_kek(x_shared: bytes, kem_shared: bytes, reader: str) -> bytes:
    """Combine both shared secrets: an attacker must break X25519 AND ML-KEM to get the key."""
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=HKDF_INFO + b"|" + reader.encode()).derive(
        x_shared + kem_shared
    )


def wrap_for(reader: Reader, method: str, secret: bytes) -> Optional[Dict[str, str]]:
    if method == WRAP_RSA:
        if reader.rsa_key is None:
            return None
        ct = reader.rsa_key.public_key().encrypt(
            secret, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None)
        )
        return {"reader": reader.name, "method": method, "ciphertext": _b64(ct)}
    if method == WRAP_HYBRID:
        if reader.x25519_key is None or reader.mlkem_key is None:
            return None
        eph = x25519.X25519PrivateKey.generate()
        x_shared = eph.exchange(reader.x25519_key.public_key())
        kem_shared, kem_ct = reader.mlkem_key.public_key().encapsulate()
        nonce = secrets.token_bytes(12)
        ct = AESGCM(_hybrid_kek(x_shared, kem_shared, reader.name)).encrypt(nonce, secret, reader.name.encode())
        return {
            "reader": reader.name,
            "method": method,
            "x25519_ephemeral": _b64(eph.public_key().public_bytes_raw()),
            "mlkem_ciphertext": _b64(kem_ct),
            "nonce": _b64(nonce),
            "ciphertext": _b64(ct),
        }
    raise ValueError(f"Unknown wrap method {method}")


def unwrap(reader: Reader, wrap: Dict[str, str]) -> bytes:
    if wrap["method"] == WRAP_RSA:
        return reader.rsa_key.decrypt(
            _unb64(wrap["ciphertext"]), padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None)
        )
    peer = x25519.X25519PublicKey.from_public_bytes(_unb64(wrap["x25519_ephemeral"]))
    x_shared = reader.x25519_key.exchange(peer)
    kem_shared = reader.mlkem_key.decapsulate(_unb64(wrap["mlkem_ciphertext"]))
    return AESGCM(_hybrid_kek(x_shared, kem_shared, reader.name)).decrypt(
        _unb64(wrap["nonce"]), _unb64(wrap["ciphertext"]), reader.name.encode()
    )


# --- documents ------------------------------------------------------------------------------


@dataclass
class ProtectedDocument:
    profile: str
    pdf: bytes
    envelope: Dict[str, object]
    password: str = field(default="", repr=False)  # kept in memory only, never in the envelope

    def envelope_json(self) -> str:
        return json.dumps(self.envelope, indent=2)


@dataclass
class OpenResult:
    reader: str
    reader_profile: str
    document_profile: str
    opened: bool
    method: Optional[str] = None
    reason: str = ""
    text_preview: str = ""
    compatibility_says: str = ""


def make_sample_pdf(lines: Optional[List[str]] = None) -> bytes:
    """A small one-page PDF written by hand (no extra dependency needed to create it)."""
    lines = lines or [
        "CONFIDENTIAL - Crypto Agility Orchestrator demo",
        "Quarterly key-rotation report for the payments cluster.",
        "This file is protected first with legacy crypto, then hybrid, then post-quantum.",
    ]
    esc = [ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for ln in lines]
    body = "BT /F1 14 Tf 60 760 Td 18 TL " + " ".join(f"({t}) Tj T*" for t in esc) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(body)} >>\nstream\n{body}\nendstream",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n{obj}\nendobj\n".encode("latin-1"))
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def _encrypt_pdf(plain_pdf: bytes, password: str, profile: str) -> bytes:
    reader = PdfReader(io.BytesIO(plain_pdf))
    writer = PdfWriter(clone_from=reader)
    writer.encrypt(user_password=password, owner_password=password, algorithm=PDF_ALGORITHM[profile])
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _decrypt_pdf(pdf: bytes, password: str) -> bytes:
    reader = PdfReader(io.BytesIO(pdf))
    if reader.is_encrypted and not reader.decrypt(password):
        raise ValueError("wrong document password")
    writer = PdfWriter(clone_from=reader)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def describe_pdf_encryption(pdf: bytes) -> Dict[str, object]:
    """Reads the /Encrypt dictionary of a PDF, so the change is visible in the file itself."""
    reader = PdfReader(io.BytesIO(pdf))
    if not reader.is_encrypted:
        return {"encrypted": False}
    enc = reader.trailer["/Encrypt"].get_object()
    v, r = int(enc.get("/V", 0)), int(enc.get("/R", 0))
    cipher = "AES-256 (AESV3)" if v == 5 else ("AES-128 (AESV2)" if v == 4 else f"RC4 {int(enc.get('/Length', 40))}-bit")
    return {"encrypted": True, "V": v, "R": r, "cipher": cipher}


def protect(plain_pdf: bytes, profile: str, readers: List[Reader]) -> ProtectedDocument:
    """Encrypt the PDF for `profile` with a fresh random password and wrap it for every reader."""
    profile = profile.upper()
    password = secrets.token_urlsafe(24)
    pdf = _encrypt_pdf(plain_pdf, password, profile)
    wraps = []
    for r in readers:
        for method in ENVELOPE_WRAPS[profile]:
            w = wrap_for(r, method, password.encode())
            if w:
                wraps.append(w)
    envelope = {
        "format": "crypto-agility-pdf-envelope/1",
        "document_profile": profile,
        "pdf_encryption": PDF_ALGORITHM[profile],
        "wrap_methods": ENVELOPE_WRAPS[profile],
        "wraps": wraps,
    }
    return ProtectedDocument(profile=profile, pdf=pdf, envelope=envelope, password=password)


def open_document(doc: ProtectedDocument, reader: Reader) -> OpenResult:
    """Try to open the document the way this reader's software would."""
    compat = compatibility_engine.evaluate_pair(reader.name, reader.profile, "document", doc.profile)
    result = OpenResult(reader.name, reader.profile, doc.profile, opened=False,
                        compatibility_says="compatible" if compat.compatible else "incompatible")
    usable = [w for w in doc.envelope["wraps"] if w["reader"] == reader.name and w["method"] in READER_ACCEPTS[reader.profile]]
    if not usable:
        offered = sorted({w["method"] for w in doc.envelope["wraps"] if w["reader"] == reader.name})
        result.reason = f"No key wrap this reader accepts (document offers {offered or 'nothing'}; reader accepts {sorted(READER_ACCEPTS[reader.profile])})."
        return result
    wrap = sorted(usable, key=lambda w: w["method"] != WRAP_HYBRID)[0]  # prefer post-quantum when offered
    try:
        password = unwrap(reader, wrap).decode()
        plain = PdfReader(io.BytesIO(_decrypt_pdf(doc.pdf, password)))
        result.opened = True
        result.method = wrap["method"]
        result.text_preview = (plain.pages[0].extract_text() or "").strip().splitlines()[0][:80]
        result.reason = f"Unwrapped the document key with {wrap['method']} and decrypted {doc.envelope['pdf_encryption']}."
    except Exception as exc:  # pragma: no cover - would indicate a real crypto failure
        result.reason = f"Decryption failed: {exc}"
    return result


class MigrationBlocked(Exception):
    def __init__(self, blockers: List[str]):
        super().__init__("; ".join(blockers))
        self.blockers = blockers


def check_migration(doc: ProtectedDocument, to_profile: str, readers: List[Reader]):
    """Same gate as for services: every reader is an upstream caller of the document."""
    callers = [{"name": r.name, "crypto_profile": r.profile} for r in readers]
    return compatibility_engine.validate_proposed_migration("document", doc.profile, to_profile.upper(), callers, [])


def migrate(doc: ProtectedDocument, to_profile: str, readers: List[Reader], custodian: Reader) -> ProtectedDocument:
    """
    Re-encrypt the document for `to_profile`. The custodian (the migration service) opens the
    current version with its own key, then protects the plaintext again under the new profile.
    Raises MigrationBlocked if the Compatibility Engine would strand a reader.
    """
    check = check_migration(doc, to_profile, readers)
    if not check.is_safe:
        raise MigrationBlocked(check.blockers)
    opened = open_document(doc, custodian)
    if not opened.opened:
        raise MigrationBlocked([f"Custodian cannot open the current version: {opened.reason}"])
    wrap = next(w for w in doc.envelope["wraps"] if w["reader"] == custodian.name and w["method"] == opened.method)
    plain = _decrypt_pdf(doc.pdf, unwrap(custodian, wrap).decode())
    return protect(plain, to_profile, readers + [custodian])


# --- the scripted demo ------------------------------------------------------------------------


def run_demo(plain_pdf: Optional[bytes] = None, out_dir: Optional[str] = None, reveal_passwords: bool = False) -> Dict[str, object]:
    """
    1. Protect a PDF with LEGACY crypto for a LEGACY reader and a HYBRID reader.
    2. Try to jump straight to MIGRATED: blocked (the LEGACY reader would be locked out).
    3. Migrate to HYBRID_CAPABLE: both readers still open it.
    4. The LEGACY reader upgrades its software (now MIGRATED-capable); migrate to MIGRATED.
    5. Show the old LEGACY reader software can no longer open the post-quantum document.
    """
    plain_pdf = plain_pdf or make_sample_pdf()
    custodian = Reader.generate("migration-service", "HYBRID_CAPABLE")
    alice = Reader.generate("alice-viewer", "LEGACY")
    bob = Reader.generate("bob-hybrid-viewer", "HYBRID_CAPABLE")
    readers = [alice, bob]
    stages: List[Dict[str, object]] = []

    def record(doc: ProtectedDocument, title: str, who: List[Reader]) -> None:
        stage = {
            "title": title,
            "profile": doc.profile,
            "pdf_encryption": describe_pdf_encryption(doc.pdf),
            "envelope_methods": doc.envelope["wrap_methods"],
            "pdf_bytes": len(doc.pdf),
            "envelope_bytes": len(doc.envelope_json()),
            "readers": [open_document(doc, r).__dict__ for r in who],
        }
        if reveal_passwords:
            stage["demo_password"] = doc.password  # only so a presenter can open the file in a PDF viewer
        if out_dir:
            base = os.path.join(out_dir, f"{len(stages) + 1}-document.{doc.profile}")
            with open(base + ".pdf", "wb") as fh:
                fh.write(doc.pdf)
            with open(base + ".envelope.json", "w") as fh:
                fh.write(doc.envelope_json())
            stage["files"] = [base + ".pdf", base + ".envelope.json"]
        stages.append(stage)

    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, "0-original.pdf"), "wb") as fh:
            fh.write(plain_pdf)

    doc = protect(plain_pdf, "LEGACY", readers + [custodian])
    record(doc, "Protected with legacy crypto", readers)

    blocked = check_migration(doc, "MIGRATED", readers)
    jump = {"attempted": "LEGACY -> MIGRATED", "allowed": blocked.is_safe, "blockers": blocked.blockers}

    doc = migrate(doc, "HYBRID_CAPABLE", readers, custodian)
    record(doc, "Migrated to hybrid (both readers still work)", readers)

    old_alice = alice
    alice = Reader.generate("alice-viewer", "MIGRATED")  # Alice upgrades her viewer
    readers = [alice, bob]
    doc = migrate(doc, "MIGRATED", readers, custodian)
    record(doc, "Migrated to post-quantum (Alice upgraded her viewer)", readers + [old_alice])

    report = {
        "ladder": PROFILE_LADDER,
        "blocked_jump": jump,
        "stages": stages,
        "readers": [r.public_info() for r in [old_alice, alice, bob, custodian]],
        "note": "Keys were generated in memory for this run and never written to disk.",
    }
    if out_dir:
        with open(os.path.join(out_dir, "report.json"), "w") as fh:
            json.dump(report, fh, indent=2, default=str)
    return report


def format_report(report: Dict[str, object]) -> str:
    lines = ["PDF crypto-migration demo", "=" * 26, ""]
    jump = report["blocked_jump"]
    for i, st in enumerate(report["stages"], start=1):
        enc = st["pdf_encryption"]
        lines.append(f"[{i}] {st['title']}")
        lines.append(f"    PDF encryption : {enc['cipher']} (PDF /V {enc['V']} /R {enc['R']}), {st['pdf_bytes']} bytes")
        lines.append(f"    Key envelope   : {' + '.join(st['envelope_methods'])}, {st['envelope_bytes']} bytes")
        for r in st["readers"]:
            mark = "OPENS " if r["opened"] else "LOCKED"
            lines.append(f"    {mark} {r['reader']} ({r['reader_profile']} software): {r['reason']}")
        if st.get("demo_password"):
            lines.append(f"    Demo password  : {st['demo_password']}  (opens the PDF in any viewer)")
        if i == 1:
            lines.append("")
            lines.append(f"    Try {jump['attempted']}: {'allowed' if jump['allowed'] else 'BLOCKED by the Compatibility Engine'}")
            lines.append("    (reader = client, document = server, so the TLS compatibility matrix applies unchanged)")
            for b in jump["blockers"]:
                lines.append(f"      - {b}")
        lines.append("")
    lines.append(report["note"])
    return "\n".join(lines)


def main() -> None:
    p = argparse.ArgumentParser(description="Show a PDF moving from legacy to hybrid to post-quantum protection.")
    p.add_argument("--input", help="PDF to protect (default: a generated sample)")
    p.add_argument("--out", default="pdf_demo_output", help="folder for the encrypted PDFs and envelopes")
    p.add_argument("--reveal-passwords", action="store_true", help="print each version's PDF password (demo only)")
    args = p.parse_args()
    plain = open(args.input, "rb").read() if args.input else None
    report = run_demo(plain, args.out, reveal_passwords=args.reveal_passwords)
    print(format_report(report))
    print(f"\nFiles written to {args.out}/")


if __name__ == "__main__":
    main()
