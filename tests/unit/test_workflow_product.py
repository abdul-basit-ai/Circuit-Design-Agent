"""Tests for the product-facing configuration and acceptance contract."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from pyspice_openfoam_agent.workflow.config import (
    DesignRequest,
    ElectricalRequirements,
    OperatingRange,
    load_design_request,
)
from pyspice_openfoam_agent.workflow.runner import scripted_responses
from pyspice_openfoam_agent.workflow.validation import build_validation_report


def request(**electrical_overrides) -> DesignRequest:
    values = dict(
        input_voltage_v=OperatingRange(minimum=10, nominal=12, maximum=14),
        output_voltage_v=5,
        output_current_a=OperatingRange(minimum=1, nominal=3, maximum=5),
        switching_frequency_hz=500e3,
        max_output_ripple_v=0.05,
        min_efficiency=0.90,
        topology="buck",
    )
    values.update(electrical_overrides)
    return DesignRequest(name="test", electrical=ElectricalRequirements(**values))


def complete_artifacts() -> dict:
    return {
        "components": {"mosfet": "M1", "inductor": "L1", "capacitor": "C1"},
        "netlist": "design.cir",
        "spice": {"converged": True, "ripple_V": 0.02, "efficiency": 0.94},
        "control_loop": {"phase_margin_deg": 58.0, "gain_margin_db": 12.0},
        "electro_thermal": {"converged": True, "final_tj_C": 82.0},
        "sweeps": {
            "vin": {"mode": "vin", "fixed_bom": True, "points": [
                {"setpoint": f"Vin={v:.2f} V", "converged": True, "ripple_mV": 20}
                for v in (10, 12, 14)]},
            "load": {"mode": "load", "fixed_bom": True, "points": [
                {"setpoint": f"Iout={a:.2f} A", "converged": True, "ripple_mV": 25}
                for a in (1, 3, 5)]},
        },
    }


def test_range_rejects_nominal_outside_bounds():
    with pytest.raises(ValidationError, match="minimum <= nominal <= maximum"):
        OperatingRange(minimum=10, nominal=9, maximum=12)


def test_config_forbids_typos(tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text("""
schema_version: 1
name: typo
electrical:
  input_voltage_v: {minimum: 10, nominal: 12, maximum: 14}
  output_voltage_v: 5
  output_current_a: {minimum: 1, nominal: 3, maximum: 5}
  switching_frequency_hz: 500000
  max_output_ripple_v: 0.05
  unknown_limit: 7
""", encoding="utf-8")
    with pytest.raises(Exception, match="unknown_limit"):
        load_design_request(path)


def test_task_adapter_preserves_ranges_and_limits():
    task = request().to_task_spec()
    assert task["vin_min"] == 10
    assert task["vin_max"] == 14
    assert task["iout_min"] == 1
    assert task["iout_nominal"] == 3
    assert task["iout_max"] == 5
    assert task["Iout"] == 5  # sizing and thermal sign-off use rated load
    assert task["tj_max_c"] == 125.0


def test_scripted_plan_verifies_both_ranges():
    calls = scripted_responses(request())
    tools = [entry["tool_calls"][0] for entry in calls if entry.get("tool_calls")]
    sweeps = [call["args"]["mode"] for call in tools if call["name"] == "run_sweeps"]
    assert sweeps == ["vin", "load"]


def test_validation_report_passes_complete_evidence():
    report = build_validation_report(request(), complete_artifacts())
    assert report.verdict == "passed"
    assert all(check.status == "passed" for check in report.checks)
    assert report.coverage["input_voltage_v"]["complete"] is True


def test_validation_report_fails_limit_and_missing_corner():
    artifacts = complete_artifacts()
    artifacts["spice"]["ripple_V"] = 0.08
    artifacts["sweeps"]["vin"]["points"].pop()
    artifacts["electro_thermal"]["final_tj_C"] = 140
    report = build_validation_report(request(), artifacts)
    assert report.verdict == "failed"
    failed = {check.id for check in report.checks if check.status == "failed"}
    assert {"output_ripple", "input_voltage_range", "junction_temperature"} <= failed


def test_validation_report_is_incomplete_without_solver_evidence():
    report = build_validation_report(request(), {"components": {}})
    assert report.verdict == "incomplete"
    assert any(check.status == "not_run" for check in report.checks)


def test_validation_report_serializes_cleanly():
    report = build_validation_report(request(), complete_artifacts())
    assert json.loads(json.dumps(report.to_dict()))["verdict"] == "passed"
