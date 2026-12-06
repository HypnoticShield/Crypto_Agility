"""
Compliance report: one-click PDF mapping the migration to NIST FIPS 203/204/205, NIST IR 8547 and
NSA CNSA 2.0.

It reports what the system actually observed (inventory profiles, executed plans, and, when the
Docker lab is running, real handshake results). It is an engineering readiness report for a
research prototype, not a certification. Dates are taken from the published documents:

* FIPS 203 (ML-KEM), FIPS 204 (ML-DSA), FIPS 205 (SLH-DSA): published by NIST, August 2024.
* NIST IR 8547 (final, October 2026): quantum-vulnerable public-key algorithms (RSA, ECDSA, EdDSA,
  ECDH, finite-field DH) deprecated after 2030 and disallowed after 2035.
* CNSA 2.0 (NSA): per-category "support and prefer by / exclusively use by" dates below, with
  ML-KEM-1024 and ML-DSA-87 as the required parameter sets for National Security Systems.
"""

from __future__ import annotations

import datetime as _dt
import io
from typing import Any, Dict, List, Optional

CNSA_TIMELINE = [
    ("Software and firmware signing", "2025", "2030"),
    ("Web browsers, servers and cloud services", "2025", "2033"),
    ("Traditional networking equipment (VPNs, routers)", "2026", "2030"),
    ("Operating systems", "2027", "2033"),
    ("Niche equipment", "2030", "2033"),
    ("Custom and legacy applications", "update or replace", "2033"),
]

PALETTE = {
    "ink": "#2b1a10",
    "accent": "#c2410c",
    "soft": "#fff1e0",
    "line": "#f0c9a0",
    "good": "#3f6212",
    "warn": "#b45309",
    "bad": "#b91c1c",
}


def _status_for(profile: str) -> Dict[str, str]:
    p = profile.upper()
    return {
        "fips203": "Yes" if p == "MIGRATED" else ("Partial" if p == "HYBRID_CAPABLE" else "No"),
        "cnsa": "No (ML-KEM-768; CNSA 2.0 needs ML-KEM-1024)" if p != "LEGACY" else "No",
    }


