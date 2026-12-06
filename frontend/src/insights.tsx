import React, { useEffect, useState } from "react";
import {
  Activity,
  BrainCircuit,
  Download,
  Flame,
  Gauge,
  Play,
  Power,
  PowerOff,
  ShieldAlert,
  ShieldCheck,
  Timer,
  Zap,
} from "lucide-react";
import { api, ErrorLine, GlassCard } from "./panels";
import { Frame, framesFromLoop, PROFILE_FILL, ReplayGraph } from "./replay";

const badge = (p: string) =>
  p === "MIGRATED" ? "badge badge-migrated" : p === "HYBRID_CAPABLE" ? "badge badge-hybrid" : "badge badge-legacy";

const LEVEL_COLOUR: Record<string, string> = {
  critical: "#ef4444",
  high: "#f97316",
  medium: "#fbbf24",
  low: "#a3d977",
};

function useBusy() {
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
  return { busy, error, guard };
}

const Stat: React.FC<{ label: string; value: React.ReactNode; tone?: string }> = ({ label, value, tone }) => (
  <div className="stat">
    <strong style={tone ? { color: tone } : undefined}>{value}</strong>
    {label}
  </div>
);

// ---------------------------------------------------------------------------------------------
// Quantum risk dashboard + compliance export
// ---------------------------------------------------------------------------------------------

interface RiskService {
  service: string;
  profile: string;
  criticality: string;
  shelf_life_years: number;
  exposure: number;
  classical_connections: string[];
  pq_connections: number;
  mosca_at_risk: boolean;
  risk_score: number;
  level: string;
  key_exchange: string;
}
interface RiskReport {
  readiness: number;
  pq_edge_share: number;
  pq_edges: number;
  total_edges: number;
  mean_risk: number;
  at_risk_services: number;
  assumptions: { crqc_year: number; years_to_crqc: number; migration_years: number; model: string };
  services: RiskService[];
  history: Array<{ at: string; label: string; readiness: number; pq_edge_share: number; mean_risk: number }>;
}

const LineChart: React.FC<{ points: RiskReport["history"] }> = ({ points }) => {
  const W = 640;
  const H = 190;
  const pad = { l: 36, r: 12, t: 12, b: 26 };
  if (points.length === 0) return null;
  const xs = (i: number) => pad.l + (points.length === 1 ? (W - pad.l - pad.r) / 2 : (i * (W - pad.l - pad.r)) / (points.length - 1));
  const ys = (v: number) => pad.t + (1 - v / 100) * (H - pad.t - pad.b);
  const path = (key: "readiness" | "mean_risk") => points.map((p, i) => `${i ? "L" : "M"}${xs(i)},${ys(p[key])}`).join(" ");
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="chart" role="img" aria-label="Readiness and mean risk over time">
      <defs>
        <linearGradient id="readyFill" x1="0" x2="0" y1="0" y2="1">
          <stop offset="0%" stopColor="#fb923c" stopOpacity="0.35" />
          <stop offset="100%" stopColor="#fb923c" stopOpacity="0" />
        </linearGradient>
      </defs>
      {[0, 25, 50, 75, 100].map((v) => (
        <g key={v}>
          <line x1={pad.l} x2={W - pad.r} y1={ys(v)} y2={ys(v)} stroke="rgba(251,146,60,0.12)" />
          <text x={pad.l - 6} y={ys(v) + 4} textAnchor="end" fontSize="10" fill="#9c7f62">
            {v}%
          </text>
        </g>
      ))}
      {points.length > 1 && (
        <path d={`${path("readiness")} L${xs(points.length - 1)},${ys(0)} L${xs(0)},${ys(0)} Z`} fill="url(#readyFill)" />
      )}
      <path d={path("readiness")} fill="none" stroke="#fb923c" strokeWidth="2.5" />
      <path d={path("mean_risk")} fill="none" stroke="#f87171" strokeWidth="2" strokeDasharray="5 4" />
      {points.map((p, i) => (
        <g key={i}>
          <circle cx={xs(i)} cy={ys(p.readiness)} r="4" fill="#fdba74" stroke="#0c0705">
            <title>{`${new Date(p.at).toLocaleString()} · ${p.label}\nreadiness ${p.readiness}% · mean risk ${p.mean_risk}`}</title>
          </circle>
          <circle cx={xs(i)} cy={ys(p.mean_risk)} r="3" fill="#f87171">
            <title>{`mean risk ${p.mean_risk}`}</title>
          </circle>
        </g>
      ))}
      <text x={pad.l} y={H - 6} fontSize="10" fill="#9c7f62">
        {new Date(points[0].at).toLocaleTimeString()}
      </text>
      <text x={W - pad.r} y={H - 6} fontSize="10" fill="#9c7f62" textAnchor="end">
        {new Date(points[points.length - 1].at).toLocaleTimeString()}
      </text>
    </svg>
  );
};

