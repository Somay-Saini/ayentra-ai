from __future__ import annotations

from ayentra.ast_analyzer import ASTAnalysisResult, CandidateSuggestion, analyze_source
from ayentra.baseline import build_baseline, diff_against_baseline, load_baseline, write_baseline
from ayentra.cloud import (
    UPGRADE_URL,
    is_gating_enforced,
    load_credentials,
    resolve_credentials,
    save_credentials,
)
from ayentra.config import AyentraConfig, load_project_config
from ayentra.contracts import (
    InvariantSpec,
    SecurityPrincipal,
    StateSnapshot,
    TransactionPolicy,
    TransitionSpec,
    domain,
    invariant,
    load_toml_invariants,
    load_toml_transitions,
    requires,
    transition_invariant,
)
from ayentra.engine import EngineCheckResult, InvariantViolation, run_verification_engine
from ayentra.junit import build_junit_xml
from ayentra.polyglot import scan_polyglot_file, scan_polyglot_path
from ayentra.regress import emit_regression_tests
from ayentra.repair import PatchVerificationResult, generate_and_verify_patch
from ayentra.report import VerificationReport, build_verification_report
from ayentra.sarif import build_sarif_report, polyglot_to_sarif, to_sarif
from ayentra.studio import StudioHandler, create_studio_server, execute_full_check, run_studio_server

__version__ = "1.0.2"

__all__ = [
    "ASTAnalysisResult",
    "AyentraConfig",
    "CandidateSuggestion",
    "EngineCheckResult",
    "InvariantSpec",
    "InvariantViolation",
    "PatchVerificationResult",
    "SecurityPrincipal",
    "StateSnapshot",
    "TransactionPolicy",
    "TransitionSpec",
    "VerificationReport",
    "analyze_source",
    "build_baseline",
    "build_junit_xml",
    "build_verification_report",
    "StudioHandler",
    "create_studio_server",
    "diff_against_baseline",
    "domain",
    "emit_regression_tests",
    "execute_full_check",
    "run_studio_server",
    "generate_and_verify_patch",
    "invariant",
    "load_baseline",
    "load_project_config",
    "load_toml_invariants",
    "load_toml_transitions",
    "polyglot_to_sarif",
    "requires",
    "run_verification_engine",
    "scan_polyglot_file",
    "scan_polyglot_path",
    "transition_invariant",
    "build_sarif_report",
    "to_sarif",
    "write_baseline",
    "resolve_credentials",
    "load_credentials",
    "save_credentials",
    "is_gating_enforced",
    "UPGRADE_URL",
]
