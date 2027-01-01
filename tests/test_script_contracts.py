"""Clean-shell entry-point and contract-runtime checks."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.contract_runtime import ContractTimeoutError, ScriptWatchdog, terminate_process_tree
from benchmarks.bench_core import CASE_ORDER, run_benchmark


ROOT = Path(__file__).resolve().parents[1]
CONTRACT_START = "<!-- clean-shell-contract:start -->"
CONTRACT_END = "<!-- clean-shell-contract:end -->"


def _documented_contract_commands() -> list[list[str]]:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    block = readme.split(CONTRACT_START, 1)[1].split(CONTRACT_END, 1)[0]
    return [
        shlex.split(line.strip())
        for line in block.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def test_documented_contract_commands_run_without_pythonpath(tmp_path: Path) -> None:
    commands = _documented_contract_commands()
    assert commands
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    for command in commands:
        # The README writes "python". Run that under the interpreter running
        # this test: the first "python" on PATH can be a different install with
        # none of the project's dependencies (inside an unactivated venv it is).
        if command[0] == "python":
            command = [sys.executable, *command[1:]]
        # The extension build writes packages. Keep them out of build/, where
        # the release's own packages live.
        if command[1:2] == ["scripts/build_extension.py"]:
            command = [*command, "--output", str(tmp_path / "extension")]
        completed = subprocess.run(
            command,
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
        assert completed.returncode == 0, (
            f"documented command failed: {' '.join(command)}\n"
            f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
        )


def test_watchdog_records_named_phases_and_failure_artifact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from scripts import contract_runtime

    # A stand-in clock, so a busy PC can't run out the bootstrap phase's budget
    # before the test reaches the phase it means to stall.
    clock = [1000.0]
    monkeypatch.setattr(contract_runtime, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    watchdog = ScriptWatchdog(
        "test-contract",
        total_timeout=1.0,
        phase_timeout=0.02,
        artifact_dir=tmp_path,
    )
    watchdog.phase("fixture")
    clock[0] += 0.03
    with pytest.raises(ContractTimeoutError):
        watchdog.check("fixture stalled")

    error = ContractTimeoutError("fixture stalled")
    watchdog.fail(error)
    report = json.loads((tmp_path / "contract-report.json").read_text(encoding="utf-8"))
    assert report["status"] == "failed"
    assert report["phases"][-1]["name"] == "fixture"
    assert report["phases"][-1]["status"] == "failed"
    assert "fixture stalled" in report["traceback"]


def test_terminate_process_tree_reaps_child() -> None:
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    terminate_process_tree(process, grace_seconds=1)
    assert process.poll() is not None


def test_benchmark_report_has_bounded_named_workloads() -> None:
    # Each worker is a fresh interpreter that imports the app, which takes
    # several seconds on a busy PC. The watchdog is an outer bound, not a speed
    # check: the per-case budgets below judge speed.
    report = run_benchmark(
        sizes=(8,),
        case_timeout_seconds=60.0,
        # Every case gets its own watchdog in full. A fixed total starved
        # whichever case ran last once the list grew.
        total_timeout_seconds=60.0 * len(CASE_ORDER),
    )

    assert report["schema_version"] == 1
    assert report["passed"] is True, report["violations"]
    assert report["case_order"] == list(CASE_ORDER)
    assert [case["name"] for case in report["cases"]] == list(CASE_ORDER)
    assert all(case["status"] == "completed" for case in report["cases"])
    assert all(case["watchdog_ms"] == 60000.0 for case in report["cases"])
    dedupe = next(case for case in report["cases"] if case["name"] == "dedupe")
    assert dedupe["duplicates"] >= 1
    # The whole page reaches the native table in one call, not one per row.
    table = next(case for case in report["cases"] if case["name"] == "table_refresh")
    assert (table["count"], table["rows_built"], table["tcl_calls"]) == (8, 8, 1)


def test_growth_budget_tightens_a_larger_tier_below_the_flat_ceiling() -> None:
    """R-178: the flat ceiling alone cannot see a complexity regression."""
    from benchmarks.bench_core import CASE_THRESHOLDS_MS, _case_threshold

    flat = _case_threshold("search", 2000, 2000)
    derived = _case_threshold("search", 2000, 2000, baseline=(200, 2.0))

    assert flat == CASE_THRESHOLDS_MS["search"]
    assert derived < flat
    # 2.0ms at 200 records, linear to 2000, times the noise tolerance.
    assert derived == pytest.approx(60.0, rel=0.01)


def test_growth_budget_scales_with_the_declared_class() -> None:
    from benchmarks.bench_core import _case_threshold

    linear = _case_threshold("search", 4000, 100_000, baseline=(1000, 10.0))
    log_linear = _case_threshold("sort", 4000, 100_000, baseline=(1000, 10.0))

    # n log n grows faster than n over the same span, so it earns more room.
    assert log_linear > linear


def test_a_case_that_cannot_grow_keeps_its_baseline_budget() -> None:
    from benchmarks.bench_core import GROWTH_FLOOR_MS, _case_threshold, CASE_GROWTH

    assert "constant" not in {CASE_GROWTH[case] for case in ("load", "search", "save")}
    # A floor keeps a sub-millisecond baseline from failing on noise alone.
    assert _case_threshold("sort", 10_000, 100_000, baseline=(100, 0.05)) == GROWTH_FLOOR_MS


def test_every_benchmark_case_declares_a_growth_class() -> None:
    from benchmarks.bench_core import CASE_GROWTH, CASE_ORDER, CASE_THRESHOLDS_MS

    assert set(CASE_GROWTH) == set(CASE_ORDER) == set(CASE_THRESHOLDS_MS)
    assert set(CASE_GROWTH.values()) <= {"constant", "linear", "n_log_n"}
