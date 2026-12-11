"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import * as d3 from "d3";
import { Card } from "@/components/ui/card";
import { RiskBadge } from "@/components/ui/RiskBadge";
import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/empty-state";
import { useCreateCaseFromCluster, useMlClusters } from "@/hooks/api";
import { CreateCaseAction } from "@/components/ml/CreateCaseAction";
import { riskMeta } from "@/lib/risk";
import type { MlClusterGroup, MlClusterNode } from "@/types/api";
import { AlertTriangle, Share2 } from "lucide-react";

interface SimNode extends d3.SimulationNodeDatum, MlClusterNode {}
interface SimLink extends d3.SimulationLinkDatum<SimNode> {
  amount: number;
  relation: string;
}

function nodeColor(band: string): string {
  const meta = riskMeta(band);
  const tier = meta.tier === "ABSTAIN_HUMAN_REVIEW" ? "abstain" : meta.tier.toLowerCase();
  return `hsl(var(--risk-${tier}))`;
}

export function MuleClustersPanel() {
  const { data, isLoading, isError } = useMlClusters(6);
  const clusters = useMemo(() => data?.clusters ?? [], [data]);
  const [selectedClusterId, setSelectedClusterId] = useState<string | null>(null);
  const [selectedNode, setSelectedNode] = useState<MlClusterNode | null>(null);
  const [creatingClusterId, setCreatingClusterId] = useState<string | null>(null);
  const createClusterCaseMutation = useCreateCaseFromCluster();
  const svgRef = useRef<SVGSVGElement | null>(null);

  async function handleCreateClusterCase(cluster: MlClusterGroup) {
    if (creatingClusterId) return;
    setCreatingClusterId(cluster.cluster_id);
    try {
      await createClusterCaseMutation.mutateAsync({
        clusterId: cluster.cluster_id,
        cluster,
      });
    } finally {
      setCreatingClusterId(null);
    }
  }

  const activeCluster: MlClusterGroup | null = useMemo(() => {
    if (!clusters.length) return null;
    return clusters.find((c) => c.cluster_id === selectedClusterId) ?? clusters[0];
  }, [clusters, selectedClusterId]);

  useEffect(() => {
    if (!activeCluster || !svgRef.current) return;
    const svg = d3.select(svgRef.current);
    svg.selectAll("*").remove();

    const width = 640;
    const height = 340;
    const nodes: SimNode[] = activeCluster.nodes.map((n) => ({ ...n }));
    const nodeIds = new Set(nodes.map((n) => n.id));
    const links: SimLink[] = activeCluster.edges
      .filter((e) => nodeIds.has(e.source) && nodeIds.has(e.target))
      .map((e) => ({ ...e }));

    const sim = d3
      .forceSimulation<SimNode>(nodes)
      .force(
        "link",
        d3
          .forceLink<SimNode, SimLink>(links)
          .id((d) => d.id)
          .distance(70),
      )
      .force("charge", d3.forceManyBody().strength(-160))
      .force("center", d3.forceCenter(width / 2, height / 2));

    const g = svg.append("g");
    const linkSel = g
      .append("g")
      .style("stroke", "hsl(var(--muted-foreground))")
      .attr("stroke-opacity", 0.5)
      .selectAll("line")
      .data(links)
      .join("line")
      .attr("stroke-width", 1.5);

    const nodeSel = g
      .append("g")
      .selectAll("circle")
      .data(nodes)
      .join("circle")
      .attr("r", (d) => (d.kind === "device" ? 7 : 10))
      .style("fill", (d) => nodeColor(d.risk_band))
      .style("stroke", "hsl(var(--card))")
      .attr("stroke-width", 1.5)
      .style("cursor", "pointer")
      .on("click", (_, d) => {
        setSelectedNode(d);
      });

    nodeSel.append("title").text((d) => `${d.id} (${d.kind}) · ${d.risk_band}`);

    sim.on("tick", () => {
      linkSel
        .attr("x1", (d) => (d.source as SimNode).x ?? 0)
        .attr("y1", (d) => (d.source as SimNode).y ?? 0)
        .attr("x2", (d) => (d.target as SimNode).x ?? 0)
        .attr("y2", (d) => (d.target as SimNode).y ?? 0);

      nodeSel.attr("cx", (d) => d.x ?? 0).attr("cy", (d) => d.y ?? 0);
    });

    return () => {
      sim.stop();
    };
  }, [activeCluster]);

  return (
    <Card className="p-5">
      <div className="mb-4 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Share2 className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
          <div>
            <h2 className="text-sm font-semibold text-foreground">
              Flagged mule &amp; shared-attribute clusters
            </h2>
            <p className="text-xs text-muted-foreground">
              Cached laundering rings (IBM AML) and shared-device/card fraud clusters (IEEE-CIS).
            </p>
          </div>
        </div>
        {data?.source && <Badge variant="outline">{data.source}</Badge>}
      </div>

      {isLoading ? (
        <p className="py-8 text-center text-xs text-muted-foreground">Loading flagged clusters...</p>
      ) : isError ? (
        <div
          role="alert"
          className="flex items-center gap-2 rounded-md border border-danger/25 bg-danger/[0.06] p-3 text-xs text-foreground"
        >
          <AlertTriangle className="h-4 w-4 shrink-0 text-danger" aria-hidden="true" />
          <span>
            ML service offline: cannot load flagged clusters from <code>GET /api/v1/ml/clusters</code>.
          </span>
        </div>
      ) : !activeCluster ? (
        <EmptyState
          icon={Share2}
          title="No cached clusters available"
          description="Ensure cached parquet artifacts exist under cache/ibm_aml or cache/ieee_cis."
        />
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          <div className="space-y-2 lg:col-span-4">
            {clusters.map((cluster) => {
              const active = cluster.cluster_id === activeCluster.cluster_id;
              return (
                <button
                  key={cluster.cluster_id}
                  type="button"
                  onClick={() => {
                    setSelectedClusterId(cluster.cluster_id);
                    setSelectedNode(null);
                  }}
                  className={`w-full rounded-md border p-3 text-left transition-colors ${
                    active
                      ? "border-ring/60 bg-accent text-foreground shadow-xs"
                      : "border-border bg-card hover:bg-muted/40"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-xs font-medium text-foreground">
                      {cluster.pattern_type}
                    </span>
                    <RiskBadge level={cluster.risk_band} />
                  </div>
                  <p className="mt-1 text-2xs text-muted-foreground">
                    {cluster.dataset} · {cluster.nodes.length} nodes · {cluster.edges.length} edges
                  </p>
                </button>
              );
            })}
          </div>

          <div className="space-y-3 lg:col-span-8">
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border/60 bg-muted/20 px-3 py-2 text-xs">
              <div>
                <span className="font-mono font-medium text-foreground">{activeCluster.cluster_id}</span>
                <span className="ml-2 text-muted-foreground">
                  {activeCluster.pattern_type} · {activeCluster.total_laundering_tx} laundering tx
                </span>
              </div>
              <CreateCaseAction
                flagged={true}
                caseId={activeCluster.case_id}
                caseNumber={activeCluster.case_number}
                pending={creatingClusterId === activeCluster.cluster_id}
                onCreate={() => void handleCreateClusterCase(activeCluster)}
                label="Create case from cluster"
              />
            </div>

            <div className="rounded-md border border-border/60 bg-card p-2">
              <svg
                ref={svgRef}
                viewBox="0 0 640 340"
                className="h-[340px] w-full"
                role="img"
                aria-label={`Cluster graph for ${activeCluster.cluster_id}`}
              />
            </div>

            {selectedNode ? (
              <div className="flex items-center justify-between rounded-md border border-border/60 bg-muted/20 px-3 py-2 text-xs">
                <div>
                  <span className="font-mono font-medium text-foreground">{selectedNode.id}</span>
                  <span className="ml-2 text-muted-foreground">({selectedNode.kind})</span>
                </div>
                <div className="flex items-center gap-2">
                  <span className="font-mono text-muted-foreground">
                    Risk {(selectedNode.risk_score * 100).toFixed(0)}%
                  </span>
                  <RiskBadge level={selectedNode.risk_band} />
                </div>
              </div>
            ) : (
              <p className="text-2xs text-muted-foreground">
                Click any node in the graph to inspect its entity ID, type, and risk score.
              </p>
            )}
          </div>
        </div>
      )}
    </Card>
  );
}
