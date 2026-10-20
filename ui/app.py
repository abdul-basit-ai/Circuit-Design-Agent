"""Configuration-first engineering workspace for converter synthesis.

Run with ``streamlit run ui/app.py``. The UI is a thin product layer over the
versioned DesignRequest and deterministic workflow; engineering rules remain
in the tested core.
"""

from __future__ import annotations

import json
import re
import sys
import threading
import uuid
from pathlib import Path

import streamlit as st
import yaml
from pydantic import ValidationError

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from pyspice_openfoam_agent.ui.run_state import RunState
from pyspice_openfoam_agent.workflow.config import (
    ComponentPolicy,
    DesignRequest,
    ElectricalRequirements,
    OperatingRange,
    ThermalRequirements,
    VerificationPlan,
)

RUNS_DIR = REPO / "runs"

st.set_page_config(
    page_title="VoltForge · Power Converter Engineering",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown("""
<style>
  :root { --vf-blue:#4f8cff; --vf-cyan:#37d4c6; --vf-ink:#e8eefc; --vf-muted:#91a0bb; }
  .stApp { background: radial-gradient(circle at 80% 0%, #14213d 0, #0b1120 35%, #070b13 75%); }
  [data-testid="stSidebar"] { background: #0a0f1b; border-right: 1px solid #1d2940; }
  .block-container { max-width: 1440px; padding-top: 2rem; padding-bottom: 4rem; }
  h1, h2, h3 { letter-spacing: -0.025em; }
  .vf-eyebrow { color: var(--vf-cyan); text-transform: uppercase; letter-spacing: .16em;
                font-size: .72rem; font-weight: 700; margin-bottom: .35rem; }
  .vf-title { font-size: 2.65rem; line-height: 1.02; font-weight: 760; color: var(--vf-ink); }
  .vf-subtitle { color: var(--vf-muted); max-width: 760px; font-size: 1.02rem; margin-top: .7rem; }
  .vf-badge { display:inline-flex; align-items:center; padding:.32rem .72rem; border-radius:999px;
              font-size:.76rem; font-weight:700; letter-spacing:.04em; }
  .vf-pass { color:#7ce7bc; background:#10352d; border:1px solid #1f6856; }
  .vf-fail { color:#ff9f9f; background:#3b171e; border:1px solid #71303b; }
  .vf-warn { color:#ffd278; background:#3a2c12; border:1px solid #705822; }
  .vf-run { color:#9cc1ff; background:#142d55; border:1px solid #27508d; }
  [data-testid="stMetric"] { background:#0e1728; border:1px solid #202e47; padding:1rem;
                             border-radius:12px; min-height:112px; }
  [data-testid="stMetricLabel"] { color:#96a5bd; }
  [data-testid="stMetricValue"] { color:#edf3ff; }
  [data-testid="stDataFrame"] { border:1px solid #202e47; border-radius:10px; overflow:hidden; }
  div[data-testid="stExpander"] { border-color:#202e47; background:#0b1322; }
  .stButton > button[kind="primary"] { background:linear-gradient(90deg,#397cf4,#2ebdb2); border:0; }
  .vf-divider { height:1px; background:linear-gradient(90deg,#273754,transparent); margin:1.6rem 0; }
</style>
""", unsafe_allow_html=True)


@st.cache_resource(show_spinner=False)
def _library():
    from pyspice_openfoam_agent.library.loader import load_library
    return load_library()


def _valid_runs() -> list[str]:
    if not RUNS_DIR.exists():
        return []
    return sorted(
        (d.name for d in RUNS_DIR.iterdir()
         if d.is_dir() and (d / "state.json").exists()),
        reverse=True,
    )


def _safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", value.strip()).strip("-")
    return cleaned[:48] or "design"


def _fmt(value, suffix: str = "", scale: float = 1.0, digits: int = 2) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value) * scale:.{digits}f}{suffix}"
    except (TypeError, ValueError):
        return "—"


def _read_artifact(path: str | None) -> bytes | None:
    if not path:
        return None
    target = Path(path)
    return target.read_bytes() if target.is_file() else None


def _header() -> None:
    left, right = st.columns([5, 1])
    with left:
        st.markdown('<div class="vf-eyebrow">Multiphysics design workspace</div>',
                    unsafe_allow_html=True)
        st.markdown('<div class="vf-title">VoltForge</div>', unsafe_allow_html=True)
        st.markdown(
            '<div class="vf-subtitle">Configure one converter, validate the exact BOM '
            'across its electrical envelope, and inspect circuit and thermal evidence '
            'without leaving the workspace.</div>', unsafe_allow_html=True)
    with right:
        st.caption("ENGINEERING CORE")
        st.markdown("**v0.2 · deterministic**")
    st.markdown('<div class="vf-divider"></div>', unsafe_allow_html=True)


