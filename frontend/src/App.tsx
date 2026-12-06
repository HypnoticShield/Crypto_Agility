import React, { useEffect, useRef, useState } from "react";
import cytoscape, { Core, EventObject } from "cytoscape";
import {
  BrainCircuit,
  FileLock2,
  Flame,
  FlaskConical,
  Loader2,
  Network,
  Radar,
  RefreshCw,
  Route,
  ShieldAlert,
  ShieldHalf,
  Zap,
} from "lucide-react";
import { ExperimentsPanel, MigrationPanel, PdfDemoPanel } from "./panels";
import { ChaosPanel, PqcLabPanel, RiskPanel, RlInsightPanel } from "./insights";
import GradientWaves from "./components/reactbits/GradientWaves";
import ShinyText from "./components/reactbits/ShinyText";

type Tab = "graph" | "migration" | "chaos" | "risk" | "rl" | "lab" | "experiments" | "pdf";

const TABS: Array<{ id: Tab; label: string; icon: React.ReactNode }> = [
  { id: "graph", label: "Dependency Graph", icon: <Network size={16} /> },
  { id: "migration", label: "Migration", icon: <Route size={16} /> },
  { id: "chaos", label: "Chaos", icon: <Flame size={16} /> },
  { id: "risk", label: "Quantum Risk", icon: <ShieldAlert size={16} /> },
  { id: "rl", label: "RL Insight", icon: <BrainCircuit size={16} /> },
  { id: "lab", label: "PQC Lab", icon: <Zap size={16} /> },
  { id: "experiments", label: "Experiments", icon: <FlaskConical size={16} /> },
  { id: "pdf", label: "PDF Demo", icon: <FileLock2 size={16} /> },
];

// Profile colours shared by the graph nodes and the legend (Dune palette).
const PROFILE_NODE = {
  LEGACY: { fill: "#dc2626", border: "#fca5a5" },
  HYBRID_CAPABLE: { fill: "#f59e0b", border: "#fde68a" },
  MIGRATED: { fill: "#65a30d", border: "#bef264" },
};

interface GraphData {
  node_count: number;
  edge_count: number;
  is_dag: boolean;
  has_cycles: boolean;
  cycles: string[][];
  topological_sort: string[] | null;
  migration_candidates: string[];
  elements: {
    nodes: Array<{
      data: {
        id: string;
        name: string;
        crypto_profile: string;
        migration_state: string;
        criticality: string;
        tls_enabled: boolean;
        in_degree: number;
        out_degree: number;
      };
    }>;
    edges: Array<{
      data: {
        id: string;
        source: string;
        target: string;
        protocol: string;
      };
    }>;
  };
}

interface ServiceImpact {
  service_id: string;
  service_name: string;
  crypto_profile: string;
  direct_dependents: string[];
  all_ancestors: string[];
  direct_dependencies: string[];
  all_descendants: string[];
}

