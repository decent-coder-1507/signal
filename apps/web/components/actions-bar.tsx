"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { AtSign, Mail, Newspaper, RefreshCw, Sparkles } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { useToast } from "@/components/ui/toast";
import { get, post } from "@/lib/api";
import { errMsg } from "@/lib/hooks";
import { fmtDateTime } from "@/lib/labels";

type ActionKey = "feeds" | "newsletters" | "x" | "brief" | "all";
type LastRun = {
  id: string;
  status: string;
  started_at: string;
  finished_at: string | null;
  outputs: Record<string, Record<string, unknown> | undefined>;
};
type ActionState = { action: ActionKey; label: string; running: boolean; last: LastRun | null };
type SocialStatus = { last: { at: string } | null };

const ICONS: Record<ActionKey, typeof RefreshCw> = { all: Sparkles, feeds: Newspaper, newsletters: Mail, x: AtSign, brief: RefreshCw };
const SHORT: Record<ActionKey, string> = { all: "Everything + brief", feeds: "Public feeds", newsletters: "Newsletters", x: "X", brief: "Build brief" };
const COLLECT_WAIT_MS = 6 * 60 * 1000;

function summary(a: ActionState): string {
  const l = a.last;
  if (!l) return "never run";
  if (a.running) return "running…";
  const ing = l.outputs.ingest_group as { new_items?: number; passed_prefilter?: number } | undefined;
  const brief = l.outputs.assemble_brief as { stories?: number } | undefined;
  const parts = [fmtDateTime(l.finished_at ?? l.started_at)];
  if (ing) parts.push(`${ing.new_items ?? 0} new, ${ing.passed_prefilter ?? 0} relevant`);
  if (brief?.stories !== undefined) parts.push(`${brief.stories} stories`);
  if (l.status !== "ok") parts.push(l.status);
  return parts.join(" · ");
}

type Toast = (msg: string, tone?: "good" | "bad") => void;
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const clickTime = () => new Date(Date.now() - 2000).toISOString();

/** Start the X collector on this laptop (signal-social:// link) and wait until it reports a new pass. */
async function collectX(toast: Toast): Promise<boolean> {
  const before = (await get<SocialStatus>("/social/status").catch(() => null))?.last?.at ?? null;
  window.location.assign("signal-social://collect"); // Chrome asks once to open the collector
  const start = Date.now();
  while (Date.now() - start < COLLECT_WAIT_MS) {
    await sleep(5000);
    const s = await get<SocialStatus>("/social/status").catch(() => null);
    if (s?.last?.at && s.last.at !== before) return true;
  }
  toast("The X collector didn't report back. Run `python scripts/social_collect.py --register` once.", "bad");
  return false;
}

/** Fetch on demand instead of polling: each button queues a run in the worker (Ops → Runs records it). */
export function ActionsBar() {
  const qc = useQueryClient();
  const toast = useToast();
  const [pending, setPending] = useState<Partial<Record<ActionKey, string>>>({});
  const busy = (k: ActionKey) => Boolean(pending[k]) || Boolean(q.data?.find((a) => a.action === k)?.running);
  const q = useQuery({
    queryKey: ["actions"],
    queryFn: () => get<ActionState[]>("/actions"),
    refetchInterval: (query) =>
      Object.keys(pending).length || query.state.data?.some((a) => a.running) ? 4000 : false,
  });

  const done = (k: ActionKey) =>
    setPending((p) => {
      const n = { ...p };
      delete n[k];
      return n;
    });

  async function waitForRun(k: ActionKey, since: string) {
    // The worker picks the job up within seconds; wait until a run newer than the click has finished.
    for (let i = 0; i < 450; i++) {
      await sleep(4000);
      const all = await get<ActionState[]>("/actions").catch(() => null);
      qc.setQueryData(["actions"], all ?? undefined);
      const a = all?.find((x) => x.action === k);
      if (a?.last && a.last.started_at >= since && !a.running && a.last.finished_at) {
        await qc.invalidateQueries({ queryKey: ["today"] });
        await qc.invalidateQueries({ queryKey: ["brief"] });
        toast(`${SHORT[k]}: ${summary(a)}`, a.last.status === "ok" ? "good" : "bad");
        return;
      }
    }
    toast(`${SHORT[k]} is taking long; check Ops → Runs.`, "bad");
  }

  async function run(k: ActionKey) {
    if (busy(k)) return;
    setPending((p) => ({ ...p, [k]: k === "x" ? "reading X…" : "queued" }));
    try {
      if (k === "x" && !(await collectX(toast))) return;
      setPending((p) => ({ ...p, [k]: "queued" }));
      const since = clickTime();
      const r = await post<{ queued: boolean; running: boolean }>(`/actions/${k}`);
      if (!r.queued && r.running) toast(`${SHORT[k]} is already running.`, "good");
      await waitForRun(k, r.queued ? since : "");
    } catch (e) {
      toast(errMsg(e), "bad");
    } finally {
      done(k);
    }
  }

  const byKey = new Map((q.data ?? []).map((a) => [a.action, a]));
  const secondary: ActionKey[] = ["feeds", "newsletters", "x", "brief"];
  const all = byKey.get("all");

  return (
    <Card className="mb-3.5 flex flex-col gap-3 lg:flex-row lg:items-center">
      <div className="flex min-w-0 flex-col gap-1">
        <Button variant="primary" onClick={() => run("all")} disabled={busy("all")}>
          <Sparkles size={14} className={clsx(busy("all") && "animate-pulse")} aria-hidden />
          {busy("all") ? (pending.all === "queued" ? "Refreshing everything…" : "Working…") : "Refresh everything + brief"}
        </Button>
        <span className="text-xs text-muted">{all ? summary(all) : "Feeds and newsletters, then a fresh brief"}</span>
      </div>
      <div className="grid flex-1 grid-cols-2 gap-2 md:grid-cols-4">
        {secondary.map((k) => {
          const a = byKey.get(k);
          const Icon = ICONS[k];
          return (
            <div key={k} className="flex min-w-0 flex-col gap-1">
              <Button variant="secondary" size="sm" onClick={() => run(k)} disabled={busy(k)} title={a?.label}>
                <Icon size={14} className={clsx(busy(k) && "animate-spin")} aria-hidden />
                {pending[k] === "reading X…" ? "Reading X…" : SHORT[k]}
              </Button>
              <span className="truncate text-[11px] text-muted" title={a ? summary(a) : undefined}>
                {a ? summary(a) : "…"}
              </span>
            </div>
          );
        })}
      </div>
    </Card>
  );
}