def _sidebar() -> str | None:
    st.sidebar.markdown("## ⚡ VoltForge")
    st.sidebar.caption("Design history")
    runs = _valid_runs()
    active = st.session_state.get("active_run")
    options = ["New design", *runs]
    index = options.index(active) if active in options else 0
    choice = st.sidebar.selectbox("Workspace", options, index=index,
                                  label_visibility="collapsed")
    if choice == "New design":
        if st.sidebar.button("＋ Start a new design", width="stretch"):
            st.session_state.pop("active_run", None)
            st.rerun()
        selected = active if active in runs else None
    else:
        selected = choice
        st.session_state["active_run"] = choice

    st.sidebar.markdown("---")
    st.sidebar.markdown("**Workflow**")
    st.sidebar.caption("1  Requirements & ranges")
    st.sidebar.caption("2  Sizing & real components")
    st.sidebar.caption("3  SPICE & control validation")
    st.sidebar.caption("4  Electro-thermal evidence")
    st.sidebar.caption("5  Auditable design package")
    st.sidebar.markdown("---")
    st.sidebar.caption("Full OpenFOAM CHT requires the provided container. Reduced thermal works locally.")
    return selected


def _uploaded_request() -> tuple[DesignRequest | None, str | None]:
    uploaded = st.file_uploader("Load a design request", type=["yaml", "yml", "json"],
                                help="Uses the same strict schema as the CLI.")
    if uploaded is None:
        return None, None
    try:
        text = uploaded.getvalue().decode("utf-8")
        raw = json.loads(text) if uploaded.name.lower().endswith(".json") else yaml.safe_load(text)
        return DesignRequest.model_validate(raw), None
    except Exception as exc:
        return None, str(exc)


