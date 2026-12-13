"""Generate reproducible SVG charts and summary metrics for README.md."""
from collections import defaultdict
import html
import json
import math
from pathlib import Path
from statistics import mean, median

ROOT = Path(__file__).resolve().parent.parent
FULL_DIR = ROOT / "results" / "full"
TWO_STAGE_DIR = ROOT / "results" / "two-stage-fresh"
FIGURES_DIR = ROOT / "docs" / "figures"

FONT_STACK = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"
PALETTE = {
    "text": "#0f172a",
    "muted": "#475569",
    "grid": "#e2e8f0",
    "axis": "#334155",
    "border": "#cbd5e1",
    "panel_bg": "#f8fafc",
    "budget": "#dc2626",
    "exhaustive": "#0891b2",
    "dp": "#ea580c",
    "nn": "#db2777",
    "nn+2opt": "#2563eb",
    "nn+2opt+reinsert": "#7c3aed",
    "nn+2opt+reinsert-twice": "#64748b",
    "nn+2opt+reinsert+segment-dp": "#059669",
    "ca-plus": "#16a34a",
    "ca-minus": "#0284c7",
    "ca-plus+2opt": "#65a30d",
    "ca-minus+2opt": "#4f46e5",
    "pareto": "#94a3b8",
}


def load_eval_requests():
    """Load full-request evaluation records from base and additional JSONL logs."""
    by_alg_n = defaultdict(list)
    by_alg = defaultdict(list)
    opt_distances = {}
    nn_distances = {}
    for filename in ("eval-request.jsonl", "eval-request-additional.jsonl"):
        path = FULL_DIR / filename
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                row = json.loads(line)
                alg = row["algorithm"]
                task = row["task"]
                tid = task["id"]
                n = len(task["required"])
                res = row["result"]
                ok = res["status"] == "completed" and not res.get("budget_exceeded")
                total_ms = res["timings"]["total"] * 1000.0
                entry = (tid, n, ok, res.get("distance"), total_ms)
                by_alg_n[(alg, n)].append(entry)
                by_alg[alg].append(entry)
                if alg == "dp" and ok:
                    opt_distances[tid] = res["distance"]
                if alg == "nn" and ok:
                    nn_distances[tid] = res["distance"]
    return by_alg_n, by_alg, opt_distances, nn_distances


def load_dp_n15_sample():
    """Load the separate 2-second memory-scaling DP sample for n=15."""
    with (FULL_DIR / "memory-scaling.jsonl").open(encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            if row["n"] == 15 and row["result"]["status"] == "completed":
                return {
                    "elapsed_ms": row["result"]["elapsed_seconds"] * 1000.0,
                    "dp_buffer_mib": row["result"]["details"]["dp_buffer_bytes"] / (1024 * 1024),
                    "peak_rss_mib": row["peak_rss_bytes"] / (1024 * 1024),
                }
    raise ValueError("Missing completed n=15 DP sample in memory-scaling.jsonl")


def percentile(values, q):
    """Compute linear-interpolated percentile for sorted or unsorted values."""
    ordered = sorted(values)
    if not ordered:
        return None
    idx = q * (len(ordered) - 1)
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return ordered[lo]
    frac = idx - lo
    return ordered[lo] * (1.0 - frac) + ordered[hi] * frac


def compute_small_n_stats(by_alg, opt_distances):
    """Compute n<=12 quality-cost metrics across the 1,350 tasks with DP optima."""
    stats = {}
    for alg, entries in by_alg.items():
        sub = [e for e in entries if e[1] <= 12 and e[2]]
        times = [e[4] for e in sub]
        gaps = [100.0 * (e[3] - opt_distances[e[0]]) / opt_distances[e[0]] for e in sub if opt_distances[e[0]] > 0]
        stats[alg] = {
            "count": len(sub),
            "median_ms": median(times),
            "mean_ms": mean(times),
            "p90_ms": percentile(times, 0.90),
            "mean_gap_pct": mean(gaps),
        }
    return stats


def compute_two_stage_savings():
    """Compute paired route distance savings over NN+2-opt per n and overall."""
    by_task = defaultdict(dict)
    with (TWO_STAGE_DIR / "requests.jsonl").open(encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            tid = row["task"]["id"]
            n = len(row["task"]["required"])
            by_task[(n, tid)][row["algorithm"]] = row["result"]["distance"]
    with (TWO_STAGE_DIR / "summary.json").open(encoding="utf-8") as handle:
        summary = json.load(handle)

    methods = (
        "nn+2opt+reinsert",
        "nn+2opt+reinsert-twice",
        "nn+2opt+reinsert+segment-dp",
    )
    groups = [("15", 15), ("20", 20), ("50", 50), ("All (1,350)", None)]
    savings = {}
    for label, target_n in groups:
        tasks = [dists for (n, _), dists in by_task.items() if target_n is None or n == target_n]
        savings[label] = {
            m: mean(dists["nn+2opt"] - dists[m] for dists in tasks)
            for m in methods
        }
    return savings, summary


def svg_header(width, height):
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
    ]


def svg_text(x, y, text, *, size=12, weight="normal", fill=PALETTE["text"], anchor="start"):
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" font-family="{html.escape(FONT_STACK)}" '
        f'font-size="{size}" font-weight="{weight}" fill="{fill}" text-anchor="{anchor}">'
        f"{html.escape(text)}</text>"
    )


