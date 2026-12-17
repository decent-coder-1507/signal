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
type ActionState = {
  action: string;
  running: boolean;
  running_since: string | null;
  joined?: string | null;
  last: LastRun | null;
  step?: string | null;
  claude_login_ok?: boolean;
  ai_failed?: number;
};
const STEP_LABEL: Record<string, string> = {
  ingest_group: "Step 1/5: fetching X, feeds and newsletters…",
  score: "Step 2/5: ranking stories with AI…",
  insights: "Step 3/5: writing summaries with AI…",
  assemble_brief: "Step 4/5: building your brief…",
  brief_cards: "Step 5/5: making cards…",
};
type SocialStatus = {
  last: { at: string } | null;
  progress: { started: string; done: number; of: number; finished: boolean } | null;
  watcher_alive?: boolean;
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
  const wasJoined = useRef(false);
  useEffect(() => {
    if (wasRunning.current && all && !all.running) {
      void qc.invalidateQueries();
      if (wasJoined.current) toast("Your scheduled brief is ready", "good");
      else if (all.last) toast(describe(all.last), all.last.status === "ok" ? "good" : "bad");
    }
    wasRunning.current = Boolean(all?.running);
    wasJoined.current = Boolean(all?.joined);
  }, [all, qc, toast]);

  async function refresh() {
    if (running) return;
    setStarting(true);
    try {
      // The server does everything: asks the laptop's X watcher for a read (cooldown permitting), waits for it,
      // then fetches feeds and newsletters and builds the brief. Nothing depends on this page staying open.
      await post("/actions/all", {});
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
      : all?.joined
        ? "Your scheduled brief is being built right now; Refresh waits for it instead of running twice."
        : `${STEP_LABEL[all?.step ?? ""] ?? "Starting…"} (safe to reload or close)`;
  const watcherOff = social.data?.watcher_alive === false;
  return (
    <Card className="mb-3.5 flex flex-wrap items-center gap-3">
      <Button variant="primary" onClick={refresh} disabled={running}>
        <RefreshCw size={14} className={running ? "animate-spin" : ""} aria-hidden />
        {running ? "Refreshing…" : "Refresh"}
      </Button>
      <span className="text-sm text-muted">{step}</span>
      {all?.claude_login_ok === false && (
        <span className="w-full text-xs text-bad" title="wsl -d Alpine -u root -- sh -c &quot;cd '/mnt/d/Development/my software tools/signal' &amp;&amp; docker compose exec worker claude&quot;">
          Claude is logged out, so AI ranking and summaries are skipped. Fix: run the command in this line&apos;s tooltip
          in PowerShell, then type /login.
        </span>
      )}
      {!running && (all?.ai_failed ?? 0) >= 5 && (
        <span className="w-full text-xs text-bad">
          Last Refresh: {all?.ai_failed} AI steps failed, so some stories have no AI ranking or summary. Press Refresh
          again to fill them in.
        </span>
      )}
      {watcherOff && (
        <span className="w-full text-xs text-warn" title="python scripts/social_collect.py --start-watcher">
          X watcher isn&apos;t running, so Refresh skips your X timeline and bookmarks (every other source still
          refreshes). Fix: double-click &quot;Start SIGNAL&quot; on your desktop.
        </span>
      )}
    </Card>
  );
}
