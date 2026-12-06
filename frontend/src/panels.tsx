import React, { useState } from "react";
import { FileUp, FlaskConical, Play, RotateCcw, Route, TimerReset, Wand2 } from "lucide-react";
import SpotlightCard from "./components/reactbits/SpotlightCard";
import { Frame, framesFromLoop, ReplayGraph, useGraphTopology } from "./replay";

// Shared helpers ----------------------------------------------------------------------------

export async function api<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, {
    method: body === undefined ? "GET" : "POST",
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ? JSON.stringify(data.detail) : `HTTP ${res.status}`);
  return data as T;
}

export const statusColour = (s: string) =>
  s === "COMPLETED" || s === "true"
    ? "var(--accent-emerald)"
    : s === "ROLLED_BACK" || s === "BLOCKED"
    ? "var(--accent-amber)"
    : s === "FAILED" || s === "false"
    ? "var(--accent-rose)"
    : "var(--text-secondary)";

// Glassy Dune panel built on React Bits SpotlightCard (orange light follows the pointer).
export const GlassCard: React.FC<{ children: React.ReactNode; style?: React.CSSProperties }> = ({ children, style }) => (
  <SpotlightCard
    className="glass-card"
    spotlightColor="#fb923c"
    intensity={0.12}
    borderGlow={0.5}
    spotlightSize={320}
    style={
      {
        "--spotlight-card-surface": "var(--bg-card)",
        "--spotlight-card-border": "var(--border-color)",
        "--spotlight-card-shadow": "var(--shadow)",
        ...style,
      } as React.CSSProperties
    }
  >
    {children}
  </SpotlightCard>
);

export const ErrorLine: React.FC<{ error: string | null }> = ({ error }) =>
  error ? <p style={{ color: "var(--accent-rose)", marginTop: "0.5rem" }}>{error}</p> : null;

// Migration (M7 + M9) -------------------------------------------------------------------------

interface Step {
  order: number;
  service: string;
  from_profile: string;
  to_profile: string;
  reason: string;
  status?: string;
  detail?: string;
}
interface Plan {
  planner: string;
  steps: Step[];
  unplanned: Record<string, string>;
  warnings: string[];
}
interface Run {
  plan_id: string;
  status: string;
  message: string;
  steps: Step[];
}
interface Loop {
  planner: string;
  success: boolean;
  runs: Run[];
  replans: number;
  compatibility_blocks: number;
  rollbacks: number;
  steps_executed: number;
  message: string;
}
interface TimelineEvent {
  service: string | null;
  type: string;
  message: string;
  plan_id: string | null;
}