def build_tradeoff_svg(by_alg_n, small_stats, dp_sample):
    """Render Figure 1: runtime scaling (n=3..50) and quality-cost trade-off (n<=12)."""
    width, height = 1120, 475
    out = svg_header(width, height)

    # Overall title
    out.append(svg_text(28, 30, "Full-Request Runtime Scaling and Quality-Cost Trade-off (200 ms Budget)", size=17, weight="700"))
    out.append(svg_text(28, 49, "Held-out evaluation split (2,025 tasks; 225 per item count). Total time covers validation, Dijkstra preprocessing, fallback prep, search, and verification.", size=11, fill=PALETTE["muted"]))

    # ---------------- Panel A: Runtime scaling vs n ----------------
    px0, py0, pw, ph = 72, 92, 455, 290
    out.append(svg_text(px0, 78, "A. Median full-request runtime by item count (log scale)", size=13.5, weight="700"))
    out.append(f'<rect x="{px0}" y="{py0}" width="{pw}" height="{ph}" fill="{PALETTE["panel_bg"]}" stroke="{PALETTE["border"]}"/>')

    sizes = [3, 5, 7, 8, 10, 12, 15, 20, 50]
    y_min_log, y_max_log = math.log10(0.2), math.log10(600.0)
    x_pos = lambda idx: px0 + 26 + (pw - 52) * idx / (len(sizes) - 1)
    y_pos_log = lambda ms: py0 + ph - ph * (math.log10(ms) - y_min_log) / (y_max_log - y_min_log)

    for tick in (0.5, 1, 2, 5, 10, 25, 100, 200, 500):
        ty = y_pos_log(tick)
        if tick == 200:
            out.append(f'<line x1="{px0}" y1="{ty:.1f}" x2="{px0+pw}" y2="{ty:.1f}" stroke="{PALETTE["budget"]}" stroke-width="1.5" stroke-dasharray="6,4"/>')
            out.append(svg_text(px0 + pw - 6, ty + 13, "200 ms cooperative budget", size=10.5, weight="600", fill=PALETTE["budget"], anchor="end"))
        else:
            out.append(f'<line x1="{px0}" y1="{ty:.1f}" x2="{px0+pw}" y2="{ty:.1f}" stroke="{PALETTE["grid"]}" stroke-width="1"/>')
        label = f"{tick:g}"
        out.append(svg_text(px0 - 8, ty + 4, label, size=10.5, fill=PALETTE["muted"], anchor="end"))

    for i, n in enumerate(sizes):
        tx = x_pos(i)
        out.append(f'<line x1="{tx:.1f}" y1="{py0}" x2="{tx:.1f}" y2="{py0+ph}" stroke="{PALETTE["grid"]}" stroke-width="0.8"/>')
        out.append(svg_text(tx, py0 + ph + 18, str(n), size=11, fill=PALETTE["text"], anchor="middle"))

    out.append(f'<path d="M{px0} {py0} V{py0+ph} H{px0+pw}" fill="none" stroke="{PALETTE["axis"]}" stroke-width="1.2"/>')
    out.append(svg_text(px0 + pw / 2, py0 + ph + 38, "Distinct required item locations (n)", size=11.5, fill=PALETTE["muted"], anchor="middle"))
    out.append(svg_text(22, py0 + ph / 2, "ms", size=11.5, fill=PALETTE["muted"], anchor="middle"))

    series = [
        ("exhaustive", "exhaustive (675/2,025)", PALETTE["exhaustive"]),
        ("dp", "dp (1,350/2,025)", PALETTE["dp"]),
        ("nn+2opt+reinsert+segment-dp", "nn+2opt+reinsert+segment-dp (2,025/2,025)", PALETTE["nn+2opt+reinsert+segment-dp"]),
        ("nn+2opt", "nn+2opt (2,025/2,025)", PALETTE["nn+2opt"]),
        ("nn", "nn (2,025/2,025)", PALETTE["nn"]),
    ]

    dp_n12_point = None
    for alg, _, color in series:
        pts = []
        for i, n in enumerate(sizes):
            completed = [e[4] for e in by_alg_n[(alg, n)] if e[2]]
            if completed:
                pts.append((n, x_pos(i), y_pos_log(median(completed))))
        if alg == "dp":
            dp_n12_point = pts[-1]
        poly = " ".join(f"{px:.1f},{py:.1f}" for _, px, py in pts)
        out.append(f'<polyline points="{poly}" fill="none" stroke="{color}" stroke-width="2.2"/>')
        for _, px, py in pts:
            out.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3.4" fill="{color}" stroke="#ffffff" stroke-width="1"/>')

    # Callout for exhaustive n<=7 guard
    ex_x, ex_y = x_pos(sizes.index(7)), y_pos_log(median([e[4] for e in by_alg_n[("exhaustive", 7)] if e[2]]))
    out.append(svg_text(ex_x + 8, ex_y - 10, "exhaustive stops at n=7", size=10, fill=PALETTE["exhaustive"], anchor="start"))

    # Separate 2s DP n=15 memory sample marker above the 200ms budget line
    n15_x = x_pos(sizes.index(15))
    n15_y = y_pos_log(dp_sample["elapsed_ms"])
    out.append(f'<line x1="{dp_n12_point[1]:.1f}" y1="{dp_n12_point[2]:.1f}" x2="{n15_x:.1f}" y2="{n15_y:.1f}" stroke="{PALETTE["dp"]}" stroke-width="1.6" stroke-dasharray="3,3"/>')
    out.append(f'<circle cx="{n15_x:.1f}" cy="{n15_y:.1f}" r="4.2" fill="#ffffff" stroke="{PALETTE["dp"]}" stroke-width="2"/>')
    out.append(svg_text(n15_x + 8, n15_y + 4, f'DP n=15: {dp_sample["elapsed_ms"]:.0f} ms (2s)', size=10.0, weight="600", fill=PALETTE["dp"], anchor="start"))

    # Compact legend in top-left of Panel A
    lx, ly = px0 + 12, py0 + 10
    out.append(f'<rect x="{lx}" y="{ly}" width="265" height="96" rx="5" fill="#ffffff" fill-opacity="0.93" stroke="{PALETTE["border"]}"/>')
    for idx, (_, label, color) in enumerate(series):
        row_y = ly + 17 + idx * 17
        out.append(f'<line x1="{lx+10}" y1="{row_y-4}" x2="{lx+28}" y2="{row_y-4}" stroke="{color}" stroke-width="2.2"/>')
        out.append(f'<circle cx="{lx+19}" cy="{row_y-4}" r="2.8" fill="{color}"/>')
        out.append(svg_text(lx + 35, row_y, label, size=10.5, fill=PALETTE["text"]))

    # ---------------- Panel B: Quality vs Cost Trade-off (n <= 12) ----------------
    qx0, qy0, qw, qh = 610, 92, 480, 290
    out.append(svg_text(qx0, 78, "B. Optimality gap vs. p90 runtime on n <= 12 (1,350 tasks)", size=13.5, weight="700"))
    out.append(f'<rect x="{qx0}" y="{qy0}" width="{qw}" height="{qh}" fill="{PALETTE["panel_bg"]}" stroke="{PALETTE["border"]}"/>')

    qx_min, qx_max = math.log10(1.15), math.log10(38.0)
    qy_min, qy_max = -1.2, 24.0
    qx = lambda ms: qx0 + qw * (math.log10(ms) - qx_min) / (qx_max - qx_min)
    qy = lambda gap: qy0 + qh - qh * (gap - qy_min) / (qy_max - qy_min)

    for tick in (1.5, 2, 3, 5, 10, 20, 30):
        tx = qx(tick)
        out.append(f'<line x1="{tx:.1f}" y1="{qy0}" x2="{tx:.1f}" y2="{qy0+qh}" stroke="{PALETTE["grid"]}" stroke-width="0.9"/>')
        out.append(svg_text(tx, qy0 + qh + 18, f"{tick:g}", size=10.5, fill=PALETTE["muted"], anchor="middle"))

    for gtick in (0, 5, 10, 15, 20):
        ty = qy(gtick)
        out.append(f'<line x1="{qx0}" y1="{ty:.1f}" x2="{qx0+qw}" y2="{ty:.1f}" stroke="{PALETTE["grid"]}" stroke-width="0.9"/>')
        out.append(svg_text(qx0 - 8, ty + 4, f"{gtick}%", size=10.5, fill=PALETTE["muted"], anchor="end"))

    out.append(f'<path d="M{qx0} {qy0} V{qy0+qh} H{qx0+qw}" fill="none" stroke="{PALETTE["axis"]}" stroke-width="1.2"/>')
    out.append(svg_text(qx0 + qw / 2, qy0 + qh + 38, "p90 full-request runtime on n <= 12 (ms, log scale)", size=11.5, fill=PALETTE["muted"], anchor="middle"))

    scatter_algs = [
        ("ca-plus", "ca-plus (21.6%)", (10, 4), "start", False),
        ("nn", "nn (10.2%)", (10, 4), "start", False),
        ("ca-minus", "ca-minus (3.9%)", (10, -10), "start", False),
        ("ca-plus+2opt", "ca-plus+2opt (1.74%)", (765, 228), "start", True),
        ("ca-minus+2opt", "ca-minus+2opt (1.53%)", (765, 249), "start", True),
        ("nn+2opt", "nn+2opt (1.41%)", (765, 270), "start", True),
        ("nn+2opt+reinsert", "nn+2opt+reinsert (0.87%)", (765, 291), "start", True),
        ("nn+2opt+reinsert+segment-dp", "nn+2opt+reinsert+segment-dp (0.49%)", (765, 312), "start", True),
        ("dp", "dp (0.00%, 26.5 ms)", (-10, -16), "end", False),
    ]

    # Compute Pareto-undominated frontier dynamically (minimizing both p90_ms and mean_gap_pct)
    candidates = sorted(
        ((small_stats[a]["p90_ms"], small_stats[a]["mean_gap_pct"], a) for a, *_ in scatter_algs),
        key=lambda item: (item[0], item[1]),
    )
    pareto_pts = []
    best_gap = float("inf")
    for t_ms, gap, alg in candidates:
        if gap < best_gap - 1e-12:
            best_gap = gap
            pareto_pts.append((qx(t_ms), qy(gap)))

    pareto_poly = " ".join(f"{px:.1f},{py:.1f}" for px, py in pareto_pts)
    out.append(f'<polyline points="{pareto_poly}" fill="none" stroke="{PALETTE["pareto"]}" stroke-width="1.8" stroke-dasharray="5,4"/>')
    out.append(svg_text(qx0 + qw - 10, qy0 + 20, "Dashed line: empirical Pareto frontier", size=10.5, fill=PALETTE["muted"], anchor="end"))

    for alg, label, (lx_val, ly_val), anchor, abs_pos in scatter_algs:
        st = small_stats[alg]
        px, py = qx(st["p90_ms"]), qy(st["mean_gap_pct"])
        color = PALETTE[alg]
        tx, ty = (lx_val, ly_val) if abs_pos else (px + lx_val, py + ly_val)
        if abs_pos:
            out.append(f'<line x1="{px:.1f}" y1="{py:.1f}" x2="{tx - 5:.1f}" y2="{ty - 3:.1f}" stroke="{PALETTE["border"]}" stroke-width="1"/>')
        out.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="4.5" fill="{color}" stroke="#ffffff" stroke-width="1.3"/>')
        out.append(svg_text(tx, ty, label, size=10.8, weight="600", fill=color, anchor=anchor))

    # Footer
    out.append(svg_text(28, height - 24, "Source: results/full/eval-request.jsonl, eval-request-additional.jsonl, and memory-scaling.jsonl (DP n=15 2s sample). All heuristics completed 2,025/2,025 eval tasks within 200 ms;", size=10, fill=PALETTE["muted"]))
    out.append(svg_text(28, height - 10, "exhaustive completed 675/2,025 (guard n<=7); dp completed 1,350/2,025 (timed out 225/225 at n=15; guard n<=15). In Panel B, 'given' (63.8% gap, 1.42 ms p90) is omitted above the y-axis.", size=10, fill=PALETTE["muted"]))
    out.append("</svg>\n")
    return "\n".join(out)


