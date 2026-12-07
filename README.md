<div align="center">

# EDA Circuit Design · PySpice–OpenFOAM Agent

**Design and simulate a DC–DC converter from a versioned electrical and thermal spec.**

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-257DE0)](pyproject.toml) [![PySpice 1.5](https://img.shields.io/badge/PySpice-1.5-7661C8)](pyproject.toml) [![OpenFOAM v2406](https://img.shields.io/badge/OpenFOAM-v2406-007D6E)](docker/Dockerfile) [![MIT license](https://img.shields.io/badge/License-MIT-172B4D)](LICENSE)

[Design workflow](#design-workflow) · [Hardware comparison](#hardware-comparison) · [Run locally](#run-locally) · [Read the verdict](#read-the-verdict)

</div>

**The problem.** Engineers spend considerable time iterating between component selection, electrical simulation, and thermal analysis. A change in the input voltage, load, or switching devices can require another round of waveform checks, loss calculations, and temperature estimates. Bringing those results together to decide whether a design meets its requirements adds further work.

**Our solution.** We built **VoltForge**, an agentic system that prepares converter designs, runs electrical and thermal checks, and brings the evidence into one verification report. The workflow grounds its decisions in circuit equations, device-loss models, and heat transfer. Engineers specify the operating range and acceptance limits, then inspect the simulated behavior and the result for each requirement. [Engineering workflow](src/pyspice_openfoam_agent/workflow/runner.py) · [Verification logic](src/pyspice_openfoam_agent/workflow/validation.py)

| LM27402 buck | LM5175 buck–boost |
| --- | --- |
| [![LM27402 measured and simulated efficiency against output current](validation/evms/lm27402_evm/overlay_lm27402_evm.png)](validation/evms/lm27402_evm/overlay_lm27402_evm.png) | [![LM5175 measured and simulated efficiency against output current](validation/evms/lm5175evm_hd/overlay_lm5175evm_hd.png)](validation/evms/lm5175evm_hd/overlay_lm5175evm_hd.png) |
| [TI user’s guide, Figure 6-1](validation/evms/lm27402_evm/source_pdf/snva406.pdf) | [TI user’s guide, Figure 5](validation/evms/lm5175evm_hd/source_pdf/snvu439.pdf) |

*The overlays compare simulated efficiency with digitized TI hardware measurements. Mean absolute error is **0.22 percentage points** for the buck board and **2.47 percentage points** for the buck–boost board across their matched load points.* [Comparison results](validation/error_report.md)

## Design workflow

A converter that delivers 5 V at nominal input can still exceed its ripple limit when the load changes. In the example request, the supply spans **10.8–13.2 V**, the load spans **1–5 A**, and the output ripple must stay below **50 mV**. Selecting an inductor and a pair of MOSFETs is only part of the job. The engineer also needs to see at which operating points the circuit met those limits and how closely the model tracks hardware. [Example request](configs/example.yaml)

VoltForge turns those limits into a candidate buck, boost, or four-switch non-inverting buck–boost design. It sizes the power stage, selects catalog parts, and builds a SPICE netlist. The requested checks combine ngspice waveforms, a loss model, feedback-loop margins, and either a reduced thermal model or an OpenFOAM conjugate heat-transfer (CHT) solve. The deterministic CLI and optional LangGraph/OpenRouter coordinator use the same engineering tools. [Workflow runner](src/pyspice_openfoam_agent/workflow/runner.py) · [Netlist builder](src/pyspice_openfoam_agent/netlist/builder.py) · [Tool implementations](src/pyspice_openfoam_agent/orchestrator/tools.py)

![The example request feeds a simplified synchronous buck stage, three engineering checks, and a per-requirement report.](docs/figures/converter-workflow.svg)

*Figure 1. The schematic shows the switching pair and output filter for the example buck. The implementation also models component losses. Electrical, control, and thermal checks supply different evidence for the same design.* [Example inputs](configs/example.yaml) · [Detailed architecture](diagram.png) · [Report logic](src/pyspice_openfoam_agent/workflow/validation.py)

## Hardware comparison

To evaluate efficiency, the validation harness injects the Texas Instruments evaluation board’s parts and compares simulation with a digitized efficiency curve at matching loads. Both boards use **12 V input**. Holding the parts fixed lets the comparison test the electrical model independently of automatic part selection. [Fixed-design harness](validation/scripts/inject_fixed_design.py) · [Validation method](validation/README.md)

| Reference board | Operating point | Matched loads | Mean absolute error | Largest signed discrepancy |
| --- | --- | ---: | ---: | ---: |
| LM27402 EVM, synchronous buck | 12 V → 1.5 V at 300 kHz | 17 | **0.22 pp** | +0.81 pp at 3 A |
| LM5175EVM-HD, four-switch buck–boost | 12 V → 12 V at 400 kHz | 10 | **2.47 pp** | −2.97 pp at 5.5 A |

At 3 A the buck model predicts **93.50%** efficiency against the board’s **92.69%**. The buck–boost model underpredicts all ten loads at the 12 V transition condition. The source of that discrepancy remains open. The board guides omit ambient temperature and airflow for these traces, so the comparisons establish electrical efficiency evidence only. A matching boost-board comparison is also open. [Full error report](validation/error_report.md) · [Candidate boost boards](validation/evms/REJECTED.md)

## Run locally

From the repository root, activate a Python 3.10+ virtual environment. Install the package and validate the example request. Schema validation runs without launching a solver.

```bash
python -m pip install -e ".[dev]"
converter-agent validate-config configs/example.yaml
```

For simulation, install the **ngspice executable and shared library**. The example uses the reduced thermal model and runs on a host with ngspice. Run it from the CLI, or open the Streamlit workspace to inspect the circuit, bill of materials, and range checks.

```bash
converter-agent run configs/example.yaml --run-dir runs/my_design
streamlit run ui/app.py
```

The deterministic workflow runs locally without credentials. For optional OpenRouter coordination in the UI, copy `.env.example` to `.env` and set `OPENROUTER_API_KEY`. [CLI](src/pyspice_openfoam_agent/cli.py) · [Streamlit workspace](ui/app.py) · [Example environment](.env.example)

<details>
<summary><strong>Windows ngspice and full OpenFOAM setup</strong></summary>

For Windows with PySpice 1.5, place `ngspice.dll` and its runtime dependencies under `.venv/Lib/site-packages/PySpice/Spice/NgSpice/Spice64_dll/dll-vs/`. Preserve the Windows package’s `share/ngspice` and `lib/ngspice` trees and put the ngspice executable on `PATH`. [PySpice runner](src/pyspice_openfoam_agent/spice/runner.py)

For full CHT, set `verification.thermal_model` to `full` in your request and use the OpenFOAM v2406 container. These commands build the image and exercise a full thermal smoke run across the three topology cases. [Container definition](docker/Dockerfile) · [Compose service](docker/docker-compose.yml) · [Smoke runner](scripts/topology_smoke.py)

```bash
docker compose -f docker/docker-compose.yml build
docker compose -f docker/docker-compose.yml run --rm -v pyspice_runs:/workspace/runs agent python3 scripts/topology_smoke.py --thermal
```

</details>

## Read the verdict

Start with `runs/my_design/validation_report.json`. Its verdict is `failed` when a requirement fails and `incomplete` when evidence needed to pass is missing. For each numerical check, inspect the limit, observed value, margin, and evidence. The input and load sweeps check the two axes separately. A pass covers the sampled points. Other voltage–load combinations require additional runs. Thermal evidence currently assumes **25 °C ambient**. [Verdict and coverage rules](src/pyspice_openfoam_agent/workflow/validation.py)

| Artifact | What to inspect |
| --- | --- |
| `design_request.json` | Normalized operating range and acceptance limits |
| `design.json` | Selected parts and canonical design |
| `validation_report.json` | Verdict, individual checks, sweep coverage, and limitations |
| `manifest.json` | Index of electrical and thermal artifacts |
| `llm_provenance.jsonl` | Prompts and responses when agent calls are used |

## Reproduce the comparison

With the Python package installed, regenerate the evaluation report and the original efficiency overlays from the checked-in CSVs. This step uses the saved measurements and simulations and runs without ngspice or OpenFOAM.

```bash
python validation/scripts/compute_error_report.py
```

For a fresh experiment, the digitizer reads vector traces from the TI PDFs and requires `pymupdf`. The point runner needs ngspice, appends to each board’s `sim_results.csv`, and skips loads already present. Use a disposable checkout and move the existing simulation CSVs aside before rerunning. The buck–boost comparison uses 1–5.5 A at 0.5 A intervals. [Digitizer](validation/scripts/digitize_efficiency.py) · [Point runner](validation/scripts/run_matched_points.py) · [Error calculation](validation/scripts/compute_error_report.py)

<details>
<summary><strong>Fresh simulation and development checks</strong></summary>

```bash
python -m pip install pymupdf
python validation/scripts/digitize_efficiency.py lm27402_evm
python validation/scripts/digitize_efficiency.py lm5175evm_hd
python validation/scripts/run_matched_points.py lm27402_evm
python validation/scripts/run_matched_points.py lm5175evm_hd 1,1.5,2,2.5,3,3.5,4,4.5,5,5.5
python validation/scripts/compute_error_report.py
```

Run the request and reporting tests, then the full suite and the three-topology smoke test in the configured host environment.

```bash
python -m pytest tests/unit/test_workflow_product.py -q
python -m pytest tests -q
python scripts/topology_smoke.py
```

[Host CI workflow](.github/workflows/ci.yml) · [Recorded CI run](https://github.com/abdul-basit-ai/Circuit-Design-Agent/actions/runs/39478360442)

</details>

[Source map](PROJECT_STRUCTURE.md) · [Engineering report](report/dc_dc_agent_report.tex) · [Audit](AUDIT.md) · [Development plan](updated_project_goals.md) · [MIT license](LICENSE)
