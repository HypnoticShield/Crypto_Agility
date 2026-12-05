"""PDF crypto-migration demo: real encryption changes, real key wraps, same compatibility gate."""

import base64

import pytest

from crypto_agility.pdf_demo import (
    WRAP_HYBRID,
    WRAP_RSA,
    MigrationBlocked,
    Reader,
    describe_pdf_encryption,
    make_sample_pdf,
    migrate,
    open_document,
    protect,
    run_demo,
)


@pytest.fixture(scope="module")
def people():
    return {
        "custodian": Reader.generate("custodian", "HYBRID_CAPABLE"),
        "legacy": Reader.generate("legacy", "LEGACY"),
        "hybrid": Reader.generate("hybrid", "HYBRID_CAPABLE"),
        "pq": Reader.generate("pq", "MIGRATED"),
    }


def test_sample_pdf_is_valid():
    assert describe_pdf_encryption(make_sample_pdf()) == {"encrypted": False}


@pytest.mark.parametrize("profile,cipher,wraps", [
    ("LEGACY", "RC4 128-bit", [WRAP_RSA]),
    ("HYBRID_CAPABLE", "AES-256 (AESV3)", [WRAP_RSA, WRAP_HYBRID]),
    ("MIGRATED", "AES-256 (AESV3)", [WRAP_HYBRID]),
])
def test_profile_decides_pdf_cipher_and_envelope(people, profile, cipher, wraps):
    doc = protect(make_sample_pdf(), profile, [people["hybrid"]])
    assert describe_pdf_encryption(doc.pdf)["cipher"] == cipher
    assert sorted(w["method"] for w in doc.envelope["wraps"]) == sorted(wraps)
    assert doc.password not in doc.envelope_json()  # the password only travels wrapped


def test_who_can_open_matches_compatibility_matrix(people):
    plain = make_sample_pdf()
    for doc_profile in ("LEGACY", "HYBRID_CAPABLE", "MIGRATED"):
        doc = protect(plain, doc_profile, [people["legacy"], people["hybrid"], people["pq"]])
        for key in ("legacy", "hybrid", "pq"):
            res = open_document(doc, people[key])
            assert res.opened == (res.compatibility_says == "compatible"), (doc_profile, key, res.reason)
            if res.opened:
                assert "CONFIDENTIAL" in res.text_preview


def test_hybrid_reader_prefers_post_quantum_wrap(people):
    doc = protect(make_sample_pdf(), "HYBRID_CAPABLE", [people["hybrid"]])
    assert open_document(doc, people["hybrid"]).method == WRAP_HYBRID


def test_unsafe_jump_is_blocked_and_ladder_works(people):
    readers = [people["legacy"], people["hybrid"]]
    doc = protect(make_sample_pdf(), "LEGACY", readers + [people["custodian"]])
    with pytest.raises(MigrationBlocked):
        migrate(doc, "MIGRATED", readers, people["custodian"])
    hybrid = migrate(doc, "HYBRID_CAPABLE", readers, people["custodian"])
    assert describe_pdf_encryption(hybrid.pdf)["V"] == 5
    assert hybrid.password != doc.password  # new document key on every migration
    assert all(open_document(hybrid, r).opened for r in readers)


def test_full_demo_and_files(tmp_path):
    report = run_demo(out_dir=str(tmp_path))
    assert report["blocked_jump"]["allowed"] is False
    final = report["stages"][-1]
    assert final["profile"] == "MIGRATED"
    assert [r["opened"] for r in final["readers"]] == [True, True, False]  # old legacy software is locked out
    assert (tmp_path / "3-document.MIGRATED.pdf").exists() and (tmp_path / "report.json").exists()


def test_pdf_demo_api(client):
    r = client.post("/api/pdf-demo/run", json={"pdf_base64": base64.b64encode(make_sample_pdf()).decode()})
    assert r.status_code == 200, r.text
    body = r.json()
    assert [s["profile"] for s in body["stages"]] == ["LEGACY", "HYBRID_CAPABLE", "MIGRATED"]
    f = client.get(f"/api/pdf-demo/files/{body['stages'][0]['files'][0]}")
    assert f.status_code == 200 and f.content.startswith(b"%PDF")
    assert client.post("/api/pdf-demo/run", json={"pdf_base64": base64.b64encode(b"hello").decode()}).status_code == 400
