# Fledge — Project Overview

## What Is Fledge?

Fledge is an **AI-powered software build system** that automates the entire lifecycle of coding projects — from architectural planning through file generation, testing, and verification — using a **two-model orchestration architecture**. It is designed to dramatically reduce cloud API costs and token consumption by intelligently pairing a large cloud model with a small local model.

The core insight: instead of sending every coding task to an expensive cloud LLM like GPT-4 or Claude, Fledge uses a **large cloud model only for high-level architecture and review** while a **small local model (9B parameters, running via `opencode`)** handles the actual file writing and code generation. This shifts the bulk of token usage from expensive API calls to free local inference, cutting cloud costs by an estimated 60-80% on most projects.

---

## The Problem Fledge Solves

Modern AI-assisted coding tools send every code generation request to large cloud models. This creates three problems:

1. **High API costs** — A single project may require hundreds of generation calls, each costing fractions of a cent, adding up to $10-50+ per project for cloud API usage.
2. **Token waste** — Cloud models process massive context windows for every call, even for simple file writes. Much of this context (project structure, conventions, requirements) is redundant across steps.
3. **No quality verification** — Typical AI coding workflows generate code without automated verification. Errors propagate through the project and are only caught when the human runs the code.

Fledge solves all three by giving the small local model only the minimal context it needs (a single step's spec) and by embedding automated test witnesses at every checkpoint.

---

## Architecture

Fledge has three major subsystems:

### 1. The Planner (Cloud LLM)

Acting as **architect and reviewer**, this is a large cloud model (Kimi K2 via NVIDIA, or GLM-4) that:

- Analyzes a user's natural-language requirements
- Resolves all design decisions — exact libraries, file structure, data schemas, error handling patterns
- Decomposes the project into atomic typed steps (`write_file`, `edit_file`, `run_command`)
- Emits a structured `plan.json` containing every step's exact specification
- Inserts verification checkpoints at risk points (state combining, cross-file contracts, concurrent logic)
- When re-invoked at checkpoints, reviews the actual files on disk and either passes or issues corrective steps
- Handles escalations when the local executor gets stuck

A planner script (`kimi_plan.py` or `glm_plan.py`) sends the prompt to the cloud API and saves the plan to `plan.json`. The planner is **only called once** to generate the initial plan, then again **only at checkpoints** when verification fails — not for every file write.

### 2. The Executor (Local 9B Model)

Running via the `opencode` CLI tool, this is a **small local model** that:

- Receives exactly one step's spec at a time (never sees the full project)
- Has full filesystem access within the project directory
- Creates files, edits existing code, or runs shell commands
- Has a 2-attempt limit before escalating back to the planner
- The local model never makes architectural decisions — it is a pure generator

Because the executor runs locally, **every file write uses zero cloud API tokens**. The only cost is local inference (free on consumer hardware).

### 3. The Orchestrator (Non-AI Sequencer)

The orchestrator (`orchestrator.py` or `orchestrator_dva.py`) is a **pure Python script that makes zero AI calls itself**. It:

- Loads the `plan.json` and walks through steps sequentially
- For `write_file` / `edit_file` steps: pipes the spec to `opencode run --auto` (the local executor)
- For `run_command` steps: executes them directly via `subprocess` (pip installs, compiles, test runs)
- Auto-detects step statuses by verifying files on disk (checks existence, content, size)
- Handles auto-fix: if the local model creates a file in the wrong directory, the orchestrator finds and moves it
- At checkpoints: reads live file contents from disk and exports a payload for the planner to review
- On escalation (executor stuck): exports failure context for the planner to diagnose
- Persists state to `<plan>.state.json` after every step, enabling resume on interruption
- Implements retry logic with configurable attempts and timeouts

#### The DVA (Deterministic Verification Architecture)

`orchestrator_dva.py` is the advanced version that incorporates a full **deterministic verification engine**. Instead of asking a human or LLM to judge correctness, it runs **executable witnesses** — actual test commands with pass/fail predicates:

- **Witness Layers** (L0-L8): L0 (Syntax check), L1 (Import graph), L2 (Types), L3 (Unit tests), L4 (Property tests), L5 (Integration), L6 (E2E), L7 (Stateful), L8 (Mutation testing)
- **Traceability Matrix**: Maps every requirement to its witnesses. No requirement passes without a passing witness.
- **Contract Validation**: Before running checkpoint, validates the entire verification contract (environment, witnesses, traceability, verdict policy) against the DVA axioms.
- **Hermetic Execution**: Witnesses run in a controlled environment with seeded randomness (`PYTHONHASHSEED`), frozen time (`faketime` or `MOCK_CURRENT_TIME`), network blocking (`HTTPX_OFFLINE`), and minimal environment variables.
- **Bulletproof principles**: The DVA implements the Five Axioms of Deterministic Verification — Evidence over Interpretation (A1), Falsification (A2), Traceability (A3), LM Constraint (A4, the LLM never decides pass/fail), and Reproducibility (A5, same inputs = same verdict).

---

## The Final Product: LLM Distiller

The planned final product that Fledge is building is the **Prompt Distiller** — a desktop GUI application for systematically querying multiple LLM APIs in parallel and recording their outputs as a distillation dataset.

### Purpose

When training or fine-tuning smaller models (like the local executor), you need high-quality input/output pairs from larger "teacher" models. The Prompt Distiller automates this data collection process at scale.

### Key Features

**Multi-API Parallel Execution**
- Connects to any OpenAI-compatible API (Groq, OpenAI, Together AI, Anthropic via proxy, local vLLM instances, etc.)
- Runs multiple API configurations simultaneously, each potentially with a different model
- Per-API concurrency control (how many simultaneous requests per API key)

**Two Execution Modes**
- **Broadcast mode**: Every prompt is sent to every API. Use this to compare how different models respond to the same inputs (model comparison, quality benchmarking).
- **Distribute mode**: When multiple APIs share the same model (e.g., two Groq API keys both serving `llama-3.1-8b-instant`), prompts are partitioned via round-robin so no prompt hits the same model twice. This maximizes throughput for data collection without redundant responses.
- When APIs serve different models, each gets the full prompt list independently.

**Persistence & Resume**
- All configurations and results are stored in SQLite
- Sessions persist across application restarts
- If the app is closed mid-run, re-opening shows which prompts completed and which did not, and can resume

**Smart Error Handling**
- Exponential backoff with full jitter on transient errors (429 rate limits, 5xx server errors, network timeouts)
- Configurable max retries and backoff parameters
- Errors are recorded per prompt per API, not fatal to the session

**GUI Dashboard (PySide6/Qt)**
- Prompt editor: multiline text input, one prompt per line, with file loading
- API configuration table: add/edit/remove API entries with base URL, API key, model selection, token limits
- Live progress table: per-(api, prompt) view showing pending/running/done/error status
- Real-time progress bar and log output
- Export to CSV and JSONL for downstream fine-tuning pipelines

**Cost & Token Optimization (Core Design Goal)**
- By running the local executor for code generation, Fledge avoids cloud API calls for every file write
- The planner is called once for architecture and only re-invoked at failed checkpoints
- Token usage is proportional to project complexity, not project size — a 100-file project costs roughly the same as a 10-file project at the planning layer
- The Distiller itself helps users build high-quality training datasets from cheap/free API endpoints (Groq offers free tier), enabling local model fine-tuning without expensive data purchasing

---

## Target Audience

1. **Developers building with local LLMs** — Anyone fine-tuning small models (like Phi-3, Llama-3.1-8B, Mistral-7B) who needs large teacher-model distillation datasets
2. **Teams reducing AI infrastructure costs** — Organizations that want to shift from $/Mtoken cloud API spending to amortized local hardware costs
3. **Quality-conscious AI workflows** — Teams that need automated verification (test witnesses, traceability matrices) for AI-generated code, not just blind generation
4. **Prompt engineers** — Systematically testing how different models respond to the same prompts across multiple providers

---

## Technical Stack (Final)

| Component | Technology |
|---|---|
| GUI Framework | PySide6 (Qt for Python) with qasync |
| Async HTTP | httpx with anyio |
| Persistence | SQLite with WAL mode, thread-safe writer lock |
| Models | Pydantic dataclasses |
| Planning LLM | Kimi K2 or GLM-4 (cloud API) |
| Executor | Any opencode-compatible local model (9B params) |
| Orchestration | Pure Python, no AI calls |
| Verification | pytest, coverage.py, JUnit XML, mutation testing |
| Environment | Python 3.11+, Windows/Linux/macOS |

---

## How Distillation Relates to Reducing Cloud Dependence

The Prompt Distiller is Fledge's flagship use case because **distillation is the mechanism that breaks cloud API dependence**. Here is the flywheel:

1. **Initial state**: You rely on cloud APIs (GPT-4, Claude) for coding help
2. **Distillation**: You use the Prompt Distiller to collect thousands of input/output pairs from cloud models, paying only for the API calls
3. **Fine-tuning**: You train a local model (like Llama-3.1-8B) on this dataset
4. **Local executor**: The fine-tuned local model now approximates the cloud model for coding tasks
5. **Fledge automation**: The Fledge orchestrator uses this local model as the executor, routing all code generation through it
6. **Loop**: The only remaining cloud calls are architecture reviews at checkpoints — a fraction of the original token count

The system is self-reinforcing: the more you distill, the better the local executor gets, the less you need cloud APIs.

---

## Project Evolution (for historical context)

The Fledge repository documents a progression through multiple iterations:

- **`orchestrator_v3.py`** → Early manual human-in-the-loop: prints prompts for the user to paste into opencode, collects verdicts via stdin
- **`orchestrator.py`** → Automated: pipes prompts directly to `opencode run --auto`, auto-detects status, exports payloads to files
- **`orchestrator_dva.py`** → Bulletproof DVA version: full verification contracts, witness execution, traceability enforcement, hermetic environments
- **`test_run/queue.py`** → Proof-of-concept job queue system for a planner prompt about concurrent job processing
- **`Test1`-`Test6`** → Iterative experiment directories comparing Base (single large model) vs Hybrid (two-model orchestration) outputs:
  - Test2: Job Queue System (both approaches succeeded)
  - Test3: SQL AST Builder (only Base succeeded; Hybrid returned wrong project)
  - Test4: CRDT Text Engine (only Base succeeded; Hybrid returned wrong project)
  - Test5: LLM Distiller v1 (CustomTkinter GUI, openai library, broadcast/distribute)
  - Test6: Prompt Distiller v2 (PySide6, httpx, SQLite persistence, proper partition algorithm)
- **`plan.json`** → The latest plan for the Prompt Distiller, with 13 steps, 9 requirements, 6 verification checkpoints, and a DVA verification contract at each stage

The latest plan in `plan.json` represents the complete, production-ready specification for the Prompt Distiller application.
