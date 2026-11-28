// ============================================================================
// Ayentra Interactive Playground, Benchmark Explorer & Portal Engine
// Strict CSP Compliant (Zero inline eval / Zero inline event attributes)
// ============================================================================

const SCENARIOS = {
  double_spend_ts: {
    id: "double_spend_ts",
    language: "typescript",
    title: "Async Escrow Double Spend",
    file: "examples/polyglot/escrow_service.ts",
    tag: "TypeScript + Node.js Dynamic",
    whyMissed: "Why normal tests miss it: Sequential unit calls finish before another request arrives, leaving available = 400. When two concurrent withdrawals interleave across await, both pass the guard.",
    verdict: "VIOLATION_VERIFIED",
    engine: "Node.js Dynamic + Promise.all Race Explorer",
    cases: 13,
    schedules: 2,
    timeMs: 267.9,
    counterexample: "EscrowService.holdFunds('600') || EscrowService.holdFunds('600')",
    trace: "Worker 1 reads available=1000, pauses at await Promise.resolve().\nWorker 2 reads available=1000, pauses at await.\nBoth resume -> available becomes -200, escrow becomes 1200.\nInvariant (this.escrow >= 0 && this.available >= 0) FAILED.",
    sandboxVerified: true,
    sandboxLabel: "3-Gate Node.js Sandbox: PASS",
    plainBug: "Async TOCTOU race in EscrowService.holdFunds allows concurrent calls to bypass available balance guard across await.",
    businessRisk: "Critical risk: Negative escrow overdraft and double-spending under parallel API requests.",
    mergeCmd: "ayentra apply-patch examples/polyglot/escrow_service.ts --yes",
    verifiedDiff: `--- a/escrow_service.ts
+++ b/escrow_service.ts
@@ -1,14 +1,26 @@
 export class EscrowService {
+  private _lock: Promise<void> = Promise.resolve();
   private available = 1000;
   private escrow = 0;
 
   async holdFunds(rawAmount: string): Promise<void> {
-    const amount = parseFloat(rawAmount);
-    if (this.available >= amount) {
-      await Promise.resolve();
-      this.available -= amount;
-      this.escrow += amount;
-    }
+    const prev = this._lock;
+    let release = () => {};
+    this._lock = new Promise<void>((r) => { release = r; });
+    await prev;
+    try {
+      const amount = parseFloat(rawAmount);
+      if (!Number.isFinite(amount) || amount <= 0) {
+        throw new RangeError("amount must be finite positive");
+      }
+      if (this.available >= amount) {
+        await Promise.resolve();
+        this.available -= amount;
+        this.escrow += amount;
+      }
+    } finally {
+      release();
+    }
   }
 }`,
    code: `<span class="cmt">// ayentra:invariant(this.escrow >= 0 && this.available >= 0)</span>
<span class="kw">export class</span> <span class="fn">EscrowService</span> {
  <span class="kw">private</span> available = <span class="num">1000</span>;
  <span class="kw">private</span> escrow = <span class="num">0</span>;

  <span class="kw">async</span> <span class="fn">holdFunds</span>(rawAmount: <span class="kw">string</span>, req: { body: Record&lt;<span class="kw">string</span>, unknown&gt; }) {
    <span class="kw">const</span> amount = parseFloat(rawAmount);
    <span class="kw">if</span> (<span class="kw">this</span>.available >= amount) {
      <span class="kw">await</span> Promise.resolve(); <span class="cmt">// Suspends microtask: Worker B enters</span>
      <span class="kw">this</span>.available -= amount;
      <span class="kw">this</span>.escrow += amount;
    }
    <span class="kw">const</span> audit = JSON.parse(rawAmount);
    Object.assign(<span class="kw">this</span>, req.body);
  }
}`
  },

  inventory_py: {
    id: "inventory_py",
    language: "python",
    title: "Inventory Over-Allocation",
    file: "examples/inventory_ledger.py",
    tag: "Python Hypothesis + Pytest",
    whyMissed: "Why normal tests miss it: Hand-written tests pass units=10 or 200. Negative values (-1) pass `units <= self.available`, subtract negative units, and inflate stock.",
    verdict: "VIOLATION_VERIFIED",
    engine: "Property Shrinking via Hypothesis",
    cases: 120,
    schedules: 0,
    timeMs: 123.6,
    counterexample: "InventoryLedger(initial_total=100).reserve(units=-1)",
    trace: "Initial: available=100, reserved=0\nCall: reserve(units=-1)\nMath: available = 100 - (-1) = 101, reserved = -1\nInvariant (self.reserved >= 0) FAILED.",
    sandboxVerified: true,
    sandboxLabel: "3-Gate Pytest Sandbox: PASS",
    plainBug: "Method InventoryLedger.reserve accepted negative units=-1, violating non-negative reserved conservation.",
    businessRisk: "Critical risk: Phantom inventory inflation and negative reserve drift.",
    mergeCmd: "ayentra apply-patch examples/inventory_ledger.py --yes",
    verifiedDiff: `--- a/examples/inventory_ledger.py
+++ b/examples/inventory_ledger.py
@@ -12,4 +12,8 @@
     def reserve(self, units: int) -> None:
+        if units <= 0:
+            raise ValueError("units must be positive")
+        if units > self.available:
+            raise ValueError("Insufficient available stock")
         self.available -= units
         self.reserved += units`,
    code: `<span class="kw">from</span> ayentra.contracts <span class="kw">import</span> domain, invariant

<span class="dec">@invariant</span>(<span class="str">"self.available >= 0 and self.reserved >= 0"</span>)
<span class="kw">class</span> <span class="fn">InventoryLedger</span>:
    <span class="kw">def</span> <span class="fn">__init__</span>(self, initial_total: <span class="kw">int</span> = <span class="num">100</span>):
        self.initial_total = initial_total
        self.available = initial_total
        self.reserved = <span class="num">0</span>

    <span class="dec">@domain</span>(units=(<span class="num">-50</span>, <span class="num">200</span>))
    <span class="kw">def</span> <span class="fn">reserve</span>(self, units: <span class="kw">int</span>) -> <span class="kw">None</span>:
        <span class="kw">if</span> units <= self.available:
            self.available -= units
            self.reserved += units`
  },

  wallet_go: {
    id: "wallet_go",
    language: "go",
    title: "Goroutine Wallet Race",
    file: "examples/polyglot/wallet_race.go",
    tag: "Go Static Preview",
    whyMissed: "Why normal tests miss it: Single-threaded `go test` passes unless run under heavy `-race` contention; spawning an unguarded goroutine over float64 balance silently races.",
    verdict: "STATIC_RISK_DETECTED",
    engine: "Go Static Concurrency & Precision Adapter",
    cases: 1,
    schedules: 0,
    timeMs: 14.2,
    counterexample: "AYENTRA-GO-002 / AYENTRA-GO-003 at WithdrawAsync (line 13)",
    trace: "Go static adapter detected:\n[AYENTRA-GO-002] Goroutine launched mutating w.balance without sync.Mutex.\n[AYENTRA-GO-003] float64 used for currency balance.\n[AYENTRA-GO-004] Division by count without zero guard.",
    sandboxVerified: false,
    sandboxLabel: "Static Diff Synthesized (Run go test -race in CI)",
    plainBug: "Go goroutine mutates shared float64 wallet balance without sync.Mutex or division guard.",
    businessRisk: "High risk: Data race panic and floating-point rounding drift in ledger transfers.",
    mergeCmd: "ayentra apply-patch examples/polyglot/wallet_race.go",
    verifiedDiff: `--- a/wallet_race.go
+++ b/wallet_race.go
@@ -11,8 +11,13 @@
 func (w *Wallet) WithdrawAsync(amount float64, count int) error {
+	if count == 0 {
+		return errors.New("division by zero")
+	}
 	if w.balance >= amount {
-		go func() {
+		w.mu.Lock()
+		defer w.mu.Unlock()
+		w.balance -= amount
-		}()
 	}`,
    code: `<span class="kw">package</span> polyglot

<span class="cmt">// ayentra:concurrency</span>
<span class="cmt">// ayentra:invariant(w.balance >= 0)</span>
<span class="kw">type</span> <span class="fn">Wallet</span> <span class="kw">struct</span> {
    balance <span class="kw">float64</span>
}

<span class="kw">func</span> (w *Wallet) <span class="fn">WithdrawAsync</span>(amount <span class="kw">float64</span>, count <span class="kw">int</span>) <span class="kw">error</span> {
    <span class="kw">if</span> w.balance >= amount {
        <span class="kw">go func</span>() {
            w.balance -= amount <span class="cmt">// Unsynchronized write race</span>
        }()
    }
    rate := amount / float64(count)
    <span class="kw">return nil</span>
}`
  },

  lock_rust: {
    id: "lock_rust",
    language: "rust",
    title: "Mutex Held Across Await",
    file: "examples/polyglot/ledger_race.rs",
    tag: "Rust Structural Adapter",
    whyMissed: "Why normal tests miss it: Synchronous tests complete sequentially without polling another future, masking the fact that MutexGuard remains locked across .await.",
    verdict: "STATIC_RISK_DETECTED",
    engine: "Rust Structural Adapter (Async Lock & Underflow)",
    cases: 1,
    schedules: 0,
    timeMs: 11.4,
    counterexample: "AYENTRA-RS-001 at debit_async (.await while guard held)",
    trace: "Rust structural adapter detected:\n[AYENTRA-RS-001] Synchronous lock guard acquired at L10 held across .await at L14.\n[AYENTRA-RS-003] .unwrap() on lock result risks lock poisoning panic.\n[AYENTRA-RS-005] Unchecked balance -= amount subtraction.",
    sandboxVerified: false,
    sandboxLabel: "Static Diff Synthesized (Verify with cargo test)",
    plainBug: "Synchronous std::sync::MutexGuard held across .await stalls async runtime workers and risks integer underflow.",
    businessRisk: "High risk: Async executor deadlock under concurrent load and lock poisoning.",
    mergeCmd: "ayentra apply-patch examples/polyglot/ledger_race.rs",
    verifiedDiff: `--- a/ledger_race.rs
+++ b/ledger_race.rs
@@ -9,7 +9,8 @@
 pub async fn debit_async(state: Arc<Mutex<Account>>, amount: u64) -> Result<u64, &'static str> {
-    let mut guard = state.lock().unwrap();
-    guard.balance -= amount;
+    let remaining = {
+        let mut guard = state.lock().map_err(|_| "lock poisoned")?;
+        guard.balance = guard.balance.checked_sub(amount).ok_or("insufficient balance")?;
+        guard.balance
+    };
     tokio_yield_sim().await;
-    Ok(guard.balance)
+    Ok(remaining)
 }`,
    code: `<span class="cmt">// ayentra:concurrency</span>
<span class="cmt">// ayentra:invariant(account.balance >= 0)</span>
<span class="kw">use</span> std::sync::{Arc, Mutex};

<span class="kw">pub async fn</span> <span class="fn">debit_async</span>(state: Arc&lt;Mutex&lt;Account&gt;&gt;, amount: u64, div: u64) -> Result&lt;u64, &amp;<span class="str">'static str</span>&gt; {
    <span class="kw">let mut</span> guard = state.lock().unwrap();
    <span class="kw">let</span> ratio = amount / div;
    guard.balance -= amount;
    tokio_yield_sim().<span class="kw">await</span>; <span class="cmt">// Guard still locked across await</span>
    Ok(guard.balance + ratio)
}`
  },

  webhook_ts: {
    id: "webhook_ts",
    language: "typescript",
    title: "Duplicate Webhook Delivery",
    file: "examples/polyglot/webhook_idempotency.ts",
    tag: "TypeScript + Node.js Dynamic",
    whyMissed: "Why normal tests miss it: Payment sandbox tests deliver one event once. Retry storms deliver the same eventId concurrently, doubling balance updates.",
    verdict: "VIOLATION_VERIFIED",
    engine: "Node.js Repeated-Call & Promise.all Explorer",
    cases: 46,
    schedules: 2,
    timeMs: 315.4,
    counterexample: "handleWebhook('evt_dup_replay') x 2 -> balance=120 (> 100)",
    trace: "Call 1: handleWebhook('evt_dup_replay') -> balance=60\nCall 2 (duplicate retry): handleWebhook('evt_dup_replay') -> balance=120\nInvariant (this.balance <= 100) FAILED.",
    sandboxVerified: true,
    sandboxLabel: "3-Gate Node.js Sandbox: PASS",
    plainBug: "Webhook handler credits balance twice when the same eventId is retried concurrently or sequentially.",
    businessRisk: "Critical risk: Duplicate financial credits on payment webhook retries.",
    mergeCmd: "ayentra apply-patch examples/polyglot/webhook_idempotency.ts --yes",
    verifiedDiff: `--- a/webhook_idempotency.ts
+++ b/webhook_idempotency.ts
@@ -1,12 +1,22 @@
 export class WebhookBillingProcessor {
+  private _lock: Promise<void> = Promise.resolve();
+  private processedEventsSet = new Set<string>();
   public balance = 0;
   public processedEvents = 0;
 
   async handleWebhook(eventId: string): Promise<void> {
+    const prev = this._lock;
+    let release = () => {};
+    this._lock = new Promise<void>((r) => { release = r; });
+    await prev;
+    try {
+      if (this.processedEventsSet.has(eventId)) return;
+      this.processedEventsSet.add(eventId);
       const bonus = 60;
       await Promise.resolve();
       this.balance += bonus;
       this.processedEvents += 1;
+    } finally { release(); }
   }
 }`,
    code: `<span class="cmt">// ayentra:invariant(this.balance <= 100 && this.processedEvents >= 0)</span>
<span class="kw">export class</span> <span class="fn">WebhookBillingProcessor</span> {
  <span class="kw">public</span> balance = <span class="num">0</span>;
  <span class="kw">public</span> processedEvents = <span class="num">0</span>;

  <span class="kw">async</span> <span class="fn">handleWebhook</span>(eventId: <span class="kw">string</span>): Promise&lt;<span class="kw">void</span>&gt; {
    <span class="kw">const</span> bonus = <span class="num">60</span>;
    <span class="kw">const</span> prev = <span class="kw">this</span>.balance;
    <span class="kw">await</span> Promise.resolve();
    <span class="kw">this</span>.balance = prev + bonus; <span class="cmt">// No eventId dedup check</span>
    <span class="kw">this</span>.processedEvents += <span class="num">1</span>;
  }
}`
  }
};