def _request_form() -> tuple[DesignRequest | None, str]:
    st.markdown("## New design")
    st.caption("Define the acceptance contract first. Maximum load is used for sizing and thermal sign-off.")

    upload_request, upload_error = _uploaded_request()
    if upload_error:
        st.error(f"Configuration is invalid: {upload_error}")
    if upload_request is not None:
        c1, c2 = st.columns([4, 1])
        c1.success(f"Loaded `{upload_request.name}` · schema v{upload_request.schema_version}")
        if c2.button("Run loaded config", type="primary", width="stretch"):
            return upload_request, "deterministic"

    with st.form("design_request", border=True):
        top_a, top_b, top_c = st.columns([2, 1, 1])
        name = top_a.text_input("Design name", "12v-to-5v-5a")
        topology = top_b.selectbox("Topology", ["auto", "buck", "boost", "buck_boost"])
        mode = top_c.selectbox("Coordinator", ["deterministic", "agent / OpenRouter"])

        st.markdown("#### Electrical envelope")
        v1, v2, v3, v4 = st.columns(4)
        vin_min = v1.number_input("Vin minimum (V)", 0.1, 400.0, 10.8, 0.1)
        vin_nom = v2.number_input("Vin typical (V)", 0.1, 400.0, 12.0, 0.1)
        vin_max = v3.number_input("Vin maximum (V)", 0.1, 400.0, 13.2, 0.1)
        vout = v4.number_input("Vout (V)", 0.1, 100.0, 5.0, 0.1)

        i1, i2, i3, i4 = st.columns(4)
        iout_min = i1.number_input("Load minimum (A)", 0.01, 100.0, 1.0, 0.1)
        iout_nom = i2.number_input("Load typical (A)", 0.01, 100.0, 3.0, 0.1)
        iout_max = i3.number_input("Load maximum (A)", 0.01, 100.0, 5.0, 0.1)
        fsw_khz = i4.number_input("Switching frequency (kHz)", 50.0, 1000.0, 500.0, 25.0)

        l1, l2, l3, l4 = st.columns(4)
        ripple_mv = l1.number_input("Max output ripple (mV)", 1.0, 1000.0, 50.0, 5.0)
        ripple_ratio = l2.slider("Inductor ripple ratio", 0.10, 0.60, 0.30, 0.05)
        min_eff_pct = l3.number_input("Minimum efficiency (%)", 0.0, 99.9, 90.0, 0.5,
                                      help="Set to 0 to make efficiency informational.")
        pm_deg = l4.number_input("Minimum phase margin (°)", 10.0, 90.0, 45.0, 1.0)

        st.markdown("#### Thermal and verification")
        t1, t2, t3, t4 = st.columns(4)
        tj_max = t1.number_input("Maximum junction temperature (°C)", 50.0, 200.0, 125.0, 5.0)
        airflow = t2.number_input("Airflow (m/s)", 0.0, 20.0, 1.0, 0.1)
        thermal_model = t3.selectbox("Thermal evidence", ["reduced", "full", "none"])
        fidelity = t4.selectbox("CHT mesh fidelity", ["balanced", "fast", "high"],
                                disabled=thermal_model != "full")
        q1, q2, q3 = st.columns(3)
        verify_vin = q1.checkbox("Verify input range", True)
        verify_load = q2.checkbox("Verify load range", True)
        run_control = q3.checkbox("Design and verify control loop", True)

        lib = _library()
        with st.expander("Component policy · optional overrides"):
            p1, p2, p3 = st.columns(3)
            mosfet = p1.selectbox("MOSFET", ["Automatic", *sorted(lib.mosfets)])
            inductor = p2.selectbox("Inductor", ["Automatic", *sorted(lib.inductors)])
            capacitor = p3.selectbox("Capacitor", ["Automatic", *sorted(lib.capacitors)])

        submitted = st.form_submit_button("Synthesize and validate", type="primary",
                                          width="stretch")

    if not submitted:
        return None, mode
    try:
        request = DesignRequest(
            name=name,
            electrical=ElectricalRequirements(
                input_voltage_v=OperatingRange(minimum=vin_min, nominal=vin_nom, maximum=vin_max),
                output_voltage_v=vout,
                output_current_a=OperatingRange(
                    minimum=iout_min, nominal=iout_nom, maximum=iout_max),
                switching_frequency_hz=fsw_khz * 1e3,
                max_output_ripple_v=ripple_mv / 1e3,
                inductor_ripple_ratio=ripple_ratio,
                min_efficiency=(min_eff_pct / 100.0 if min_eff_pct else None),
                min_phase_margin_deg=pm_deg,
                topology=topology,
            ),
            thermal=ThermalRequirements(
                max_junction_temperature_c=tj_max,
                ambient_temperature_c=25.0,
                airflow_m_s=airflow,
            ),
            verification=VerificationPlan(
                run_control_loop=run_control,
                run_spice=True,
                verify_input_range=verify_vin,
                verify_load_range=verify_load,
                thermal_model=thermal_model,
                full_thermal_fidelity=fidelity,
            ),
            components=ComponentPolicy(
                mosfet=None if mosfet == "Automatic" else mosfet,
                inductor=None if inductor == "Automatic" else inductor,
                capacitor=None if capacitor == "Automatic" else capacitor,
            ),
        )
        return request, "openrouter" if mode.startswith("agent") else "deterministic"
    except ValidationError as exc:
        st.error(f"The design request is contradictory or incomplete: {exc}")
        return None, mode


def _run_background(request_data: dict, mode: str, run_id: str) -> None:
    request = DesignRequest.model_validate(request_data)
    run_dir = RUNS_DIR / run_id
    try:
        if mode == "deterministic":
            from pyspice_openfoam_agent.workflow.runner import run_design_request
            run_design_request(request, run_dir)
        else:
            from pyspice_openfoam_agent.orchestrator.graph import run_agent
            run_agent(request.to_task_spec(), run_dir)
    except Exception as exc:
        RunState(run_dir).finish(None, error=str(exc))


def _launch(request: DesignRequest, mode: str) -> str:
    run_id = f"{_safe_name(request.name)}_{uuid.uuid4().hex[:6]}"
    run_dir = RUNS_DIR / run_id
    RunState(run_dir).init(request.to_task_spec(), max_steps=14)
    thread = threading.Thread(
        target=_run_background,
        args=(request.model_dump(mode="json"), mode, run_id),
        daemon=True,
    )
    thread.start()
    st.session_state["active_run"] = run_id
    return run_id


def _badge(state: dict, validation: dict) -> None:
    status = state.get("status")
    verdict = validation.get("verdict")
    if status == "running":
        label, style = "SIMULATION RUNNING", "vf-run"
    elif status == "error":
        label, style = "RUN ERROR", "vf-fail"
    elif verdict == "passed":
        label, style = "VALIDATED", "vf-pass"
    elif verdict == "failed":
        label, style = "REQUIREMENTS FAILED", "vf-fail"
    else:
        label, style = "EVIDENCE INCOMPLETE", "vf-warn"
    st.markdown(f'<span class="vf-badge {style}">{label}</span>', unsafe_allow_html=True)