export const App: React.FC = () => {
  const cyRef = useRef<HTMLDivElement>(null);
  const cyInstance = useRef<Core | null>(null);

  const [graphData, setGraphData] = useState<GraphData | null>(null);
  const [selectedNode, setSelectedNode] = useState<any | null>(null);
  const [impactData, setImpactData] = useState<ServiceImpact | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [activeTab, setActiveTab] = useState<Tab>("graph");

  const fetchGraph = async () => {
    setIsLoading(true);
    try {
      const res = await fetch("/api/graph");
      const data: GraphData = await res.json();
      setGraphData(data);
    } catch (err) {
      console.error("Failed to fetch graph:", err);
    } finally {
      setIsLoading(false);
    }
  };

  const triggerDiscovery = async () => {
    setIsLoading(true);
    try {
      await fetch("/api/discovery/trigger?namespace=crypto-testbed&persist=true", {
        method: "POST",
      });
      await fetchGraph();
    } catch (err) {
      console.error("Discovery failed:", err);
    } finally {
      setIsLoading(false);
    }
  };

  useEffect(() => {
    fetchGraph();
  }, []);

  useEffect(() => {
    if (!cyRef.current || !graphData || activeTab !== "graph") return;

    if (cyInstance.current) {
      cyInstance.current.destroy();
    }

    const cy = cytoscape({
      container: cyRef.current,
      elements: [
        ...graphData.elements.nodes.map((n) => ({
          group: "nodes" as const,
          data: n.data,
        })),
        ...graphData.elements.edges.map((e) => ({
          group: "edges" as const,
          data: e.data,
        })),
      ],
      style: [
        {
          selector: "node",
          style: {
            label: "data(name)",
            color: "#fdf4e3",
            "text-outline-color": "#0c0705",
            "text-outline-width": 2,
            "font-family": "JetBrains Mono, monospace",
            "font-size": "12px",
            "text-valign": "bottom",
            "text-margin-y": 8,
            width: 54,
            height: 54,
            "border-width": 3,
          },
        },
        {
          selector: "node[crypto_profile = 'LEGACY']",
          style: {
            "background-color": PROFILE_NODE.LEGACY.fill,
            "border-color": PROFILE_NODE.LEGACY.border,
          },
        },
        {
          selector: "node[crypto_profile = 'HYBRID_CAPABLE']",
          style: {
            "background-color": PROFILE_NODE.HYBRID_CAPABLE.fill,
            "border-color": PROFILE_NODE.HYBRID_CAPABLE.border,
          },
        },
        {
          selector: "node[crypto_profile = 'MIGRATED']",
          style: {
            "background-color": PROFILE_NODE.MIGRATED.fill,
            "border-color": PROFILE_NODE.MIGRATED.border,
          },
        },
        {
          selector: "edge",
          style: {
            width: 3,
            "line-color": "rgba(251, 146, 60, 0.45)",
            "target-arrow-color": "#fdba74",
            "target-arrow-shape": "triangle",
            "curve-style": "bezier",
            "arrow-scale": 1.4,
          },
        },
        {
          selector: "node:selected",
          style: {
            "border-width": 5,
            "border-color": "#fde7c3",
            "overlay-color": "#fb923c",
            "overlay-opacity": 0.15,
          },
        },
      ],
      layout: {
        name: "breadthfirst",
        directed: true,
        padding: 70,
        spacingFactor: 1.5,
      },
    });

    cy.on("tap", "node", async (evt: EventObject) => {
      const node = evt.target;
      const data = node.data();
      setSelectedNode(data);

      try {
        const res = await fetch(`/api/graph/impact/${data.id}`);
        if (res.ok) {
          const impact: ServiceImpact = await res.json();
          setImpactData(impact);
        }
      } catch (err) {
        console.error("Impact fetch error:", err);
      }
    });

    cyInstance.current = cy;

    return () => {
      if (cyInstance.current) {
        cyInstance.current.destroy();
      }
    };
  }, [graphData, activeTab]);

  const getProfileBadgeClass = (profile: string) => {
    switch (profile) {
      case "MIGRATED":
        return "badge badge-migrated";
      case "HYBRID_CAPABLE":
        return "badge badge-hybrid";
      default:
        return "badge badge-legacy";
    }
  };

  return (
    <>
    <div className="dune-backdrop" aria-hidden="true">
      <GradientWaves
        waveColor="#fb923c"
        horizonColor="#9a3412"
        brightness={1.15}
        crestColor="#fde7c3"
        amplitude={3.2}
        swell={40}
        lightAngle={60}
        speed={0.2}
        dpr={1}
      />
    </div>
    <div className="app-container">
      <header className="navbar">
        <div className="brand-title">
          <span className="brand-mark">
            <ShieldHalf size={20} />
          </span>
          <div>
            <ShinyText text="Crypto-Agility Orchestrator" color="#fdba74" shineColor="#fff7ed" speed={3} delay={2} />
            <span className="brand-sub">Legacy → Hybrid → Post-Quantum</span>
          </div>
          {isLoading && (
            <span className="loading-pill">
              <Loader2 size={12} className="spin" /> Loading
            </span>
          )}
        </div>
        <nav className="nav-tabs">
          {TABS.map((t) => (
            <button
              key={t.id}
              className={`nav-tab ${activeTab === t.id ? "active" : ""}`}
              onClick={() => setActiveTab(t.id)}
            >
              {t.icon}
              {t.label}
            </button>
          ))}
        </nav>
      </header>

      {activeTab === "migration" && <MigrationPanel onChanged={fetchGraph} />}
      {activeTab === "chaos" && <ChaosPanel />}
      {activeTab === "risk" && <RiskPanel />}
      {activeTab === "rl" && <RlInsightPanel />}
      {activeTab === "lab" && <PqcLabPanel />}
      {activeTab === "experiments" && <ExperimentsPanel />}
      {activeTab === "pdf" && <PdfDemoPanel />}
      {activeTab === "graph" && (
      <div className="main-content">
        <div className="graph-container">
          <div className="graph-toolbar">
            <button className="btn-action btn-primary" onClick={triggerDiscovery}>
              <Radar size={14} /> Scan Testbed
            </button>
            <button className="btn-action" onClick={fetchGraph}>
              <RefreshCw size={14} /> Refresh Graph
            </button>
          </div>

          <div id="cy" ref={cyRef} />

          <div className="graph-legend">
            {Object.entries(PROFILE_NODE).map(([name, c]) => (
              <span key={name}>
                <i className="legend-dot" style={{ background: c.fill, boxShadow: `0 0 0 2px ${c.border}` }} />
                {name}
              </span>
            ))}
          </div>
        </div>

        {/* Side Panel for Node Details & Impact Analysis */}
        <aside className="side-panel">
          {selectedNode ? (
            <>
              <div className="panel-header">
                <h3 style={{ fontSize: "1.2rem", marginBottom: "0.25rem" }}>
                  {selectedNode.name}
                </h3>
                <span className={getProfileBadgeClass(selectedNode.crypto_profile)}>
                  {selectedNode.crypto_profile}
                </span>
              </div>

              <div className="meta-group">
                <span className="meta-label">Migration State</span>
                <span className="meta-value">{selectedNode.migration_state}</span>
              </div>

              <div className="meta-group">
                <span className="meta-label">Criticality</span>
                <span className="meta-value">{selectedNode.criticality}</span>
              </div>

              <div className="meta-group">
                <span className="meta-label">Namespace</span>
                <span className="meta-value">{selectedNode.namespace}</span>
              </div>

              {impactData && (
                <>
                  <div className="panel-header" style={{ marginTop: "1rem" }}>
                    <h4 className="panel-subtitle">
                      Dependency & Impact Analysis
                    </h4>
                  </div>

                  <div className="meta-group">
                    <span className="meta-label">
                      Direct Callers ({impactData.direct_dependents.length})
                    </span>
                    <span className="meta-value">
                      {impactData.direct_dependents.join(", ") || "None (Top-level client)"}
                    </span>
                  </div>

                  <div className="meta-group">
                    <span className="meta-label">
                      Transitive Upstream Impact ({impactData.all_ancestors.length})
                    </span>
                    <span className="meta-value" style={{ color: "var(--accent-rose)" }}>
                      {impactData.all_ancestors.join(", ") || "None"}
                    </span>
                  </div>

                  <div className="meta-group">
                    <span className="meta-label">
                      Direct Dependencies ({impactData.direct_dependencies.length})
                    </span>
                    <span className="meta-value">
                      {impactData.direct_dependencies.join(", ") || "None (Leaf service)"}
                    </span>
                  </div>
                </>
              )}
            </>
          ) : (
            <div className="empty-state">
              <Network size={36} />
              <p>Select a node on the canvas to view cryptographic capabilities and transitive impact.</p>
            </div>
          )}

          {graphData && (
            <div style={{ marginTop: "auto", borderTop: "1px solid var(--border-color)", paddingTop: "1rem" }}>
              <div className="meta-group">
                <span className="meta-label">Migration Candidates (Bottom-Up)</span>
                <span className="meta-value" style={{ color: "var(--accent-emerald)" }}>
                  {graphData.migration_candidates.join(", ") || "None ready"}
                </span>
              </div>
            </div>
          )}
        </aside>
      </div>
      )}
    </div>
    </>
  );
};