const QUICKSTART_TABS = {
  cli: {
    title: "3-Step Local Setup (Python, TS/JS, Go, Rust, JVM, C++, C#, Ruby)",
    raw: "pip install ayentra && ayentra scan src/ && ayentra check examples/polyglot/escrow_service.ts",
    html: `<span class="syn-comment"># 1. Install offline core and inspect local toolchains</span>
$ pip install ayentra &amp;&amp; ayentra languages

<span class="syn-comment"># 2. Scan multi-language repository and discover candidate invariants</span>
$ ayentra scan src/ --sarif ayentra.sarif

<span class="syn-comment"># 3. Execute dynamic concurrency verification (Python &amp; TypeScript/Node.js)</span>
$ ayentra check examples/polyglot/escrow_service.ts
<span class="syn-str"># Status: VIOLATION_VERIFIED | Worker 1 &amp; 2 holdFunds("600") -&gt; available: -200</span>
<span class="syn-comment"># GitHub Action: Somay-Saini/ayentra-ai@main</span>`
  },
  workflow: {
    title: ".github/workflows/ayentra.yml",
    raw: `name: Ayentra Verification Gate
on:
  pull_request:
    branches: [main]
jobs:
  verify:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: Somay-Saini/ayentra-ai@main
        with:
          target: src/
          sarif-out: ayentra.sarif`,
    html: `<span class="syn-key">name</span>: <span class="syn-str">Ayentra Verification Gate</span>
<span class="syn-key">on</span>:
  <span class="syn-key">pull_request</span>:
    <span class="syn-key">branches</span>: [<span class="syn-str">main</span>]

<span class="syn-key">jobs</span>:
  <span class="syn-key">verify</span>:
    <span class="syn-key">runs-on</span>: <span class="syn-str">ubuntu-latest</span>
    <span class="syn-key">steps</span>:
      - <span class="syn-key">uses</span>: <span class="syn-str">actions/checkout@v4</span>
      - <span class="syn-key">uses</span>: <span class="syn-str">Somay-Saini/ayentra-ai@main</span>
        <span class="syn-key">with</span>:
          <span class="syn-key">target</span>: <span class="syn-str">src/</span>
          <span class="syn-key">sarif-out</span>: <span class="syn-str">ayentra.sarif</span>`
  },
  toml: {
    title: "ayentra.toml (Universal Repo Configuration)",
    raw: `[tool.ayentra]
target = "src/"
seed = 42
max_examples = 120
baseline = "ayentra-baseline.json"
sarif_output = "ayentra.sarif"
check_concurrency = true`,
    html: `<span class="syn-sec">[tool.ayentra]</span>
<span class="syn-key">target</span> = <span class="syn-str">"src/"</span>
<span class="syn-key">seed</span> = <span class="syn-num">42</span>
<span class="syn-key">max_examples</span> = <span class="syn-num">120</span>
<span class="syn-key">baseline</span> = <span class="syn-str">"ayentra-baseline.json"</span>
<span class="syn-key">sarif_output</span> = <span class="syn-str">"ayentra.sarif"</span>
<span class="syn-key">check_concurrency</span> = <span class="syn-bool">true</span>`
  },
  polyglot: {
    title: "Terminal: ayentra scan examples/polyglot",
    raw: "ayentra scan examples/polyglot --sarif polyglot.sarif",
    html: `<span class="syn-comment"># Scan Go, TypeScript, Rust, Java, C++, C#, Ruby in one pass</span>
$ ayentra scan examples/polyglot --sarif polyglot.sarif
<span class="syn-str">escrow_service.ts      | TypeScript Static Preview   | 1 contract | 4 findings</span>
<span class="syn-str">wallet_race.go         | Go Static Preview           | 1 contract | 5 findings</span>
<span class="syn-str">ledger_race.rs         | Rust Structural Adapter     | 1 contract | 3 findings</span>
<span class="syn-str">PaymentService.java    | JVM Structural Adapter      | 1 contract | 4 findings</span>
<span class="syn-str">order_book.cpp         | C/C++ Structural Adapter    | 1 contract | 5 findings</span>`
  }
};