def _pipeline(state: dict) -> None:
    history = state.get("history", [])
    complete = sum(1 for h in history if h.get("ok"))
    maximum = max(int(state.get("max_steps", 1)), 1)
    st.progress(min(complete / maximum, 1.0), text=f"Pipeline · {complete} completed stages")
    if state.get("error"):
        st.error(state["error"])
    labels = [f"{'✓' if h.get('ok') else '×'} {h.get('tool', '?').replace('_', ' ')}"
              for h in history]
    if labels:
        st.caption("  ·  ".join(labels))


def _summary_metrics(artifacts: dict) -> None:
    spice = artifacts.get("spice") or {}
    control = artifacts.get("control_loop") or {}
    reduced = artifacts.get("electro_thermal") or {}
    thermal = artifacts.get("thermal") or {}
    tj_map = thermal.get("tj_per_device_C") or {}
    tj = max(tj_map.values()) if tj_map else reduced.get("final_tj_C")
    cols = st.columns(5)
    cols[0].metric("Efficiency", _fmt(spice.get("efficiency"), "%", 100))
    cols[1].metric("Output ripple", _fmt(spice.get("ripple_V"), " mV", 1000))
    cols[2].metric("Total loss", _fmt(spice.get("losses_W"), " W"))
    cols[3].metric("Phase margin", _fmt(control.get("phase_margin_deg"), "°"))
    cols[4].metric("Junction temperature", _fmt(tj, " °C"))


def _validation_panel(validation: dict) -> None:
    st.markdown("### Requirements verdict")
    if not validation:
        st.info("The acceptance report is created when the pipeline finalizes.")
        return
    rows = [{
        "": {"passed": "✓", "failed": "×", "not_run": "—"}.get(c.get("status"), "—"),
        "Requirement": c.get("requirement"),
        "Observed": json.dumps(c.get("observed"), ensure_ascii=False),
        "Margin": c.get("margin"), "Unit": c.get("unit"), "Evidence": c.get("evidence"),
    } for c in validation.get("checks", [])]
    if rows:
        st.dataframe(rows, width="stretch", hide_index=True)
    for note in validation.get("limitations", []):
        st.warning(note, icon="⚠️")


def _circuit_panel(artifacts: dict) -> None:
    sizing = artifacts.get("sizing") or {}
    components = artifacts.get("components") or {}
    st.markdown("### Circuit and BOM")
    if not components:
        st.info("Component selection has not completed yet.")
        return
    c1, c2 = st.columns([3, 2])
    with c1:
        schematic = artifacts.get("schematic_png")
        if schematic and Path(schematic).exists():
            st.image(schematic, width="stretch")
        else:
            st.caption("The schematic is rendered after electrical simulation.")
    with c2:
        st.markdown(f"**{str(sizing.get('topology', '—')).replace('_', ' ').title()} topology**")
        st.dataframe([{"Role": role.replace("_", " ").title(), "Part": part}
                      for role, part in components.items() if part],
                     width="stretch", hide_index=True)
        st.caption(f"Duty {sizing.get('D', 0):.3f} · Lmin {_fmt(sizing.get('L_min_H'), ' µH', 1e6)} · "
                   f"Cmin {_fmt(sizing.get('C_min_F'), ' µF', 1e6)}")


def _envelope_panel(artifacts: dict) -> None:
    st.markdown("### Operating envelope")
    sweeps = artifacts.get("sweeps") or {}
    if not sweeps:
        st.info("Range evidence appears after the requested corner simulations complete.")
        return
    for key, label in (("vin", "Input-voltage sweep"), ("load", "Load-current sweep")):
        sweep = sweeps.get(key)
        if sweep:
            st.markdown(f"**{label}** · {'fixed BOM' if sweep.get('fixed_bom') else 'BOM not proven'}")
            st.dataframe(sweep.get("points", []), width="stretch", hide_index=True)


