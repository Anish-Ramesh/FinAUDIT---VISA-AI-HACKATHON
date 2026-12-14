"""Rebuild backend/seed/demo_history.db: the two synthetic demo datasets under all six standards.

    cd backend && python scripts/build_demo_seed.py

Runs the real pipeline (profile -> rules -> agents -> sign) into a scratch history and ledger,
then copies the history to seed/. Only synthetic rows are used and only metadata is stored.
"""
import asyncio
import os
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
tmp = Path(tempfile.mkdtemp())
os.environ["FINAUDIT_HISTORY_DB"] = str(tmp / "history.db")
os.environ["FINAUDIT_LEDGER_PATH"] = str(tmp / "ledger.jsonl")
sys.path.insert(0, str(HERE))

from api.endpoints import _evaluate, _sample_frame  # noqa: E402
from core.rules_engine import STANDARDS  # noqa: E402
from services.ingestion import profile_dataset  # noqa: E402


async def main():
    n = 0
    for kind, name in (("governed", "dataset1_clean_payments.csv"), ("risky", "dataset2_risky_payments.csv")):
        df = _sample_frame(kind, 800)
        metadata = profile_dataset(df, privacy_mode="standard")
        del df
        for std in STANDARDS:
            r = await _evaluate(name, metadata, std, market=False)
            n += 1
            print(f"{name:32s} {std:20s} {r['scores']['health_score']:6.1f}  {r['opinion']}")
    dst = HERE / "seed" / "demo_history.db"
    dst.parent.mkdir(exist_ok=True)
    shutil.copy(tmp / "history.db", dst)
    print(f"{n} audits -> {dst}")


asyncio.run(main())