const SBOM_TABS = {
  airgapped: {
    title: "requirements-security.txt (Zero-Trust Hash Pinning)",
    raw: `ayentra --hash=sha256:<release-wheel-sha256> --hash=sha256:<release-sdist-sha256>\npip install --require-hashes -r requirements-security.txt`,
    html: `<span class="syn-comment"># requirements-security.txt - Cryptographically Pinned Offline Installation</span>
ayentra \
  --hash=sha256:&lt;release-wheel-sha256&gt; \
  --hash=sha256:&lt;release-sdist-sha256&gt;

$ pip install --require-hashes -r requirements-security.txt
<span class="syn-str"># Zero telemetry | Standard CycloneDX inventory | Somay-Saini/ayentra-ai</span>`
  },
  cyclonedx: {
    title: "cyclonedx-bom-1.5.json (Standard Inventory)",
    raw: `{"bomFormat":"CycloneDX","specVersion":"1.5","component":{"name":"ayentra","licenses":[{"license":{"id":"MIT"}}]}}`,
    html: `{
  <span class="syn-key">"$schema"</span>: <span class="syn-str">"http://cyclonedx.org/schema/bom-1.5.json"</span>,
  <span class="syn-key">"bomFormat"</span>: <span class="syn-str">"CycloneDX"</span>,
  <span class="syn-key">"specVersion"</span>: <span class="syn-str">"1.5"</span>,
  <span class="syn-key">"metadata"</span>: { <span class="syn-key">"component"</span>: { <span class="syn-key">"name"</span>: <span class="syn-str">"ayentra"</span>, <span class="syn-key">"license"</span>: <span class="syn-str">"MIT"</span> } },
  <span class="syn-key">"components"</span>: [ <span class="syn-str">"hypothesis"</span>, <span class="syn-str">"pytest"</span>, <span class="syn-str">"rich"</span>, <span class="syn-str">"sortedcontainers"</span> ]
}`
  },
  deps: {
    title: "Runtime Dependencies & Air-Gapped Execution Guarantees",
    raw: "hypothesis>=6.0.0 | pytest>=7.0.0 | rich>=13.0.0 | Optional Node.js 22+ for TS/JS runtime",
    html: `<span class="syn-str">Core Runtime: Pure Python (py3-none-any), 3 dependencies (hypothesis, pytest, rich)</span>
<span class="syn-str">Polyglot Dynamic Add-on: Uses local Node.js runtime with stubbed fetch() (offline)</span>
<span class="syn-str">Isolation: Zero outbound network calls in CLI check/scan/benchmark modes</span>`
  }
};

