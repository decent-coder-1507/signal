"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { useState } from "react";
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
type ActionState = { action: string; running: boolean; last: LastRun | null };
type SocialStatus = { last: { at: string } | null; cooldown_minutes?: number };
type Toast = (msg: string, tone?: "good" | "bad") => void;

const X_WAIT_MS = 6 * 60 * 1000; // X is optional: after this, refresh carries on without it (9 reads take ~3-4 min)
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const clickTime = () => new Date(Date.now() - 2000).toISOString();

function describe(l: LastRun | null | undefined): string {
  if (!l) return "Never refreshed";
  const ing = l.outputs.ingest_group as { new_items?: number; passed_prefilter?: number } | undefined;
  const brief = l.outputs.assemble_brief as { stories?: number } | undefined;
  const parts = [`Last refreshed ${fmtDateTime(l.finished_at ?? l.started_at)}`];
  if (ing) parts.push(`${ing.passed_prefilter ?? 0} relevant of ${ing.new_items ?? 0} new`);
  if (brief?.stories !== undefined) parts.push(`${brief.stories} stories in the brief`);
  return parts.join(" · ");
}

/** Read X through Chrome on this laptop (signal-social:// link); false if it doesn't report back in time. */
async function readX(): Promise<boolean | "recent"> {
  const status = await get<SocialStatus>("/social/status").catch(() => null);
  const before = status?.last?.at ?? null;
  // Read X at most every cooldown_minutes (default 90): a Refresh soon after still refreshes everything else.
  if (before && Date.now() - new Date(before).getTime() < (status?.cooldown_minutes ?? 90) * 60_000) return "recent";
  window.location.assign("signal-social://collect");
  const start = Date.now();
  while (Date.now() - start < X_WAIT_MS) {
    await sleep(5000);
    const s = await get<SocialStatus>("/social/status").catch(() => null);
    if (s?.last?.at && s.last.at !== before) return true;
  }
  return false;
}

async function waitForRefresh(since: string, toast: Toast): Promise<LastRun | null> {
  for (let i = 0; i < 450; i++) {
    await sleep(4000);
    const all = await get<ActionState[]>("/actions").catch(() => null);
    const a = all?.find((x) => x.action === "all");
    if (a?.last && a.last.started_at >= since && !a.running && a.last.finished_at) return a.last;
  }
  toast("Refresh is taking long; it keeps running in the background.", "bad");
  return null;
}

/** One button: X, every feed and newsletter, then a fresh brief. Nothing runs on a timer except the 07:30 brief. */
export function ActionsBar() {
  const qc = useQueryClient();
  const toast = useToast();
  const [step, setStep] = useState<string | null>(null);
  const q = useQuery({ queryKey: ["actions"], queryFn: () => get<ActionState[]>("/actions") });
  const all = q.data?.find((a) => a.action === "all");
  const busy = step !== null || Boolean(all?.running);

  async function refresh() {
    if (busy) return;
    try {
      setStep("Reading X…");
      const gotX = await readX();
      setStep("Fetching feeds and newsletters, building your brief…");
      const since = clickTime();
      const r = await post<{ queued: boolean }>("/actions/all");
      const last = await waitForRefresh(r.queued ? since : "", toast);
      await qc.invalidateQueries();
      const xNote = gotX === "recent" ? " · X was read recently, so it wasn't re-read" : gotX ? "" : " · X skipped (collector didn't answer)";
      if (last) toast(describe(last) + xNote, last.status === "ok" ? "good" : "bad");
    } catch (e) {
      toast(errMsg(e), "bad");
    } finally {
      setStep(null);
    }
  }

  return (
    <Card className="mb-3.5 flex flex-wrap items-center gap-3">
      <Button variant="primary" onClick={refresh} disabled={busy}>
        <RefreshCw size={14} className={busy ? "animate-spin" : ""} aria-hidden />
        {busy ? "Refreshing…" : "Refresh"}
      </Button>
      <span className="text-sm text-muted">{step ?? (all?.running ? "Refreshing…" : describe(all?.last))}</span>
    </Card>
  );
}
