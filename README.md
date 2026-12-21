# Mithril Dark Factory

**Mithril Dark Factory** is a reusable, 4-seat autonomous software factory built on [Band](https://band.ai) that takes staged specifications from zero to containerized, independently verified, quantitatively optimized releases — with **zero human steering after dispatch**.

On the **Exposure** track, the factory autonomously delivered all **4 of 4 stages** (`stage-1/` through `stage-4/`), passing every official isolated-mode harness gate (`claimed stage: 4`, `highest contiguous: 4`), `1,426` independent black-box Clause Ledger assertions across stages, `838/838` headless-browser assertions on the Stage 2 operational dashboard, and over `1.15 million` capped-Docker simulation HTTP requests with **zero rule violations, zero timeouts, and zero audit discrepancies**.

---

## Headline Results (Exposure Track)

| Stage | Frozen Commit | Official Isolated Harness | Independent Black-Box QA | Quantitative Unseen Holdout (Capped 2 vCPU / 3 GiB Docker) | Worst Capped-Docker Latency | Active Chat Span |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Stage 1** | [`422447f`](stage-1/) | `8/8` PASS (S2 probe fail) | `272/272` (`C01–C31`) + `SIGKILL` (`137`) | 24 paired cases (`127K` reqs): `largest` `55.8–63.7%`; `dense` **`100.0%`** in `18–19 ms` | HTTP `3.94 ms` p95 / `93.3 ms` max · Plan `57.5 ms` max | `41.2 min` |
| **Stage 2** | [`787b56b`](stage-2/) | `8/8 + 12/12` PASS (S3 probe fail) | `249/249` (`C01–C35`) + `838/838` Playwright | 26 paired cases (`149K` reqs): **`largest` `70.52%` mean**; `overlap` **`99.99%`**; `dense` **`100.0%`** | HTTP `3.83 ms` p95 / `106.6 ms` max · Plan `99.7 ms` max | `73.9 min` |
| **Stage 3** | [`70a36e3`](stage-3/) | `8/8 + 12/12 + 6/6` PASS (S4 probe fail) | `376/376` (`C01–C36`) + `SIGKILL` (`137`) | 24 cases (`235K` reqs): **`79.72%` 12-quarter mean** (`staggered/largest` **`89.41%`**, `shared/largest` **`88.55%`**) | HTTP `4.38 ms` p95 / `344.2 ms` max · Plan `189.2 ms` max | `64.4 min` |
| **Stage 4** | [`ba114fb`](stage-4/) | **`8/8 + 12/12 + 6/6 + 6/6` PASS (`4/4`)** | `529/529` (`C01–C42`) + `838/838` Playwright | 42 cases (`649K` reqs): **`68.00%` 32-qtr mean** (`73.6%` across 24 standard-load qtrs; `staggered/largest` **`80.29%`**, `shared/largest` **`79.85%`**, `interrupted/largest` **`77.40%`**, `interrupted/default` **`70.13%` mean**) | HTTP `7.57 ms` p95 / `315.1 ms` max · Plan `175.2 ms` max | `49.2 min` (`84.6 min` incl. 42-case gate) |

- **Zero runtime dependencies:** Every stage runs on pure `python:3.13-slim` stdlib (`10`-line `Dockerfile`, `<0.4 s` health startup, `70–281 MiB` peak container RSS, zero outbound network calls).
- **Zero human intervention:** `4` total human messages across the entire run (`1` initial dispatch per room); all design decisions, bug catches, formal `REJECT → fix → PASS` loops, and freezes happened autonomously via `@handle` handoffs.
- **Measured total spend (all 4 seats, all 4 stages):** **`$30.24`** API-equivalent (`$27.84` across 12 Codex `gpt-6.2-sol` sessions in [`usage.json`](usage.json) + `$2.40` across 6 OpenCode `mistral/deepseek-v4-1-flash-1017` QA sessions — averaging **`$7.56` per stage**).

---

## Browser Dashboard (`GET /dashboard`, Stage 2+)

The self-hosted operational dashboard (`stage-2/exposure/dashboard/`, carried forward through `stage-4/`) unites visual craft with operational clarity and **zero external asset loads**:

- **Dual Editorial Theme:** Warm ivory Light theme and high-contrast forest-charcoal Dark theme (`localStorage`-persisted), `tabular-nums` alignment on every KPI and table cell, and clean responsive reflow across desktop (`1440×900`) and mobile (`390×844`) with zero horizontal overflow.
- **Header & Credential Clarity:** Masked bearer credential input with an explicit `Show/Hide` toggle, manual refresh button, and `As of` freshness indicator.
- **Urgency-First KPIs & Reconciled Inline SVG Charts:** Priority-ordered KPI cards paired with two interactive inline SVG visualizations (severity/state distribution and team backlog mix) with hover tooltips reconciled against compound/overdue states.
- **High-Signal Operational Table:** Quick status filter pills, team selector, live client-side search, sortable columns, computed relative deadline deltas (`due in Nd` / `overdue by Nd`), subtle critical left-edge striping, and a clickable detail drawer.
- **Verified:** `838/838` Playwright assertions (`0` console errors, `0` page errors, `0` external network requests) across auth, error, empty, populated, filtered, and light/dark states.

---

## Repository Layout

```text
.
├── README.md                        # Project overview, headline results, quick verification
├── FACTORY.md                       # Turnkey setup, architecture, measured time & cost, catches, reuse guide
├── usage.json                       # Harness-generated Codex token usage (12 exact workspace sessions)
├── room-1.json                      # Unchanged Band full-session export — Stage 1
├── room-2.json                      # Unchanged Band full-session export — Stage 2
├── room-3.json                      # Unchanged Band full-session export — Stage 3
├── room-4.json                      # Unchanged Band full-session export — Stage 4
├── mandates/                        # Generic, problem-agnostic seat instructions (0 track vocabulary)
│   ├── lead-architect.md            # @lead-architect — Codex gpt-6.2-sol (high)
│   ├── core-builder.md              # @core-builder — Codex gpt-6.2-sol (high)
│   ├── systems-optimizer.md         # @systems-optimizer — Codex gpt-6.2-sol (high)
│   └── qa-verifier.md               # @qa-verifier — OpenCode mistral/deepseek-v4-1-flash-1017 (high)
├── stage-1/                         # Frozen Stage 1 service, Dockerfile, RUN.md, unit tests (tree 601b5c56)
├── stage-2/                         # Frozen Stage 2 service + browser dashboard (tree 9e11518e)
├── stage-3/                         # Frozen Stage 3 service (dependencies + history) (tree 795ef809)
└── stage-4/                         # Frozen Stage 4 service (bitemporal state + adaptive planning) (tree 696d5bf6)
```

---

## Quick Verification

From the official buildathon harness repository:

```bash
# 1. Offline submission check (gates 1, 2, mandate genericity, room integrity, secret scan)
python -m harness check /path/to/mithril-dark-factory --track exposure

# 2. Isolated end-to-end verification across all four frozen stages (no outbound network)
python -m harness run --track exposure --repo /path/to/mithril-dark-factory --all --mode isolated
```

To run any individual stage directly (for example, Stage 2 with its live browser dashboard):

```bash
cd stage-2
docker build -t exposure-stage2 .
docker run --rm -p 8080:8080 -v "$(pwd)/.data:/data" exposure-stage2
# Open http://localhost:8080/dashboard (see stage-2/RUN.md for full curl walkthrough)
```

See [`FACTORY.md`](FACTORY.md) for the complete factory architecture, copy-paste Band setup, per-seat cost and wall-clock accounting, autonomous defect recoveries, and instructions for pointing the factory at any new problem.