const BENCHMARK_SCOPES = {
  corpus30: `
    <div class="cards-grid-four">
      <div class="card-panel"><div class="metric-label">Total Corpus</div><div class="metric-value">30 Cases</div><div class="metric-sub">Across 8 language stacks</div></div>
      <div class="card-panel"><div class="metric-label" style="color: var(--accent-green);">Buggy Cases Caught</div><div class="metric-value" style="color: var(--accent-green);">23 / 23 (100%)</div><div class="metric-sub">Python, TS/JS, Go, Rust, JVM, C++, C#, Ruby</div></div>
      <div class="card-panel"><div class="metric-label" style="color: var(--accent-blue);">Clean Control FP Rate</div><div class="metric-value" style="color: var(--accent-blue);">0 / 5 (0.0%)</div><div class="metric-sub">Safe locked &amp; guarded controls pass</div></div>
      <div class="card-panel"><div class="metric-label">Honest Unsupported Scope</div><div class="metric-value">2 Controls</div><div class="metric-sub">Labeled UNSUPPORTED in 3,820 ms total</div></div>
    </div>
    <div class="data-table-card">
      <div class="data-table-header">
        <strong>Scope 1 Sample Breakdown (Reproduce locally via <code>ayentra benchmark</code>)</strong>
        <span class="status-pill pill-pass">Suite SHA-256: 5ad0a1bc5703...</span>
      </div>
      <div class="table-scroll">
        <table class="data-table" aria-label="Scope 1 30-case multi-language benchmark summary">
          <thead><tr><th>ID</th><th>Stack</th><th>Scenario</th><th>Confidence Verdict</th><th class="center-col">Outcome</th><th class="num-col">Time</th></tr></thead>
          <tbody>
            <tr><td><code>PY-01</code></td><td>Python</td><td>Scheduler TOCTOU race</td><td><code>VIOLATION_VERIFIED</code></td><td class="center-col"><span class="pass-badge">CAUGHT</span></td><td class="num-col">488.5 ms</td></tr>
            <tr><td><code>PY-07</code></td><td>Python</td><td>Locked wallet clean control</td><td><code>NO_VIOLATION_FOUND</code></td><td class="center-col"><span class="status-pill pill-info">PASS_CLEAN</span></td><td class="num-col">775.8 ms</td></tr>
            <tr><td><code>PY-08</code></td><td>Python</td><td>External C-FFI socket control</td><td><code>UNSUPPORTED</code></td><td class="center-col"><span class="status-pill pill-warn">UNSUPPORTED</span></td><td class="num-col">&lt; 1 ms</td></tr>
            <tr><td><code>TS-01</code></td><td>TypeScript</td><td>Async escrow double-spend across await</td><td><code>VIOLATION_VERIFIED</code></td><td class="center-col"><span class="pass-badge">CAUGHT</span></td><td class="num-col">286.3 ms</td></tr>
            <tr><td><code>TS-02</code></td><td>TypeScript</td><td>Duplicate webhook balance amplification</td><td><code>VIOLATION_VERIFIED</code></td><td class="center-col"><span class="pass-badge">CAUGHT</span></td><td class="num-col">268.2 ms</td></tr>
            <tr><td><code>TS-07</code></td><td>TypeScript</td><td>Promise-serialized safe escrow control</td><td><code>NO_VIOLATION_FOUND</code></td><td class="center-col"><span class="status-pill pill-info">PASS_CLEAN</span></td><td class="num-col">266.5 ms</td></tr>
            <tr><td><code>GO-01/03</code></td><td>Go</td><td>Missing defer Unlock &amp; WaitGroup race</td><td><code>STATIC_RISK_DETECTED</code></td><td class="center-col"><span class="pass-badge">CAUGHT</span></td><td class="num-col">5.7 ms</td></tr>
            <tr><td><code>RS-01/02</code></td><td>Rust</td><td>MutexGuard across .await &amp; sub underflow</td><td><code>STATIC_RISK_DETECTED</code></td><td class="center-col"><span class="pass-badge">CAUGHT</span></td><td class="num-col">6.2 ms</td></tr>
            <tr><td><code>JVM/CPP/CS/RB</code></td><td>4 Stacks</td><td>SQL concat, strcpy, async void, coupon race</td><td><code>STATIC_RISK_DETECTED</code></td><td class="center-col"><span class="pass-badge">CAUGHT</span></td><td class="num-col">18.7 ms</td></tr>
          </tbody>
        </table>
      </div>
    </div>`,

  dogfood7: `
    <div class="cards-grid-four">
      <div class="card-panel"><div class="metric-label">Architectures</div><div class="metric-value">7 Patterns</div><div class="metric-sub">Curated production scenarios</div></div>
      <div class="card-panel"><div class="metric-label">Inputs Explored</div><div class="metric-value">173 Cases</div><div class="metric-sub">Property &amp; concurrency bounds</div></div>
      <div class="card-panel"><div class="metric-label" style="color: var(--accent-danger);">Bugs Found</div><div class="metric-value" style="color: var(--accent-danger);">7 / 7</div><div class="metric-sub">Shrunk to minimal triggers</div></div>
      <div class="card-panel"><div class="metric-label" style="color: var(--accent-green);">Sandbox Patches</div><div class="metric-value" style="color: var(--accent-green);">7 Verified</div><div class="metric-sub">Zero test suite regressions</div></div>
    </div>
    <div class="data-table-card">
      <div class="data-table-header"><strong>Scope 2: 7 Curated Backend Architectures (<code>ayentra dogfood</code>)</strong><span class="status-pill pill-pass">ALL 7 VERIFIED</span></div>
      <div class="table-scroll">
        <table class="data-table" aria-label="7 dogfood backend patterns">
          <thead><tr><th>Pattern</th><th>Domain</th><th>Bug Prevented</th><th class="center-col">Status</th></tr></thead>
          <tbody>
            <tr><td><code>customer_pilot</code></td><td>Payment Ledger</td><td>Negative balance drift in escrow transfer</td><td class="center-col"><span class="pass-badge">VERIFIED</span></td></tr>
            <tr><td><code>redis_token_bucket</code></td><td>Rate Limiter</td><td>Token underflow allows unbounded burst requests</td><td class="center-col"><span class="pass-badge">VERIFIED</span></td></tr>
            <tr><td><code>scheduler_race</code></td><td>Thread Scheduler</td><td>TOCTOU race under parallel barrier contention</td><td class="center-col"><span class="pass-badge">VERIFIED</span></td></tr>
            <tr><td><code>inventory_ledger</code></td><td>Order Inventory</td><td>Negative unit allocation inflates available stock</td><td class="center-col"><span class="pass-badge">VERIFIED</span></td></tr>
            <tr><td><code>celery_task_queue</code></td><td>Worker Pipeline</td><td>Unacknowledged retries corrupt active count</td><td class="center-col"><span class="pass-badge">VERIFIED</span></td></tr>
            <tr><td><code>requests_connection_pool</code></td><td>HTTP Pool</td><td>Socket counter underflow on timeout release</td><td class="center-col"><span class="pass-badge">VERIFIED</span></td></tr>
            <tr><td><code>data_parser</code></td><td>Telemetry Stream</td><td>NaN and infinity values bypass numeric parser</td><td class="center-col"><span class="pass-badge">VERIFIED</span></td></tr>
          </tbody>
        </table>
      </div>
    </div>`,

  latency15: `
    <div class="cards-grid-four">
      <div class="card-panel"><div class="metric-label">Gate 1: Bug Replay</div><div class="metric-value">27.94 ms</div><div class="metric-sub">Re-runs failing counterexample</div></div>
      <div class="card-panel"><div class="metric-label">Gate 2: Edge Sweep</div><div class="metric-value">210.32 ms</div><div class="metric-sub">120+ generated cases checked</div></div>
      <div class="card-panel"><div class="metric-label">Gate 3: Full Pytest</div><div class="metric-value">2,302.62 ms</div><div class="metric-sub">Clean existing suite execution</div></div>
      <div class="card-panel"><div class="metric-label" style="color: var(--accent-green);">Average Total</div><div class="metric-value" style="color: var(--accent-green);">2,734.07 ms</div><div class="metric-sub">15 / 15 Python repair targets pass</div></div>
    </div>
    <div class="data-table-card">
      <div class="data-table-header"><strong>Scope 3: Sandbox Patch Verification Timing Breakdown (Python 3.14 Windows)</strong><span class="status-pill pill-info">8 Built-in AST Safety Guards</span></div>
      <div class="table-scroll">
        <table class="data-table" aria-label="Repair verification latency breakdown">
          <thead><tr><th>Target</th><th>Guard Category</th><th class="num-col">Replay</th><th class="num-col">Sweep</th><th class="num-col">Full Test</th><th class="num-col">Total</th></tr></thead>
          <tbody>
            <tr><td><code>customer_pilot.py</code></td><td>Conservation Law</td><td class="num-col">8.7 ms</td><td class="num-col">275.6 ms</td><td class="num-col">2,488.9 ms</td><td class="num-col"><strong>3,522.0 ms</strong></td></tr>
            <tr><td><code>scheduler_race.py</code></td><td>Thread Schedule Race</td><td class="num-col">211.3 ms</td><td class="num-col">1,124.1 ms</td><td class="num-col">2,492.7 ms</td><td class="num-col"><strong>4,355.2 ms</strong></td></tr>
            <tr><td><code>financial_split.py</code></td><td>Decimal Quantize Guard</td><td class="num-col">21.2 ms</td><td class="num-col">78.3 ms</td><td class="num-col">2,290.8 ms</td><td class="num-col"><strong>2,518.9 ms</strong></td></tr>
            <tr><td><code>mapping_reader.py</code></td><td>Dict Key Guard</td><td class="num-col">23.2 ms</td><td class="num-col">163.9 ms</td><td class="num-col">2,195.8 ms</td><td class="num-col"><strong>2,499.4 ms</strong></td></tr>
            <tr><td><code>session_token_validator.py</code></td><td>UUID Check</td><td class="num-col">20.5 ms</td><td class="num-col">107.4 ms</td><td class="num-col">2,253.5 ms</td><td class="num-col"><strong>2,462.9 ms</strong></td></tr>
          </tbody>
        </table>
      </div>
    </div>`
};

