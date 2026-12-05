"""
M11: compare the Manual, Heuristic and RL planners on identical generated scenarios.

Every planner gets a fresh copy of the same seeded digital-twin scenario and is run through the
REAL Orchestrator (compatibility gate, safety policy, telemetry, rollback, re-planning). Nothing
about a planner is special-cased here: the runner records what happened and nothing else.

    python -m crypto_agility.experiments --seeds 1000-1049 --out experiments/results

Outputs: results.csv (one row per scenario x planner), results.json, summary.json,
hand-written SVG charts and a short REPORT.md.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import time
from typing import Any, Dict, Iterable, List, Optional

from crypto_agility.orchestrator import InMemoryRecorder, Orchestrator
from crypto_agility.planning import HeuristicPlanner, ManualPlanner, MigrationPlan, PlanningState
from crypto_agility.policy import SafetyPolicy
from crypto_agility.simulation import DigitalTwinExecutor, DigitalTwinTelemetry, generate_scenario

FIELDS = [
    "scenario_id", "seed", "services", "dependencies", "planner", "success", "compatibility_failures",
    "rollbacks", "replans", "steps_executed", "simulated_completion_seconds", "downtime_service_seconds",
    "planning_ms", "message",
]
DEFAULT_PLANNERS = ("manual", "heuristic", "rl")


class TimedPlanner:
    """Wraps any planner to measure wall-clock planning time without changing its behaviour."""

    def __init__(self, inner):
        self.inner = inner
        self.name = inner.name
        self.seconds = 0.0

    def generate_plan(self, state: PlanningState) -> MigrationPlan:
        started = time.perf_counter()
        try:
            return self.inner.generate_plan(state)
        finally:
            self.seconds += time.perf_counter() - started


def build_planner(name: str, rl_planner=None):
    if name == "manual":
        return ManualPlanner()
    if name == "heuristic":
        return HeuristicPlanner()
    if name == "rl":
        if rl_planner is None:
            from crypto_agility.rl.planner import RLPlanner

            rl_planner = RLPlanner.load_default()
        return rl_planner
    raise ValueError(f"Unknown planner '{name}'")


async def run_one(seed: int, planner, policy: SafetyPolicy, max_replans: int = 3) -> Dict[str, Any]:
    twin = generate_scenario(seed)
    recorder = InMemoryRecorder()
    orch = Orchestrator(DigitalTwinExecutor(twin), DigitalTwinTelemetry(twin), recorder=recorder, policy=policy)

    def get_state(states):
        counts: Dict[str, int] = {}
        for rb in recorder.rollbacks:
            counts[rb["service"]] = counts.get(rb["service"], 0) + 1
        return twin.planning_state(states=states, rollback_counts=counts)

    timed = TimedPlanner(planner)
    loop = await orch.run_closed_loop(timed, get_state, refresh_inventory=twin.rediscover, max_replans=max_replans)
    return {
        "scenario_id": f"scn-{seed}",
        "seed": seed,
        "services": len(twin.services),
        "dependencies": len(twin.dependencies),
        "planner": planner.name,
        "success": bool(loop.success and twin.all_at("MIGRATED")),
        "compatibility_failures": loop.compatibility_blocks,
        "rollbacks": loop.rollbacks,
        "replans": loop.replans,
        "steps_executed": loop.steps_executed,
        "simulated_completion_seconds": round(twin.clock, 1),
        "downtime_service_seconds": round(twin.degraded_seconds, 1),
        "planning_ms": round(timed.seconds * 1000, 2),
        "message": loop.message,
    }


async def run_experiment(seeds: Iterable[int], planners: Iterable[str] = DEFAULT_PLANNERS,
                         policy: Optional[SafetyPolicy] = None, rl_planner=None, max_replans: int = 3) -> List[Dict[str, Any]]:
    policy = policy or SafetyPolicy(observation_window_seconds=30)
    built = {name: build_planner(name, rl_planner) for name in planners}
    rows = []
    for seed in seeds:
        for name, planner in built.items():
            rows.append(await run_one(seed, planner, policy, max_replans))
    return rows


def summarise(rows: List[Dict[str, Any]]) -> Dict[str, Dict[str, float]]:
    out: Dict[str, Dict[str, float]] = {}
    for name in dict.fromkeys(r["planner"] for r in rows):
        mine = [r for r in rows if r["planner"] == name]
        done = [r for r in mine if r["success"]]
        n = len(mine)

        def mean(key, subset=mine):
            return round(sum(r[key] for r in subset) / len(subset), 2) if subset else None

        out[name] = {
            "scenarios": n,
            "success_rate": round(len(done) / n, 3) if n else 0.0,
            "mean_compatibility_failures": mean("compatibility_failures"),
            "mean_rollbacks": mean("rollbacks"),
            "mean_replans": mean("replans"),
            "mean_steps_executed": mean("steps_executed"),
            "mean_downtime_service_seconds": mean("downtime_service_seconds"),
            "mean_completion_seconds_successful": mean("simulated_completion_seconds", done),
            "mean_planning_ms": mean("planning_ms"),
        }
    return out


# --- output --------------------------------------------------------------------------------

COLOURS = {"manual": "#b45309", "heuristic": "#2563eb", "rl": "#059669"}


def bar_chart_svg(title: str, values: Dict[str, float], unit: str = "") -> str:
    """A tiny dependency-free SVG bar chart (no matplotlib, so the approved stack stays small)."""
    width, height, left, top, bar_h, gap = 520, 60 + 44 * len(values), 110, 44, 28, 16
    peak = max([v for v in values.values() if v is not None] + [1e-9])
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" font-family="sans-serif">',
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
        f'<text x="16" y="26" font-size="16" font-weight="600" fill="#111827">{title}</text>',
    ]
    for i, (name, v) in enumerate(values.items()):
        y = top + i * (bar_h + gap)
        w = 0 if v is None else (width - left - 90) * (v / peak)
        label = "n/a" if v is None else (f"{v:.0%}" if unit == "%" else f"{v:g}{unit}")
        parts += [
            f'<text x="{left - 10}" y="{y + 19}" font-size="13" text-anchor="end" fill="#374151">{name}</text>',
            f'<rect x="{left}" y="{y}" width="{max(w, 1):.1f}" height="{bar_h}" rx="4" fill="{COLOURS.get(name, "#6b7280")}"/>',
            f'<text x="{left + w + 8:.1f}" y="{y + 19}" font-size="13" fill="#111827">{label}</text>',
        ]
    parts.append("</svg>")
    return "\n".join(parts)


CHARTS = [
    ("success_rate", "Success rate", "%"),
    ("mean_compatibility_failures", "Compatibility blocks per scenario", ""),
    ("mean_rollbacks", "Rollbacks per scenario", ""),
    ("mean_downtime_service_seconds", "Simulated downtime (service-seconds)", ""),
    ("mean_completion_seconds_successful", "Simulated completion time, successful runs (s)", ""),
    ("mean_planning_ms", "Planning time per scenario (ms)", ""),
]


def write_outputs(rows: List[Dict[str, Any]], summary: Dict[str, Dict[str, float]], out_dir: str, config: Dict[str, Any]) -> List[str]:
    os.makedirs(out_dir, exist_ok=True)
    written = []
    path = os.path.join(out_dir, "results.csv")
    with open(path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    written.append(path)
    for name, data in (("results.json", rows), ("summary.json", {"config": config, "summary": summary})):
        path = os.path.join(out_dir, name)
        with open(path, "w") as fh:
            json.dump(data, fh, indent=2)
        written.append(path)
    for key, title, unit in CHARTS:
        path = os.path.join(out_dir, f"{key}.svg")
        with open(path, "w") as fh:
            fh.write(bar_chart_svg(title, {p: s[key] for p, s in summary.items()}, unit))
        written.append(path)
    path = os.path.join(out_dir, "REPORT.md")
    with open(path, "w") as fh:
        fh.write(report_markdown(summary, config))
    written.append(path)
    return written


def report_markdown(summary: Dict[str, Dict[str, float]], config: Dict[str, Any]) -> str:
    header = "| Planner | Success | Compat blocks | Rollbacks | Re-plans | Steps | Downtime (svc·s) | Completion (s) | Planning (ms) |"
    lines = [
        "# M11 experiment results",
        "",
        f"Scenarios: seeds {config['seeds']} ({config['scenario_count']} generated digital-twin scenarios, never used in RL training).",
        "Every planner ran through the same Orchestrator, Compatibility Engine and Safety Policy.",
        "",
        header,
        "|" + "---|" * 9,
    ]
    for name, s in summary.items():
        lines.append(
            f"| {name} | {s['success_rate']:.0%} | {s['mean_compatibility_failures']} | {s['mean_rollbacks']} | "
            f"{s['mean_replans']} | {s['mean_steps_executed']} | {s['mean_downtime_service_seconds']} | "
            f"{s['mean_completion_seconds_successful']} | {s['mean_planning_ms']} |"
        )
    lines += [
        "",
        "Values are means per scenario. Completion time is simulated time and only counts successful runs.",
        "Results come from the digital twin, not a live cluster; see docs/rl.md for limitations.",
        "",
    ]
    return "\n".join(lines)


def parse_seeds(text: str) -> List[int]:
    seeds: List[int] = []
    for part in text.split(","):
        if "-" in part:
            a, b = part.split("-")
            seeds.extend(range(int(a), int(b) + 1))
        elif part.strip():
            seeds.append(int(part))
    return seeds


def main() -> None:
    p = argparse.ArgumentParser(description="Compare planners on generated digital-twin scenarios.")
    p.add_argument("--seeds", default="1000-1049", help="e.g. 1000-1049 or 1,2,3")
    p.add_argument("--planners", default=",".join(DEFAULT_PLANNERS))
    p.add_argument("--out", default="experiments/results")
    p.add_argument("--max-replans", type=int, default=3)
    args = p.parse_args()
    seeds = parse_seeds(args.seeds)
    planners = [x.strip() for x in args.planners.split(",") if x.strip()]
    rows = asyncio.run(run_experiment(seeds, planners, max_replans=args.max_replans))
    summary = summarise(rows)
    config = {"seeds": args.seeds, "scenario_count": len(seeds), "planners": planners, "max_replans": args.max_replans}
    for path in write_outputs(rows, summary, args.out, config):
        print("wrote", path)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