def _thermal_panel(artifacts: dict) -> None:
    st.markdown("### Thermal evidence")
    reduced = artifacts.get("electro_thermal") or {}
    thermal = artifacts.get("thermal") or {}
    if reduced:
        c1, c2, c3 = st.columns(3)
        c1.metric("Reduced-model Tj", _fmt(reduced.get("final_tj_C"), " °C"))
        c2.metric("Iterations", reduced.get("iterations", "—"))
        c3.metric("Operating load", _fmt(reduced.get("iout_A"), " A"))
    if thermal:
        st.markdown("**OpenFOAM CHT per-device temperatures**")
        st.dataframe([{"Region": k, "Tj (°C)": v}
                      for k, v in (thermal.get("tj_per_device_C") or {}).items()],
                     width="stretch", hide_index=True)
        image = artifacts.get("tj_multiview_png") or artifacts.get("tj_png")
        if image and Path(image).exists():
            st.image(image, width="stretch")
        html = artifacts.get("tj_3d_html")
        if html and Path(html).exists():
            with st.expander("Interactive thermal field"):
                st.components.v1.html(Path(html).read_text(encoding="utf-8"), height=620)
    elif not reduced:
        st.info("No thermal evidence is available yet.")


def _downloads(state: dict, artifacts: dict) -> None:
    st.markdown("### Engineering package")
    final = state.get("final") or {}
    files = [
        ("Design request", final.get("design_request"), "design_request.json", "application/json"),
        ("Validation report", final.get("validation_report"), "validation_report.json", "application/json"),
        ("Manifest", final.get("manifest"), "manifest.json", "application/json"),
        ("SPICE netlist", artifacts.get("netlist"), "design.cir", "text/plain"),
    ]
    for col, (label, path, filename, mime) in zip(st.columns(4), files):
        data = _read_artifact(path)
        col.download_button(label, data=data or b"", file_name=filename, mime=mime,
                            disabled=data is None, width="stretch")
    wave = artifacts.get("waveforms_png")
    if wave and Path(wave).exists():
        with st.expander("Electrical waveform evidence"):
            st.image(wave, width="stretch")
    netlist = artifacts.get("netlist")
    if netlist and Path(netlist).exists():
        with st.expander("Inspect generated SPICE netlist"):
            st.code(Path(netlist).read_text(encoding="utf-8"), language="text")


def _compare_runs() -> None:
    runs = _valid_runs()
    if len(runs) < 2:
        return
    with st.expander("Compare previous designs"):
        chosen = st.multiselect("Runs", runs, default=runs[:2], max_selections=5)
        rows = []
        for run_id in chosen:
            state = RunState(RUNS_DIR / run_id).read() or {}
            art = state.get("artifacts") or {}
            spice, control = art.get("spice") or {}, art.get("control_loop") or {}
            rows.append({
                "Run": run_id, "Verdict": (art.get("validation") or {}).get("verdict"),
                "Topology": (art.get("sizing") or {}).get("topology"),
                "Efficiency": spice.get("efficiency"),
                "Ripple (mV)": (spice.get("ripple_V") or 0) * 1e3,
                "PM (°)": control.get("phase_margin_deg"),
                "Tj (°C)": (art.get("electro_thermal") or {}).get("final_tj_C"),
            })
        if rows:
            st.dataframe(rows, width="stretch", hide_index=True)


def _dashboard(run_id: str, state: dict) -> None:
    artifacts = state.get("artifacts") or {}
    final_artifacts = ((state.get("final") or {}).get("artifacts") or {})
    validation = artifacts.get("validation") or final_artifacts.get("validation", {})
    h1, h2 = st.columns([4, 1])
    with h1:
        st.markdown(f"## {run_id}")
        _badge(state, validation)
    with h2:
        if st.button("New design", width="stretch"):
            st.session_state.pop("active_run", None)
            st.rerun()
    _pipeline(state)
    _summary_metrics(artifacts)
    for renderer in (_validation_panel, _circuit_panel, _envelope_panel, _thermal_panel):
        st.markdown('<div class="vf-divider"></div>', unsafe_allow_html=True)
        renderer(validation if renderer is _validation_panel else artifacts)
    st.markdown('<div class="vf-divider"></div>', unsafe_allow_html=True)
    _downloads(state, artifacts)
    _compare_runs()


def main() -> None:
    _header()
    selected = _sidebar()
    active = st.session_state.get("active_run") or selected
    state = RunState(RUNS_DIR / active).read() if active else None

    if state:
        _dashboard(active, state)
    else:
        request, mode = _request_form()
        if request is not None:
            run_id = _launch(request, mode)
            st.toast(f"Started {run_id}")
            st.rerun()

    if state and state.get("status") == "running":
        import time
        time.sleep(2)
        st.rerun()


if __name__ == "__main__":
    main()