const MODAL_CONTENT = {
  privacy: {
    title: "Privacy Policy",
    body: `<h4>1. Offline-First Architecture</h4><p>Ayentra runs locally on developer workstations or inside your CI runner. Source files, ASTs, and bug counterexamples never leave your environment.</p><h4>2. Zero Telemetry</h4><p>No tracking beacons, analytics scripts, or telemetry pings exist in the CLI or this site.</p><h4>3. Inquiries</h4><p>Emails sent to <a href="mailto:ayentra.ai@gmail.com" style="color: var(--accent-terracotta); font-weight: 700;">ayentra.ai@gmail.com</a> are used only for direct correspondence and purged within 48 hours upon request.</p>`
  },
  terms: {
    title: "Terms of Service",
    body: `<h4>1. Open Core &amp; Paid CI</h4><p>Single-file local verification and polyglot static scans are free under open-source terms. Paid Team/Scale subscriptions govern shared multi-file CI gates and automated repair workflows.</p><h4>2. Non-Destructive Sandbox</h4><p>Suggested repairs execute inside temporary sandboxes first and never modify source files unless approved with explicit flags.</p>`
  },
  cookies: {
    title: "Cookie & Local Storage Notice",
    body: `<h4>Zero Tracking Cookies</h4><p>This site sets zero advertising or tracking cookies. Browser localStorage only remembers whether you dismissed the privacy banner.</p>`
  },
  pilot: {
    title: "Ayentra Plans & Founding Partners",
    body: `<h4>Flat Repo &amp; Run Pricing (Zero Seat Tax)</h4><p>Every tier covers all 8 language adapters with zero per-developer fees.</p><p><strong>Developer ($0):</strong> Unlimited single-file offline CLI checks and 8-language <code>ayentra scan</code>.</p><p><strong>Starter ($29/mo or $279/yr):</strong> 1,000 CI runs/mo, up to 12 repos, multi-file CI, and SARIF 2.1.0.</p><p><strong>Team ($149/mo or $1,429/yr):</strong> 6,000 CI runs/mo, up to 40 repos, concurrency scheduler, PR bot, and 14-day free trial.</p><p><strong>Scale ($499/mo or $4,790/yr):</strong> 24,000 CI runs/mo, unlimited repos, 3-gate sandbox repair, and Ed25519 receipts.</p><p><strong>Enterprise ($1,500 to $3,500/mo):</strong> Dedicated VPC runners via <a href="mailto:ayentra.ai@gmail.com" style="color: var(--accent-terracotta); font-weight: 700;">ayentra.ai@gmail.com</a>.</p>`
  },
  trial: {
    title: "Start Your 14-Day Free Team Trial (No Card)",
    body: `<h4>60-Second Self-Serve Setup</h4><p>Run up to 1,000 Team CI checks across 40 repos for 14 days with zero credit card required.</p><p style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;"><strong>1. Trial Key:</strong> <code>AYENTRA-TRIAL-TEAM-14D</code> <button type="button" class="btn-secondary btn-sm" data-copy="AYENTRA-TRIAL-TEAM-14D">Copy Key</button> <button type="button" class="btn-primary btn-sm" data-action="activate-trial-portal">Verify in Portal</button></p><p><strong>2. Local CLI Login:</strong></p><pre class="inline-code-box">pip install ayentra &amp;&amp; ayentra auth login --key AYENTRA-TRIAL-TEAM-14D</pre><p style="margin-top: 10px;"><strong>3. GitHub Action (.github/workflows/ayentra.yml):</strong></p><pre class="inline-code-box">name: Ayentra Gate\non: [pull_request]\njobs:\n  verify:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: actions/checkout@v4\n      - uses: Somay-Saini/ayentra-ai@main\n        with:\n          target: src/</pre><p style="margin-top: 10px;">Need a custom org trial key or promo code <code>FOUNDINGBUILDER</code>? Email <a href="mailto:ayentra.ai@gmail.com" style="color: var(--accent-terracotta); font-weight: 700;">ayentra.ai@gmail.com</a>.</p>`
  }
};

const BILLING_PLANS = {
  monthly: {
    starter: { priceHtml: `$29 <span style="font-size: 14px; font-weight: 500; color: var(--text-muted);">/ mo</span>`, sub: "Flat repo pricing (or $279/yr)", url: "https://checkout.dodopayments.com/buy/pdt_0NsvPTZAwuxWOw76whvow?quantity=1", label: "Get Ayentra Starter" },
    team: { priceHtml: `$149 <span style="font-size: 14px; font-weight: 500; color: var(--text-muted);">/ mo</span>`, sub: "Unlimited devs (or $1,429/yr)", url: "https://checkout.dodopayments.com/buy/pdt_0NsvPbm5xu3A9YZEVxA3t?quantity=1", label: "Subscribe Now" },
    scale: { priceHtml: `$499 <span style="font-size: 14px; font-weight: 500; color: var(--text-muted);">/ mo</span>`, sub: "Unlimited repos (or $4,790/yr)", url: "https://checkout.dodopayments.com/buy/pdt_0NsvPgFnu7J4IBUBBxh8B?quantity=1", label: "Get Ayentra Scale" }
  },
  annual: {
    starter: { priceHtml: `$279 <span style="font-size: 14px; font-weight: 500; color: var(--text-muted);">/ yr</span>`, sub: "$23.25/mo effective (Save 20%)", url: "https://checkout.dodopayments.com/buy/pdt_0NsvPZlVzs2JY4pY2MSS4?quantity=1", label: "Get Starter Annual" },
    team: { priceHtml: `$1,429 <span style="font-size: 14px; font-weight: 500; color: var(--text-muted);">/ yr</span>`, sub: "$119/mo effective (Save 20%)", url: "https://checkout.dodopayments.com/buy/pdt_0NsvPeC8p0G2iwiNQxbLx?quantity=1", label: "Subscribe Annual" },
    scale: { priceHtml: `Not Available`, sub: "Annual billing pending higher Dodo limit ($4,790/yr)", url: "", label: "Not Available (Annual)", disabled: true }
  }
};

