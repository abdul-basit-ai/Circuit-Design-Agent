<div align="center">

# EDA Circuit Design · PySpice–OpenFOAM Agent

**Design and simulate a DC–DC converter from a versioned electrical and thermal spec.**

</div>

> **Problem.** A converter sized for its nominal operating point can miss its ripple, stability, or thermal limits as input voltage and load change. Can one workflow connect those requirements to the evidence used to check them?
>
> **Answer.** VoltForge converts a YAML or JSON request into a candidate circuit, runs electrical and thermal checks, and exports a report with the result, margin, and evidence for each requested check. A deterministic CLI and an optional LangGraph/OpenRouter coordinator drive the same engineering tools.
>
> **Evidence.** Against published TI evaluation-board efficiency curves, the electrical model recorded **0.22 percentage points mean absolute error across 17 buck load points** and **2.47 percentage points across 10 buck–boost load points**. Both comparisons use fixed reference parts and a single input voltage. [Read the error report](validation/error_report.md)

<div align="center">

[Evidence](#how-the-model-compares-with-hardware) · [Pipeline](#what-a-run-does) · [Run locally](#run-locally) · [Outputs](#read-the-run) · [Developer guide](#developer-guide)

</div>

## How the model compares with hardware

<p align="center">
  <img src="validation/evms/lm27402_evm/overlay_lm27402_evm.png" width="640" alt="Measured and simulated efficiency against output current for the LM27402 buck evaluation board">
</p>

The chart pairs simulated efficiency with a digitized curve from TI's LM27402 evaluation-board guide. Its worst mismatch is at 3 A, where the model is **0.81 percentage points optimistic**. [Buck measurement source](validation/evms/lm27402_evm/source_pdf/snva406.pdf)

| Topology | Reference operating point | Matched loads | Mean absolute error | Worst signed error |
| --- | --- | ---: | ---: | ---: |
| Synchronous buck | LM27402 EVM, 12 V → 1.5 V at 300 kHz | 17 | **0.22 pp** | **+0.81 pp** at 3 A |
| Four-switch non-inverting buck–boost | LM5175EVM-HD, 12 V → 12 V at 400 kHz | 10 | **2.47 pp** | **−2.97 pp** at 5.5 A |
| Synchronous boost | No qualifying reference selected in the documented search | — | — | — |

Signed error is simulated minus digitized measured efficiency. The digitization uncertainty is **±0.3 pp**. The buck–boost model underpredicted all ten points, and the residual at this transition condition remains unexplained. The evaluation-board comparisons cover electrical efficiency. They use injected BOMs, so automatic part selection, temperature accuracy, and generalization across the full operating envelope still need separate evidence. [Buck–boost overlay](validation/evms/lm5175evm_hd/overlay_lm5175evm_hd.png) · [Methods and limitations](validation/error_report.md) · [Reproduction guide](validation/README.md)

## What a run does

```mermaid
flowchart LR
    req["YAML or JSON request"] --> exec["Deterministic CLI or Streamlit"]
    exec --> size["Size the circuit<br/>and select catalog parts"]
    size --> net["Build and lint<br/>the SPICE netlist"]
    net --> elec["Simulate waveforms,<br/>losses and input/load sweeps"]
    elec --> ctrl["Check feedback-loop<br/>stability margins"]
    elec --> therm["Estimate device temperatures<br/>with reduced or full CHT"]
    ctrl --> report["Requirement report<br/>and design artifacts"]
    therm --> report
    classDef input fill:#e8f4ff,stroke:#24649c,color:#143957
    classDef electric fill:#eaf7ed,stroke:#2b7c51,color:#153c2c
    classDef thermal fill:#fff0df,stroke:#aa5d2a,color:#583016
    classDef output fill:#eee9ff,stroke:#634da0,color:#322558
    class req,exec input
    class size,net,elec,ctrl electric
    class therm thermal
    class report output
```

- **Electrical.** Analytical sizing and feasibility screening feed a curated component library and netlist builder. PySpice/ngspice supplies transient waveforms, ripple, efficiency, and device losses. A Type III compensator stage checks phase and gain margins.
- **Thermal.** The reduced-order model estimates junction temperatures for screening. The full tier builds an OpenFOAM v2406 conjugate heat-transfer (CHT) case. The tool layer also supports thermal mitigation and NSGA-II candidate exploration.
- **Coordination.** The CLI follows a scripted plan. The optional OpenRouter mode in Streamlit coordinates through LangGraph. The simulator and engineering tools supply the values used in the validation report. [Detailed architecture](diagram.png) · [Diagram source](docs/architecture.mmd)

## Run locally

Use Python 3.10+ and an activated virtual environment. The first command checks the request schema without running a simulation.

```bash
python -m pip install -e ".[dev]"
converter-agent validate-config configs/example.yaml
```

The example targets **5 V output from 10.8–13.2 V input** at **1–5 A load** and **500 kHz**, with a **50 mV** ripple limit. Once the ngspice command and shared library are available, run the deterministic workflow or launch the VoltForge workspace. The configured reduced thermal tier runs without OpenFOAM.

```bash
converter-agent run configs/example.yaml --run-dir runs/my_design
streamlit run ui/app.py
```

The UI accepts a YAML/JSON request or guided range entry and shows the verdict, circuit and BOM, range evidence, thermal results, and downloadable artifacts. For optional agent coordination, copy [the example environment](.env.example) to `.env` and set `OPENROUTER_API_KEY` locally. Leave the UI in deterministic mode for local runs without credentials. [Example request](configs/example.yaml) · [CLI](src/pyspice_openfoam_agent/cli.py) · [Streamlit app](ui/app.py)

<details>
<summary><strong>ngspice and OpenFOAM setup</strong></summary>

The host needs the ngspice executable on `PATH` for netlist linting and the ngspice shared library for transients. For Windows with PySpice 1.5, place `ngspice.dll` and its runtime dependencies under `.venv/Lib/site-packages/PySpice/Spice/NgSpice/Spice64_dll/dll-vs/`. Preserve the Windows package's `share/ngspice` and `lib/ngspice` trees. [PySpice runner](src/pyspice_openfoam_agent/spice/runner.py)

For full CHT, use the supplied Docker image, which includes OpenFOAM v2406, `blockMesh`, and `chtMultiRegionSimpleFoam`. Set `thermal_model: full` under `verification` in your request when you want that tier. The second command exercises the three representative topology cases with CHT. The named volume keeps solver files on container-native storage.

```bash
docker compose -f docker/docker-compose.yml build
docker compose -f docker/docker-compose.yml run --rm -v pyspice_runs:/workspace/runs agent python3 scripts/topology_smoke.py --thermal
```

[Dockerfile](docker/Dockerfile) · [Compose service](docker/docker-compose.yml)

</details>

## Read the run

| Artifact | What it contains |
| --- | --- |
| `design_request.json` | Normalized inputs and acceptance limits |
| `design.json` | Canonical design and selected catalog parts |
| `validation_report.json` | `passed`, `failed`, or `incomplete` verdict with per-check limits, values, margins, and evidence |
| `manifest.json` | Index of the generated run artifacts |
| `llm_provenance.jsonl` | Prompt and response records for agent calls when used |

The range checks sweep input voltage and load independently. A passing range report covers the requested points on those two axes. A full voltage-by-load matrix remains outside that evidence. Reduced thermal results carry their model-fidelity limit. The current thermal solver evidence assumes **25 °C ambient**, which the report flags when the request specifies a different value. [Verdict logic](src/pyspice_openfoam_agent/workflow/validation.py)

## Developer guide

```bash
python -m pytest tests/unit/test_workflow_product.py -q
python -m pytest tests -q
python scripts/topology_smoke.py
```

The first command exercises request validation, coverage and verdict logic. The topology smoke runs the engineering tool layer for buck, boost, and buck–boost with ngspice. The Linux host CI run for `71e49e3` recorded **221 passed, 10 skipped**, and all three topology smoke cases passed with the full CHT stage disabled. [Workflow and test log](https://github.com/abdul-basit-ai/Pyspice-Openfoam-agent/actions/runs/39478360442) · [Smoke runner](scripts/topology_smoke.py)

[Source map](PROJECT_STRUCTURE.md) · [Audit](AUDIT.md) · [Engineering report](report/dc_dc_agent_report.tex) · [Development plan](updated_project_goals.md) · [MIT license](LICENSE)