export const MigrationPanel: React.FC<{ onChanged: () => void }> = ({ onChanged }) => {
  const [planner, setPlanner] = useState("heuristic");
  const [fault, setFault] = useState("");
  const [plan, setPlan] = useState<Plan | null>(null);
  const [loop, setLoop] = useState<Loop | null>(null);
  const [events, setEvents] = useState<TimelineEvent[]>([]);
  const [frames, setFrames] = useState<Frame[] | null>(null);
  const [topoKey, setTopoKey] = useState(0);
  const topo = useGraphTopology(topoKey);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const guard = async (fn: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  const generate = () =>
    guard(async () => setPlan(await api<Plan>("/api/plans/generate", { planner, target_profile: "MIGRATED" })));

  const run = () =>
    guard(async () => {
      const body: Record<string, unknown> = { planner, target_profile: "MIGRATED", max_replans: 2 };
      if (fault) body.fault = { service: fault, mode: "error", on_profile: "MIGRATED" };
      const before = await api<any>("/api/graph");
      const start: Record<string, string> = Object.fromEntries(
        before.elements.nodes.map((n: any) => [n.data.name, n.data.crypto_profile])
      );
      const result = await api<Loop>("/api/orchestrator/run", body);
      setLoop(result);
      setFrames(framesFromLoop(result, start));
      setTopoKey((k) => k + 1);
      const ids = new Set(result.runs.map((r) => r.plan_id));
      const tl = await api<{ events: TimelineEvent[] }>("/api/orchestrator/timeline?limit=2000");
      setEvents(tl.events.filter((e) => e.plan_id === null || ids.has(e.plan_id)).slice(-80));
      onChanged();
    });

  const reset = () =>
    guard(async () => {
      await api("/api/simulation/reset", {});
      setPlan(null);
      setLoop(null);
      setEvents([]);
      setFrames(null);
      setTopoKey((k) => k + 1);
      onChanged();
    });

  const stale = () =>
    guard(async () => {
      await api("/api/demo/stale-inventory", { service: "service-a", recorded_profile: "HYBRID_CAPABLE" });
      onChanged();
    });

  return (
    <div className="page"><div className="page-inner">
      <GlassCard>
        <h3>Plan and run a migration</h3>
        <p className="card-lead">
          Runs on the digital twin by default. Pick a planner, optionally inject a fault, and watch the closed loop
          detect, roll back and re-plan.
        </p>
        <div className="controls">
          <label>
            Planner{" "}
            <select className="field" value={planner} onChange={(e) => setPlanner(e.target.value)}>
              <option value="manual">manual (runbook)</option>
              <option value="heuristic">heuristic</option>
              <option value="rl">rl (PPO)</option>
            </select>
          </label>
          <label>
            Inject fault on{" "}
            <select className="field" value={fault} onChange={(e) => setFault(e.target.value)}>
              <option value="">none</option>
              <option value="service-b">service-b (errors at MIGRATED)</option>
              <option value="service-c">service-c (errors at MIGRATED)</option>
            </select>
          </label>
          <button className="btn-action" disabled={busy} onClick={generate}>
            <Wand2 size={14} /> Generate plan
          </button>
          <button className="btn-action btn-primary" disabled={busy} onClick={run}>
            <Play size={14} /> Run closed loop
          </button>
          <button className="btn-action" disabled={busy} onClick={stale}>
            <TimerReset size={14} /> Make inventory stale (service-a)
          </button>
          <button className="btn-action" disabled={busy} onClick={reset}>
            <RotateCcw size={14} /> Reset to all-LEGACY
          </button>
        </div>
        <ErrorLine error={error} />
      </GlassCard>

      {frames && topo && (
        <GlassCard>
          <h4>Live replay</h4>
          <p className="card-lead" style={{ marginTop: 0 }}>
            Every step of the run, in order. Nodes flash red on a rollback and amber when the compatibility gate blocks a
            step; connections turn solid green once both ends negotiate ML-KEM.
          </p>
          <ReplayGraph services={topo.services} edges={topo.edges} frames={frames} height={340} />
        </GlassCard>
      )}

      {plan && (
        <GlassCard>
          <h4>
            <Route size={15} style={{ verticalAlign: "-2px", marginRight: 6 }} />
            Proposed plan ({plan.planner})
          </h4>
          <table className="data-table">
            <tbody>
              {plan.steps.map((s) => (
                <tr key={s.order}>
                  <td>{s.order}</td>
                  <td>{s.service}</td>
                  <td>{s.from_profile} → {s.to_profile}</td>
                  <td style={{ color: "var(--text-secondary)" }}>{s.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {[...plan.warnings, ...Object.entries(plan.unplanned).map(([k, v]) => `${k}: ${v}`)].map((w) => (
            <p key={w} style={{ color: "var(--accent-amber)" }}>{w}</p>
          ))}
        </GlassCard>
      )}

      {loop && (
        <GlassCard>
          <h4 style={{ color: loop.success ? "var(--accent-emerald)" : "var(--accent-rose)" }}>
            {loop.success ? "Migration complete" : "Migration stopped"}: {loop.message}
          </h4>
          <div className="stat-row">
            <div className="stat"><strong>{loop.steps_executed}</strong>steps executed</div>
            <div className="stat"><strong>{loop.rollbacks}</strong>rollbacks</div>
            <div className="stat"><strong>{loop.compatibility_blocks}</strong>compatibility blocks</div>
            <div className="stat"><strong>{loop.replans}</strong>re-plans</div>
          </div>
          {loop.runs.map((r, i) => (
            <div key={r.plan_id} style={{ marginTop: "0.6rem" }}>
              <strong>Run {i + 1}</strong>{" "}
              <span style={{ color: statusColour(r.status) }}>{r.status}</span>
              <table className="data-table">
                <tbody>
                  {r.steps.map((s) => (
                    <tr key={`${r.plan_id}-${s.order}`}>
                      <td>{s.service}</td>
                      <td>{s.from_profile} → {s.to_profile}</td>
                      <td style={{ color: statusColour(s.status || "") }}>{s.status}</td>
                      <td style={{ color: "var(--text-secondary)" }}>{s.detail}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}
        </GlassCard>
      )}

      {events.length > 0 && (
        <GlassCard>
          <h4>Timeline</h4>
          <table className="data-table">
            <tbody>
              {events.map((e, i) => (
                <tr key={i}>
                  <td style={{ fontFamily: "var(--font-mono)" }}>{e.type}</td>
                  <td>{e.service || ""}</td>
                  <td style={{ color: "var(--text-secondary)" }}>{e.message}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </GlassCard>
      )}
    </div></div>
  );
};

// Experiments (M11) -------------------------------------------------------------------------

type Summary = Record<string, Record<string, number | null>>;

const METRICS: Array<[string, string]> = [
  ["success_rate", "Success rate"],
  ["mean_compatibility_failures", "Compatibility blocks"],
  ["mean_rollbacks", "Rollbacks"],
  ["mean_replans", "Re-plans"],
  ["mean_steps_executed", "Steps executed"],
  ["mean_downtime_service_seconds", "Downtime (service·s)"],
  ["mean_completion_seconds_successful", "Completion time (s)"],
  ["mean_planning_ms", "Planning time (ms)"],
];

export const ExperimentsPanel: React.FC = () => {
  const [count, setCount] = useState(20);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [notes, setNotes] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await api<{ summary: Summary; notes: string[] }>("/api/experiments/run", { scenarios: count });
      setSummary(res.summary);
      setNotes(res.notes);
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  const planners = summary ? Object.keys(summary) : [];
  return (
    <div className="page"><div className="page-inner">
      <GlassCard>
        <h3>Compare planners on generated scenarios</h3>
        <p className="card-lead">
          Every planner gets the same seeded digital-twin scenarios (seeds from 1000, never used for RL training) and runs
          through the same orchestrator, compatibility gate and safety policy.
        </p>
        <div className="controls">
        <label>
          Scenarios
          <input
            type="number"
            min={1}
            max={50}
            value={count}
            onChange={(e) => setCount(Number(e.target.value))}
            className="field" style={{ width: 80 }}
          />
        </label>
        <button className="btn-action btn-primary" disabled={busy} onClick={run}>
          <FlaskConical size={14} /> {busy ? "Running…" : "Run experiment"}
        </button>
        </div>
        <ErrorLine error={error} />
        {notes.map((n) => (
          <p key={n} style={{ color: "var(--accent-amber)" }}>{n}</p>
        ))}
      </GlassCard>
      {summary && (
        <GlassCard>
          <table className="data-table">
            <thead>
              <tr>
                <th>Metric (mean per scenario)</th>
                {planners.map((p) => (
                  <th key={p}>{p}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {METRICS.map(([key, label]) => {
                const values = planners.map((p) => summary[p][key]);
                const peak = Math.max(...values.map((v) => v ?? 0), 1e-9);
                return (
                  <tr key={key}>
                    <td>{label}</td>
                    {values.map((v, i) => (
                      <td key={planners[i]}>
                        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                          <div className="bar" style={{ width: `${((v ?? 0) / peak) * 80}px` }} />
                          {v === null ? "n/a" : key === "success_rate" ? `${Math.round(v * 100)}%` : v}
                        </div>
                      </td>
                    ))}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </GlassCard>
      )}
    </div></div>
  );
};

// PDF demo ------------------------------------------------------------------------------------

interface ReaderResult {
  reader: string;
  reader_profile: string;
  opened: boolean;
  reason: string;
  text_preview: string;
}
interface Stage {
  title: string;
  profile: string;
  pdf_encryption: { cipher: string; V: number; R: number };
  envelope_methods: string[];
  pdf_bytes: number;
  envelope_bytes: number;
  readers: ReaderResult[];
  files: string[];
  demo_password?: string;
}
interface PdfReport {
  blocked_jump: { attempted: string; allowed: boolean; blockers: string[] };
  stages: Stage[];
  downloads: string[];
  note: string;
}

const PROFILE_COLOUR: Record<string, string> = {
  LEGACY: "var(--accent-rose)",
  HYBRID_CAPABLE: "var(--accent-amber)",
  MIGRATED: "var(--accent-emerald)",
};

export const PdfDemoPanel: React.FC = () => {
  const [file, setFile] = useState<File | null>(null);
  const [report, setReport] = useState<PdfReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      let pdf_base64: string | undefined;
      if (file) {
        const bytes = new Uint8Array(await file.arrayBuffer());
        let binary = "";
        for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
        pdf_base64 = btoa(binary);
      }
      setReport(await api<PdfReport>("/api/pdf-demo/run", { pdf_base64, reveal_passwords: true }));
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="page"><div className="page-inner">
      <GlassCard>
        <h3>Change the encryption of a PDF: legacy → hybrid → post-quantum</h3>
        <p className="card-lead">
          The PDF itself moves from RC4-128 to AES-256, and the key that unlocks it moves from an RSA-2048 wrap to an
          X25519 + ML-KEM-768 hybrid wrap. Readers are treated like callers, so the same compatibility gate applies.
        </p>
        <div className="controls">
          <input
            type="file"
            className="field"
            accept="application/pdf"
            onChange={(e) => setFile(e.target.files?.[0] || null)}
          />
          <button className="btn-action btn-primary" disabled={busy} onClick={run}>
            <FileUp size={14} /> {busy ? "Encrypting…" : file ? "Run on my PDF" : "Run on sample PDF"}
          </button>
        </div>
        <ErrorLine error={error} />
      </GlassCard>

      {report &&
        report.stages.map((st, i) => (
          <GlassCard key={st.profile} style={{ borderLeft: `4px solid ${PROFILE_COLOUR[st.profile]}` }}>
            <h4 style={{ color: PROFILE_COLOUR[st.profile] }}>
              {i + 1}. {st.title} ({st.profile})
            </h4>
            <div className="meta-group" style={{ marginTop: "0.5rem" }}>
              <span className="meta-label">PDF encryption</span>
              <span className="meta-value">
                {st.pdf_encryption.cipher} · /V {st.pdf_encryption.V} /R {st.pdf_encryption.R} · {st.pdf_bytes} bytes
              </span>
            </div>
            <div className="meta-group">
              <span className="meta-label">Key envelope</span>
              <span className="meta-value">{st.envelope_methods.join(" + ")} · {st.envelope_bytes} bytes</span>
            </div>
            {st.readers.map((r, j) => (
              <p key={j} style={{ margin: "0.25rem 0", color: r.opened ? "var(--accent-emerald)" : "var(--accent-rose)" }}>
                {r.opened ? "✔ opens" : "✖ locked out"} — {r.reader} ({r.reader_profile} software):{" "}
                <span style={{ color: "var(--text-secondary)" }}>{r.reason}</span>
              </p>
            ))}
            <p style={{ marginTop: "0.5rem" }}>
              {st.files.map((f) => (
                <a key={f} href={`/api/pdf-demo/files/${f}`} className="file-link">
                  {f}
                </a>
              ))}
            </p>
            {st.demo_password && (
              <p style={{ color: "var(--text-muted)", fontSize: "0.8rem" }}>
                Demo password to open this file in a PDF viewer: <code>{st.demo_password}</code>
              </p>
            )}
            {i === 0 && (
              <p style={{ marginTop: "0.6rem", color: "var(--accent-amber)" }}>
                Tried {report.blocked_jump.attempted}: {report.blocked_jump.allowed ? "allowed" : "blocked"} —{" "}
                {report.blocked_jump.blockers.join("; ")}
              </p>
            )}
          </GlassCard>
        ))}
      {report && <p style={{ color: "var(--text-muted)" }}>{report.note}</p>}
    </div></div>
  );
};