function switchBillingCycle(cycle) {
  const cfg = BILLING_PLANS[cycle];
  if (!cfg) return;
  document.querySelectorAll(".billing-btn[data-billing]").forEach((btn) => {
    const active = btn.getAttribute("data-billing") === cycle;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-checked", active ? "true" : "false");
  });
  for (const tier of ["starter", "team", "scale"]) {
    const valEl = document.getElementById(`price-${tier}-val`);
    const subEl = document.getElementById(`price-${tier}-sub`);
    const ctaEl = document.getElementById(`cta-${tier}-checkout`);
    if (valEl) valEl.innerHTML = cfg[tier].priceHtml;
    if (subEl) subEl.textContent = cfg[tier].sub;
    if (ctaEl) {
      ctaEl.textContent = cfg[tier].label;
      ctaEl.removeAttribute("target");
      ctaEl.removeAttribute("rel");
      if (cfg[tier].disabled) {
        ctaEl.removeAttribute("href");
        ctaEl.setAttribute("aria-disabled", "true");
        ctaEl.classList.remove("btn-primary");
        ctaEl.classList.add("btn-secondary", "btn-disabled");
      } else {
        ctaEl.setAttribute("href", cfg[tier].url);
        ctaEl.removeAttribute("aria-disabled");
        ctaEl.classList.remove("btn-secondary", "btn-disabled");
        ctaEl.classList.add("btn-primary");
      }
    }
  }
}

let currentScenarioId = "double_spend_ts";
let currentViewMode = "inspector";
let currentQuickstartTab = "cli";
let currentSbomTab = "airgapped";

document.addEventListener("DOMContentLoaded", () => {
  setupEventDelegation();
  checkCookieConsent();
});

function formatCodeWithLineNumbers(codeHtml) {
  return codeHtml
    .split("\n")
    .map((line, i) => `<div class="code-line-row"><span class="line-num">${i + 1}</span><span class="line-code">${line || " "}</span></div>`)
    .join("");
}

