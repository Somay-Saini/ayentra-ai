from __future__ import annotations

import json
from pathlib import Path
import pytest

from ayentra.cli import main
from ayentra.js_runner import is_node_available, run_js_ts_dynamic_verification
from ayentra.polyglot_repair import synthesize_polyglot_patch
from ayentra.universal_ir import VerificationStatus


NODE_OK, _ = is_node_available()


@pytest.mark.skipif(not NODE_OK, reason="Node.js runtime not installed")
def test_node_detects_async_toctou_and_sandbox_repairs_escrow_and_webhook(tmp_path: Path) -> None:
    escrow = Path(r"C:\Users\Somay\Desktop\idea1\examples\polyglot\escrow_service.ts")
    res = run_js_ts_dynamic_verification(escrow, seed=42, max_examples=60)
    assert res.status == VerificationStatus.VIOLATION_VERIFIED
    assert res.cases_evaluated > 0
    assert res.schedules_explored >= 1
    assert len(res.counterexamples) >= 1

    # CLI check exits 1 on verified TS violation and writes universal receipt JSON
    receipt_path = tmp_path / "escrow_receipt.json"
    rc = main(["check", str(escrow), "--json-out", str(receipt_path)])
    assert rc == 1
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert receipt["schema_version"] == "ayentra-universal-receipt-v1"
    assert receipt["status"] == "VIOLATION_VERIFIED"

    # 3-stage Node.js sandbox patch verification passes completely
    repair = synthesize_polyglot_patch(escrow, seed=42, max_examples=60)
    assert repair.sandbox_verified is True
    assert repair.status_label == "VERIFIED CANDIDATE FIX"
    assert repair.verification_details["gate_1_syntax"] is True
    assert repair.verification_details["gate_2_dynamic_invariants"] is True
    assert repair.verification_details["gate_3_static_rescan"] is True

    # Webhook duplicate/concurrent race + idempotency repair passes 3-gate Node sandbox too!
    webhook = Path(r"C:\Users\Somay\Desktop\idea1\examples\polyglot\webhook_idempotency.ts")
    w_res = run_js_ts_dynamic_verification(webhook, seed=42, max_examples=60)
    assert w_res.status == VerificationStatus.VIOLATION_VERIFIED
    w_repair = synthesize_polyglot_patch(webhook, seed=42, max_examples=60)
    assert w_repair.sandbox_verified is True, w_repair.verification_details


@pytest.mark.skipif(not NODE_OK, reason="Node.js runtime not installed")
def test_node_clean_serialized_control_has_zero_false_positives(tmp_path: Path) -> None:
    safe_ts = tmp_path / "safe_escrow.ts"
    safe_ts.write_text(
        "// ayentra:invariant(this.available >= 0 && this.escrow >= 0)\n"
        "export class SafeEscrow {\n"
        "  private _lock: Promise<void> = Promise.resolve();\n"
        "  available = 1000;\n"
        "  escrow = 0;\n"
        "  async holdFunds(amount: number): Promise<void> {\n"
        "    const prev = this._lock;\n"
        "    let release = () => {};\n"
        "    this._lock = new Promise<void>((r) => { release = r; });\n"
        "    await prev;\n"
        "    try {\n"
        "      if (Number.isFinite(amount) && amount > 0 && this.available >= amount) {\n"
        "        await Promise.resolve();\n"
        "        this.available -= amount;\n"
        "        this.escrow += amount;\n"
        "      }\n"
        "    } finally {\n"
        "      release();\n"
        "    }\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    res = run_js_ts_dynamic_verification(safe_ts, seed=42, max_examples=60)
    assert res.status == VerificationStatus.NO_VIOLATION_FOUND
    assert res.counterexamples == []
    assert res.findings == []


@pytest.mark.skipif(not NODE_OK, reason="Node.js runtime not installed")
def test_node_detects_class_arrow_async_race(tmp_path: Path) -> None:
    arrow_ts = tmp_path / "arrow_class_race.ts"
    arrow_ts.write_text(
        "// ayentra:invariant(this.available >= 0 && this.escrow >= 0)\n"
        "export class ArrowEscrow {\n"
        "  available: number = 100;\n"
        "  escrow: number = 0;\n"
        "  release = async (amount: number): Promise<boolean> => {\n"
        "    if (this.available < amount) return false;\n"
        "    await Promise.resolve();\n"
        "    this.available -= amount;\n"
        "    this.escrow += amount;\n"
        "    return true;\n"
        "  };\n"
        "}\n",
        encoding="utf-8",
    )
    res = run_js_ts_dynamic_verification(arrow_ts, seed=42, max_examples=60)
    assert res.status == VerificationStatus.VIOLATION_VERIFIED
    assert res.schedules_explored >= 1
    assert any("release" in ce.method_or_fn for ce in res.counterexamples)
