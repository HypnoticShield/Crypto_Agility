"""M11: planner comparison runner, outputs and API."""

import csv
import json

from crypto_agility.experiments import (
    bar_chart_svg,
    parse_seeds,
    run_experiment,
    summarise,
    write_outputs,
)

SEEDS = [1000, 1001, 1002, 1003]


async def test_same_scenarios_for_every_planner_and_reproducible():
    rows = await run_experiment(SEEDS, ["manual", "heuristic"])
    assert len(rows) == len(SEEDS) * 2
    for seed in SEEDS:
        pair = [r for r in rows if r["seed"] == seed]
        assert {r["planner"] for r in pair} == {"manual", "heuristic"}
        assert len({(r["services"], r["dependencies"]) for r in pair}) == 1
    again = await run_experiment(SEEDS, ["manual", "heuristic"])
    strip = lambda rs: [{k: v for k, v in r.items() if k != "planning_ms"} for r in rs]  # noqa: E731
    assert strip(rows) == strip(again)


async def test_safety_gate_holds_for_every_planner():
    """The heuristic never proposes an unsafe step; the manual runbook is stopped by the gate."""
    rows = await run_experiment(SEEDS, ["manual", "heuristic"])
    summary = summarise(rows)
    assert summary["heuristic"]["mean_compatibility_failures"] == 0
    assert summary["manual"]["mean_compatibility_failures"] > 0
    assert summary["heuristic"]["success_rate"] >= summary["manual"]["success_rate"]


async def test_outputs_written(tmp_path):
    rows = await run_experiment(SEEDS[:2], ["heuristic"])
    summary = summarise(rows)
    files = write_outputs(rows, summary, str(tmp_path), {"seeds": "1000-1001", "scenario_count": 2, "planners": ["heuristic"]})
    names = {p.split("/")[-1] for p in files}
    assert {"results.csv", "results.json", "summary.json", "REPORT.md", "success_rate.svg"} <= names
    with open(tmp_path / "results.csv") as fh:
        assert len(list(csv.DictReader(fh))) == 2
    assert json.loads((tmp_path / "summary.json").read_text())["summary"]["heuristic"]["scenarios"] == 2


def test_svg_and_seed_parsing():
    svg = bar_chart_svg("Success", {"manual": 0.1, "heuristic": 0.9, "rl": None}, "%")
    assert svg.startswith("<svg") and "90%" in svg and "n/a" in svg
    assert parse_seeds("1-3,7") == [1, 2, 3, 7]


def test_experiment_api(client):
    r = client.post("/api/experiments/run", json={"scenarios": 2, "planners": ["manual", "heuristic"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body["summary"]) == {"manual", "heuristic"} and len(body["rows"]) == 4
    listed = client.get("/api/experiments").json()
    assert listed[0]["id"] == body["id"]
