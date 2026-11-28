"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Hammer } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { inputClass } from "@/components/ui/field";
import { useToast } from "@/components/ui/toast";
import { get, post } from "@/lib/api";
import { errMsg } from "@/lib/hooks";

type SprintIdea = { id: string; title: string; one_liner: string; effort: { days?: number | string } | null };
type Sprint =
  | { state: "none" }
  | { state: "proposed"; idea: SprintIdea }
  | {
      state: "active" | "overdue";
      idea: SprintIdea;
      day: number;
      days: number;
      next_step: string | null;
      last_log: string | null;
      brief_ready: boolean;
    };

/** GOALS step 4: one POC at a time, two weeks, ending in a repo and a post. Proposed for you; one click to start. */
export function SprintCard() {
  const qc = useQueryClient();
  const toast = useToast();
  const q = useQuery({
    queryKey: ["sprint"],
    queryFn: () => get<Sprint>("/lab/sprint"),
    // While the build brief is being prepared in the background, check back now and then.
    refetchInterval: (query) => {
      const d = query.state.data;
      return d && d.state === "active" && !d.brief_ready ? 15000 : false;
    },
  });
  const [text, setText] = useState("");
  const [mode, setMode] = useState<"log" | "ship" | "drop">("log");
  const [busy, setBusy] = useState(false);

  async function act(path: string, body?: object, done?: string) {
    setBusy(true);
    try {
      qc.setQueryData(["sprint"], await post<Sprint>(path, body));
      setText("");
      setMode("log");
      if (done) toast(done, "good");
      await qc.invalidateQueries({ queryKey: ["proposals"] });
    } catch (e) {
      toast(errMsg(e), "bad");
    } finally {
      setBusy(false);
    }
  }

  const s = q.data;
  if (!s || s.state === "none") return null;
  const days = s.idea.effort?.days;

  if (s.state === "proposed") {
    return (
      <Card className="mb-3.5 flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0 flex-1">
          <p className="label flex items-center gap-1.5">
            <Hammer size={13} aria-hidden /> Next build · 2-week sprint{days ? ` · ~${days} days of work` : ""}
          </p>
          <p className="mt-1 text-[15px] font-medium leading-snug">{s.idea.title}</p>
          <p className="text-sm text-muted">{s.idea.one_liner}</p>
        </div>
        <div className="flex gap-2">
          <Button variant="ghost" disabled={busy} onClick={() => act("/lab/sprint/skip", { idea_id: s.idea.id })}>
            Another idea
          </Button>
          <Button
            variant="primary"
            disabled={busy}
            onClick={() => act("/lab/sprint/start", { idea_id: s.idea.id }, "Sprint started: your build brief is being prepared")}
          >
            Start sprint
          </Button>
        </div>
      </Card>
    );
  }

  const overdue = s.state === "overdue";
  const submit = () => {
    if (mode === "ship") return act("/lab/sprint/ship", { text }, "Shipped! Your 'what I built' post is being drafted");
    if (mode === "drop") return act("/lab/sprint/drop", { text }, "Dropped. Next idea is up");
    if (text.trim()) return act("/lab/sprint/log", { text }, "Logged");
  };
  return (
    <Card className="mb-3.5 space-y-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="label flex items-center gap-1.5">
          <Hammer size={13} aria-hidden /> {overdue ? `Sprint over time · day ${s.day} of ${s.days}` : `Sprint · day ${s.day} of ${s.days}`}
        </p>
        <div className="flex flex-wrap gap-2 text-sm">
          {s.brief_ready ? (
            <Link href={`/api/ideas/${s.idea.id}/brief.zip`} className="underline">
              Build brief (BRIEF.md + CLAUDE.md)
            </Link>
          ) : (
            <span className="text-muted">Preparing your build brief…</span>
          )}
        </div>
      </div>
      <p className="text-[15px] font-medium leading-snug">{s.idea.title}</p>
      {s.next_step && !overdue && <p className="text-sm text-muted">Next: {s.next_step}</p>}
      {overdue && <p className="text-sm text-muted">Ship what you have, take one more week, or drop it with a reason.</p>}
      <form
        className="flex flex-wrap gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        <input
          className={`${inputClass} min-w-0 flex-1`}
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder={
            mode === "ship" ? "Paste the repo or demo link (https://…)" : mode === "drop" ? "Why drop it? One line" : "What did you get done? (optional, one line)"
          }
          aria-label="Sprint note"
        />
        <Button type="submit" variant={mode === "log" ? "secondary" : "primary"} disabled={busy || (mode !== "log" && !text.trim())}>
          {mode === "ship" ? "Ship it" : mode === "drop" ? "Drop" : "Log"}
        </Button>
      </form>
      <div className="flex flex-wrap gap-3 text-xs">
        {mode !== "ship" && (
          <button type="button" className="font-semibold underline" onClick={() => setMode("ship")}>
            {overdue ? "Ship what I have" : "Shipped it"}
          </button>
        )}
        {overdue && (
          <button type="button" className="underline" disabled={busy} onClick={() => act("/lab/sprint/extend", undefined, "One more week")}>
            +1 week
          </button>
        )}
        {mode !== "drop" && (
          <button type="button" className="text-muted underline" onClick={() => setMode("drop")}>
            Drop it
          </button>
        )}
        {mode !== "log" && (
          <button type="button" className="text-muted underline" onClick={() => setMode("log")}>
            Cancel
          </button>
        )}
      </div>
    </Card>
  );
}
