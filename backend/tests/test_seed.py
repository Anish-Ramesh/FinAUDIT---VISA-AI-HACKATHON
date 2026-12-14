import os
import tempfile
from pathlib import Path


def test_seed_loads_into_fresh_instance_with_a_different_key(monkeypatch):
    """A hosted instance (own key, empty disk) shows the committed demo audits and can reopen them."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from fastapi.testclient import TestClient

    import main
    from services import history
    from services.provenance import provenance_service

    tmp = Path(tempfile.mkdtemp())
    monkeypatch.setattr(history, "DB_PATH", tmp / "fresh.db")
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setattr(provenance_service, "private_key", other)
    monkeypatch.setattr(provenance_service, "public_key", other.public_key())

    assert history.load_seed(main.SEED_DB, provenance_service.sign_record) == 12
    assert history.load_seed(main.SEED_DB, provenance_service.sign_record) == 0   # only into an empty history

    c = TestClient(main.app)
    runs = c.get("/api/history/runs").json()["runs"]
    assert len(runs) == 12
    entry = c.get(f"/api/history/run/{runs[0]['id']}").json()
    assert provenance_service.verify(entry["provenance"])["valid"]
    # stored report opens without re-running; it carries this instance's signature
    assert entry["report"]["provenance"]["signature"] == entry["provenance"]["signature"]
    assert provenance_service.verify(entry["provenance"], entry["report"])["valid"]
    assert len(entry["siblings"]) == 5 and entry["standard"] not in entry["siblings"]
    r = c.post("/api/analyze/re-evaluate", json={**{k: entry[k] for k in ("metadata", "standard", "filename",
               "dataset_key", "provenance", "aliases")}, "record": False})
    assert r.status_code == 200, r.text
    assert c.get(f"/api/ledger/{runs[0]['fingerprint']}").json()["found"]
