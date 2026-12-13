# Workload-Aware Warehouse Picking

**When one warehouse picker must visit $n$ required shelf locations and deliver the basket to a fixed conveyor ($S \to P \to C$), which routing algorithm gives the best distance–latency trade-off—and when should we switch methods?**

Instead of assuming a single algorithm is best for every order, this project benchmarks exact solvers, greedy heuristics, destination-aware variants, 2-opt, and a two-stage post-processor over a shared shortest-path aisle graph, and evaluates interpretable workload-based selection rules on held-out tasks.

> **TL;DR — Key Findings (Fixed 10×40 m Synthetic Warehouse, 200 ms Request Budget)**
> - **Exact Subset DP** proves globally optimal routes for **1,350 / 1,350** held-out tasks up to `n = 12` (`26.61 ms` median at `n = 12`), then hits the 200 ms timeout on all **225 / 225** tasks at `n = 15`.
> - **`NN + 2-opt`** completes all **2,025 / 2,025** held-out tasks in **`1.27 ms`** median full-request time (`6.57 ms` at `n = 50`), cutting travel distance by **`7.43%`** on average vs. Nearest Neighbor (`1.41%` mean optimality gap on `n <= 12`).
> - **Count-based offline selection** (`dp` for `n <= 13.5`, `nn+2opt` otherwise) completes **2,025 / 2,025** held-out tasks, reduces median distance from `156 m` to `152 m`, and saves **`1.43 m`** on average vs. fixed `NN + 2-opt` (95% seed-group bootstrap CI `1.23–1.63 m`). Under a single-split rule, extra numeric features and pattern labels did not improve over item count alone.
> - **Two-stage large-order refinement** (`nn+2opt+reinsert+segment-dp`) solves the `n >= 15` gap where exact DP times out: across **1,350** fresh large tasks (`n in {15, 20, 50}`), it saves **`1.68 m`** on average over `NN + 2-opt` (`0.41 m` over double reinsertion, 95% CI `0.29–0.53 m`) at **`3.44 ms`** median total time with **0 / 5,400** timeouts.

---

## Demo Video

