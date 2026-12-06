import React, { useEffect, useMemo, useRef, useState } from "react";
import cytoscape, { Core } from "cytoscape";
import { Pause, Play, SkipBack, SkipForward } from "lucide-react";

// Live migration replay: services turn red (LEGACY) -> amber (HYBRID) -> green (MIGRATED),
// edges light up when both ends negotiate ML-KEM, and rollbacks / blocks flash on the node.

export type Profile = "LEGACY" | "HYBRID_CAPABLE" | "MIGRATED";

export interface Frame {
  profiles: Record<string, string>;
  label: string;
  service?: string;
  kind?: "start" | "deploy" | "ok" | "rollback" | "blocked" | "done";
}

export interface LoopLike {
  runs: Array<{ steps: Array<{ service: string; from_profile: string; to_profile: string; status?: string; detail?: string }> }>;
}

export const PROFILE_FILL: Record<string, { fill: string; border: string }> = {
  LEGACY: { fill: "#dc2626", border: "#fca5a5" },
  HYBRID_CAPABLE: { fill: "#f59e0b", border: "#fde68a" },
  MIGRATED: { fill: "#65a30d", border: "#bef264" },
};

const rung = (p: string) => (p === "MIGRATED" ? 2 : p === "HYBRID_CAPABLE" ? 1 : 0);

/** Turns an orchestrator loop result into replay frames, starting from the given profiles. */
export function framesFromLoop(loop: LoopLike, start: Record<string, string>): Frame[] {
  const cur = { ...start };
  const frames: Frame[] = [{ profiles: { ...cur }, label: "Start", kind: "start" }];
  loop.runs.forEach((run, ri) => {
    run.steps.forEach((s) => {
      const st = s.status || "";
      if (st === "COMPLETED") {
        cur[s.service] = s.to_profile;
        frames.push({ profiles: { ...cur }, label: `Run ${ri + 1}: ${s.service} → ${s.to_profile}`, service: s.service, kind: "ok" });
      } else if (st === "ROLLED_BACK" || st === "FAILED") {
        frames.push({
          profiles: { ...cur, [s.service]: s.to_profile },
          label: `Run ${ri + 1}: canary ${s.service} → ${s.to_profile}`,
          service: s.service,
          kind: "deploy",
        });
        frames.push({
          profiles: { ...cur },
          label: `Rollback ${s.service}: ${s.detail || "unhealthy after rollout"}`,
          service: s.service,
          kind: "rollback",
        });
      } else if (st === "BLOCKED") {
        frames.push({
          profiles: { ...cur },
          label: `Blocked ${s.service} → ${s.to_profile}: ${s.detail || "compatibility gate"}`,
          service: s.service,
          kind: "blocked",
        });
      }
    });
  });
  frames.push({ profiles: { ...cur }, label: "End state", kind: "done" });
  return frames;
}

