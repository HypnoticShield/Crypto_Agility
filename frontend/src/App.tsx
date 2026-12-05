import React, { useEffect, useRef, useState } from "react";
import cytoscape, { Core, EventObject } from "cytoscape";
import { ExperimentsPanel, MigrationPanel, PdfDemoPanel } from "./panels";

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
  const [activeTab, setActiveTab] = useState<"graph" | "migration" | "experiments" | "pdf">("graph");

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
            color: "#f1f5f9",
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
            "background-color": "#f43f5e",
            "border-color": "#fb7185",
          },
        },
        {
          selector: "node[crypto_profile = 'HYBRID_CAPABLE']",
          style: {
            "background-color": "#f59e0b",
            "border-color": "#fbbf24",
          },
        },
        {
          selector: "node[crypto_profile = 'MIGRATED']",
          style: {
            "background-color": "#10b981",
            "border-color": "#34d399",
          },
        },
        {
          selector: "edge",
          style: {
            width: 3,
            "line-color": "#475569",
            "target-arrow-color": "#94a3b8",
            "target-arrow-shape": "triangle",
            "curve-style": "bezier",
            "arrow-scale": 1.4,
          },
        },
        {
          selector: "node:selected",
          style: {
            "border-width": 5,
            "border-color": "#38bdf8",
          },
        },
      ],
      layout: {
        name: "breadthfirst",
        directed: true,
        padding: 40,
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
    <div className="app-container">
      <header className="navbar">
        <div className="brand-title">
          <span>⚡</span>
          <span>Crypto-Agility Orchestrator</span>
          {isLoading && <span style={{ fontSize: "0.8rem", color: "#38bdf8" }}>[Loading...]</span>}
        </div>
        <div className="nav-tabs">
          <button
            className={`nav-tab ${activeTab === "graph" ? "active" : ""}`}
            onClick={() => setActiveTab("graph")}
          >
            Dependency Graph
          </button>
          <button
            className={`nav-tab ${activeTab === "migration" ? "active" : ""}`}
            onClick={() => setActiveTab("migration")}
          >
            Migration
          </button>
          <button
            className={`nav-tab ${activeTab === "experiments" ? "active" : ""}`}
            onClick={() => setActiveTab("experiments")}
          >
            Experiments
          </button>
          <button
            className={`nav-tab ${activeTab === "pdf" ? "active" : ""}`}
            onClick={() => setActiveTab("pdf")}
          >
            PDF Demo
          </button>
        </div>
      </header>

      {activeTab === "migration" && <MigrationPanel onChanged={fetchGraph} />}
      {activeTab === "experiments" && <ExperimentsPanel />}
      {activeTab === "pdf" && <PdfDemoPanel />}
      {activeTab === "graph" && (
      <div className="main-content">
        <div className="graph-container">
          <div className="graph-toolbar">
            <button className="btn-action" onClick={triggerDiscovery}>
              🔄 Scan Testbed
            </button>
            <button className="btn-action" onClick={fetchGraph}>
              📐 Refresh Graph
            </button>
          </div>

          <div id="cy" ref={cyRef} />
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
                    <h4 style={{ fontSize: "0.95rem", color: "#38bdf8" }}>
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
                    <span className="meta-value" style={{ color: "#fb7185" }}>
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
            <div style={{ color: "var(--text-muted)", textAlign: "center", marginTop: "40%" }}>
              <p>Select a node on the canvas to view cryptographic capabilities and transitive impact.</p>
            </div>
          )}

          {graphData && (
            <div style={{ marginTop: "auto", borderTop: "1px solid var(--border-color)", paddingTop: "1rem" }}>
              <div className="meta-group">
                <span className="meta-label">Migration Candidates (Bottom-Up)</span>
                <span className="meta-value" style={{ color: "#34d399" }}>
                  {graphData.migration_candidates.join(", ") || "None ready"}
                </span>
              </div>
            </div>
          )}
        </aside>
      </div>
      )}
    </div>
  );
};