def build_workload_and_two_stage_svg(views, savings, two_stage_summary):
    """Render Figure 2: 2-opt gains by pattern and large-order two-stage refinement."""
    width, height = 1120, 455
    out = svg_header(width, height)

    out.append(svg_text(28, 30, "Workload Effects on 2-opt Savings and Large-Order Two-Stage Refinement", size=17, weight="700"))
    out.append(svg_text(28, 49, "Left: paired savings of NN+2-opt over NN by pattern (eval, 405 tasks/pattern). Right: extra savings over NN+2-opt on 1,350 fresh large orders (n=15, 20, 50).", size=11, fill=PALETTE["muted"]))

    # ---------------- Panel A: Pattern-level 2-opt savings ----------------
    ax0, ay0, aw, ah = 135, 92, 390, 275
    out.append(svg_text(28, 78, "A. NN minus NN+2-opt distance by pattern (95% CI)", size=13.5, weight="700"))
    out.append(f'<rect x="{ax0}" y="{ay0}" width="{aw}" height="{ah}" fill="{PALETTE["panel_bg"]}" stroke="{PALETTE["border"]}"/>')

    pattern_items = sorted(
        views["G_nn_vs_2opt_by_pattern"].items(),
        key=lambda item: item[1]["mean_difference_m"],
        reverse=True,
    )
    max_x = 28.0
    ax = lambda val: ax0 + aw * val / max_x
    for tick in (0, 5, 10, 15, 20, 25):
        tx = ax(tick)
        out.append(f'<line x1="{tx:.1f}" y1="{ay0}" x2="{tx:.1f}" y2="{ay0+ah}" stroke="{PALETTE["grid"]}" stroke-width="1"/>')
        out.append(svg_text(tx, ay0 + ah + 18, str(tick), size=10.5, fill=PALETTE["muted"], anchor="middle"))

    row_step = ah / len(pattern_items)
    bar_h = 26
    for idx, (pattern, info) in enumerate(pattern_items):
        cy = ay0 + row_step * (idx + 0.5)
        mean_m = info["mean_difference_m"]
        ci_lo, ci_hi = info["ci95_group_bootstrap_m"]
        bw = ax(mean_m) - ax0
        out.append(svg_text(ax0 - 10, cy + 4, pattern, size=11.5, weight="600", fill=PALETTE["text"], anchor="end"))
        out.append(f'<rect x="{ax0}" y="{cy - bar_h/2:.1f}" width="{bw:.1f}" height="{bar_h}" rx="3" fill="{PALETTE["nn+2opt"]}" fill-opacity="0.88"/>')
        # 95% bootstrap CI whisker
        x_lo, x_hi = ax(ci_lo), ax(ci_hi)
        out.append(f'<line x1="{x_lo:.1f}" y1="{cy:.1f}" x2="{x_hi:.1f}" y2="{cy:.1f}" stroke="{PALETTE["text"]}" stroke-width="1.6"/>')
        out.append(f'<line x1="{x_lo:.1f}" y1="{cy-5:.1f}" x2="{x_lo:.1f}" y2="{cy+5:.1f}" stroke="{PALETTE["text"]}" stroke-width="1.6"/>')
        out.append(f'<line x1="{x_hi:.1f}" y1="{cy-5:.1f}" x2="{x_hi:.1f}" y2="{cy+5:.1f}" stroke="{PALETTE["text"]}" stroke-width="1.6"/>')
        out.append(svg_text(x_hi + 7, cy + 4, f"{mean_m:.2f} m", size=11, weight="600", fill=PALETTE["text"]))

    out.append(f'<path d="M{ax0} {ay0} V{ay0+ah} H{ax0+aw}" fill="none" stroke="{PALETTE["axis"]}" stroke-width="1.2"/>')
    out.append(svg_text(ax0 + aw / 2, ay0 + ah + 38, "Mean distance saved over NN (m; 15 seed-group bootstrap CI)", size=11.5, fill=PALETTE["muted"], anchor="middle"))

    # ---------------- Panel B: Two-stage large-order savings ----------------
    bx0, by0, bw_plot, bh_plot = 605, 92, 485, 275
    out.append(svg_text(bx0, 78, "B. Extra distance saved over NN+2-opt on large orders", size=13.5, weight="700"))
    out.append(f'<rect x="{bx0}" y="{by0}" width="{bw_plot}" height="{bh_plot}" fill="{PALETTE["panel_bg"]}" stroke="{PALETTE["border"]}"/>')

    max_y = 3.2
    by = lambda val: by0 + bh_plot - bh_plot * val / max_y
    for tick in (0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0):
        ty = by(tick)
        out.append(f'<line x1="{bx0}" y1="{ty:.1f}" x2="{bx0+bw_plot}" y2="{ty:.1f}" stroke="{PALETTE["grid"]}" stroke-width="1"/>')
        out.append(svg_text(bx0 - 8, ty + 4, f"{tick:.1f}", size=10.5, fill=PALETTE["muted"], anchor="end"))

    group_labels = [
        ("15", "n = 15 (450)"),
        ("20", "n = 20 (450)"),
        ("50", "n = 50 (450)"),
        ("All (1,350)", "All (1,350)"),
    ]
    methods = [
        ("nn+2opt+reinsert", "reinsert (1x)", PALETTE["nn+2opt+reinsert"]),
        ("nn+2opt+reinsert-twice", "reinsert-twice", PALETTE["nn+2opt+reinsert-twice"]),
        ("nn+2opt+reinsert+segment-dp", "reinsert + segment-dp (6-item)", PALETTE["nn+2opt+reinsert+segment-dp"]),
    ]

    group_w = bw_plot / len(group_labels)
    bar_w = 27
    gap_w = 5
    cluster_w = len(methods) * bar_w + (len(methods) - 1) * gap_w

    for g_idx, (key, display_label) in enumerate(group_labels):
        g_left = bx0 + g_idx * group_w + (group_w - cluster_w) / 2
        out.append(svg_text(bx0 + (g_idx + 0.5) * group_w, by0 + bh_plot + 18, display_label, size=11, weight="600", fill=PALETTE["text"], anchor="middle"))
        for m_idx, (alg, _, color) in enumerate(methods):
            val = savings[key][alg]
            rx = g_left + m_idx * (bar_w + gap_w)
            ry = by(val)
            rh = by(0.0) - ry
            out.append(f'<rect x="{rx:.1f}" y="{ry:.1f}" width="{bar_w}" height="{rh:.1f}" rx="2" fill="{color}"/>')
            out.append(svg_text(rx + bar_w / 2, ry - 5, f"{val:.2f}", size=9.8, weight="600", fill=color, anchor="middle"))

    out.append(f'<path d="M{bx0} {by0} V{by0+bh_plot} H{bx0+bw_plot}" fill="none" stroke="{PALETTE["axis"]}" stroke-width="1.2"/>')
    out.append(svg_text(bx0 - 38, by0 + bh_plot / 2, "m", size=11.5, fill=PALETTE["muted"], anchor="middle"))
    out.append(svg_text(bx0 + bw_plot / 2, by0 + bh_plot + 38, "Item count group (fresh unseen seeds 3000-3029)", size=11.5, fill=PALETTE["muted"], anchor="middle"))

    # Legend and timing summary box inside Panel B top-right
    lx, ly = bx0 + bw_plot - 260, by0 + 10
    out.append(f'<rect x="{lx}" y="{ly}" width="250" height="92" rx="5" fill="#ffffff" fill-opacity="0.95" stroke="{PALETTE["border"]}"/>')
    for idx, (alg, label, color) in enumerate(methods):
        row_y = ly + 18 + idx * 17
        out.append(f'<rect x="{lx+10}" y="{row_y-9}" width="11" height="11" rx="2" fill="{color}"/>')
        med_ms = two_stage_summary[alg]["median_total_ms"]
        out.append(svg_text(lx + 27, row_y, f"{label} ({med_ms:.2f} ms med)", size=10.2, fill=PALETTE["text"]))
    ci_lo, ci_hi = two_stage_summary["two_stage_vs_two_reinsertions"]["ci95_seed_bootstrap_m"]
    diff_m = two_stage_summary["two_stage_vs_two_reinsertions"]["mean_saving_m"]
    out.append(svg_text(lx + 10, ly + 71, f"Two-stage vs reinsert-twice: +{diff_m:.2f} m", size=10, weight="600", fill=PALETTE["nn+2opt+reinsert+segment-dp"]))
    out.append(svg_text(lx + 10, ly + 84, f"(95% CI {ci_lo:.2f}-{ci_hi:.2f} m; 0/5,400 timeouts)", size=9.8, fill=PALETTE["muted"]))

    # Footer
    out.append(svg_text(28, height - 22, "Source: Panel A uses results/full/eval-views.json (G_nn_vs_2opt_by_pattern, 2,025 eval tasks across 15 seed groups). Panel B uses results/two-stage-fresh/requests.jsonl and summary.json", size=10, fill=PALETTE["muted"]))
    out.append(svg_text(28, height - 8, "(1,350 fresh tasks, 30 seed groups, 200 ms full-request budget, 5,400/5,400 completed; NN+2-opt baseline mean 228.32 m, median 2.47 ms).", size=10, fill=PALETTE["muted"]))
    out.append("</svg>\n")
    return "\n".join(out)