export const ReplayGraph: React.FC<{
  services: string[];
  edges: Array<[string, string]>;
  frames: Frame[];
  height?: number;
  autoPlay?: boolean;
}> = ({ services, edges, frames, height = 320, autoPlay = true }) => {
  const ref = useRef<HTMLDivElement>(null);
  const cy = useRef<Core | null>(null);
  const [idx, setIdx] = useState(0);
  const [playing, setPlaying] = useState(autoPlay);
  const [speed, setSpeed] = useState(900);
  const key = useMemo(() => services.join(",") + "|" + edges.map((e) => e.join(">")).join(","), [services, edges]);

  useEffect(() => {
    setIdx(0);
    setPlaying(autoPlay);
  }, [frames, autoPlay]);

  useEffect(() => {
    if (!ref.current) return;
    const inst = cytoscape({
      container: ref.current,
      elements: [
        ...services.map((s) => ({ group: "nodes" as const, data: { id: s, name: s, profile: "LEGACY" } })),
        ...edges.map(([a, b]) => ({ group: "edges" as const, data: { id: `${a}->${b}`, source: a, target: b } })),
      ],
      style: [
        {
          selector: "node",
          style: {
            label: "data(name)",
            color: "#f5f5f5",
            "text-outline-color": "#1c1c1c",
            "text-outline-width": 2,
            "font-family": "JetBrains Mono, monospace",
            "font-size": "11px",
            "text-valign": "bottom",
            "text-margin-y": 6,
            width: 40,
            height: 40,
            "border-width": 3,
            "transition-property": "background-color, border-color, width, height",
            "transition-duration": 0.45,
          } as any,
        },
        ...Object.entries(PROFILE_FILL).map(([p, c]) => ({
          selector: `node[profile = '${p}']`,
          style: { "background-color": c.fill, "border-color": c.border },
        })),
        {
          selector: "edge",
          style: {
            width: 2.5,
            "line-color": "rgba(220, 38, 38, 0.55)",
            "line-style": "dashed",
            "target-arrow-color": "#fca5a5",
            "target-arrow-shape": "triangle",
            "curve-style": "bezier",
            "transition-property": "line-color",
            "transition-duration": 0.45,
          } as any,
        },
        { selector: "edge.pq", style: { "line-color": "#a3e635", "target-arrow-color": "#bef264", "line-style": "solid" } },
        { selector: "node.active", style: { width: 52, height: 52, "border-color": "#d9f5ff", "border-width": 5 } },
        { selector: "node.flash-rollback", style: { "overlay-color": "#ef4444", "overlay-opacity": 0.55, "overlay-padding": 14, "overlay-shape": "ellipse" } as any },
        { selector: "node.flash-blocked", style: { "overlay-color": "#f59e0b", "overlay-opacity": 0.5, "overlay-padding": 14, "overlay-shape": "ellipse" } as any },
        { selector: "node.flash-ok", style: { "overlay-color": "#a3e635", "overlay-opacity": 0.35, "overlay-padding": 10, "overlay-shape": "ellipse" } as any },
      ],
      layout: { name: "breadthfirst", directed: true, padding: 30, spacingFactor: 1.2 },
      userZoomingEnabled: false,
      userPanningEnabled: false,
      boxSelectionEnabled: false,
    });
    cy.current = inst;
    return () => {
      inst.destroy();
      cy.current = null;
    };
  }, [key]);

  // apply a frame
  useEffect(() => {
    const inst = cy.current;
    const f = frames[idx];
    if (!inst || !f) return;
    inst.nodes().forEach((n) => {
      n.data("profile", f.profiles[n.id()] || "LEGACY");
      n.removeClass("active flash-rollback flash-blocked flash-ok");
    });
    inst.edges().forEach((e) => {
      const pq = rung(f.profiles[e.data("source")] || "LEGACY") >= 1 && rung(f.profiles[e.data("target")] || "LEGACY") >= 1;
      if (pq) e.addClass("pq");
      else e.removeClass("pq");
    });
    if (f.service) {
      const n = inst.getElementById(f.service);
      n.addClass("active");
      const cls = f.kind === "rollback" ? "flash-rollback" : f.kind === "blocked" ? "flash-blocked" : f.kind === "ok" ? "flash-ok" : "";
      if (cls) {
        n.addClass(cls);
        const t = window.setTimeout(() => n.removeClass(cls), Math.min(speed * 0.7, 650));
        return () => window.clearTimeout(t);
      }
    }
  }, [idx, frames, key, speed]);

  // playback
  useEffect(() => {
    if (!playing) return;
    if (idx >= frames.length - 1) {
      setPlaying(false);
      return;
    }
    const t = window.setTimeout(() => setIdx((i) => Math.min(i + 1, frames.length - 1)), speed);
    return () => window.clearTimeout(t);
  }, [playing, idx, frames.length, speed]);

  const f = frames[idx];
  const counts = f ? Object.values(f.profiles) : [];
  const kindColour =
    f?.kind === "rollback" ? "var(--accent-rose)" : f?.kind === "blocked" ? "var(--accent-amber)" : f?.kind === "ok" ? "var(--accent-emerald)" : "var(--accent-light)";

  return (
    <div className="replay">
      <div className="replay-canvas" ref={ref} style={{ height }} />
      <div className="replay-status" style={{ color: kindColour }}>
        <span className="replay-step">
          {idx + 1}/{frames.length}
        </span>
        {f?.label}
      </div>
      <div className="replay-controls">
        <button className="btn-action" onClick={() => setIdx(0)} title="Back to start">
          <SkipBack size={14} />
        </button>
        <button
          className="btn-action btn-primary"
          onClick={() => {
            if (idx >= frames.length - 1) setIdx(0);
            setPlaying((p) => !p);
          }}
        >
          {playing ? <Pause size={14} /> : <Play size={14} />} {playing ? "Pause" : "Play"}
        </button>
        <button className="btn-action" onClick={() => setIdx(frames.length - 1)} title="Jump to end">
          <SkipForward size={14} />
        </button>
        <input
          className="scrubber"
          type="range"
          min={0}
          max={Math.max(frames.length - 1, 0)}
          value={idx}
          onChange={(e) => {
            setPlaying(false);
            setIdx(Number(e.target.value));
          }}
        />
        <select className="field" value={speed} onChange={(e) => setSpeed(Number(e.target.value))}>
          <option value={1500}>0.5×</option>
          <option value={900}>1×</option>
          <option value={450}>2×</option>
          <option value={200}>4×</option>
        </select>
      </div>
      <div className="replay-legend">
        {(["LEGACY", "HYBRID_CAPABLE", "MIGRATED"] as const).map((p) => (
          <span key={p}>
            <i className="legend-dot" style={{ background: PROFILE_FILL[p].fill }} /> {p} ({counts.filter((c) => c === p).length})
          </span>
        ))}
        <span>
          <i className="legend-line pq" /> ML-KEM connection
        </span>
        <span>
          <i className="legend-line" /> classical connection
        </span>
      </div>
    </div>
  );
};

/** Loads nodes and edges from the dependency graph API. */
export function useGraphTopology(refreshKey: unknown = null) {
  const [topo, setTopo] = useState<{ services: string[]; edges: Array<[string, string]>; profiles: Record<string, string> } | null>(null);
  useEffect(() => {
    fetch("/api/graph")
      .then((r) => r.json())
      .then((g) => {
        const services = g.elements.nodes.map((n: any) => n.data.id as string);
        const names: Record<string, string> = Object.fromEntries(g.elements.nodes.map((n: any) => [n.data.id, n.data.name]));
        const profiles: Record<string, string> = Object.fromEntries(g.elements.nodes.map((n: any) => [n.data.name, n.data.crypto_profile]));
        setTopo({
          services: services.map((id: string) => names[id]),
          edges: g.elements.edges.map((e: any) => [names[e.data.source], names[e.data.target]] as [string, string]),
          profiles,
        });
      })
      .catch(() => setTopo(null));
  }, [refreshKey]);
  return topo;
}
