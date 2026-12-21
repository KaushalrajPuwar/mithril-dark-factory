<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/hero-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/hero-light.svg">
  <img alt="Mithril Dark Factory — Four-Seat Autonomous Software Factory" src="assets/hero-light.svg" width="100%">
</picture>

<br/>

![Stages](https://img.shields.io/badge/Stages-4%20%2F%204%20Isolated%20PASS-23473c?style=flat-square)
![Track](https://img.shields.io/badge/Track-Exposure-557c66?style=flat-square)
![Team](https://img.shields.io/badge/Team-ChickenPastry-202a24?style=flat-square)
![Runtime](https://img.shields.io/badge/Runtime-Python%203.13%20Stdlib%20%C2%B7%200%20Deps-23473c?style=flat-square)
![Harnesses](https://img.shields.io/badge/Harnesses-Codex%20%2B%20OpenCode-754369?style=flat-square)
![Total Spend](https://img.shields.io/badge/Measured%20Spend-%2430.24%20Total-a5651d?style=flat-square)
[![Demo Video](https://img.shields.io/badge/Demo%20Video-Watch%20on%20YouTube%20(4%3A37)-c84b31?style=flat-square&logo=youtube&logoColor=white)](https://youtu.be/hyEU9vWRAFg)
[![Presentation PDF](https://img.shields.io/badge/Presentation-9--Slide%20PDF-181a1c?style=flat-square)](Mithril-Dark-Factory-Presentation.pdf)

<p>
  <strong>Team ChickenPastry</strong> — Kaushal (<code>@kaushal</code>, Leader) &amp; Kunal Mittal (<code>@freakun</code>)
</p>

<p>
  <a href="#how-to-read-this-repository">Judge Map</a> &nbsp;·&nbsp;
  <a href="#stage-2-operational-dashboard">Dashboard UI</a> &nbsp;·&nbsp;
  <a href="#factory-architecture">Architecture</a> &nbsp;·&nbsp;
  <a href="#4-stage-quantitative-proof">Benchmarks</a> &nbsp;·&nbsp;
  <a href="#autonomous-defects-caught">Real Catches</a> &nbsp;·&nbsp;
  <a href="#quick-verification">Verify</a> &nbsp;·&nbsp;
  <a href="FACTORY.md"><code>FACTORY.md</code></a> &nbsp;·&nbsp;
  <a href="Mithril-Dark-Factory-Presentation.pdf">Slides (PDF)</a> &nbsp;·&nbsp;
  <a href="https://youtu.be/hyEU9vWRAFg">Demo Video</a>
</p>

</div>

---

**Mithril Dark Factory** is a generic, reusable **4-seat autonomous software factory** built on [Band](https://band.ai) across two agent harnesses (`Codex` + `OpenCode`) and two model providers (`gpt-6.2-sol` + `mistral/deepseek-v4-1-flash-1017`). Dispatched once per stage with **zero human steering**, the factory took the **Exposure** track from zero to four frozen, zero-dependency, independently certified services.

<div align="center">

| **4 / 4 Stages Frozen** | **1.15M+ Docker Sim Reqs** | **838 / 838 UI Checks** | **$30.24 Total Spend** |
| :---: | :---: | :---: | :---: |
| `claimed_stage: 4` · `0` prior-stage edits | `0` violations · `0` audit diffs · `≤189 ms` plan | Dual Light/Dark · `0` external loads | `$27.84` Codex + `$2.40` DeepSeek QA |

</div>

---

## How to Read This Repository

| Rubric Criterion | Weight | Where to Look | Verified Evidence |
| :--- | :---: | :--- | :--- |
| **Exposure Score** | **30%** | [`stage-1/`](stage-1/) – [`stage-4/`](stage-4/) | `4/4` isolated harness PASS, pure Python 3.13 stdlib (`10`-line `Dockerfile`), `79.7%` S3 holdout mean, `80.3%` S4 peak, `≤189.2 ms` max plan latency. |
| **Factory** | **25%** | [`FACTORY.md`](FACTORY.md) · [`mandates/`](mandates/) · [`usage.json`](usage.json) | Turnkey Band setup, `0` Exposure terms in `mandates/`, exact per-seat time & spend across both providers, failure post-mortems, 3-step reuse guide. |
| **Agent Teamwork** | **25%** | [`room-1.json`](room-1.json) – [`room-4.json`](room-4.json) · `git log --stat` | Four unchanged Band full-session exports (`1` human dispatch/stage, `0` steering), `16` un-squashed per-seat commits, real QA `REJECT → fix → PASS` loop. |
| **App (Stage 2 UI)** | **20%** | [`stage-2/exposure/dashboard/`](stage-2/exposure/dashboard/) | Editorial Light/Dark operational dashboard (`833 LOC`), masked token toggle, urgency KPIs, 2 reconciled inline SVG charts with hover tooltips, `0` external requests. |
| **Demo & Slides** | — | [YouTube Demo (4:37)](https://youtu.be/hyEU9vWRAFg) · [`Mithril-Dark-Factory-Presentation.pdf`](Mithril-Dark-Factory-Presentation.pdf) | Full Band Console handoffs, Stage 2 `REJECT → fix → PASS`, live Docker dashboard walkthrough, fresh-clone `4/4` isolated verification, and 9-slide architecture deck. |

---

## Stage 2 Operational Dashboard

Self-hosted at `GET /dashboard` (built in `stage-2/`, carried through `stage-4/`), uniting editorial typography and high-density operational utility with **zero external fonts, CDNs, or libraries**. Verified across `1440×900` desktop and `390×844` mobile viewports (`838/838` Playwright assertions, `0` console errors, `0` warnings).

<table>
  <tr>
    <td width="50%" align="center">
      <img src="assets/dashboard-light.png" alt="Stage 2 Exposure Dashboard — Editorial Light Theme (1440×900)" width="100%"/>
      <sub><strong>Editorial Ivory Light Theme</strong> — Urgency KPIs, reconciled SVG charts, relative deadline deltas, critical row striping</sub>
    </td>
    <td width="50%" align="center">
      <img src="assets/dashboard-dark.png" alt="Stage 2 Exposure Dashboard — Forest Charcoal Dark Theme (1440×900)" width="100%"/>
      <sub><strong>Forest Charcoal Dark Theme</strong> — Persisted toggle, masked token <code>Show/Hide</code>, compound status pills, live search &amp; ecosystem filters</sub>
    </td>
  </tr>
</table>

---

## Factory Architecture

Each stage runs through four role-named Band seats with explicit ownership boundaries and **cross-provider adversarial verification** (`OpenCode` running `DeepSeek v4.1 Flash` independently verifies `Codex` builds from scratch):

```mermaid
flowchart LR
    H["Human (1 Dispatch / Stage)"] --> A["Lead Architect<br/>@lead-architect<br/>Codex · gpt-6.2-sol"]
    A -->|"Clause Ledger C01..Cnn<br/>+ full spec"| B["Core Builder<br/>@core-builder<br/>Codex · gpt-6.2-sol"]
    A -->|"Parallel baseline<br/>+ simulator profiles"| O["Systems Optimizer<br/>@systems-optimizer<br/>Codex · gpt-6.2-sol"]
    A -->|"Clause Ledger +<br/>serial Docker slot"| Q["QA Verifier<br/>@qa-verifier<br/>OpenCode · DeepSeek v4.1 Flash"]
    B -->|"Un-squashed SHA"| O
    O -->|"Optimized SHA<br/>+ Docker metrics"| Q
    Q -->|"Formal REJECT<br/>(clause + repro)"| B
    Q -->|"Independent PASS<br/>(SHA + tree hashes)"| A
```

| Seat | Mandate | Stack | Role Boundary | Output % | Spend |
| :--- | :--- | :--- | :--- | ---: | ---: |
| **Lead Architect** | [`lead-architect.md`](mandates/lead-architect.md) | Codex · `gpt-6.2-sol` (`high`) | Clause Ledger (`C01..Cnn`), stage copy, serial Docker mutex, tree-hash freeze | `6.6%` | `$4.87` |
| **Core Builder** | [`core-builder.md`](mandates/core-builder.md) | Codex · `gpt-6.2-sol` (`high`) | Service, crash-safe journal, `Dockerfile`, `RUN.md`, dashboard UI, unit tests | `13.1%` | `$6.54` |
| **Systems Optimizer** | [`systems-optimizer.md`](mandates/systems-optimizer.md) | Codex · `gpt-6.2-sol` (`high`) | External baseline, capped-Docker multi-profile benchmarks, soft-cutoff planners | `24.1%` | `$16.43` |
| **QA Verifier** | [`qa-verifier.md`](mandates/qa-verifier.md) | OpenCode · `mistral/deepseek-v4-1-flash-1017` | Independent black-box Clause Ledger suite, `--mode isolated`, `SIGKILL`, Playwright | **`56.2%`** | **`$2.40`** |

---

## 4-Stage Quantitative Proof

<div align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/metrics-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/metrics-light.svg">
  <img alt="4-Stage Exposure Loss Reduction and Capped-Docker Latency Margin" src="assets/metrics-light.svg" width="100%">
</picture>
</div>

| Stage | Frozen SHA | Isolated Harness | Independent QA Suite | Capped-Docker Holdout (2 vCPU / 3 GiB) | Max Latency (HTTP / Plan) | Active Span |
| :--- | :--- | :--- | :--- | :--- | :--- | ---: |
| **Stage 1** | [`422447f`](stage-1/) | `8/8` PASS *(S2 probe fail)* | `272/272` (`C01–C31`) + `SIGKILL` | `24` cases (`127K` reqs): `largest` `55.8–63.7%`; `dense` **`100.0%`** in `18ms` | `93.3 ms` / `57.5 ms` | `41.2 min` |
| **Stage 2** | [`787b56b`](stage-2/) | `8/8 + 12/12` *(S3 probe fail)* | `249/249` (`C01–C35`) + `838/838` UI | `26` cases (`149K` reqs): `largest` **`70.52%` mean**; `overlap` **`99.99%`** | `106.6 ms` / `99.7 ms` | `73.9 min` |
| **Stage 3** | [`70a36e3`](stage-3/) | `8/8 + 12/12 + 6/6` *(S4 fail)* | `376/376` (`C01–C36`) + `SIGKILL` | `24` cases (`235K` reqs): **`79.72%` 12-qtr mean** (`staggered` **`89.41%`**) | `344.2 ms` / `189.2 ms` | `64.4 min` |
| **Stage 4** | [`ba114fb`](stage-4/) | **`4 / 4` PASS (`32/32`)** | `529/529` (`C01–C42`) + `838/838` UI | `42` cases (`649K` reqs): `73.6%` 24-qtr std-load (`68.0%` all 32; `staggered` **`80.29%`**, `interrupted/default` **`70.13%`**) | `315.1 ms` / `175.2 ms` | `49.2 min` *(84.6m gate)* |

---

## Autonomous Defects Caught

- **Stage 1 (`e82701b → 422447f`):** `Systems Optimizer` caught `4/4` `dense` stress timeouts (`600` adv × `3,000` rel) and replaced linear scans with interval-indexed lookups — flipping `dense` to **`100.0%` reduction in `18–19 ms`**.
- **Stage 2 (`94e5339 → REJECT B1 → 787b56b`):** Cross-model `QA Verifier` formally **REJECTED** `94e5339` when `dashboard.css:270` (`text-transform: capitalize`) broke `'open'` DOM matching (`11/12`); `Core Builder` shipped a surgical 1-line fix (`787b56b`) and QA re-certified to `12/12` + `838/838` Playwright `PASS`.
- **Stage 3 (`79fb78f → 960aff6`, `a5cfee8 → 70a36e3`):** Fixed Stage 1→3 vs. 2→3 `as_of` history-floor preservation (`C31`); `Systems Optimizer` caught rare `707–880 ms` spikes and bounded search to **`189.2 ms` max** while `Lead Architect` withdrew QA's superseded `a5cfee8` verdict for clean re-certification.
- **Stage 4 (`ba114fb`):** `Systems Optimizer` preflight detected an exiting QA container (`qa-stage4-88223`) and held its 42-case Docker gate until QA confirmed zero running containers — preserving single-container isolation across `648,881` requests.

---

## Quick Verification

```bash
# 1. Offline gates (mandate genericity, seat-slug match, room export integrity, secret scan)
python -m harness check /path/to/mithril-dark-factory --track exposure

# 2. Isolated end-to-end verification across all 4 frozen stages (zero outbound network)
python -m harness run --track exposure --repo /path/to/mithril-dark-factory --all --mode isolated
```

<details>
<summary><strong>Run the Stage 2 Live Dashboard Locally</strong></summary>

```bash
cd stage-2
docker build -t exposure-stage2 .
docker run --rm -p 8080:8080 -v "$(pwd)/.data:/data" exposure-stage2
# Open http://localhost:8080/dashboard (full curl walkthrough in stage-2/RUN.md)
```

</details>

<details>
<summary><strong>Repository Layout &amp; Frozen Stage Tree Hashes</strong></summary>

```text
mithril-dark-factory/
├── README.md                        # Team, track, visual overview, and judge navigation map
├── FACTORY.md                       # Architecture, copy-paste Band setup, time & spend, failure fixes, reuse guide
├── usage.json                       # Harness-generated Codex usage (12 exact sessions, $27.84, 0 flags)
├── room-1.json … room-4.json        # Unchanged Band full-session downloads (1 human dispatch per stage)
├── mandates/                        # Generic, zero-track-vocabulary seat mandates
│   ├── lead-architect.md            # @lead-architect · Codex gpt-6.2-sol (high)
│   ├── core-builder.md              # @core-builder · Codex gpt-6.2-sol (high)
│   ├── systems-optimizer.md         # @systems-optimizer · Codex gpt-6.2-sol (high)
│   └── qa-verifier.md               # @qa-verifier · OpenCode mistral/deepseek-v4-1-flash-1017 (high)
├── assets/                          # Light/Dark README header & metric SVGs + Stage 2 UI screenshots
├── stage-1/                         # Frozen @ 422447f (tree 601b5c5618e228045d0ec92d61a3ec3c2f9a4869)
├── stage-2/                         # Frozen @ 787b56b (tree 9e11518e71b09ac800663e5a8153fff007c4952b)
├── stage-3/                         # Frozen @ 70a36e3 (tree 795ef809e4f81a672e8b1eff0ed3525f0395d1c7)
└── stage-4/                         # Frozen @ ba114fb (tree 696d5bf6330388befdbe38968158ef2d565e9d91)
```

</details>

---

<div align="center">
<sub>Full turnkey setup, cost accounting, failure post-mortems, and problem-agnostic reuse guide in <a href="FACTORY.md"><strong>FACTORY.md</strong></a>.</sub>
</div>
