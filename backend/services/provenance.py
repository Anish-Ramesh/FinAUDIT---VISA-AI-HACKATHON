"""
Cryptographic attestation — Phase 2.

* RSA-2048 / PSS / SHA-256 signature over ``timestamp | fingerprint`` (as Phase 1)
* The attested record now also binds the standard, the coverage and a digest
  of the full rule-result set, so no individual verdict can be edited.
* Key resolution: FINAUDIT_PRIVATE_KEY env (PEM or base64 PEM) -> key file on
  disk -> freshly generated pair. Keys are never committed to the repository.
* ``verify()`` lets any holder of a report check it against the public key.
* Hash-chained append-only ledger: each attestation records the previous
  entry's hash, so deleting or reordering past audits is detectable.
  The ledger stores fingerprints only, never data.
"""
import base64
import hashlib
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

BASE_DIR = Path(__file__).resolve().parent.parent
KEY_DIR = Path(os.environ.get("FINAUDIT_KEY_DIR", BASE_DIR / "keys"))
PRIVATE_KEY_PATH = KEY_DIR / "private_key.pem"
LEDGER_PATH = Path(os.environ.get("FINAUDIT_LEDGER_PATH", BASE_DIR / "data" / "ledger.jsonl"))
GENESIS = "0" * 64
_PSS = padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.MAX_LENGTH)


