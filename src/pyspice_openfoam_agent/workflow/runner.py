"""Deterministic execution of a :class:`DesignRequest`.

This is the reusable non-LLM workflow used by the CLI and suitable for API
workers.  It deliberately drives the same orchestrator tools as the agent, so
there is one engineering implementation and two ways to coordinate it.
"""

from __future__ import annotations

from pathlib import Path

from pyspice_openfoam_agent.orchestrator.graph import run_agent
from pyspice_openfoam_agent.workflow.config import DesignRequest


def scripted_responses(request: DesignRequest) -> list[dict]:
    e, t, verify = request.electrical, request.thermal, request.verification
    size_args = {
        "Vin": e.input_voltage_v.nominal,
        "Vout": e.output_voltage_v,
        "Iout": e.output_current_a.maximum,
        "fsw_khz": e.switching_frequency_hz / 1e3,
        "Vripple": e.max_output_ripple_v,
        "ripple_ratio": e.inductor_ripple_ratio,
        "vin_min": e.input_voltage_v.minimum,
        "vin_max": e.input_voltage_v.maximum,
    }
    if e.topology != "auto":
        size_args["topology"] = e.topology
    select_args = {
        key: value for key, value in request.components.model_dump().items() if value
    }
    calls = [
        {"tool_calls": [{"name": "size_converter", "args": size_args}]},
        {"tool_calls": [{"name": "select_components", "args": select_args}]},
        {"tool_calls": [{"name": "build_netlist", "args": {}}]},
    ]
    if verify.run_control_loop:
        calls.append({"tool_calls": [{"name": "analyze_control_loop", "args": {}}]})
    if verify.run_spice:
        calls.append({"tool_calls": [{"name": "run_spice", "args": {}}]})
        if verify.verify_input_range and not e.input_voltage_v.is_fixed:
            calls.append({"tool_calls": [{
                "name": "run_sweeps",
                "args": {"mode": "vin", "points": e.input_voltage_v.verification_points()},
            }]})
        if verify.verify_load_range and not e.output_current_a.is_fixed:
            calls.append({"tool_calls": [{
                "name": "run_sweeps",
                "args": {"mode": "load", "points": e.output_current_a.verification_points()},
            }]})
    if verify.thermal_model in ("reduced", "full"):
        calls.append({"tool_calls": [{
            "name": "electro_thermal_converge",
            "args": {"v_in_m_s": t.airflow_m_s},
        }]})
    if verify.thermal_model == "full":
        calls.append({"tool_calls": [{
            "name": "run_thermal",
            "args": {"v_in_m_s": t.airflow_m_s,
                     "fidelity": verify.full_thermal_fidelity},
        }]})
    calls.append({"done": True, "final": {
        "summary": f"Deterministic design workflow completed for {request.name}."
    }})
    return calls


def run_design_request(request: DesignRequest, run_dir: str | Path) -> dict:
    """Run a request through the real toolchain without an LLM dependency."""
    responses = scripted_responses(request)
    return run_agent(
        request.to_task_spec(), run_dir, max_steps=len(responses) + 1,
        mock_responses=responses,
    )
