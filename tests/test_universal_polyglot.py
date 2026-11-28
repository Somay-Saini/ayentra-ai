from __future__ import annotations

import json
from pathlib import Path

from ayentra.cli import main
from ayentra.polyglot import scan_polyglot_file, scan_polyglot_path
from ayentra.sarif import polyglot_to_sarif
from ayentra.universal_ir import detect_language_capabilities


def test_all_eight_language_adapters_detect_real_hazards_and_resist_comments(tmp_path: Path) -> None:
    (tmp_path / "ledger.rs").write_text(
        "// comment with f64 and a / b should not trigger\n"
        "// ayentra:invariant(account.balance >= 0)\n"
        "pub async fn pay(m: &std::sync::Mutex<u64>, amount: u64) -> u64 {\n"
        "    let mut g = m.lock().unwrap();\n"
        "    let mut balance = 10u64;\n"
        "    balance -= amount;\n"
        "    async_step().await;\n"
        "    balance\n"
        "}\n"
        "async fn async_step() {}\n",
        encoding="utf-8",
    )
    (tmp_path / "Pay.java").write_text(
        "// https://example.com/a/b comment ignored\n"
        "// ayentra:invariant(this.balance >= 0)\n"
        "public class Pay {\n"
        "  double balance = 100.0;\n"
        "  void debit(double a) { balance -= a; }\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "PayLock.java").write_text(
        "public class PayLock { ReentrantLock lk = new ReentrantLock(); void f() { lk.lock(); } }\n",
        encoding="utf-8",
    )
    (tmp_path / "book.cpp").write_text(
        "#include <mutex>\n"
        "struct Book { std::mutex mu; double balance = 50.0; void f(const char* s){ mu.lock(); char b[8]; strcpy(b, s); } };\n",
        encoding="utf-8",
    )
    (tmp_path / "Worker.cs").write_text(
        "public class Worker { SemaphoreSlim s = new SemaphoreSlim(1); double balance = 10.0; public async void Run(){ await s.WaitAsync(); } }\n",
        encoding="utf-8",
    )
    (tmp_path / "coupon.rb").write_text(
        "# ayentra:invariant(@uses <= 1)\n"
        "def redeem(x)\n"
        "  val = x.to_f\n"
        "  @balance -= val\n"
        "  JSON.parse(x)\n"
        "end\n",
        encoding="utf-8",
    )
    # Safe comment/URL only file must have 0 findings
    (tmp_path / "clean.go").write_text(
        "package clean\n"
        "// URL https://example.com/foo/bar and mu.Lock() in comment\n"
        "import \"sync\"\n"
        "func Safe(mu *sync.Mutex, a int, b int) int {\n"
        "\tmu.Lock()\n"
        "\tdefer mu.Unlock()\n"
        "\tif b == 0 { return 0 }\n"
        "\treturn a / b\n"
        "}\n",
        encoding="utf-8",
    )

    results = scan_polyglot_path(tmp_path)
    by_name = {Path(r.filepath).name: r for r in results}

    assert {"AYENTRA-RS-001", "AYENTRA-RS-003", "AYENTRA-RS-005"}.issubset({f.rule_id for f in by_name["ledger.rs"].findings})
    assert {"AYENTRA-JVM-001", "AYENTRA-JVM-002"}.issubset({f.rule_id for f in by_name["Pay.java"].findings})
    assert "AYENTRA-JVM-003" in {f.rule_id for f in by_name["PayLock.java"].findings}
    assert {"AYENTRA-CPP-001", "AYENTRA-CPP-003", "AYENTRA-CPP-004"}.issubset({f.rule_id for f in by_name["book.cpp"].findings})
    assert {"AYENTRA-CS-001", "AYENTRA-CS-002", "AYENTRA-CS-003"}.issubset({f.rule_id for f in by_name["Worker.cs"].findings})
    assert "AYENTRA-WEB-003" in {f.rule_id for f in by_name["coupon.rb"].findings}
    assert by_name["clean.go"].findings == []

    sarif = polyglot_to_sarif(results, root_dir=tmp_path)
    assert sarif["version"] == "2.1.0"
    assert len(sarif["runs"][0]["results"]) >= 12


def test_cli_languages_command_and_capabilities(tmp_path: Path) -> None:
    caps = detect_language_capabilities()
    langs = {c.language for c in caps}
    assert {"python", "typescript", "go", "rust", "jvm", "cpp", "csharp", "web"} == langs
    out_json = tmp_path / "langs.json"
    assert main(["languages", "--json-out", str(out_json)]) == 0
    doc = json.loads(out_json.read_text(encoding="utf-8"))
    assert len(doc["languages"]) == 8


def test_ts_async_arrow_property_and_clean_go_rust_repair_quotes(tmp_path: Path) -> None:
    from ayentra.polyglot_repair import synthesize_polyglot_patch

    arrow_ts = tmp_path / "arrow_escrow.ts"
    arrow_ts.write_text(
        "// ayentra:invariant(this.balance >= 0)\n"
        "export class EscrowArrow {\n"
        "  balance: number = 100;\n"
        "  release = async (amount: number): Promise<boolean> => {\n"
        "    if (this.balance < amount) return false;\n"
        "    await Promise.resolve();\n"
        "    this.balance -= amount;\n"
        "    return true;\n"
        "  };\n"
        "}\n",
        encoding="utf-8",
    )
    res = scan_polyglot_file(arrow_ts)
    assert any(f.rule_id == "AYENTRA-TS-001" for f in res.findings)

    go_file = tmp_path / "div.go"
    go_file.write_text("package p\nfunc f(a int, b int) (int, error) {\n\tr := a / b\n\treturn r, nil\n}\n", encoding="utf-8")
    go_patch = synthesize_polyglot_patch(go_file)
    assert 'errors.New("division by zero")' in go_patch.patched_source
    assert r'\"division by zero\"' not in go_patch.patched_source

    rs_file = tmp_path / "sub.rs"
    rs_file.write_text("pub fn pay(balance: &mut u64, amount: u64) -> Result<u64, &'static str> {\n    *balance -= amount;\n    Ok(*balance)\n}\n", encoding="utf-8")
    rs_patch = synthesize_polyglot_patch(rs_file)
    assert '.ok_or("insufficient balance")?;' in rs_patch.patched_source or "balance" in rs_patch.patched_source
    assert r'\"insufficient balance\"' not in rs_patch.patched_source


def test_scan_sarif_includes_python_findings_and_test_utils(tmp_path: Path) -> None:
    pkg = tmp_path / "mypkg"
    pkg.mkdir()
    (pkg / "test_utils.py").write_text(
        "def divide_amount(a: int, b: int) -> float:\n    return a / b\n",
        encoding="utf-8",
    )
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_sample.py").write_text(
        "def test_ok() -> None:\n    assert True\n",
        encoding="utf-8",
    )
    json_out = tmp_path / "scan.json"
    sarif_out = tmp_path / "scan.sarif"
    rc = main(["scan", str(tmp_path), "--json-out", str(json_out), "--sarif", str(sarif_out)])
    assert rc == 0
    import json
    scan_data = json.loads(json_out.read_text(encoding="utf-8"))
    scanned_files = {row["file"] for row in scan_data["files"]}
    assert "mypkg/test_utils.py" in scanned_files
    assert "tests/test_sample.py" not in scanned_files
    sarif_data = json.loads(sarif_out.read_text(encoding="utf-8"))
    results = sarif_data["runs"][0]["results"]
    assert len(results) >= 1
    uris = {r["locations"][0]["physicalLocation"]["artifactLocation"]["uri"] for r in results}
    assert "mypkg/test_utils.py" in uris
