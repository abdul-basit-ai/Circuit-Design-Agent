"""Strict, versioned input contract for a converter design run.

The physics modules intentionally use compact internal objects.  This module is
the stable product boundary: it records operating ranges, acceptance limits,
verification fidelity, and component policy without relying on UI defaults or
an LLM to infer them.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


class ConfigurationError(ValueError):
    """A design request cannot be loaded or is internally inconsistent."""


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class OperatingRange(StrictModel):
    """A closed operating range with an explicit nominal point."""

    minimum: float = Field(gt=0)
    nominal: float = Field(gt=0)
    maximum: float = Field(gt=0)

    @model_validator(mode="after")
    def ordered(self) -> "OperatingRange":
        if not self.minimum <= self.nominal <= self.maximum:
            raise ValueError("range must satisfy minimum <= nominal <= maximum")
        return self

    @classmethod
    def fixed(cls, value: float) -> "OperatingRange":
        return cls(minimum=value, nominal=value, maximum=value)

    def verification_points(self) -> list[float]:
        """Unique min/nominal/max points, retaining their engineering order."""
        return list(dict.fromkeys((self.minimum, self.nominal, self.maximum)))

    @property
    def is_fixed(self) -> bool:
        return self.minimum == self.maximum


class ElectricalRequirements(StrictModel):
    input_voltage_v: OperatingRange
    output_voltage_v: float = Field(gt=0)
    output_current_a: OperatingRange
    switching_frequency_hz: float = Field(ge=50e3, le=1e6)
    max_output_ripple_v: float = Field(gt=0)
    inductor_ripple_ratio: float = Field(default=0.30, gt=0, lt=1)
    min_efficiency: float | None = Field(default=None, gt=0, le=1)
    min_phase_margin_deg: float = Field(default=45.0, gt=0)
    min_gain_margin_db: float = Field(default=6.0, gt=0)
    topology: Literal["auto", "buck", "boost", "buck_boost"] = "auto"

    @model_validator(mode="after")
    def plausible(self) -> "ElectricalRequirements":
        if self.max_output_ripple_v >= self.output_voltage_v:
            raise ValueError("max_output_ripple_v must be below output_voltage_v")
        if self.topology == "buck" and self.output_voltage_v >= self.input_voltage_v.minimum:
            raise ValueError("buck requires Vout below Vin across the full input range")
        if self.topology == "boost" and self.output_voltage_v <= self.input_voltage_v.maximum:
            raise ValueError("boost requires Vout above Vin across the full input range")
        return self


class ThermalRequirements(StrictModel):
    max_junction_temperature_c: float = Field(default=125.0, gt=25, le=200)
    ambient_temperature_c: float = Field(default=25.0, ge=-40, le=100)
    airflow_m_s: float = Field(default=1.0, ge=0, le=20)


class VerificationPlan(StrictModel):
    run_control_loop: bool = True
    run_spice: bool = True
    verify_input_range: bool = True
    verify_load_range: bool = True
    thermal_model: Literal["none", "reduced", "full"] = "reduced"
    full_thermal_fidelity: Literal["fast", "balanced", "high"] = "balanced"


class ComponentPolicy(StrictModel):
    mosfet: str | None = None
    inductor: str | None = None
    capacitor: str | None = None


class DesignRequest(StrictModel):
    """Complete user-authored contract for one design and its acceptance test."""

    schema_version: Literal[1] = 1
    name: str = Field(default="converter-design", min_length=1, max_length=100)
    electrical: ElectricalRequirements
    thermal: ThermalRequirements = Field(default_factory=ThermalRequirements)
    verification: VerificationPlan = Field(default_factory=VerificationPlan)
    components: ComponentPolicy = Field(default_factory=ComponentPolicy)

    def to_task_spec(self) -> dict:
        """Flatten to the existing orchestrator task while retaining limits."""
        e, t = self.electrical, self.thermal
        task = {
            "request_schema_version": self.schema_version,
            "request_name": self.name,
            "Vin": e.input_voltage_v.nominal,
            "Vout": e.output_voltage_v,
            # The design/sign-off point is maximum rated load.  Nominal load
            # remains an explicit sweep point; using it for thermal sign-off
            # would understate worst-case dissipation.
            "Iout": e.output_current_a.maximum,
            "fsw_khz": e.switching_frequency_hz / 1e3,
            "Vripple": e.max_output_ripple_v,
            "ripple_ratio": e.inductor_ripple_ratio,
            "vin_min": e.input_voltage_v.minimum,
            "vin_max": e.input_voltage_v.maximum,
            "iout_min": e.output_current_a.minimum,
            "iout_nominal": e.output_current_a.nominal,
            "iout_max": e.output_current_a.maximum,
            "efficiency_target": e.min_efficiency,
            "min_phase_margin_deg": e.min_phase_margin_deg,
            "min_gain_margin_db": e.min_gain_margin_db,
            "tj_max_c": t.max_junction_temperature_c,
            "ambient_c": t.ambient_temperature_c,
            "airflow_m_s": t.airflow_m_s,
            "thermal_model": self.verification.thermal_model,
        }
        if e.topology != "auto":
            task["topology"] = e.topology
        for key in ("mosfet", "inductor", "capacitor"):
            value = getattr(self.components, key)
            if value:
                task[f"{key}_override"] = value
        return task

    @classmethod
    def from_task_spec(cls, task: dict) -> "DesignRequest":
        """Adapt legacy flat UI/agent input to the versioned request contract."""
        vin = float(task.get("Vin", 0))
        iout = float(task.get("Iout", 0))
        vin_min = float(task.get("vin_min", vin))
        vin_max = float(task.get("vin_max", vin))
        iout_min = float(task.get("iout_min", iout))
        iout_nominal = float(task.get("iout_nominal", iout))
        iout_max = float(task.get("iout_max", iout))
        return cls(
            name=str(task.get("request_name", "legacy-request")),
            electrical=ElectricalRequirements(
                input_voltage_v=OperatingRange(
                    minimum=vin_min, nominal=vin, maximum=vin_max),
                output_voltage_v=float(task["Vout"]),
                output_current_a=OperatingRange(
                    minimum=iout_min, nominal=iout_nominal, maximum=iout_max),
                switching_frequency_hz=float(task["fsw_khz"]) * 1e3,
                max_output_ripple_v=float(task["Vripple"]),
                inductor_ripple_ratio=float(task.get("ripple_ratio", 0.30)),
                min_efficiency=task.get("efficiency_target"),
                min_phase_margin_deg=float(task.get("min_phase_margin_deg", 45.0)),
                min_gain_margin_db=float(task.get("min_gain_margin_db", 6.0)),
                topology=task.get("topology", "auto"),
            ),
            thermal=ThermalRequirements(
                max_junction_temperature_c=float(task.get("tj_max_c", 125.0)),
                ambient_temperature_c=float(task.get("ambient_c", 25.0)),
                airflow_m_s=float(task.get("airflow_m_s", 1.0)),
            ),
            verification=VerificationPlan(
                thermal_model=task.get("thermal_model", "reduced")),
            components=ComponentPolicy(
                mosfet=task.get("mosfet_override"),
                inductor=task.get("inductor_override"),
                capacitor=task.get("capacitor_override"),
            ),
        )


def load_design_request(path: str | Path) -> DesignRequest:
    """Load a strict YAML or JSON design request."""
    source = Path(path)
    try:
        text = source.read_text(encoding="utf-8")
        raw = json.loads(text) if source.suffix.lower() == ".json" else yaml.safe_load(text)
        if not isinstance(raw, dict):
            raise ConfigurationError("configuration root must be a mapping/object")
        return DesignRequest.model_validate(raw)
    except ConfigurationError:
        raise
    except Exception as exc:
        raise ConfigurationError(f"invalid design request {source}: {exc}") from exc