[![Presentation and Demo Video](https://img.youtube.com/vi/uUVSwEJ94YM/hqdefault.jpg)](https://youtu.be/uUVSwEJ94YM)

- **Presentation & Live Demo (YouTube):** <https://youtu.be/uUVSwEJ94YM> *(1 min 33 sec — covers problem formulation, runtime–distance trade-offs, offline selection, two-stage refinement, and live walkthrough of Scenarios A, B, C, and I).*
- You can also launch the interactive route visualizer locally (`python3 -m demo`) to inspect stored records, compare algorithms side by side on the warehouse map, and run live browser recalculations.

---

## 1. Problem Formulation & Warehouse Model

Each picking task specifies a picker starting node `S`, a set of distinct required shelf locations `P`, and a fixed drop-off conveyor `C`:

| Term | Definition |
|---|---|
| `S` | Picker starting position (default `(0, 0)`, plus `(16, 20)` and `(0, 40)` in experiments) |
| `P` | Distinct required shelf locations (duplicate item picks at one coordinate share a single visit) |
| `C` | Fixed conveyor handoff point at `(36, 0)` |
| `n` | Number of distinct required locations `|P|` |
| Objective | Minimize traversable aisle distance of `S -> all p in P -> C` (open path; no return to `S`) |

All experiments run on a fixed synthetic 10×40 m picking zone (`warehouse-10x40-v1`):

- **10 vertical aisles** at `x = 0, 4, ..., 36 m`, each `40 m` long
- **3 horizontal cross-aisles** at `y = 0, 20, 40 m` (the picker cannot cut across shelves)
- **180 picking locations** along `y = 2, 4, ..., 38 m` on every aisle excluding cross-aisle `y = 20`
- **210 graph nodes** and **227 undirected edges**

**Scope boundaries:** This is a synthetic single-picker, single-basket model designed for controlled algorithm comparison. Multi-picker congestion, batching, capacity trips, order deadlines, and real fulfillment center telemetry are outside the current implementation.

---

## 2. System Architecture & Algorithm Portfolio

The solver decouples **aisle distance calculation** from **visit-order optimization** so every routing candidate operates on the exact same shortest-path table:

```text
Fixed warehouse + task (S, P, C)
  -> validate nodes, consolidate duplicates, handle endpoint picks at S or C
  -> build shared shortest-path distance table & predecessors via Dijkstra
  -> run requested visit-order algorithm (or fallback to NN if needed)
  -> apply optional local improvement (2-opt, reinsertion, 6-item segment DP)
  -> reconstruct full aisle path and validate connectivity & exact distance
  -> return route, stage timings, optimality flag, and fallback provenance
```

### Routing Candidates (12 Implemented Methods)

| CLI Name | Category | Method Summary |
|---|---|---|
| `given` | Input baseline | Visits `P` in the given input order |
| `exhaustive` | Exact | Checks all permutations (`n <= 7` guard) |
| `dp` | Exact | Held–Karp subset DP adapted for open `S -> P -> C` paths (`n <= 15` guard, 256 MiB estimate) |
| `nn` | Greedy | Nearest Neighbor from current position (`d(cur, item)`) |
| `ca-plus` | Greedy (experimental) | Minimizes `d(cur, item) + alpha * d(item, C)` |
| `ca-minus` | Greedy (experimental) | Minimizes `d(cur, item) - alpha * d(item, C)` |
| `nn+2opt` | Local search | Fixed-endpoint 2-opt starting from `nn` (`<= 10,000` evaluations) |
| `ca-plus+2opt` | Local search | Fixed-endpoint 2-opt starting from `ca-plus` |
| `ca-minus+2opt` | Local search | Fixed-endpoint 2-opt starting from `ca-minus` |
| `nn+2opt+reinsert` | Post-processing | 1 pass of single-location reinsertion on `nn+2opt` |
| `nn+2opt+reinsert-twice` | Post-processing | 2 passes of single-location reinsertion on `nn+2opt` |
| `nn+2opt+reinsert+segment-dp` | Two-stage refinement | 1 pass of reinsertion followed by sliding-window 6-item subset DP (stride 3, fixed boundaries) |

### Why Destination-Aware Scoring Must Be Tested Empirically

Intuitively, scoring picks by distance to the conveyor (`ca-plus` or `ca-minus`) might avoid backtracking. A minimal straight-aisle counterexample (`S = 8`, `P = {1, 9}`, `C = 0`) shows why this intuition can backfire:

| Method | Visit Path | Distance |
|---|---|---:|
| `nn` | `8 -> 9 -> 1 -> 0` | `10` |
| `ca-plus` (`alpha = 1`) | `8 -> 1 -> 9 -> 0` | `24` |
| `ca-plus+2opt` | `8 -> 9 -> 1 -> 0` | `10` |

By pulling the conveyor-near item (`1`) to the front, `ca-plus` forces a round trip back to `9` and more than doubles route length. Conversely, `ca-minus` penalizes visiting conveyor-near items too early, pushing them toward the end of the tour—which explains the asymmetric empirical gap between `ca-plus` and `ca-minus` below.

---

## 3. Experimental Design

Two complementary benchmark suites evaluate scaling, workload sensitivity, selection rules, and large-order refinement:

1. **Main Benchmark (`results/full/`) — 4,050 tasks:**
   - **Factors:** 9 sizes (`n in {3, 5, 7, 8, 10, 12, 15, 20, 50}`) × 5 patterns (`clustered`, `random-stow-like`, `directional`, `paired-near`, `paired-far`) × 3 starting points (`(0,0)`, `(16,20)`, `(0,40)`) × 30 seeds (`100–129`).
   - **Leak-free split:** Even seeds (`100–128`) form **2,025 development tasks**; odd seeds (`101–129`) form **2,025 held-out evaluation tasks**. All patterns, sizes, starts, and mirrored `paired-near`/`paired-far` pairs sharing a seed stay in the same group.
   - **Calibration:** `alpha = 0.5` for `ca-plus`/`ca-minus` was selected on a separate development-only pilot (`results/calibration/`). Selection rules were trained on development data and frozen in [`results/full/rules.json`](results/full/rules.json) before touching evaluation tasks.
2. **Large-Order Two-Stage Benchmark (`results/two-stage-fresh/` & `results/two-stage-repeat/`):**
   - **1,350 fresh unseen tasks** from seeds `3000–3029` across `n in {15, 20, 50}` (450 per size, verified disjoint from all item sets in `results/full/`), plus a repeated timing check of `60` tasks × `10` randomized repetitions (`2,400` runs).

**Timing & Budget Definitions:**
- **Candidate mode (`eval-candidate*.jsonl`):** Measures search time only on a precomputed shared Dijkstra table under a `200 ms` cooperative search budget.
- **Request mode (`eval-request*.jsonl`):** Measures full end-to-end `run_request` latency—input validation, Dijkstra preprocessing, NN fallback preparation, candidate search, and aisle-path reconstruction/verification—under a `200 ms` cooperative total budget (`Python 3.13.5`, macOS arm64, distance caching disabled).
- Cooperative deadlines do not preempt mid-step; if a requested method hits a size guard or timeout, `run_request` preserves the requested failure status while returning a validated fallback route when available.

---

## 4. Results & Trade-off Analysis

### 4.1 Runtime Scaling vs. Optimality Gap

![Full-Request Runtime Scaling and Quality-Cost Trade-off](docs/figures/runtime-distance-tradeoff.svg)

*Figure 1. **Left:** Median full-request runtime (`log10` scale) across all 9 item counts on the 2,025 held-out evaluation tasks (`225` per `n`, `200 ms` cooperative budget). The hollow marker at `n = 15` (`316 ms`) comes from the separate 2-second memory-scaling sample ([`results/full/memory-scaling.jsonl`](results/full/memory-scaling.jsonl)). **Right:** Mean optimality gap `100 × (L - L*) / L*` vs. p90 full-request runtime across the `1,350` tasks with `n <= 12` where `dp` proves `L*`. Source: [`results/full/eval-request.jsonl`](results/full/eval-request.jsonl) and [`results/full/eval-request-additional.jsonl`](results/full/eval-request-additional.jsonl), generated by [`experiments/plot_readme.py`](experiments/plot_readme.py).*

![Completed-task median route distance by item count](results/full/eval-candidate.svg)

*Figure 2. Completed-task median route distance by item count from candidate-mode measurements ([`results/full/eval-candidate-summary.json`](results/full/eval-candidate-summary.json)). Failed runs are excluded from medians: `exhaustive` completed `675 / 2,025` (`n <= 7`), `dp` completed `1,350 / 2,025` (`n <= 12`), and all 7 core heuristics completed `2,025 / 2,025`.*

### 4.2 Full Held-Out Evaluation Summary (2,025 Tasks, 200 ms Budget)

| Algorithm | Completed / Attempted | Median Distance | Median Full-Request Time | p90 Full-Request Time | Mean Gap (`n <= 12`, 1,350 tasks) | Mean Saving vs. `nn` |
|---|---:|---:|---:|---:|---:|---:|
| `dp` | 1,350 / 2,025 | 136 m *(n ≤ 12)* | 1.50 ms | 26.51 ms | **0.00%** | +8.37% |
| `exhaustive` | 675 / 2,025 | 116 m *(n ≤ 7)* | 0.81 ms | 6.00 ms | **0.00%** *(n ≤ 7)* | +6.61% |
| `nn+2opt+reinsert+segment-dp` | **2,025 / 2,025** | **156 m** | 1.68 ms | 9.30 ms | **0.49%** | **+8.16%** |
| `nn+2opt+reinsert-twice` | **2,025 / 2,025** | **156 m** | 1.38 ms | 8.51 ms | 0.85% | +7.90% |
| `nn+2opt+reinsert` | **2,025 / 2,025** | **156 m** | 1.33 ms | 7.31 ms | 0.86% | +7.89% |
| `nn+2opt` | **2,025 / 2,025** | **156 m** | 1.27 ms | 6.16 ms | 1.41% | +7.43% |
| `ca-minus+2opt` | **2,025 / 2,025** | **156 m** | 1.26 ms | 6.14 ms | 1.53% | +6.98% |
| `ca-plus+2opt` | **2,025 / 2,025** | **156 m** | 1.28 ms | 6.26 ms | 1.74% | +6.67% |
| `ca-minus` | 2,025 / 2,025 | 160 m | 1.23 ms | 5.68 ms | 3.93% | +4.44% |
| `nn` | 2,025 / 2,025 | 172 m | 1.21 ms | 5.45 ms | 10.21% | 0.00% |
| `ca-plus` | 2,025 / 2,025 | 188 m | 1.23 ms | 5.68 ms | 21.57% | -10.95% |
| `given` | 2,025 / 2,025 | 280 m | 1.22 ms | 5.53 ms | 63.79% | -97.54% |

*Data provenance: Base 9 algorithms from [`results/full/eval-request-summary.json`](results/full/eval-request-summary.json); the 3 post-processing extensions from [`results/full/eval-request-additional.jsonl`](results/full/eval-request-additional.jsonl) on the identical 2,025 held-out tasks. `dp` failed with `timeout` on 225/225 tasks at `n = 15` and `resource_limit` (`dp_size`) on 450/450 tasks at `n in {20, 50}`.*

### 4.3 Interpreting the Runtime–Distance Trade-off

1. **The exponential exact cliff occurs right between `n = 12` and `n = 15`.**
   Held–Karp DP scales smoothly from `0.51 ms` at `n = 3` to `5.61 ms` at `n = 10` and `26.61 ms` at `n = 12`, matching `exhaustive` with zero mismatches across all `675` tasks where both finish. At `n = 15`, `O(n² · 2ⁿ)` transitions push DP past the `200 ms` budget on `225 / 225` tasks (`316.5 ms` elapsed with a `5.63 MiB` DP buffer and `24.47 MiB` process peak RSS in the separate 2-second memory sample).
2. **`NN + 2-opt` captures most of the possible gain at sub-10 ms latency.**
   Unoptimized `given` order wastes enormous distance as orders grow (`1,220 m` median at `n = 50` vs. `272 m` for `nn` and `260 m` for `nn+2opt`). `nn+2opt` reaches a local optimum on `2,022 / 2,025` tasks, improves `nn` by `7.43%` (`95%` seed-group CI `14.56–15.98 m`), stays at a `1.41%` mean optimality gap on `n <= 12`, and finishes `n = 50` in `6.57 ms` median total time.
3. **2-opt dominates greedy Conveyor-Aware tweaks.**
   Raw `ca-plus` (`alpha = 0.5`) degrades `nn` by `-10.95%` (`21.57%` optimality gap), confirming the straight-aisle counterexample at scale. Raw `ca-minus` improves `nn` by `+4.44%` (`3.93%` gap), yet once 2-opt is applied, `nn+2opt` (`1.41%` gap) edges out both `ca-minus+2opt` (`1.53%`) and `ca-plus+2opt` (`1.74%`).

### 4.4 Workload Effects & Offline Algorithm Selection

![Workload Effects and Large-Order Two-Stage Refinement](docs/figures/workload-and-two-stage.svg)

*Figure 3. **Left:** Descriptive paired distance saved by `NN+2-opt` over `NN` across the 5 spatial patterns (`405` held-out tasks each, `15` seed-group bootstrap 95% CIs; [`results/full/eval-views.json`](results/full/eval-views.json)). **Right:** Extra distance saved over `NN+2-opt` by post-processing methods on `1,350` fresh large orders (`n = 15, 20, 50`, `450` per size, `0 / 5,400` budget exceedances; [`results/two-stage-fresh/summary.json`](results/two-stage-fresh/summary.json)).*

- **Spatial pattern and dispersion strongly shape 2-opt gains:** Across the held-out evaluation set, `nn+2opt` saves `21.60 m` on average in `random-stow-like` orders (`95%` CI `20.29–22.76 m`) versus `12.59 m` in `clustered` (`11.48–13.80 m`) and `12.22 m` in `directional` (`10.97–13.57 m`) orders. Tasks above the evaluation median dispersion (`23.54 m`) gain `17.32 m` from 2-opt compared with `13.14 m` below the median. Because mirrored `paired-near`/`paired-far` pairs also alter start-point geometry, these subgroup contrasts are descriptive rather than causal.
- **Held-out offline selector comparison ([`results/full/eval-policy-comparison.json`](results/full/eval-policy-comparison.json)):**

| Policy | Completed / 2,025 | Median Distance | Median Policy Time | Mean Saved vs. Fixed | Est. Offline Regret |
|---|---:|---:|---:|---:|---:|
| Fixed `nn+2opt` | 2,025 | 156 m | 2.41 ms | — | 2.69 m *(95% CI 2.45–2.94 m)* |
| Count rule (`n <= 13.5 -> dp`) | 2,025 | **152 m** | 3.47 ms | **1.43 m** *(95% CI 1.23–1.63 m)* | **1.27 m** *(95% CI 1.12–1.42 m)* |
| Numeric rule | 2,025 | **152 m** | 3.47 ms | **1.43 m** | **1.27 m** |
| Numeric + pattern rule | 2,025 | **152 m** | 3.48 ms | **1.43 m** | **1.27 m** |

All three feature-based trainers selected the **exact same single-split boundary** (`dp` for `n <= 13.5`, `nn+2opt` otherwise). Thus, while count-based switching delivers a reliable `1.43 m` average improvement (`100%` completion), these results provide **no evidence** that extra numeric features or pattern labels improve upon item count alone under a one-split decision tree. *(Note: the policy evaluator computes features independently before calling `run_request`, so median policy time includes duplicate Dijkstra setup.)*

### 4.5 Bridging the Large-Order Gap (`n >= 15`): Two-Stage Refinement

When `n >= 15`, global DP exceeds the `200 ms` budget, yet `nn+2opt` still leaves `0.87%–1.41%` optimality gaps on small instances. To recover part of that gap cheaply on large orders, `nn+2opt+reinsert+segment-dp` performs one pass of single-location reinsertion followed by exact 6-location subset DP over consecutive sliding windows (stride 3, boundaries fixed).

Tested on **1,350 fresh unseen large tasks** (`seeds 3000–3029`, `450` tasks each at `n = 15, 20, 50`):

| Method | Mean Distance (`n=15 / 20 / 50`) | Overall Mean Distance | Saving vs. `nn+2opt` | Median Total Time | p95 Total Time |
|---|---:|---:|---:|---:|---:|
| `nn+2opt` | 193.22 / 218.56 / 273.17 m | 228.32 m | — | 2.47 ms | 7.73 ms |
| `nn+2opt+reinsert` | 191.83 / 217.09 / 272.41 m | 227.11 m | +1.21 m | 2.71 ms | 9.09 ms |
| `nn+2opt+reinsert-twice` | 191.71 / 217.02 / 272.40 m | 227.04 m | +1.27 m | 2.92 ms | 10.45 ms |
| `nn+2opt+reinsert+segment-dp` | **191.01 / 216.60 / 272.30 m** | **226.64 m** | **+1.68 m** | 3.44 ms | 11.26 ms |

- Across `5,400` total runs, **0** tasks exceeded the `200 ms` budget.
- Savings over `nn+2opt` were `2.20 m` at `n = 15`, `1.96 m` at `n = 20`, and `0.87 m` at `n = 50`.
- Two-stage refinement outperformed double reinsertion (`nn+2opt+reinsert-twice`) by **`0.41 m`** on average (`95%` seed-group CI `0.29–0.53 m`), showing that optimizing 6-location blocks finds improvements single-item moves miss.
- In a separate `60`-task × `10`-repetition randomized timing check ([`results/two-stage-repeat/summary.json`](results/two-stage-repeat/summary.json)), all `2,400` runs stayed well below `200 ms` (`3.34 ms` median, `11.13 ms` p95 for the two-stage method).

---

## 5. Conclusions & Limitations

### Conclusions

1. **Use exact DP when `n <= 12` (under a 200 ms SLA):** Held–Karp DP guarantees `0.00%` optimality gap in `<= 26.6 ms` median full-request time up to `n = 12`, but cannot be relied on past `n = 15` under `200 ms`.
2. **Use `NN + 2-opt` + two-stage refinement for `n >= 15`:** `NN + 2-opt` eliminates most greedy suboptimality (`7.43%` over `NN`) in milliseconds, and `reinsert + 6-item segment DP` yields an additional `1.68 m` mean saving across `n in {15, 20, 50}` for roughly `+1 ms` median overhead.
3. **Item count (`n`) is the primary regime switch in this study:** Switching between exact DP and fast heuristic local search at `n = 13.5` cleanly dominates any fixed algorithm on the `2,025`-task held-out benchmark.

### Limitations

- **Synthetic single-picker setting:** Results hold for one fixed 10×40 m warehouse graph, one conveyor `(36, 0)`, and single-basket picking without congestion or batching.
- **Single benchmark environment:** Latencies were measured on Python 3.13.5 / macOS arm64; the `n = 13.5` cutoff reflects this environment and the `200 ms` budget, not a universal hardware constant.
- **Cooperative timeouts:** Time checks occur at algorithm checkpoints rather than via preemptive OS timers.
- **Offline selector prototype:** [`picking/runner.py`](picking/runner.py) still takes an explicit `algorithm` name; integrating the selector directly into `run_request` (without duplicate Dijkstra table construction) remains future work.

---

## 6. Running the Code, Tests & Interactive Demo

The codebase uses **Python 3.10+ standard library only** (no third-party dependencies required). Verified with Python 3.12+ and 3.13.5.

### Clone, Test & CLI Usage

```sh
git clone https://github.com/jeromee2/algorithm-project-portfolio.git
cd algorithm-project-portfolio

# Run the full 44-test automated suite
python3 -m unittest discover -s tests -v

# Run a single 5-location example from the CLI (prints JSON)
python3 -m picking --algorithm dp
python3 -m picking --algorithm nn+2opt+reinsert+segment-dp --budget-seconds 0.2
python3 -m picking --algorithm ca-minus+2opt --coefficient 0.5
```

### Python API Example

```python
from picking import build_warehouse
from picking.runner import run_request

result = run_request(
    build_warehouse(),
    start=(0, 0),
    required=[(0, 8), (8, 14), (20, 30), (32, 6)],
    algorithm="nn+2opt+reinsert+segment-dp",
    budget_seconds=0.2,
)
print(result.status, result.distance, result.returned_algorithm, result.path)
```

### Regenerating the README Figures

```sh
python3 -m experiments.plot_readme
```

### Interactive Local Demonstration

Start the local web viewer (`http://127.0.0.1:8765/`):

```sh
python3 -m demo
# or specify another port if 8765 is busy:
python3 -m demo --port 8766
```

The viewer reads the saved experiment records in [`results/full/`](results/full/), animates reconstructed aisle paths side by side for two selected algorithms across Scenarios A–I, and supports live local recalculation under custom budgets and CA coefficients.

### Static Online Export (Read-Only)

To export a static standalone copy (used by [`vercel.json`](vercel.json); displays saved results without live recalculation):

```sh
python3 -m demo.export_static public
python3 -m http.server 8767 --directory public
```

---

## 7. Project Structure & Documentation Index

- [`picking/`](picking/) — Warehouse graph, Dijkstra shortest-path preparation, routing algorithms, and request runner
- [`experiments/`](experiments/) — Workload generator, benchmark runner, two-stage experiments, and figure generators
- [`analysis/`](analysis/) — A–H descriptive views, held-out policy comparison, and memory-scaling checks
- [`demo/`](demo/) — Local HTTP demo server, animated UI, and static site exporter
- [`tests/`](tests/) — 44 automated unit & integration tests (routing correctness, experiments, demo API, static export)
- [`results/`](results/) — Saved benchmark JSONL/JSON records and plots

| Document | Contents |
|---|---|
| [Research proposal](docs/01-interdeliverable-proposal.md) | Research questions, methodology, validation design, and literature review |
| [Algorithm design](docs/02-algorithm-design.md) | Mathematical model and technical specification |
| [Workload refinement](docs/03-workload-model-refinement.md) | Feature selection rationale and fixed-environment design |
| [Direction summary](docs/04-direction-summary-2026-11-02.md) | Earlier roadmap and future multi-picker extensions |
| [Implementation baseline](docs/05-implementation-baseline.md) | Initial module contracts and Stage 1–3 criteria |
| [Completion report](docs/06-stage2-stage3-completion.md) | Routing verification records, examples, and edge-case tests |
| [Plan review & decisions](docs/07-plan-review-and-decisions.md) | Design revisions during implementation |
| [Role B experiments](docs/08-role-b-experiments.md) | Full experiment reproduction commands and evaluation rules |
| [Role B results](docs/09-role-b-results.md) | Held-out benchmark and offline selector findings |
| [Two-stage improvement](docs/15-two-stage-improvement.md) | Large-order `reinsert + segment-dp` design and 1,350-task evaluation |

---

## 8. References

Reference links verified 2026-11-02. These sources motivate the warehouse model, exact/heuristic solvers, and algorithm-selection framing; they do not imply reproduction of any proprietary fulfillment system.

- **[R1] Coupang.** "The Secrets of the WMS Logistics Technology That Powers Coupang" *(source in Korean)*. [Official article](https://www.coupang.jobs/kr/life-at-coupang/coupang-news/%EC%BF%A0%ED%8C%A1%EC%9D%84-%EC%9B%80%EC%A7%81%EC%9D%B4%EB%8A%94-wms-%EB%AC%BC%EB%A5%98-%EA%B8%B0%EC%88%A0%EC%9D%98-%EB%B9%84%EB%B0%80/)
- **[R2] Coupang (2022).** "A symphony of people and technology: An inside look at a Coupang fulfillment center." [Official article](https://www.coupang.jobs/en/life-at-coupang/coupang-news/a-symphony-of-people-and-technology-an-inside-look-at-a-coupang-fulfillment-center/)
- **[R3] de Koster, R., Le-Duc, T., & Roodbergen, K. J. (2007).** "Design and control of warehouse order picking: A literature review." *European Journal of Operational Research*, 182(2), 481–501. [DOI](https://doi.org/10.1016/j.ejor.2006.07.009)
- **[R4] Ratliff, H. D., & Rosenthal, A. S. (1983).** "Order-Picking in a Rectangular Warehouse: A Solvable Case of the Traveling Salesman Problem." *Operations Research*, 31(3), 507–521. [DOI](https://pubsonline.informs.org/doi/10.1287/opre.31.3.507)
- **[R5] Held, M., & Karp, R. M. (1962).** "A Dynamic Programming Approach to Sequencing Problems." *Journal of the Society for Industrial and Applied Mathematics*, 10(1), 196–210. [DOI](https://doi.org/10.1137/0110015)
- **[R6] Rice, J. R. (1976).** "The Algorithm Selection Problem." *Advances in Computers*, 15, 65–118. [DOI](https://doi.org/10.1016/S0065-2458(08)60520-3)
- **[R7] Winkelhaus, S., Zhang, M., Grosse, E. H., & Glock, C. H. (2022).** "Hybrid order picking: A simulation model of a joint manual and autonomous order picking system." *Computers & Industrial Engineering*, 167, 107981. [DOI](https://doi.org/10.1016/j.cie.2022.107981)
