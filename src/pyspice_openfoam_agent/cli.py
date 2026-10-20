"""Command-line product interface for configuration-driven design runs."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

from pyspice_openfoam_agent.workflow.config import (
    ConfigurationError,
    DesignRequest,
    load_design_request,
)
from pyspice_openfoam_agent.workflow.runner import run_design_request


EXAMPLE_REQUEST = {
    "schema_version": 1,
    "name": "12v-to-5v-5a",
    "electrical": {
        "input_voltage_v": {"minimum": 10.8, "nominal": 12.0, "maximum": 13.2},
        "output_voltage_v": 5.0,
        "output_current_a": {"minimum": 1.0, "nominal": 3.0, "maximum": 5.0},
        "switching_frequency_hz": 500000,
        "max_output_ripple_v": 0.05,
        "inductor_ripple_ratio": 0.3,
        "min_efficiency": 0.90,
        "min_phase_margin_deg": 45,
        "min_gain_margin_db": 6,
        "topology": "buck",
    },
    "thermal": {
        "max_junction_temperature_c": 125,
        "ambient_temperature_c": 25,
        "airflow_m_s": 1.0,
    },
    "verification": {
        "run_control_loop": True,
        "run_spice": True,
        "verify_input_range": True,
        "verify_load_range": True,
        "thermal_model": "reduced",
        "full_thermal_fidelity": "balanced",
    },
    "components": {"mosfet": None, "inductor": None, "capacitor": None},
}


def _default_run_dir(request: DesignRequest) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    safe_name = "".join(c if c.isalnum() or c in "-_" else "-" for c in request.name)
    return Path("runs") / f"{stamp}_{safe_name}"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="converter-agent",
                                     description="Configuration-driven DC-DC design and validation")
    sub = parser.add_subparsers(dest="command", required=True)
    validate = sub.add_parser("validate-config", help="validate a YAML/JSON request without running solvers")
    validate.add_argument("config", type=Path)
    run = sub.add_parser("run", help="run the deterministic engineering workflow")
    run.add_argument("config", type=Path)
    run.add_argument("--run-dir", type=Path)
    example = sub.add_parser("example-config", help="print or write an example YAML request")
    example.add_argument("--output", type=Path)
    sub.add_parser("schema", help="print the design-request JSON Schema")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "example-config":
            rendered = yaml.safe_dump(EXAMPLE_REQUEST, sort_keys=False)
            if args.output:
                args.output.write_text(rendered, encoding="utf-8")
                print(args.output)
            else:
                print(rendered, end="")
            return 0
        if args.command == "schema":
            print(json.dumps(DesignRequest.model_json_schema(), indent=2))
            return 0
        request = load_design_request(args.config)
        if args.command == "validate-config":
            print(json.dumps({"valid": True, "name": request.name,
                              "task": request.to_task_spec()}, indent=2))
            return 0
        run_dir = args.run_dir or _default_run_dir(request)
        final = run_design_request(request, run_dir)
        print(json.dumps({"run_dir": str(run_dir),
                          "verdict": final.get("validation_verdict"),
                          "validation_report": final.get("validation_report"),
                          "manifest": final.get("manifest"),
                          "caveats": final.get("caveats", [])}, indent=2))
        return 0 if final.get("validation_verdict") == "passed" else 2
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Exception as exc:  # top-level boundary: concise CLI failure
        print(f"run failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