function escapeHtml(str) {
  return String(str).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function renderDiffLines(diffText) {
  return diffText.split("\n").map((line) => {
    const esc = escapeHtml(line);
    if (line.startsWith("+") && !line.startsWith("+++")) return `<span class="diff-line diff-add">${esc}</span>`;
    if (line.startsWith("-") && !line.startsWith("---")) return `<span class="diff-line diff-del">${esc}</span>`;
    if (line.startsWith("@@")) return `<span class="diff-line diff-hunk">${esc}</span>`;
    return `<span class="diff-line">${esc}</span>`;
  }).join("");
}

function renderScenario(id) {
  const data = SCENARIOS[id];
  if (!data) return;
  currentScenarioId = id;

  document.querySelectorAll(".scenario-tab[data-scenario]").forEach((btn) => {
    const active = btn.getAttribute("data-scenario") === id;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", active ? "true" : "false");
  });

  const fileEl = document.getElementById("pane-file-name");
  const tagEl = document.getElementById("pane-tag");
  const missedEl = document.getElementById("why-missed-bar");
  const codeEl = document.getElementById("code-content");
  const inspectorEl = document.getElementById("inspector-body");

  if (fileEl) fileEl.textContent = data.file;
  if (tagEl) tagEl.textContent = data.tag;
  if (missedEl) missedEl.innerHTML = `<strong>Why normal tests miss it:</strong> ${escapeHtml(data.whyMissed.replace(/^Why normal tests miss it:\s*/, ""))}`;
  if (codeEl) codeEl.innerHTML = formatCodeWithLineNumbers(data.code);

  if (inspectorEl) {
    renderVerificationResult(data, false);
  }
  if (currentViewMode === "prbot") {
    renderPrBotCard(data);
  }
}

function renderVerificationResult(data, animateToast) {
  const inspectorEl = document.getElementById("inspector-body");
  if (!inspectorEl) return;

  const verdictClass = data.verdict === "VIOLATION_VERIFIED" ? "pill-fail" : "pill-warn";
  const sandboxHtml = data.sandboxVerified
    ? `<ul class="sandbox-check-list">
         <li class="sandbox-check-item"><span>Counterexample Replay</span><strong style="color: var(--accent-green);">PASS</strong></li>
         <li class="sandbox-check-item"><span>Adversarial Property Sweep</span><strong style="color: var(--accent-green);">PASS</strong></li>
         <li class="sandbox-check-item"><span>Static Rescan &amp; Regression Suite</span><strong style="color: var(--accent-green);">PASS</strong></li>
       </ul>`
    : `<p style="font-size: 13px; color: var(--text-secondary); margin-top: 6px;">${escapeHtml(data.sandboxLabel)}. Diff synthesized for developer review.</p>`;

  inspectorEl.innerHTML = `
    <div class="step-card">
      <div class="step-header">
        <span class="step-title">1. Confidence Verdict &amp; Trace</span>
        <span class="status-pill ${verdictClass}">${escapeHtml(data.verdict)}</span>
      </div>
      <div style="font-size: 13px; color: var(--text-secondary);">Engine: <strong>${escapeHtml(data.engine)}</strong> | Evaluated: ${data.cases} cases</div>
      <div class="counterexample-box">
        <div style="font-weight: 700; margin-bottom: 4px;">${escapeHtml(data.counterexample)}</div>
        <div style="white-space: pre-wrap;">${escapeHtml(data.trace)}</div>
      </div>
    </div>

    <div class="sandbox-card">
      <div class="step-header">
        <span class="step-title">2. Candidate Repair &amp; Sandbox</span>
        <span class="status-pill ${data.sandboxVerified ? "pill-pass" : "pill-info"}">${data.sandboxVerified ? "Verified Fix" : "Static Diff"}</span>
      </div>
      ${sandboxHtml}
      <div class="pr-diff-container">
        <div class="pr-diff-header"><span>Unified Patch Diff</span><span>${escapeHtml(data.file)}</span></div>
        <div class="pr-diff-content">${renderDiffLines(data.verifiedDiff)}</div>
      </div>
      <div style="display: flex; gap: 8px; flex-wrap: wrap;">
        <button type="button" class="btn-secondary btn-sm" data-action="copy-diff">Copy Unified Diff</button>
        <button type="button" class="btn-secondary btn-sm" data-action="download-receipt">Export JSON Receipt</button>
      </div>
    </div>

    <div class="receipt-card">
      <div class="receipt-title-row">
        <span style="color: var(--code-str); font-weight: 700;">ayentra-universal-receipt-v1</span>
        <span class="receipt-val">${data.timeMs} ms</span>
      </div>
      <div class="receipt-kv"><span class="receipt-key">Language:</span><span class="receipt-val">${escapeHtml(data.language)}</span></div>
      <div class="receipt-kv"><span class="receipt-key">Status:</span><span class="receipt-pass-val">${escapeHtml(data.sandboxLabel)}</span></div>
    </div>
  `;

  if (animateToast) {
    showToast(`Completed verification on ${data.file}`);
  }
}

function renderPrBotCard(data) {
  const wrap = document.getElementById("pr-bot-standalone-card");
  if (!wrap) return;
  wrap.innerHTML = `
    <div class="pr-bot-card">
      <div class="pr-bot-header">
        <strong>ayentra-bot [Simulated Preview] commented on ${escapeHtml(data.file)}</strong>
        <span class="status-pill pill-fail">${escapeHtml(data.verdict)}</span>
      </div>
      <div style="padding: 16px;">
        <p style="font-size: 14px; color: var(--text-primary); margin-bottom: 8px;"><strong>Bug:</strong> ${escapeHtml(data.plainBug)}</p>
        <p style="font-size: 13.5px; color: var(--accent-danger); margin-bottom: 12px;"><strong>Risk:</strong> ${escapeHtml(data.businessRisk)}</p>
        <div class="pr-diff-container">
          <div class="pr-diff-header"><span>Candidate Fix Diff</span><span>${escapeHtml(data.file)}</span></div>
          <div class="pr-diff-content">${renderDiffLines(data.verifiedDiff)}</div>
        </div>
        <div style="display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px; margin-top: 12px;">
          <code>$ ${escapeHtml(data.mergeCmd)}</code>
          <button type="button" class="btn-primary btn-sm" data-action="copy-merge-cmd">Copy Apply Command</button>
        </div>
      </div>
    </div>
  `;
}

function renderBenchmarkScope(scopeKey) {
  const container = document.getElementById("benchmark-container");
  if (!container || !BENCHMARK_SCOPES[scopeKey]) return;
  container.innerHTML = BENCHMARK_SCOPES[scopeKey];
  document.querySelectorAll(".scope-tab[data-bench-scope]").forEach((btn) => {
    const active = btn.getAttribute("data-bench-scope") === scopeKey;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", active ? "true" : "false");
  });
}

function switchQuickstartTab(key) {
  const item = QUICKSTART_TABS[key];
  if (!item) return;
  currentQuickstartTab = key;
  document.querySelectorAll(".quickstart-tab[data-quickstart-tab]").forEach((btn) => {
    const active = btn.getAttribute("data-quickstart-tab") === key;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", active ? "true" : "false");
  });
  const titleEl = document.getElementById("quickstart-title");
  const codeEl = document.getElementById("quickstart-code-body");
  if (titleEl) titleEl.textContent = item.title;
  if (codeEl) codeEl.innerHTML = item.html;
}

function switchSbomTab(key) {
  const item = SBOM_TABS[key];
  if (!item) return;
  currentSbomTab = key;
  document.querySelectorAll(".quickstart-tab[data-sbom-tab]").forEach((btn) => {
    const active = btn.getAttribute("data-sbom-tab") === key;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", active ? "true" : "false");
  });
  const titleEl = document.getElementById("sbom-title");
  const codeEl = document.getElementById("sbom-code-body");
  if (titleEl) titleEl.textContent = item.title;
  if (codeEl) codeEl.innerHTML = item.html;
}

function switchViewMode(mode) {
  currentViewMode = mode;
  const insp = document.getElementById("workspace-inspector");
  const pr = document.getElementById("workspace-prbot");
  const tInsp = document.getElementById("tab-view-inspector");
  const tPr = document.getElementById("tab-view-prbot");
  if (mode === "prbot") {
    if (insp) insp.style.display = "none";
    if (pr) pr.style.display = "block";
    if (tInsp) { tInsp.classList.remove("active"); tInsp.setAttribute("aria-selected", "false"); }
    if (tPr) { tPr.classList.add("active"); tPr.setAttribute("aria-selected", "true"); }
    renderPrBotCard(SCENARIOS[currentScenarioId]);
  } else {
    if (insp) insp.style.display = "grid";
    if (pr) pr.style.display = "none";
    if (tInsp) { tInsp.classList.add("active"); tInsp.setAttribute("aria-selected", "true"); }
    if (tPr) { tPr.classList.remove("active"); tPr.setAttribute("aria-selected", "false"); }
  }
}

function downloadJsonBlob(filename, obj, notice) {
  const blob = new Blob([JSON.stringify(obj, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
  showToast(notice);
}

function openModal(type) {
  const data = MODAL_CONTENT[type];
  const modal = document.getElementById("site-modal");
  const title = document.getElementById("modal-title");
  const body = document.getElementById("modal-body");
  if (!data || !modal || !title || !body) return;
  title.textContent = data.title;
  body.innerHTML = data.body;
  modal.style.display = "flex";
  document.body.style.overflow = "hidden";
}

function closeModal() {
  const modal = document.getElementById("site-modal");
  if (modal) modal.style.display = "none";
  document.body.style.overflow = "";
}

async function checkLicenseBalance() {
  const input = document.getElementById("portal-license-input");
  const btn = document.getElementById("portal-check-btn");
  const alertBox = document.getElementById("portal-status-alert");
  const modePill = document.getElementById("portal-record-mode-pill");
  if (!input) return;

  const key = input.value.trim();
  if (!key) {
    if (alertBox) {
      alertBox.style.display = "block";
      alertBox.style.background = "var(--accent-danger-soft)";
      alertBox.style.color = "var(--accent-danger)";
      alertBox.textContent = "Enter an Ayentra license key or select a sample preview key.";
    }
    return;
  }

  if (btn) { btn.disabled = true; btn.textContent = "Checking..."; }

  try {
    const res = await fetch(`/api/portal?key=${encodeURIComponent(key)}`);
    const data = await res.json();
    if (btn) { btn.disabled = false; btn.textContent = "Check Balance"; }

    if (data.valid) {
      if (alertBox) alertBox.style.display = "none";
      const isDemo = Boolean(data.is_demo) || key.includes("DEMO");
      if (modePill) {
        modePill.textContent = isDemo ? "SAMPLE DEMO PREVIEW (Simulated Record)" : "LIVE VERIFIED SUBSCRIPTION";
        modePill.className = `status-pill ${isDemo ? "pill-warn" : "pill-pass"}`;
      }
      document.getElementById("portal-plan-name").textContent = (data.plan_tier || "Ayentra Team") + (isDemo ? " (Demo)" : "");
      document.getElementById("portal-plan-price").textContent = data.monthly_price || "$249 / month";
      document.getElementById("portal-credits-metric").textContent = `${data.remaining_credits.toLocaleString()} / ${data.total_credits.toLocaleString()} Runs`;
      document.getElementById("portal-credits-used").textContent = `${data.used_credits.toLocaleString()} ${isDemo ? "sample runs used" : "CI runs used this cycle"}`;
      document.getElementById("portal-percent-text").textContent = `${data.percent_remaining}% Available`;
      document.getElementById("portal-progress-bar").style.width = `${Math.max(5, data.percent_remaining)}%`;
      document.getElementById("portal-renewal-date").textContent = isDemo ? "Sample Record Only" : "Active Customer Record";
    } else if (alertBox) {
      alertBox.style.display = "block";
      alertBox.style.background = "var(--accent-danger-soft)";
      alertBox.style.color = "var(--accent-danger)";
      alertBox.textContent = data.error || "License key not found.";
    }
  } catch (_err) {
    if (btn) { btn.disabled = false; btn.textContent = "Check Balance"; }
    const ku = key.toUpperCase();
    if (ku === "AYENTRA-STARTER-DEMO" || ku === "AYENTRA-TEAM-DEMO" || ku === "AYENTRA-SCALE-DEMO" || ku === "AYENTRA-TRIAL-TEAM-14D") {
      const isScale = ku.includes("SCALE");
      const isStarter = ku.includes("STARTER");
      const isTrial = ku.includes("TRIAL");
      const total = isScale ? 24000 : (isStarter || isTrial ? 1000 : 6000);
      const used = isTrial ? 45 : (isScale ? 1420 : (isStarter ? 140 : 580));
      const rem = total - used;
      const pct = Math.round((rem / total) * 100);
      if (modePill) {
        modePill.textContent = "SAMPLE DEMO PREVIEW (Simulated Record)";
        modePill.className = "status-pill pill-warn";
      }
      document.getElementById("portal-plan-name").textContent = (isScale ? "Ayentra Scale" : (isStarter ? "Ayentra Starter" : (isTrial ? "Ayentra Team (14-Day Trial)" : "Ayentra Team"))) + " (Demo)";
      document.getElementById("portal-plan-price").textContent = isScale ? "$499 / month" : (isStarter ? "$29 / month" : (isTrial ? "$0 (14-Day Trial)" : "$149 / month"));
      document.getElementById("portal-credits-metric").textContent = `${rem.toLocaleString()} / ${total.toLocaleString()} Runs`;
      document.getElementById("portal-credits-used").textContent = `${used.toLocaleString()} sample runs used`;
      document.getElementById("portal-percent-text").textContent = `${pct}% Available`;
      document.getElementById("portal-progress-bar").style.width = `${pct}%`;
      document.getElementById("portal-renewal-date").textContent = "Sample Record Only";
      if (alertBox) alertBox.style.display = "none";
    } else if (alertBox) {
      alertBox.style.display = "block";
      alertBox.style.background = "var(--accent-danger-soft)";
      alertBox.style.color = "var(--accent-danger)";
      alertBox.textContent = "Unable to connect to portal API.";
    }
  }
}

function setupEventDelegation() {
  document.addEventListener("click", (e) => {
    const scenarioBtn = e.target.closest("[data-scenario]");
    if (scenarioBtn) { renderScenario(scenarioBtn.getAttribute("data-scenario")); return; }

    const qBtn = e.target.closest("[data-quickstart-tab]");
    if (qBtn) { switchQuickstartTab(qBtn.getAttribute("data-quickstart-tab")); return; }

    const sBtn = e.target.closest("[data-sbom-tab]");
    if (sBtn) { switchSbomTab(sBtn.getAttribute("data-sbom-tab")); return; }

    const bBtn = e.target.closest("[data-bench-scope]");
    if (bBtn) { renderBenchmarkScope(bBtn.getAttribute("data-bench-scope")); return; }

    const billBtn = e.target.closest("[data-billing]");
    if (billBtn) { switchBillingCycle(billBtn.getAttribute("data-billing")); return; }

    const disabledCta = e.target.closest(".btn-disabled[aria-disabled='true']");
    if (disabledCta) {
      e.preventDefault();
      showToast("Scale Annual is temporarily unavailable until higher Dodo cart limit.");
      return;
    }

    const modalBtn = e.target.closest("[data-modal]");
    if (modalBtn) { openModal(modalBtn.getAttribute("data-modal")); return; }

    const demoKeyBtn = e.target.closest("[data-demo-key]");
    if (demoKeyBtn) {
      const inp = document.getElementById("portal-license-input");
      if (inp) inp.value = demoKeyBtn.getAttribute("data-demo-key");
      checkLicenseBalance();
      return;
    }

    const copyEl = e.target.closest("[data-copy]");
    if (copyEl) {
      copyToClipboard(copyEl.getAttribute("data-copy"), "Copied command to clipboard");
      return;
    }

    const actionEl = e.target.closest("[data-action]");
    if (!actionEl) {
      if (e.target.id === "site-modal") closeModal();
      return;
    }

    const action = actionEl.getAttribute("data-action");
    const cur = SCENARIOS[currentScenarioId];
    if (action === "run-check") renderVerificationResult(cur, true);
    else if (action === "view-inspector") switchViewMode("inspector");
    else if (action === "view-prbot") switchViewMode("prbot");
    else if (action === "copy-diff") copyToClipboard(cur.verifiedDiff, "Copied candidate unified diff");
    else if (action === "copy-merge-cmd") copyToClipboard(cur.mergeCmd, "Copied apply command");
    else if (action === "copy-quickstart") copyToClipboard(QUICKSTART_TABS[currentQuickstartTab].raw, "Copied quickstart snippet");
    else if (action === "copy-sbom") copyToClipboard(SBOM_TABS[currentSbomTab].raw, "Copied SBOM snippet");
    else if (action === "portal-check") checkLicenseBalance();
    else if (action === "activate-trial-portal") {
      closeModal();
      const inp = document.getElementById("portal-license-input");
      if (inp) inp.value = "AYENTRA-TRIAL-TEAM-14D";
      checkLicenseBalance();
      const portalEl = document.getElementById("portal");
      if (portalEl) portalEl.scrollIntoView({ behavior: "smooth" });
    }
    else if (action === "close-modal") closeModal();
    else if (action === "accept-cookies") acceptCookies();
    else if (action === "copy-ci-summary") {
      copyToClipboard(`### Ayentra (${cur.language}): ${cur.verdict}\n- File: ${cur.file}\n- Counterexample: ${cur.counterexample}\n- Fix: ${cur.mergeCmd}`, "Copied CI summary");
    } else if (action === "download-receipt") {
      downloadJsonBlob(`ayentra-receipt-${cur.id}.json`, {
        schema_version: "ayentra-universal-receipt-v1",
        language: cur.language,
        filepath: cur.file,
        status: cur.verdict,
        counterexample: cur.counterexample,
        sandbox_verified: cur.sandboxVerified,
        cases_evaluated: cur.cases,
        schedules_explored: cur.schedules,
      }, "Downloaded ayentra-universal-receipt-v1 JSON");
    } else if (action === "download-sarif") {
      downloadJsonBlob("ayentra-report.sarif", {
        $schema: "https://raw.githubusercontent.com/oasis-tcs/sarif-spec/master/Schemata/sarif-schema-2.1.0.json",
        version: "2.1.0",
        runs: [{ tool: { driver: { name: "Ayentra", informationUri: "https://github.com/Somay-Saini/ayentra-ai" } }, results: [{ ruleId: cur.verdict, level: "error", message: { text: cur.plainBug }, locations: [{ physicalLocation: { artifactLocation: { uri: cur.file } } }] }] }]
      }, "Downloaded SARIF 2.1.0 report");
    }
  });

  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeModal();
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
      e.preventDefault();
      renderVerificationResult(SCENARIOS[currentScenarioId], true);
    }
  });

  const portalInput = document.getElementById("portal-license-input");
  if (portalInput) {
    portalInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); checkLicenseBalance(); }
    });
  }
}

function checkCookieConsent() {
  try {
    if (!localStorage.getItem("ayentra_cookie_consent")) {
      const b = document.getElementById("cookie-banner");
      if (b) b.style.display = "block";
    }
  } catch (_e) {}
}

function acceptCookies() {
  try { localStorage.setItem("ayentra_cookie_consent", "true"); } catch (_e) {}
  const b = document.getElementById("cookie-banner");
  if (b) b.style.display = "none";
}

function copyToClipboard(text, message) {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(() => showToast(message)).catch(() => fallbackCopy(text, message));
  } else {
    fallbackCopy(text, message);
  }
}

function fallbackCopy(text, message) {
  const ta = document.createElement("textarea");
  ta.value = text;
  document.body.appendChild(ta);
  ta.select();
  document.execCommand("copy");
  ta.remove();
  showToast(message);
}

function showToast(msg) {
  const t = document.getElementById("site-toast");
  if (!t) return;
  t.textContent = msg;
  t.classList.add("show");
  setTimeout(() => t.classList.remove("show"), 2300);
}