def main():
    FIGURES_DIR.mkdir(parents=True, exist_ok=True)
    by_alg_n, by_alg, opt_distances, nn_distances = load_eval_requests()
    dp_sample = load_dp_n15_sample()
    small_stats = compute_small_n_stats(by_alg, opt_distances)
    with (FULL_DIR / "eval-views.json").open(encoding="utf-8") as handle:
        views = json.load(handle)
    savings, two_stage_summary = compute_two_stage_savings()

    tradeoff_path = FIGURES_DIR / "runtime-distance-tradeoff.svg"
    workload_path = FIGURES_DIR / "workload-and-two-stage.svg"
    tradeoff_path.write_text(build_tradeoff_svg(by_alg_n, small_stats, dp_sample), encoding="utf-8")
    workload_path.write_text(build_workload_and_two_stage_svg(views, savings, two_stage_summary), encoding="utf-8")

    print(f"Wrote {tradeoff_path.relative_to(ROOT)}")
    print(f"Wrote {workload_path.relative_to(ROOT)}")
    print("\n--- Verified n<=12 metrics (1,350 tasks) ---")
    for alg, st in sorted(small_stats.items(), key=lambda kv: kv[1]["mean_gap_pct"]):
        print(
            f"{alg:28s} | n={st['count']} | med={st['median_ms']:.3f}ms | "
            f"mean={st['mean_ms']:.3f}ms | p90={st['p90_ms']:.3f}ms | gap={st['mean_gap_pct']:.3f}%"
        )
    print("\n--- Verified two-stage savings vs NN+2-opt (1,350 fresh tasks) ---")
    for group, vals in savings.items():
        print(f"{group:12s} | " + " | ".join(f"{k}={v:.3f}m" for k, v in vals.items()))
    print(
        f"\n--- Verified DP n=15 2s sample ---\n"
        f"elapsed={dp_sample['elapsed_ms']:.2f}ms, dp_buffer={dp_sample['dp_buffer_mib']:.3f}MiB, peak_rss={dp_sample['peak_rss_mib']:.2f}MiB"
    )


if __name__ == "__main__":
    main()
