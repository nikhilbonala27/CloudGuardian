# CloudGuardian

CloudGuardian is a read-only, agentic Kubernetes resource optimization tool. It investigates CPU and memory utilization, identifies rightsizing opportunities, checks operational risks, and generates validated YAML patch recommendations without modifying the cluster.

**Tech stack:** Python · LangGraph · MCP · Ollama · FastAPI · Kubernetes · Prometheus

## Features

- Goal-driven investigations with a local LLM and LangGraph orchestration.
- MCP tools for Kubernetes inventory, historical metrics, HPA configuration, and container health.
- Deterministic CPU and memory sizing with safety checks for spikes, throttling, restarts, and missing telemetry.
- Validated, request-only YAML patch generation.
- Web dashboard with streaming tool execution traces, findings, and downloadable reports.
- Synthetic demo data, optional live cluster integration, automated tests, and agent evaluations.

## Architecture

```mermaid
flowchart TD
    A[Optimization goal] --> B[LangGraph agent]
    B -->|Select tools| C[MCP client]
    C --> D[MCP server]
    D --> E[Kubernetes and Prometheus]
    D --> F[Deterministic sizing and validation]
    E --> D
    F --> D
    D -->|Evidence| C
    C --> B
    B --> G[Findings and validated YAML drafts]
```

The LLM plans investigations and selects tools based on observed evidence. Python calculates resource recommendations, enforces validation rules, and generates YAML. The model cannot modify Kubernetes or bypass validation.

## Getting started

Requires Python 3.11 or later.

```bash
python -m venv .venv
```

Activate the virtual environment:

```powershell
# Windows
.\.venv\Scripts\Activate.ps1
```

```bash
# macOS / Linux
source .venv/bin/activate
```

Install dependencies and start the dashboard:

```bash
pip install -e ".[all]"
python -m cloudguardian serve
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000).

### Run a demo

```bash
python -m cloudguardian scan --source demo --output output
```

The synthetic demo analyzes seven workloads and identifies four with potential request reductions. No Kubernetes cluster or LLM is required for this scan.

To demonstrate the agent's LangGraph and MCP workflow without a model:

```bash
python -m cloudguardian investigate "Investigate checkout/payment-api and generate a validated patch" --planner scripted
```

Scripted mode is a reproducible workflow fixture, not an AI model.

### Run the local AI agent

Install [Ollama](https://ollama.com/download), start it, and pull a tool-capable model:

```bash
ollama pull qwen2.5:7b
python -m cloudguardian investigate "Optimize checkout/payment-api and assess scaling risks" --planner ollama
```

To enable Ollama in the web dashboard, set `CG_ENABLE_OLLAMA=1` in your shell before starting the server. No paid AI API is required.

### Connect a live cluster

A working Kubernetes context and Prometheus endpoint are required. Set `CG_KUBE_CONTEXT`, `CG_NAMESPACE`, and `CG_PROMETHEUS_URL` as appropriate, then run:

```bash
python -m cloudguardian scan --source live --output output
```

Use a read-only Kubernetes identity and sufficient historical telemetry. Sample local workloads and an example RBAC Role are provided in `demo/`.

## Tests and evaluation

```bash
python -m unittest discover -s tests -v
python -m cloudguardian eval --planner scripted
```

The prototype includes 36 automated tests and six scripted evaluation scenarios. Evaluation covers overprovisioning, HPA dependencies, historical spikes, incomplete telemetry, and multi-container workloads. GitHub Actions runs the tests and scripted evaluations automatically.

To evaluate an installed local LLM, use `python -m cloudguardian eval --planner ollama`.

## Limitations

CloudGuardian is a prototype. Synthetic and mocked integration tests do not establish production safety or live LLM accuracy. Resource reductions represent requested capacity, not guaranteed cloud-bill savings. All patch recommendations require human review.


## Customization and Extensibility

You can use AI coding assistants to configure CloudGuardian for your existing Kubernetes and Prometheus environment. To integrate an external LLM API or a different local model backend, modify or extend cloudguardian/planners.py without changing the core agent workflow, MCP tools, or optimization logic.