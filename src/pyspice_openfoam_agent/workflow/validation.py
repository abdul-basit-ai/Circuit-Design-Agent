"""Requirement-to-evidence validation for completed design runs."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from pyspice_openfoam_agent.workflow.config import DesignRequest, OperatingRange

CheckStatus = Literal["passed", "failed", "not_run"]


@dataclass
class ValidationCheck:
    id: str
    category: str
    status: CheckStatus
    requirement: str
    observed: Any = None
    margin: float | None = None
    unit: str | None = None
    evidence: str = ""
    note: str = ""


@dataclass
class ValidationReport:
    schema_version: int
    request_name: str
    request: dict
    verdict: Literal["passed", "failed", "incomplete"]
    checks: list[ValidationCheck]
    coverage: dict
    limitations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _check(check_id: str, category: str, requirement: str, value: float | None,
           limit: float, unit: str, *, minimum: bool = False,
           evidence: str) -> ValidationCheck:
    if value is None:
        return ValidationCheck(check_id, category, "not_run", requirement,
                               unit=unit, evidence=evidence, note="required evidence is missing")
    passed = value >= limit if minimum else value <= limit
    margin = value - limit if minimum else limit - value
    return ValidationCheck(check_id, category, "passed" if passed else "failed",
                           requirement, round(float(value), 6), round(float(margin), 6),
                           unit, evidence)


def _point_value(label: str) -> float | None:
    match = re.search(r"=\s*([-+]?\d+(?:\.\d+)?)", label or "")
    return float(match.group(1)) if match else None


def _coverage_check(kind: str, required: OperatingRange, sweep: dict | None,
                    ripple_limit: float) -> tuple[ValidationCheck, dict]:
    check_id = kind.replace(" ", "_") + "_range"
    requested = required.verification_points()
    if required.is_fixed:
        return (
            ValidationCheck(check_id, "electrical", "passed",
                            f"validate {kind} nominal point", requested,
                            evidence="nominal SPICE operating point"),
            {"required": requested, "observed": requested, "complete": True},
        )
    points = (sweep or {}).get("points", [])
    observed = [v for v in (_point_value(p.get("setpoint", "")) for p in points)
                if v is not None]
    missing = [target for target in requested
               if not any(abs(got - target) <= max(1e-6, abs(target) * 1e-4)
                          for got in observed)]
    bad = [p.get("setpoint", "unknown") for p in points if not p.get("converged")]
    ripple_bad = [p.get("setpoint", "unknown") for p in points
                  if p.get("ripple_mV") is not None
                  and float(p["ripple_mV"]) / 1e3 > ripple_limit]
    fixed_bom = bool((sweep or {}).get("fixed_bom"))
    complete = not missing and not bad and not ripple_bad and fixed_bom
    note_parts = []
    if missing:
        note_parts.append(f"missing points {missing}")
    if bad:
        note_parts.append(f"unconverged points {bad}")
    if ripple_bad:
        note_parts.append(f"ripple limit missed at {ripple_bad}")
    if points and not fixed_bom:
        note_parts.append("sweep does not prove that the same BOM was used at every point")
    status: CheckStatus = "passed" if complete else ("not_run" if not points else "failed")
    return (
        ValidationCheck(check_id, "electrical", status,
                        f"all requested {kind} points converge and meet ripple",
                        observed, evidence=f"{kind} SPICE sweep",
                        note="; ".join(note_parts)),
        {"required": requested, "observed": observed, "complete": complete,
         "fixed_bom": fixed_bom},
    )


def build_validation_report(request: DesignRequest, artifacts: dict,
                            tool_failures: list[str] | None = None) -> ValidationReport:
    """Compare the explicit request against solver evidence without inference."""
    e, t, plan = request.electrical, request.thermal, request.verification
    spice = artifacts.get("spice") or {}
    control = artifacts.get("control_loop") or {}
    reduced = artifacts.get("electro_thermal") or {}
    full = artifacts.get("thermal") or {}
    sweeps = dict(artifacts.get("sweeps") or {})
    legacy_sweep = artifacts.get("sweep") or {}
    if legacy_sweep.get("mode"):
        sweeps.setdefault(legacy_sweep["mode"], legacy_sweep)

    checks: list[ValidationCheck] = []
    checks.append(ValidationCheck(
        "circuit_artifacts", "design",
        "passed" if artifacts.get("components") and artifacts.get("netlist") else "not_run",
        "selected BOM and generated netlist exist",
        {"bom": bool(artifacts.get("components")), "netlist": bool(artifacts.get("netlist"))},
        evidence="component selector and netlist builder"))
    checks.append(ValidationCheck(
        "steady_state", "electrical",
        "passed" if spice.get("converged") else ("failed" if spice else "not_run"),
        "SPICE reaches periodic steady state", spice.get("converged"),
        evidence="ngspice transient"))
    checks.append(_check("output_ripple", "electrical",
                         f"ripple <= {e.max_output_ripple_v:g} V",
                         spice.get("ripple_V"), e.max_output_ripple_v, "V",
                         evidence="ngspice steady-state waveform"))
    if e.min_efficiency is not None:
        checks.append(_check("efficiency", "electrical",
                             f"efficiency >= {e.min_efficiency:.3f}",
                             spice.get("efficiency"), e.min_efficiency, "ratio",
                             minimum=True, evidence="temperature-aware loss model"))
    if plan.run_control_loop:
        checks.append(_check("phase_margin", "control",
                             f"phase margin >= {e.min_phase_margin_deg:g} deg",
                             control.get("phase_margin_deg"), e.min_phase_margin_deg, "deg",
                             minimum=True, evidence="python-control loop analysis"))
        checks.append(_check("gain_margin", "control",
                             f"gain margin >= {e.min_gain_margin_db:g} dB",
                             control.get("gain_margin_db"), e.min_gain_margin_db, "dB",
                             minimum=True, evidence="python-control loop analysis"))

    coverage: dict[str, dict] = {}
    if plan.verify_input_range:
        c, coverage["input_voltage_v"] = _coverage_check(
            "input voltage", e.input_voltage_v, sweeps.get("vin"), e.max_output_ripple_v)
        checks.append(c)
    if plan.verify_load_range:
        c, coverage["output_current_a"] = _coverage_check(
            "load current", e.output_current_a, sweeps.get("load"), e.max_output_ripple_v)
        checks.append(c)

    if plan.thermal_model != "none":
        thermal_value = None
        thermal_converged = False
        evidence = ""
        if plan.thermal_model == "full":
            tj_map = full.get("tj_per_device_C") or {}
            thermal_value = max(tj_map.values()) if tj_map else None
            thermal_converged = bool(full.get("converged"))
            evidence = "OpenFOAM conjugate heat-transfer solve"
        else:
            thermal_value = reduced.get("final_tj_C")
            thermal_converged = bool(reduced.get("converged"))
            evidence = "reduced-order electro-thermal fixed point"
        checks.append(ValidationCheck(
            "thermal_convergence", "thermal",
            "passed" if thermal_converged else ("failed" if thermal_value is not None else "not_run"),
            f"{plan.thermal_model} thermal model converges", thermal_converged,
            evidence=evidence))
        checks.append(_check("junction_temperature", "thermal",
                             f"Tj,max <= {t.max_junction_temperature_c:g} degC",
                             thermal_value, t.max_junction_temperature_c, "degC",
                             evidence=evidence))

    statuses = {c.status for c in checks}
    verdict = "failed" if "failed" in statuses else "incomplete" if "not_run" in statuses else "passed"
    limitations = list(tool_failures or [])
    if plan.thermal_model == "reduced":
        limitations.append("thermal compliance uses a reduced-order model; run full CHT for sign-off")
    if ((plan.verify_input_range and not e.input_voltage_v.is_fixed)
            and (plan.verify_load_range and not e.output_current_a.is_fixed)):
        limitations.append(
            "range evidence uses orthogonal Vin and load axis sweeps at the "
            "worst-case design point, not every Cartesian Vin x load combination")
    if t.ambient_temperature_c != 25.0:
        limitations.append("current solver evidence assumes 25 degC ambient; configured ambient is not yet applied")
        # A configured condition that the solver did not apply makes the
        # verdict incomplete even if the numerical checks happen to pass.
        if verdict == "passed":
            verdict = "incomplete"
    return ValidationReport(
        1, request.name, request.model_dump(mode="json"), verdict,
        checks, coverage, limitations,
    )


def write_validation_report(report: ValidationReport, run_dir: str | Path) -> Path:
    path = Path(run_dir) / "validation_report.json"
    path.write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
    return path