export const RiskPanel: React.FC = () => {
  const [crqc, setCrqc] = useState(2035);
  const [years, setYears] = useState(2);
  const [report, setReport] = useState<RiskReport | null>(null);
  const [withLab, setWithLab] = useState(true);
  const { busy, error, guard } = useBusy();

  const load = () => guard(async () => setReport(await api<RiskReport>(`/api/risk?crqc_year=${crqc}&migration_years=${years}`)));
  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <div className="page">
      <div className="page-inner">
        <GlassCard>
          <h3>
            <ShieldAlert size={17} className="h-icon" />
            Quantum risk: harvest now, decrypt later
          </h3>
          <p className="card-lead">
            Traffic recorded today can be decrypted once a cryptographically relevant quantum computer (CRQC) exists. A
            connection is safe only if both ends negotiate hybrid ML-KEM. Mosca's inequality flags a service when its data
            shelf life plus the migration time outlasts the years until a CRQC.
          </p>
          <div className="controls">
            <label>
              CRQC year
              <input className="field" type="number" min={2026} max={2060} value={crqc} onChange={(e) => setCrqc(Number(e.target.value))} style={{ width: 90 }} />
            </label>
            <label>
              Migration time (years)
              <input className="field" type="number" min={0} max={20} step={0.5} value={years} onChange={(e) => setYears(Number(e.target.value))} style={{ width: 80 }} />
            </label>
            <button className="btn-action btn-primary" disabled={busy} onClick={load}>
              <Gauge size={14} /> {busy ? "Scoring…" : "Re-score"}
            </button>
            <span className="spacer" />
            <label title="Run real handshakes in the Docker lab and include them in the report">
              <input type="checkbox" checked={withLab} onChange={(e) => setWithLab(e.target.checked)} /> include real lab handshakes
            </label>
            <a className="btn-action" href={`/api/compliance/report.pdf?lab=${withLab}`} download>
              <Download size={14} /> Compliance PDF (FIPS 203/204/205, CNSA 2.0)
            </a>
          </div>
          <ErrorLine error={error} />
        </GlassCard>

        {report && (
          <>
            <div className="stat-row big">
              <Stat label="PQC readiness" value={`${report.readiness}%`} tone="#fdba74" />
              <Stat label={`ML-KEM connections (${report.pq_edges}/${report.total_edges})`} value={`${report.pq_edge_share}%`} tone="#bef264" />
              <Stat label="Mean HNDL risk (0-100)" value={report.mean_risk} tone="#fca5a5" />
              <Stat label="Services at risk (Mosca)" value={report.at_risk_services} tone={report.at_risk_services ? "#fca5a5" : "#bef264"} />
            </div>

            <GlassCard>
              <h4>
                <Activity size={15} className="h-icon" />
                Readiness over time
              </h4>
              <LineChart points={report.history} />
              <div className="replay-legend">
                <span>
                  <i className="legend-line solid-orange" /> readiness
                </span>
                <span>
                  <i className="legend-line dashed-red" /> mean HNDL risk
                </span>
                <span>A point is recorded after every migration run and reset.</span>
              </div>
            </GlassCard>

            <GlassCard>
              <h4>Exposure by service</h4>
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Service</th>
                    <th>Profile</th>
                    <th>Shelf life</th>
                    <th>Classical connections</th>
                    <th>HNDL risk</th>
                  </tr>
                </thead>
                <tbody>
                  {report.services.map((s) => (
                    <tr key={s.service}>
                      <td>
                        <strong>{s.service}</strong>
                        <div className="muted">{s.criticality}</div>
                      </td>
                      <td>
                        <span className={badge(s.profile)}>{s.profile}</span>
                        <div className="muted small">{s.key_exchange}</div>
                      </td>
                      <td>{s.shelf_life_years} yrs</td>
                      <td>
                        {s.classical_connections.length ? (
                          s.classical_connections.map((c) => (
                            <code key={c} className="chip">
                              {c}
                            </code>
                          ))
                        ) : (
                          <span style={{ color: "var(--accent-emerald)" }}>none</span>
                        )}
                      </td>
                      <td style={{ minWidth: 170 }}>
                        <div className="risk-bar">
                          <div style={{ width: `${s.risk_score}%`, background: LEVEL_COLOUR[s.level] }} />
                        </div>
                        <span style={{ color: LEVEL_COLOUR[s.level] }}>
                          {s.risk_score} · {s.level}
                          {s.mosca_at_risk ? " · at risk" : ""}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="muted small" style={{ marginTop: 8 }}>
                {report.assumptions.model} CRQC assumed in {report.assumptions.crqc_year} ({report.assumptions.years_to_crqc} years away).
              </p>
            </GlassCard>
          </>
        )}
      </div>
    </div>
  );
};

// ---------------------------------------------------------------------------------------------
// RL explainability
// ---------------------------------------------------------------------------------------------

interface Candidate {
  service: string;
  profile: string;
  next_profile: string | null;
  probability: number;
  masked_probability: number;
  allowed: boolean;
  why_blocked: string | null;
}
interface Decision {
  step: number;
  chosen: string;
  from: string;
  to: string;
  probability: number;
  masked_probability: number;
  probability_mass_blocked: number;
  value_estimate: number;
  reward: number;
  event: string;
  candidates: Candidate[];
}
interface Baseline {
  sequence: string[];
  total_reward: number;
  finished: boolean;
  agreement_with_rl?: number;
  stats?: Record<string, number>;
}
interface Explanation {
  decisions: Decision[];
  rl: Baseline;
  topological: Baseline;
  heuristic: Baseline;
  reward_model: Record<string, number>;
}

const Sequence: React.FC<{ title: string; b: Baseline; highlight?: boolean }> = ({ title, b, highlight }) => (
  <div className={`seq-card ${highlight ? "seq-highlight" : ""}`}>
    <div className="seq-head">
      <strong>{title}</strong>
      <span>
        reward <b>{b.total_reward}</b>
      </span>
    </div>
    <div className="seq-chips">
      {b.sequence.map((s, i) => (
        <span key={i} className="seq-chip">
          <em>{i + 1}</em>
          {s}
        </span>
      ))}
    </div>
    <div className="muted small">
      {b.finished ? "reaches MIGRATED" : "does not finish"}
      {b.agreement_with_rl !== undefined ? ` · ${b.agreement_with_rl}% same order as RL` : ""}
      {b.stats ? ` · ${b.stats.compat_failures ?? 0} blocked, ${b.stats.rollbacks ?? 0} rollbacks` : ""}
    </div>
  </div>
);

export const RlInsightPanel: React.FC = () => {
  const [exp, setExp] = useState<Explanation | null>(null);
  const [sel, setSel] = useState(0);
  const { busy, error, guard } = useBusy();
  const run = () =>
    guard(async () => {
      setExp(await api<Explanation>("/api/rl/explain"));
      setSel(0);
    });
  const d = exp?.decisions[sel];

  return (
    <div className="page">
      <div className="page-inner">
        <GlassCard>
          <h3>
            <BrainCircuit size={17} className="h-icon" />
            Why did the RL agent choose that?
          </h3>
          <p className="card-lead">
            The PPO policy scores every service at each step. Services whose next move would break a TLS connection are
            masked out by the Compatibility Engine before the choice is made. Below, each decision shows the raw and masked
            probabilities, the critic's value estimate and the reward, next to a plain topological-sort order and the
            heuristic planner on the same inventory.
          </p>
          <button className="btn-action btn-primary" disabled={busy} onClick={run}>
            <BrainCircuit size={14} /> {busy ? "Thinking…" : "Explain the RL plan for the current inventory"}
          </button>
          <ErrorLine error={error} />
        </GlassCard>

        {exp && exp.decisions.length === 0 && (
          <GlassCard>
            <p>Nothing to explain: every service is already MIGRATED. Reset to all-LEGACY on the Migration tab first.</p>
          </GlassCard>
        )}

        {exp && exp.decisions.length > 0 && (
          <>
            <div className="seq-grid">
              <Sequence title="RL policy (PPO)" b={exp.rl} highlight />
              <Sequence title="Heuristic planner" b={exp.heuristic} />
              <Sequence title="Topological sort" b={exp.topological} />
            </div>

            <GlassCard>
              <div className="decision-tabs">
                {exp.decisions.map((x, i) => (
                  <button key={i} className={`nav-tab ${i === sel ? "active" : ""}`} onClick={() => setSel(i)}>
                    {x.step}. {x.chosen}
                  </button>
                ))}
              </div>
              {d && (
                <>
                  <div className="stat-row">
                    <Stat label="chosen move" value={`${d.chosen} → ${d.to}`} />
                    <Stat label="policy probability" value={`${(d.probability * 100).toFixed(1)}%`} tone="#fdba74" />
                    <Stat label="after masking" value={`${(d.masked_probability * 100).toFixed(1)}%`} tone="#bef264" />
                    <Stat label="mass on unsafe moves" value={`${(d.probability_mass_blocked * 100).toFixed(1)}%`} tone="#fca5a5" />
                    <Stat label="critic value V(s)" value={d.value_estimate} />
                    <Stat label={`reward (${d.event})`} value={d.reward} tone={d.reward >= 0 ? "#bef264" : "#fca5a5"} />
                  </div>
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Service</th>
                        <th>Move</th>
                        <th>Policy probability</th>
                        <th>After compatibility mask</th>
                      </tr>
                    </thead>
                    <tbody>
                      {[...d.candidates]
                        .sort((a, b) => b.probability - a.probability)
                        .map((c) => (
                          <tr key={c.service} className={c.service === d.chosen ? "row-chosen" : c.allowed ? "" : "row-blocked"}>
                            <td>
                              {c.service === d.chosen ? "▶ " : ""}
                              {c.service}
                            </td>
                            <td>
                              <span className={badge(c.profile)}>{c.profile}</span>
                              {c.next_profile ? ` → ${c.next_profile}` : ""}
                            </td>
                            <td>
                              <div className="prob">
                                <div className="prob-bar raw" style={{ width: `${c.probability * 100}%` }} />
                                <span>{(c.probability * 100).toFixed(1)}%</span>
                              </div>
                            </td>
                            <td>
                              {c.allowed ? (
                                <div className="prob">
                                  <div className="prob-bar" style={{ width: `${c.masked_probability * 100}%` }} />
                                  <span>{(c.masked_probability * 100).toFixed(1)}%</span>
                                </div>
                              ) : (
                                <span className="muted">masked: {c.why_blocked}</span>
                              )}
                            </td>
                          </tr>
                        ))}
                    </tbody>
                  </table>
                </>
              )}
              <p className="muted small" style={{ marginTop: 10 }}>
                Reward model: {Object.entries(exp.reward_model).map(([k, v]) => `${k.replace(/_/g, " ")} ${v > 0 ? "+" : ""}${v}`).join(" · ")}
              </p>
            </GlassCard>
          </>
        )}
      </div>
    </div>
  );
};

// ---------------------------------------------------------------------------------------------
// Real PQC lab
// ---------------------------------------------------------------------------------------------

interface LabStatus {
  available: boolean;
  running: boolean;
  detail: string;
  openssl?: string | null;
  nodes: Array<{ service: string; running: boolean; profile: string | null }>;
}
interface Handshake {
  source?: string;
  target?: string;
  group?: string | null;
  client_profile?: string;
  server_profile?: string;
  ok: boolean | null;
  protocol?: string | null;
  signature?: string | null;
  post_quantum_kex?: boolean;
  handshake_ms?: number | null;
  error?: string | null;
  runs?: number;
}

export const PqcLabPanel: React.FC = () => {
  const [status, setStatus] = useState<LabStatus | null>(null);
  const [edges, setEdges] = useState<Handshake[] | null>(null);
  const [bench, setBench] = useState<Handshake[] | null>(null);
  const { busy, error, guard } = useBusy();

  const refresh = () => guard(async () => setStatus(await api<LabStatus>("/api/pqc-lab/status")));
  useEffect(() => {
    refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const start = () =>
    guard(async () => {
      await api("/api/pqc-lab/start", {});
      setStatus(await api<LabStatus>("/api/pqc-lab/status"));
    });
  const stop = () =>
    guard(async () => {
      await api("/api/pqc-lab/stop", {});
      setStatus(await api<LabStatus>("/api/pqc-lab/status"));
      setEdges(null);
      setBench(null);
    });
  const verify = () =>
    guard(async () => {
      const r = await api<{ edges: Handshake[]; detail?: string; running: boolean }>("/api/pqc-lab/verify?runs=3", {});
      if (!r.running) throw new Error(r.detail || "Lab is not running");
      setEdges(r.edges);
      setStatus(await api<LabStatus>("/api/pqc-lab/status"));
    });
  const benchmark = () =>
    guard(async () => {
      const r = await api<{ results: Handshake[]; detail?: string; running: boolean }>("/api/pqc-lab/benchmark?runs=15", {});
      if (!r.running) throw new Error(r.detail || "Lab is not running");
      setBench(r.results);
    });

  const maxMs = Math.max(...(bench || []).map((b) => b.handshake_ms || 0), 1);

  return (
    <div className="page">
      <div className="page-inner">
        <GlassCard>
          <h3>
            <Zap size={17} className="h-icon" />
            Real post-quantum handshakes
          </h3>
          <p className="card-lead">
            Five Docker containers run OpenSSL 3.5, which implements ML-KEM (FIPS 203) and ML-DSA (FIPS 204) natively. Four
            mirror the testbed services and follow their crypto profile; "Verify" copies the inventory's profiles onto them
            and performs real TLS handshakes along every dependency. Without Docker, everything else keeps working in
            simulation mode.
          </p>
          <div className="controls">
            {status && (
              <span className={`lab-pill ${status.running ? "on" : "off"}`}>
                {status.running ? <ShieldCheck size={14} /> : <PowerOff size={14} />}
                {status.running ? `Lab running · ${status.openssl || "OpenSSL"}` : status.available ? "Lab stopped" : "Docker unavailable"}
              </span>
            )}
            {!status?.running && (
              <button className="btn-action btn-primary" disabled={busy || (status !== null && !status.available)} onClick={start}>
                <Power size={14} /> {busy ? "Starting…" : "Start lab"}
              </button>
            )}
            {status?.running && (
              <>
                <button className="btn-action btn-primary" disabled={busy} onClick={verify}>
                  <ShieldCheck size={14} /> {busy ? "Shaking hands…" : "Verify inventory with real handshakes"}
                </button>
                <button className="btn-action" disabled={busy} onClick={benchmark}>
                  <Timer size={14} /> Benchmark key exchange
                </button>
                <button className="btn-action" disabled={busy} onClick={stop}>
                  <PowerOff size={14} /> Stop lab
                </button>
              </>
            )}
          </div>
          {status && !status.available && <p className="muted" style={{ marginTop: 8 }}>{status.detail}</p>}
          <ErrorLine error={error} />
          {status?.running && (
            <div className="lab-nodes">
              {status.nodes.map((n) => (
                <span key={n.service} className="lab-node">
                  <i className="legend-dot" style={{ background: PROFILE_FILL[n.profile || ""]?.fill || "#a8a29e" }} />
                  {n.service} <em>{n.profile}</em>
                </span>
              ))}
            </div>
          )}
        </GlassCard>

        {edges && (
          <GlassCard>
            <h4>Handshakes along every dependency</h4>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Connection</th>
                  <th>Client → server profile</th>
                  <th>Result</th>
                  <th>Protocol</th>
                  <th>Key exchange</th>
                  <th>Signature</th>
                  <th>Handshake</th>
                </tr>
              </thead>
              <tbody>
                {edges.map((e) => (
                  <tr key={`${e.source}-${e.target}`}>
                    <td>
                      {e.source} → {e.target}
                    </td>
                    <td className="small">
                      {e.client_profile} → {e.server_profile}
                    </td>
                    <td style={{ color: e.ok ? "var(--accent-emerald)" : "var(--accent-rose)" }}>{e.ok ? "✔ connected" : `✖ ${e.error}`}</td>
                    <td>{e.protocol || "–"}</td>
                    <td style={{ color: e.post_quantum_kex ? "var(--accent-emerald)" : undefined }}>
                      {e.group || "–"}
                      {e.post_quantum_kex ? " (ML-KEM)" : ""}
                    </td>
                    <td>{e.signature || "–"}</td>
                    <td>{e.handshake_ms != null ? `${e.handshake_ms} ms` : "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </GlassCard>
        )}

        {bench && (
          <GlassCard>
            <h4>Key-exchange benchmark (TLS 1.3, 15 handshakes each)</h4>
            <div className="bench">
              {bench.map((b) => (
                <div key={b.group} className="bench-row">
                  <span className="bench-name">
                    {b.group}
                    {b.group?.includes("MLKEM") ? <em> post-quantum</em> : <em className="classical"> classical</em>}
                  </span>
                  <div className="bench-track">
                    <div className="bench-bar" style={{ width: `${((b.handshake_ms || 0) / maxMs) * 100}%`, opacity: b.ok ? 1 : 0.3 }} />
                  </div>
                  <span className="bench-ms">{b.ok ? `${b.handshake_ms} ms` : b.error}</span>
                </div>
              ))}
            </div>
            <p className="muted small" style={{ marginTop: 8 }}>
              Measured from one container to another with openssl s_client. Each run includes starting a process; that
              start-up time is measured separately and subtracted. Absolute numbers depend on this laptop. ML-KEM itself costs microseconds, so differences between groups here are mostly noise; compare groups
              against each other.
            </p>
          </GlassCard>
        )}
      </div>
    </div>
  );
};

// ---------------------------------------------------------------------------------------------
// Chaos mode
// ---------------------------------------------------------------------------------------------

interface ChaosResult {
  planner: string;
  success: boolean;
  loop: { runs: any[]; rollbacks: number; compatibility_blocks: number; replans: number; steps_executed: number; message: string };
  start_profiles: Record<string, string>;
  final_profiles: Record<string, string>;
  downtime_service_seconds: number;
  simulated_seconds: number;
}
interface ChaosReport {
  seed: number;
  intensity: number;
  faults: Array<{ service: string; profile: string; mode: string }>;
  results: ChaosResult[];
  dependencies: Array<[string, string]>;
  notes: string[];
}

export const ChaosPanel: React.FC = () => {
  const [intensity, setIntensity] = useState(0.6);
  const [seed, setSeed] = useState("");
  const [planners, setPlanners] = useState<Record<string, boolean>>({ manual: true, heuristic: true, rl: true });
  const [report, setReport] = useState<ChaosReport | null>(null);
  const { busy, error, guard } = useBusy();

  const run = () =>
    guard(async () => {
      const body: Record<string, unknown> = {
        intensity,
        planners: Object.entries(planners)
          .filter(([, v]) => v)
          .map(([k]) => k),
      };
      if (seed.trim()) body.seed = Number(seed);
      const r = await api<ChaosReport>("/api/chaos/run", body);
      setReport(r);
      setSeed(String(r.seed));
    });

  return (
    <div className="page">
      <div className="page-inner">
        <GlassCard>
          <h3>
            <Flame size={17} className="h-icon" />
            Chaos mode
          </h3>
          <p className="card-lead">
            Injects random TLS handshake failures and latency spikes into rollouts, then gives every planner an identical
            copy of the testbed with the same chaos. Watch which planners detect the failures, roll back, re-plan and still
            finish. Your real inventory is not touched.
          </p>
          <div className="controls">
            <label>
              Intensity
              <input type="range" min={0.1} max={1} step={0.05} value={intensity} onChange={(e) => setIntensity(Number(e.target.value))} className="scrubber" style={{ width: 140 }} />
              <code>{Math.round(intensity * 100)}%</code>
            </label>
            <label>
              Seed
              <input className="field" placeholder="random" value={seed} onChange={(e) => setSeed(e.target.value.replace(/[^0-9]/g, ""))} style={{ width: 90 }} />
            </label>
            {Object.keys(planners).map((p) => (
              <label key={p}>
                <input type="checkbox" checked={planners[p]} onChange={(e) => setPlanners({ ...planners, [p]: e.target.checked })} /> {p}
              </label>
            ))}
            <button className="btn-action btn-primary btn-chaos" disabled={busy} onClick={run}>
              <Flame size={14} /> {busy ? "Breaking things…" : "Unleash chaos"}
            </button>
          </div>
          <ErrorLine error={error} />
          {report?.notes.map((n) => (
            <p key={n} style={{ color: "var(--accent-amber)" }}>
              {n}
            </p>
          ))}
          {report && (
            <div className="fault-chips">
              <span className="muted">Seed {report.seed} injected:</span>
              {report.faults.map((f, i) => (
                <code key={i} className="chip chip-fault">
                  {f.service} → {f.profile}: {f.mode === "error" ? "handshake failures" : "latency spike"}
                </code>
              ))}
              <span className="muted">plus random failures scaled by each service's risk.</span>
            </div>
          )}
        </GlassCard>

        {report && (
          <div className="chaos-grid">
            {report.results.map((r) => {
              const frames: Frame[] = framesFromLoop(r.loop as any, r.start_profiles);
              return (
                <GlassCard key={r.planner} style={{ borderTop: `3px solid ${r.success ? "var(--accent-emerald)" : "var(--accent-rose)"}` }}>
                  <h4 style={{ color: r.success ? "var(--accent-emerald)" : "var(--accent-rose)" }}>
                    {r.planner}: {r.success ? "survived" : "stopped"}
                  </h4>
                  <p className="muted small">{r.loop.message}</p>
                  <div className="stat-row">
                    <Stat label="rollbacks" value={r.loop.rollbacks} />
                    <Stat label="blocked" value={r.loop.compatibility_blocks} />
                    <Stat label="re-plans" value={r.loop.replans} />
                    <Stat label="downtime (svc·s)" value={r.downtime_service_seconds} />
                  </div>
                  <ReplayGraph services={Object.keys(r.start_profiles)} edges={report.dependencies} frames={frames} height={240} />
                </GlassCard>
              );
            })}
          </div>
        )}
        {!report && (
          <GlassCard>
            <p className="muted">
              <Play size={14} style={{ verticalAlign: "-2px" }} /> Pick an intensity and press Unleash chaos. A fixed seed replays the same chaos.
            </p>
          </GlassCard>
        )}
      </div>
    </div>
  );
};
