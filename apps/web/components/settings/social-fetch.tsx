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

type JobResult = { job: string; platform: string; ok: boolean; rows?: number; error?: { code?: string; message?: string; hint?: string } };
type SocialStatus = {
  last: { at: string; results: JobResult[] } | null;
  sources: { id: string; name: string; enabled: boolean }[];
};
type FetchOut = { status: string; found: number; new: number; error: string | null };

const RECENT_MS = 5 * 60 * 1000; // the collector skips a pass this soon after the last one
const WAIT_MS = 5 * 60 * 1000;

/** ADR-032: X and Instagram are read on this laptop by OpenCLI through your Chrome, only when you click. */
export function SocialFetch() {
  const qc = useQueryClient();
  const toast = useToast();
  const q = useQuery({ queryKey: ["social-status"], queryFn: () => get<SocialStatus>("/social/status") });
  const [phase, setPhase] = useState<"idle" | "collecting" | "ingesting">("idle");

  async function ingest(s: SocialStatus) {
    setPhase("ingesting");
    let found = 0;
    let fresh = 0;
    const errors: string[] = [];
    for (const src of s.sources.filter((x) => x.enabled)) {
      try {
        const r = await post<FetchOut>(`/sources/${src.id}/fetch`);
        found += r.found;
        fresh += r.new;
        if (r.error) errors.push(`${src.name}: ${r.error}`);
      } catch (e) {
        errors.push(`${src.name}: ${errMsg(e)}`);
      }
    }
    await qc.invalidateQueries({ queryKey: ["sources"] });
    await qc.invalidateQueries({ queryKey: ["social-status"] });
    toast(errors.length ? errors.join(" · ") : `X & Instagram: ${found} posts read, ${fresh} new`, errors.length ? "bad" : "good");
    setPhase("idle");
  }

  async function run() {
    const before = q.data?.last?.at ?? null;
    if (before && Date.now() - new Date(before).getTime() < RECENT_MS && q.data) {
      await ingest(q.data); // just collected: ingest what is there instead of reading the accounts again
      return;
    }
    setPhase("collecting");
    window.location.href = "signal-social://collect"; // Chrome asks once to open the SIGNAL collector
    const start = Date.now();
    while (Date.now() - start < WAIT_MS) {
      await new Promise((r) => setTimeout(r, 5000));
      try {
        const s = await get<SocialStatus>("/social/status");
        if (s.last?.at && s.last.at !== before) {
          qc.setQueryData(["social-status"], s);
          await ingest(s);
          return;
        }
      } catch {
        /* keep waiting */
      }
    }
    setPhase("idle");
    toast("The collector didn't report back. Run `python scripts/social_collect.py --register` once on this laptop.", "bad");
  }

  const last = q.data?.last;
  const busy = phase !== "idle";
  return (
    <Card className="space-y-3 p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="font-medium">X &amp; Instagram</h3>
          <p className="text-sm text-muted">
            Reads the accounts you follow on X and your saved Instagram posts through your Chrome on this laptop. Only when you
            click; nothing is posted.
          </p>
        </div>
        <Button variant="primary" onClick={run} disabled={busy}>
          <RefreshCw size={14} className={busy ? "animate-spin" : ""} aria-hidden />
          {phase === "collecting" ? "Reading your feeds…" : phase === "ingesting" ? "Adding to SIGNAL…" : "Fetch X & Instagram"}
        </Button>
      </div>
      {last && (
        <p className="text-xs text-muted">
          Last read {fmtDateTime(last.at)}:{" "}
          {last.results
            .map((r) => `${r.platform === "x" ? "X" : "Instagram"} ${r.job} ${r.ok ? `${r.rows ?? 0}` : `failed (${r.error?.code ?? "error"})`}`)
            .join(" · ")}
        </p>
      )}
    </Card>
  );
}