def _normalise(x):
    """Language-neutral numbers: 100.0 and 100 must hash identically, because
    JavaScript (and many JSON clients) serialise integral floats without '.0'."""
    if isinstance(x, float):
        if x.is_integer():
            return int(x)
        return float(repr(x))
    if isinstance(x, dict):
        return {str(k): _normalise(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_normalise(v) for v in x]
    return x


def canonical(data) -> bytes:
    return json.dumps(_normalise(data), sort_keys=True, default=str, separators=(",", ":"),
                      ensure_ascii=True).encode("utf-8")


class ProvenanceService:
    def __init__(self):
        self.key_source = "generated"
        self.private_key = self._load_or_create_key()
        self.public_key = self.private_key.public_key()
        self._lock = threading.Lock()
        self._ledger = self._load_ledger()

    # -- keys ---------------------------------------------------------------
    def _load_or_create_key(self):
        env = os.environ.get("FINAUDIT_PRIVATE_KEY", "").strip()
        if env:
            pem = env.encode() if env.startswith("-----") else base64.b64decode(env)
            self.key_source = "environment"
            return serialization.load_pem_private_key(pem, password=None)
        if PRIVATE_KEY_PATH.exists():
            self.key_source = "disk"
            return serialization.load_pem_private_key(PRIVATE_KEY_PATH.read_bytes(), password=None)
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        try:
            KEY_DIR.mkdir(parents=True, exist_ok=True)
            PRIVATE_KEY_PATH.write_bytes(key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption()))
            try:
                os.chmod(PRIVATE_KEY_PATH, 0o600)
            except OSError:
                pass
        except OSError:
            print("⚠️  [Provenance] Key could not be persisted; attestations will not survive restart.")
        return key

    def public_key_pem(self) -> str:
        return self.public_key.public_bytes(serialization.Encoding.PEM,
                                            serialization.PublicFormat.SubjectPublicKeyInfo).decode()

    def key_id(self) -> str:
        der = self.public_key.public_bytes(serialization.Encoding.DER,
                                           serialization.PublicFormat.SubjectPublicKeyInfo)
        return hashlib.sha256(der).hexdigest()[:16]

    # -- fingerprints -------------------------------------------------------
    def compute_fingerprint(self, data) -> str:
        return hashlib.sha256(canonical(data)).hexdigest()

    @staticmethod
    def build_record(filename, standard, scores, metadata, analysis, extras: dict | None = None) -> dict:
        """The attested record A. Binds every number the report shows.

        ``extras`` (Phase 2.1): confirmed column mappings, the drift baseline's
        fingerprint, and digests of the generated remediation artifacts and of
        the external reference context.
        """
        fp = provenance_service.compute_fingerprint
        extra = {k: v for k, v in (extras or {}).items() if v not in (None, {}, [])}
        return {**extra, 
            "filename": filename,
            "standard": standard,
            "health_score": scores.get("health_score"),
            "overall_score": scores.get("overall_score"),
            "binary_score": scores.get("binary_score"),
            "coverage": scores.get("coverage"),
            "metadata_hash": fp(metadata),
            "rules_hash": fp(scores.get("rule_results", {})),
            "analysis_summary_hash": fp(analysis) if analysis else None,
        }

    # -- ledger -------------------------------------------------------------
    def _load_ledger(self):
        entries = []
        try:
            if LEDGER_PATH.exists():
                for line in LEDGER_PATH.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        entries.append(json.loads(line))
        except (OSError, json.JSONDecodeError):
            entries = []
        return entries[-5000:]

    def _append_ledger(self, entry):
        self._ledger.append(entry)
        try:
            LEDGER_PATH.parent.mkdir(parents=True, exist_ok=True)
            with LEDGER_PATH.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
        except OSError:
            pass  # read-only filesystem: ledger stays in memory

    def ledger(self, limit=50):
        return list(reversed(self._ledger[-limit:]))

    def verify_ledger(self) -> dict:
        prev = self._ledger[0]["prev_hash"] if self._ledger else GENESIS
        for i, e in enumerate(self._ledger):
            body = {k: e[k] for k in ("seq", "timestamp", "fingerprint", "prev_hash")}
            if e["prev_hash"] != prev or self.compute_fingerprint(body) != e["entry_hash"]:
                return {"valid": False, "broken_at": e["seq"], "length": len(self._ledger)}
            prev = e["entry_hash"]
        return {"valid": True, "length": len(self._ledger), "head": prev}

    # -- sign / verify ------------------------------------------------------
    def sign_record(self, record: dict) -> dict:
        fingerprint = self.compute_fingerprint(record)
        timestamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        payload = f"{timestamp}|{fingerprint}".encode()
        signature = self.private_key.sign(payload, _PSS, hashes.SHA256())
        try:  # genuine round-trip check rather than a hard-coded True
            self.public_key.verify(signature, payload, _PSS, hashes.SHA256())
            self_check = True
        except InvalidSignature:
            self_check = False
        with self._lock:
            prev = self._ledger[-1]["entry_hash"] if self._ledger else GENESIS
            body = {"seq": len(self._ledger) + 1, "timestamp": timestamp,
                    "fingerprint": fingerprint, "prev_hash": prev}
            entry = {**body, "entry_hash": self.compute_fingerprint(body),
                     "standard": record.get("standard")}
            self._append_ledger(entry)
        return {
            "timestamp": timestamp,
            "fingerprint": fingerprint,
            "signature": base64.b64encode(signature).decode(),
            "algorithm": "RSA-PSS-SHA256",
            "key_id": self.key_id(),
            "record": record,
            "ledger_seq": entry["seq"],
            "ledger_entry_hash": entry["entry_hash"],
            "prev_hash": prev,
            "self_check": self_check,
        }

    def verify(self, provenance: dict, report: dict | None = None) -> dict:
        """Third-party style verification.

        1. If the report body is supplied, rebuild the record from it and check
           that it hashes to the signed fingerprint (detects edited numbers).
        2. Check the RSA-PSS signature over ``timestamp | fingerprint``.
        """
        checks = []
        try:
            fp = provenance["fingerprint"]
            ts = provenance["timestamp"]
            sig = base64.b64decode(provenance["signature"])
        except (KeyError, TypeError, ValueError):
            return {"valid": False, "checks": [{"check": "format", "ok": False,
                                                "detail": "Provenance block is malformed"}]}
        record = provenance.get("record")
        if record is not None:
            ok = self.compute_fingerprint(record) == fp
            checks.append({"check": "record_fingerprint", "ok": ok,
                           "detail": "Attested record hashes to the signed fingerprint" if ok
                           else "Attested record was modified after signing"})
        if report is not None and record is not None:
            rebuilt = self.build_record(report.get("filename"), report.get("standard"),
                                        report.get("scores", {}), report.get("metadata", {}),
                                        report.get("analysis"), report_extras(report))
            diffs = [k for k in rebuilt if rebuilt[k] != record.get(k)]
            checks.append({"check": "report_body", "ok": not diffs,
                           "detail": "Report body matches the attested record" if not diffs
                           else f"Report fields changed since signing: {', '.join(diffs)}"})
        try:
            self.public_key.verify(sig, f"{ts}|{fp}".encode(), _PSS, hashes.SHA256())
            checks.append({"check": "signature", "ok": True,
                           "detail": f"RSA-PSS signature valid for key {self.key_id()}"})
        except InvalidSignature:
            checks.append({"check": "signature", "ok": False,
                           "detail": "Signature does not verify against this service's public key"})
        in_ledger = any(e["fingerprint"] == fp for e in self._ledger)
        checks.append({"check": "ledger", "ok": in_ledger, "informational": True,
                       "detail": "Fingerprint found in the append-only ledger" if in_ledger
                       else "Fingerprint not in this instance's ledger (issued elsewhere or before restart)"})
        valid = all(c["ok"] for c in checks if not c.get("informational"))
        return {"valid": valid, "checks": checks, "key_id": self.key_id()}


    def verify_context(self, provenance: dict | None, metadata: dict | None = None, scores: dict | None = None,
                       analysis: dict | None = None) -> tuple:
        """Is this client-supplied context exactly what we signed? -> (ok, reason)."""
        if not provenance or not isinstance(provenance, dict):
            return False, "missing provenance: send the signed report's provenance block"
        res = self.verify(provenance)
        if not res["valid"]:
            return False, "signature invalid: " + "; ".join(c["detail"] for c in res["checks"] if not c["ok"])
        rec = provenance.get("record") or {}
        if metadata is not None and self.compute_fingerprint(metadata) != rec.get("metadata_hash"):
            return False, "metadata does not match the signed report"
        if scores is not None:
            if self.compute_fingerprint(scores.get("rule_results", {})) != rec.get("rules_hash"):
                return False, "rule results do not match the signed report"
            if canonical(scores.get("health_score")) != canonical(rec.get("health_score")):
                return False, "score does not match the signed report"
        if analysis is not None and rec.get("analysis_summary_hash") and                 self.compute_fingerprint(analysis) != rec.get("analysis_summary_hash"):
            return False, "analysis does not match the signed report"
        return True, "ok"


def report_extras(report: dict) -> dict:
    """The optional record fields, rebuilt from a report body (must mirror endpoints._evaluate)."""
    fp = lambda x: hashlib.sha256(canonical(x)).hexdigest() if x else None  # noqa: E731
    return {"aliases_hash": fp(report.get("aliases")),
            "baseline_fingerprint": (report.get("baseline") or {}).get("fingerprint"),
            "artifacts_hash": fp(report.get("artifacts")),
            "market_context_hash": fp(report.get("market_context"))}


provenance_service = ProvenanceService()
