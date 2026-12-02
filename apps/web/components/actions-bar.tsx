"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { useToast } from "@/components/ui/toast";
import { get, post } from "@/lib/api";
import { errMsg } from "@/lib/hooks";
import { fmtDateTime } from "@/lib/labels";

type LastRun = {
  status: string;
  started_at: string;
  finished_at: string | null;
  outputs: Record<string, Record<string, unknown> | undefined>;
};
type ActionState = { action: string; running: boolean; running_since: string | null; last: LastRun | null };
type SocialStatus = {
  last: { at: string } | null;
  progress: { started: string; done: number; of: number; finished: boolean } | null;
  cooldown_minutes?: number;
};

function describe(l: LastRun | null | undefined): string {
  if (!l) return "Never refreshed";
  const ing = l.outputs.ingest_group as { new_items?: number; passed_prefilter?: number; x?: string } | undefined;
  const brief = l.outputs.assemble_brief as { stories?: number } | undefined;
  const parts = [`Last refreshed ${fmtDateTime(l.finished_at ?? l.started_at)}`];
  if (ing) parts.push(`${ing.passed_prefilter ?? 0} relevant of ${ing.new_items ?? 0} new`);
  if (brief?.stories !== undefined) parts.push(`${brief.stories} top picks`);
  return parts.join(" · ");
}

function xRecent(s: SocialStatus | undefined, nowMs: number): boolean {
  const at = s?.last?.at;
  return !!at && nowMs - new Date(at).getTime() < (s?.cooldown_minutes ?? 90) * 60_000;
}

/** One button: X, every feed and newsletter, then a fresh brief. The Refresh runs on the server; this page only shows
 * its state, so a reload (or another tab) never stops or loses it. */
export function ActionsBar() {
  const qc = useQueryClient();
  const toast = useToast();
  const [starting, setStarting] = useState(false);
  const actions = useQuery({
    queryKey: ["actions"],
    queryFn: () => get<ActionState[]>("/actions"),
    refetchInterval: (q) => (q.state.data?.find((a) => a.action === "all")?.running ? 4000 : false),
  });
  const all = actions.data?.find((a) => a.action === "all");
  const running = Boolean(all?.running) || starting;
  const social = useQuery({
    queryKey: ["social-status"],
    queryFn: () => get<SocialStatus>("/social/status"),
    refetchInterval: running ? 4000 : false,
  });

  // When a Refresh finishes (seen here even after a reload), bring every view up to date and say what came in.
  const wasRunning = useRef(false);
  useEffect(() => {
    if (wasRunning.current && all && !all.running) {
      void qc.invalidateQueries();
      if (all.last) toast(describe(all.last), all.last.status === "ok" ? "good" : "bad");
    }
    wasRunning.current = Boolean(all?.running);
  }, [all, qc, toast]);

  async function refresh() {
    if (running) return;
    setStarting(true);
    // Decide about X right inside the click (Chrome only opens the collector link from a real click).
    const launchX = !xRecent(social.data, Date.now());
    if (launchX) window.location.assign("signal-social://collect");
    try {
      await post("/actions/all", { wait_for_x: launchX }); // the server waits for that X pass itself
      await qc.invalidateQueries({ queryKey: ["actions"] });
    } catch (e) {
      toast(errMsg(e), "bad");
    } finally {
      setStarting(false);
    }
  }

  const p = social.data?.progress;
  const xLive = running && p && !p.finished && all?.running_since && new Date(p.started) >= new Date(new Date(all.running_since).getTime() - 60_000);
  const step = !running
    ? describe(all?.last)
    : xLive
      ? `Reading X… ${p.done}/${p.of}`
      : "Fetching feeds and newsletters, building your brief… (safe to reload or close)";
  return (
    <Card className="mb-3.5 flex flex-wrap items-center gap-3">
      <Button variant="primary" onClick={refresh} disabled={running}>
        <RefreshCw size={14} className={running ? "animate-spin" : ""} aria-hidden />
        {running ? "Refreshing…" : "Refresh"}
      </Button>
      <span className="text-sm text-muted">{step}</span>
    </Card>
  );
}