def build_report(
    risk: Dict[str, Any],
    plans: List[Dict[str, Any]],
    lab: Optional[Dict[str, Any]] = None,
    generated_at: Optional[_dt.datetime] = None,
) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    generated_at = generated_at or _dt.datetime.now(_dt.timezone.utc)
    C = {k: colors.HexColor(v) for k, v in PALETTE.items()}
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Title"], textColor=C["accent"], fontSize=20, spaceAfter=4)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=C["accent"], spaceBefore=10, spaceAfter=4)
    body = ParagraphStyle("body", parent=ss["BodyText"], textColor=C["ink"], fontSize=9.5, leading=13)
    small = ParagraphStyle("small", parent=body, fontSize=8, leading=10, textColor=colors.HexColor("#6b4c35"))
    cell = ParagraphStyle("cell", parent=body, fontSize=8, leading=10)

    def table(rows: List[List[Any]], widths: List[float]) -> Table:
        data = [[Paragraph(str(c), cell) if not isinstance(c, Paragraph) else c for c in r] for r in rows]
        t = Table(data, colWidths=[w * mm for w in widths], repeatRows=1)
        t.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), C["soft"]),
                    ("LINEBELOW", (0, 0), (-1, -1), 0.4, C["line"]),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        return t

    services = risk["services"]
    n = len(services)
    migrated = sum(1 for s in services if s["profile"] == "MIGRATED")
    lab_edges = (lab or {}).get("edges") or []
    lab_ran = bool(lab and lab.get("running"))
    lab_ok = [e for e in lab_edges if e.get("ok")]
    lab_pq = [e for e in lab_ok if e.get("post_quantum_kex")]
    lab_mldsa = [e for e in lab_ok if (e.get("signature") or "").lower().startswith("mldsa")]

    story: List[Any] = [
        Paragraph("Post-Quantum Migration Compliance Report", h1),
        Paragraph(
            f"Crypto-Agility Orchestrator · generated {generated_at.strftime('%Y-%m-%d %H:%M UTC')}", small
        ),
        Spacer(1, 6),
        Paragraph("1. Summary", h2),
        Paragraph(
            f"<b>{migrated} of {n}</b> services are fully migrated (TLS 1.3 with hybrid ML-KEM key exchange only). "
            f"Readiness is <b>{risk['readiness']}%</b>; <b>{risk['pq_edges']} of {risk['total_edges']}</b> service-to-service "
            f"connections negotiate post-quantum key exchange ({risk['pq_edge_share']}%). "
            f"{risk['at_risk_services']} service(s) remain at harvest-now-decrypt-later risk under Mosca's inequality "
            f"(CRQC assumed in {risk['assumptions']['crqc_year']}, migration time {risk['assumptions']['migration_years']} years).",
            body,
        ),
        Spacer(1, 4),
        Paragraph(
            (
                f"Real-handshake verification (Docker lab): {len(lab_ok)} of {len(lab_edges)} connections completed a TLS handshake, "
                f"{len(lab_pq)} with ML-KEM key exchange and {len(lab_mldsa)} authenticated with ML-DSA signatures. "
                f"Library: {(lab or {}).get('openssl') or 'OpenSSL'}."
            )
            if lab_ran
            else "Real-handshake verification: the Docker PQC lab was not running, so results below come from the inventory and the digital twin only.",
            body,
        ),
        Paragraph("2. Standards mapping", h2),
        table(
            [
                ["Standard", "Scope", "Status in this system"],
                [
                    "FIPS 203 (ML-KEM)",
                    "Key establishment",
                    f"Hybrid X25519MLKEM768 on MIGRATED services ({migrated}/{n}) and offered by HYBRID_CAPABLE services. "
                    + (f"Verified on {len(lab_pq)} real lab connection(s)." if lab_ran else "Not verified with real handshakes in this report."),
                ],
                [
                    "FIPS 204 (ML-DSA)",
                    "Signatures (certificates, TLS auth)",
                    (f"ML-DSA-65 certificates used by MIGRATED lab nodes ({len(lab_mldsa)} verified connection(s)). " if lab_ran else "")
                    + "Cluster testbed certificates are still RSA-2048: gap.",
                ],
                ["FIPS 205 (SLH-DSA)", "Stateless hash-based signatures", "Not used. Candidate for long-lived roots of trust and code signing: gap."],
                [
                    "NIST IR 8547 (final, Oct 2026)",
                    "Transition timeline",
                    "RSA / ECC / finite-field DH deprecated after 2030 and disallowed after 2035. "
                    f"{n - migrated} service(s) still depend on them for key exchange.",
                ],
                [
                    "CNSA 2.0 (NSA)",
                    "National Security Systems",
                    "Requires ML-KEM-1024 and ML-DSA-87. This system uses ML-KEM-768 / ML-DSA-65, which meet NIST but not CNSA 2.0 "
                    "parameter sets. Upgrade path: the SecP384r1MLKEM1024 group (benchmarked in the lab) and ML-DSA-87 certificates.",
                ],
            ],
            [38, 38, 104],
        ),
        Paragraph("3. CNSA 2.0 deadlines", h2),
        table(
            [["Category", "Support and prefer by", "Exclusively use by"]] + [list(r) for r in CNSA_TIMELINE],
            [90, 45, 45],
        ),
        Paragraph(
            "The services in this testbed are web servers and cloud services (TLS between microservices), so the 2025 / 2033 row applies.",
            small,
        ),
        Paragraph("4. Per-service status", h2),
        table(
            [["Service", "Profile", "TLS / key exchange", "Signature", "HNDL risk", "FIPS 203", "CNSA 2.0"]]
            + [
                [
                    s["service"],
                    s["profile"],
                    f"{s['tls']}; {s['key_exchange']}",
                    s["signature"],
                    f"{s['risk_score']} ({s['level']})",
                    _status_for(s["profile"])["fips203"],
                    _status_for(s["profile"])["cnsa"],
                ]
                for s in services
            ],
            [24, 24, 46, 30, 18, 14, 24],
        ),
    ]

    if lab_edges:
        story += [
            Paragraph("5. Real handshake results (Docker lab)", h2),
            table(
                [["Connection", "Client / server profile", "Result", "Protocol / group", "Signature", "Handshake"]]
                + [
                    [
                        f"{e['source']} -> {e['target']}",
                        f"{e.get('client_profile') or '-'} / {e.get('server_profile') or '-'}",
                        "OK" if e.get("ok") else f"FAILED: {e.get('error') or ''}",
                        f"{e.get('protocol') or '-'} / {e.get('group') or '-'}",
                        e.get("signature") or "-",
                        f"{e['handshake_ms']} ms" if e.get("handshake_ms") is not None else "-",
                    ]
                    for e in lab_edges
                ],
                [32, 38, 30, 38, 18, 22],
            ),
        ]

    story += [Paragraph("6. Migration history", h2)]
    if plans:
        rows = [["When", "Planner", "Status", "Steps"]]
        for p in plans[:10]:
            steps = ", ".join(f"{s['service']}→{s['to']} ({s['status']})" for s in p["steps"][:12])
            when = p["created_at"].strftime("%Y-%m-%d %H:%M") if hasattr(p["created_at"], "strftime") else str(p["created_at"])
            rows.append([when, p["planner"], p["status"], steps])
        story.append(table(rows, [28, 20, 27, 105]))
    else:
        story.append(Paragraph("No migration has been executed yet.", body))

    story += [
        Spacer(1, 10),
        Paragraph(
            "This is an engineering readiness report produced by a research prototype. It is not a FIPS 140-3 validation "
            "or a CNSA 2.0 certification. Standards references: NIST FIPS 203, 204, 205 (August 2024); NIST IR 8547 "
            "(final, October 2026); NSA CNSA 2.0 algorithms and FAQ.",
            small,
        ),
    ]

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=15 * mm, bottomMargin=15 * mm,
                            title="Post-Quantum Migration Compliance Report", author="Crypto-Agility Orchestrator")
    doc.build(story)
    return buf.getvalue()
