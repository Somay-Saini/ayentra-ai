from __future__ import annotations

import textwrap
from pathlib import Path

from ayentra.polyglot import scan_polyglot_file, scan_polyglot_path
from ayentra.sarif import polyglot_to_sarif


def test_go_static_preview_adapter_detects_contracts_and_risks(tmp_path: Path) -> None:
    go_file = tmp_path / "ledger.go"
    go_file.write_text(
        textwrap.dedent(
            """
            package ledger

            import "sync"

            // ayentra:concurrency
            // ayentra:invariant(l.balance >= 0)
            type Ledger struct {
                mu sync.Mutex
                balance float64
            }

            func (l *Ledger) Transfer(amount float64, parts int) float64 {
                l.mu.Lock()
                go func() { l.balance -= amount }()
                return amount / parts
            }
            """
        ),
        encoding="utf-8",
    )
    res = scan_polyglot_file(go_file)
    assert res.adapter == "Go Static Preview"
    assert len(res.contracts) == 1
    assert res.contracts[0].check_concurrency is True
    rule_ids = {f.rule_id for f in res.findings}
    assert "AYENTRA-GO-001" in rule_ids
    assert "AYENTRA-GO-003" in rule_ids
    assert "AYENTRA-GO-004" in rule_ids


def test_ts_static_preview_adapter_detects_toctou_and_mass_assign(tmp_path: Path) -> None:
    ts_file = tmp_path / "wallet.ts"
    ts_file.write_text(
        textwrap.dedent(
            """
            // ayentra:invariant(this.balance >= 0)
            export class Wallet {
              balance = 100;

              async debit(raw: string, payload: Record<string, unknown>) {
                const amount = parseFloat(raw);
                if (this.balance >= amount) {
                  await fetch("/audit");
                  this.balance -= amount;
                }
                const meta = JSON.parse(raw);
                Object.assign(this, payload);
                return meta;
              }
            }
            """
        ),
        encoding="utf-8",
    )
    res = scan_polyglot_file(ts_file)
    assert res.adapter == "TypeScript Static Preview"
    assert len(res.contracts) == 1
    rule_ids = {f.rule_id for f in res.findings}
    assert {"AYENTRA-TS-001", "AYENTRA-TS-002", "AYENTRA-TS-003", "AYENTRA-TS-004"}.issubset(rule_ids)


def test_polyglot_directory_scan_skips_node_modules_and_builds_sarif(tmp_path: Path) -> None:
    nm = tmp_path / "node_modules" / "pkg"
    nm.mkdir(parents=True)
    (nm / "ignored.ts").write_text("const x = JSON.parse('{}');\n", encoding="utf-8")
    app = tmp_path / "service.ts"
    app.write_text("export function f(s: string) { return JSON.parse(s); }\n", encoding="utf-8")

    results = scan_polyglot_path(tmp_path)
    assert len(results) == 1
    assert Path(results[0].filepath).name == "service.ts"

    sarif = polyglot_to_sarif(results, root_dir=tmp_path)
    assert sarif["version"] == "2.1.0"
    assert len(sarif["runs"][0]["results"]) == 1
    assert sarif["runs"][0]["results"][0]["ruleId"] == "AYENTRA-TS-004"


def test_cli_scan_and_suggest_invariants_polyglot(tmp_path: Path) -> None:
    from ayentra.cli import main
    import json

    (tmp_path / "worker.go").write_text(
        "package worker\nfunc Run() { go func() {}() }\n",
        encoding="utf-8",
    )
    (tmp_path / "api.ts").write_text(
        "export function parse(s: string) { return JSON.parse(s); }\n",
        encoding="utf-8",
    )
    scan_json = tmp_path / "scan.json"
    scan_sarif = tmp_path / "scan.sarif"
    assert main(["scan", str(tmp_path), "--json-out", str(scan_json), "--sarif", str(scan_sarif)]) == 0
    report = json.loads(scan_json.read_text(encoding="utf-8"))
    assert len(report["files"]) == 2
    sarif_doc = json.loads(scan_sarif.read_text(encoding="utf-8"))
    assert len(sarif_doc["runs"][0]["results"]) >= 2

    sug_json = tmp_path / "sug.json"
    assert main(["suggest-invariants", str(tmp_path / "api.ts"), "--json-out", str(sug_json)]) == 0
    assert json.loads(sug_json.read_text(encoding="utf-8"))["suggestions"]
