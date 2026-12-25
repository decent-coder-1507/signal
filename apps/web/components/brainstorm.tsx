"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Sparkles } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Dialog } from "@/components/ui/dialog";
import { Field, inputClass } from "@/components/ui/field";
import { useToast } from "@/components/ui/toast";
import { del, get, post } from "@/lib/api";
import { errMsg } from "@/lib/hooks";
import type { Finding } from "@/lib/lab-types";
import { fmtDateTime } from "@/lib/labels";
import { safeUrl } from "@/lib/safe-url";

type Shift = { name: string; what_is_changing: string; second_order: string; unmet_need: string; counter_view: string; evidence: string[] };
type Passed = { title: string; idea: string; for: string; stage: string; reason: string; revive_if?: string; findings?: Finding[] };
type Problem = { who: string; problem: string; today: string; url: string; why_it_changes: string };
type BankProblem = {
  id: string;
  who: string;
  problem: string;
  how_often: string;
  cost: string;
  today: string;
  seen: number;
  evidence: { url: string; source: string; quote?: string }[];
};
type Result = {
  started_at: string;
  topic?: string | null;
  note?: string;
  read?: { stories: number; problems: number };
  shifts?: Shift[];
  problems?: Problem[];
  candidates?: number;
  researched?: number;
  ideas?: { id: string; title: string; one_liner: string; verdict: string }[];
  passed?: Passed[];
  waiting?: Rough[];
};
type Rough = { n: number; title: string; idea: string; for: string };
type Reaction = "know" | "yes" | "no";
type Action = {
  action: string;
  running: boolean;
  step?: string | null;
  claude_login_ok?: boolean;
  last: { status: string; outputs: { lab_brainstorm?: object } } | null;
};
const STEPS: Record<string, string> = {
  read_problems: "First: reading new posts and notices for real people's problems…",
  brainstorm_shifts: "Step 1/6: finding what is really changing under a month of news…",
  brainstorm_problems: "Step 2/6: looking on the web for real people's problems…",
  brainstorm_diverge: "Step 3/6: thinking up different products for different people…",
  brainstorm_cull: "Step 4/6: a critic is rejecting the weak ones…",
  brainstorm_research: "Step 5/6: researching the best ones on the web (the longest step)…",
  brainstorm_deepen: "Step 6/6: thinking the survivors through…",
};

const REACTIONS: [Reaction, string][] = [
  ["know", "I know such people"],
  ["yes", "Interesting"],
  ["no", "No"],
];

/** The rough ideas before any research: his yes and no decide what gets researched. */
function RoughIdeas({ ideas, onSend }: { ideas: Rough[]; onSend: (reactions: Record<number, Reaction>, note: string) => void }) {
  const [said, setSaid] = useState<Record<number, Reaction>>({});
  const [note, setNote] = useState("");
  return (
    <div className="space-y-3 text-sm" data-testid="rough-ideas">
      <p>
        <span className="font-semibold">Your turn.</span> React to any of these {ideas.length} rough ideas; skip the ones you have no view on. Your picks are researched first (up to 4), and a “No” never is.
      </p>
      <ul className="space-y-3">
        {ideas.map((i) => (
          <li key={i.n} className="rounded-xl border border-border p-3">
            <p className="font-semibold">{i.title}</p>
            <p className="text-muted">For: {i.for}</p>
            <p className="mt-1">{i.idea}</p>
            <div className="mt-2 flex flex-wrap gap-2" role="group" aria-label={`Your reaction to ${i.title}`}>
              {REACTIONS.map(([key, label]) => (
                <Button
                  key={key}
                  size="sm"
                  variant={said[i.n] === key ? "primary" : "secondary"}
                  aria-pressed={said[i.n] === key}
                  onClick={() =>
                    setSaid((s) => {
                      const next = { ...s };
                      if (s[i.n] === key) delete next[i.n];
                      else next[i.n] = key;
                      return next;
                    })
                  }
                >
                  {label}
                </Button>
              ))}
            </div>
          </li>
        ))}
      </ul>
      <Field label="Anything to add? (optional)">
        <textarea className={inputClass} rows={2} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} placeholder="Why you like or dislike some, or how you would change one." />
      </Field>
      <div className="flex flex-wrap gap-2">
        <Button variant="primary" disabled={!Object.keys(said).length && !note.trim()} onClick={() => onSend(said, note)}>Research my picks</Button>
        <Button onClick={() => onSend({}, "")}>Let SIGNAL choose</Button>
      </div>
    </div>
  );
}

export function Findings({ items }: { items: Finding[] }) {
  return (
    <ul className="space-y-1.5 text-sm">
      {items.map((f, n) => (
        <li key={n} className="break-words">
          <Badge tone={f.cuts === "for" ? "good" : "bad"}>{f.cuts}</Badge>{" "}
          <span className="text-xs text-muted">{f.kind}</span> {f.claim}{" "}
          {safeUrl(f.url) && (
            <a href={safeUrl(f.url)} target="_blank" rel="noopener noreferrer" className="text-xs text-accent hover:underline">
              {new URL(f.url).hostname}
            </a>
          )}
        </li>
      ))}
    </ul>
  );
}

/** The Brainstorm button and what the last one thought, including what it rejected and why. Runs on the server. */
export function Brainstorm() {
  const qc = useQueryClient();
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [topic, setTopic] = useState("");
  const [starting, setStarting] = useState(false);
  const q = useQuery({
    queryKey: ["actions", "brainstorm"],
    queryFn: () => get<Action[]>("/actions"),
    refetchInterval: (s) => (s.state.data?.find((a) => a.action === "brainstorm")?.running ? 5000 : false),
  });
  const a = q.data?.find((x) => x.action === "brainstorm");
  const past = useQuery({ queryKey: ["lab", "brainstorms"], queryFn: () => get<Result[]>("/lab/brainstorms") }).data ?? [];
  const [shown, setShown] = useState(0);
  const running = Boolean(a?.running) || starting;
  const was = useRef(false);
  useEffect(() => {
    if (was.current && a && !a.running) void qc.invalidateQueries({ queryKey: ["lab"] });
    was.current = Boolean(a?.running);
  }, [a, qc]);

  async function start(answer?: { reactions: Record<number, Reaction>; note: string }) {
    setOpen(false);
    setShown(0);
    setStarting(true);
    try {
      await post("/actions/brainstorm", answer ?? { topic: topic.trim() || null });
      await qc.invalidateQueries({ queryKey: ["actions"] });
      setTopic("");
    } catch (e) {
      toast(errMsg(e), "bad");
    } finally {
      setStarting(false);
    }
  }

  const r = past[shown];
  const failed = a?.last && !a.last.outputs.lab_brainstorm;
  return (
    <Card className="mb-4 space-y-3" data-testid="brainstorm">
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="primary" disabled={running} onClick={() => setOpen(true)}>
          <Sparkles size={14} aria-hidden /> {running ? "Brainstorming…" : "Brainstorm"}
        </Button>
        <span className="min-w-0 flex-1 text-sm text-muted">
          {running
            ? `${STEPS[a?.step ?? ""] ?? "Starting…"} (takes a while; safe to close)`
            : failed
              ? r?.waiting
                ? "The research did not finish. Send your reactions again: it continues from where it stopped."
                : "The last brainstorm did not finish. Start it again: it continues from where it stopped."
              : !r
                ? "Thinks deeply over a month of news, researches the best ideas, and says so when none is good enough."
                : (r.note ??
                  `${fmtDateTime(r.started_at)}${r.topic ? ` · on “${r.topic}”` : ""}: read ${r.read?.stories} stories → ${r.candidates} ideas → ${r.waiting ? "waiting for your yes or no" : `${r.researched} researched → ${r.ideas?.length ? `${r.ideas.length} worth your time` : "none strong enough"}`}`)}
        </span>
        {!running && past.length > 1 && (
          <select aria-label="Earlier brainstorms" className={inputClass + " mt-0 w-auto"} value={shown} onChange={(e) => setShown(Number(e.target.value))}>
            {past.map((b, n) => (
              <option key={b.started_at} value={n}>
                {fmtDateTime(b.started_at)}
                {b.topic ? ` · ${b.topic.slice(0, 40)}` : ""}
              </option>
            ))}
          </select>
        )}
      </div>
      {a?.claude_login_ok === false && <p className="text-xs text-bad">Claude is logged out, so a brainstorm can&apos;t run. See Today for the fix.</p>}
      {!running && r?.waiting && <RoughIdeas key={r.started_at} ideas={r.waiting} onSend={(reactions, note) => void start({ reactions, note })} />}
      {!running && r?.ideas?.map((i) => (
        <Link key={i.id} href={`/lab/${i.id}`} className="block rounded-xl border border-border p-3 text-sm hover:border-accent">
          <Badge tone={i.verdict === "build" ? "good" : "warn"}>{i.verdict === "build" ? "Build" : "Test first"}</Badge> <span className="font-semibold">{i.title}</span>
          <span className="block text-muted">{i.one_liner}</span>
        </Link>
      ))}
      {!running && Boolean(r?.shifts?.length) && (
        <details className="text-sm">
          <summary className="cursor-pointer font-medium">What is really changing ({r?.shifts?.length})</summary>
          <ul className="mt-2 space-y-3">
            {r?.shifts?.map((s) => (
              <li key={s.name}>
                <p className="font-semibold">{s.name}</p>
                <p>{s.what_is_changing}</p>
                <p className="mt-1"><span className="text-muted">What follows:</span> {s.second_order}</p>
                <p className="mt-1"><span className="text-muted">Nobody serves this yet:</span> {s.unmet_need}</p>
                <p className="mt-1"><span className="text-muted">Why it may be wrong:</span> {s.counter_view}</p>
                <p className="mt-1 text-xs text-muted">From: {s.evidence.join(" · ")}</p>
              </li>
            ))}
          </ul>
        </details>
      )}
      {!running && Boolean(r?.problems?.length) && (
        <details className="text-sm">
          <summary className="cursor-pointer font-medium">Real problems found on the web ({r?.problems?.length})</summary>
          <ul className="mt-2 space-y-3">
            {r?.problems?.map((p, n) => (
              <li key={n}>
                <p className="font-semibold">{p.who}</p>
                <p>{p.problem}</p>
                <p className="mt-1"><span className="text-muted">Today:</span> {p.today}</p>
                <p className="mt-1"><span className="text-muted">Why it changes:</span> {p.why_it_changes}</p>
                {safeUrl(p.url) && (
                  <a href={safeUrl(p.url)} target="_blank" rel="noopener noreferrer" className="text-xs text-accent hover:underline">{new URL(p.url).hostname}</a>
                )}
              </li>
            ))}
          </ul>
        </details>
      )}
      {!running && Boolean(r?.passed?.length) && (
        <details className="text-sm">
          <summary className="cursor-pointer font-medium">Rejected, and why ({r?.passed?.length})</summary>
          <ul className="mt-2 space-y-3">
            {r?.passed?.map((p) => (
              <li key={p.title}>
                <p className="font-semibold">{p.title} <Badge tone="muted">{p.stage}</Badge></p>
                <p className="text-muted">{p.idea}</p>
                <p className="mt-1">{p.reason}</p>
                {p.revive_if && <p className="mt-1"><span className="text-muted">Worth another look if:</span> {p.revive_if}</p>}
                {Boolean(p.findings?.length) && (
                  <details className="mt-1">
                    <summary className="cursor-pointer text-xs text-muted">What the research found ({p.findings?.length})</summary>
                    <div className="mt-1"><Findings items={p.findings ?? []} /></div>
                  </details>
                )}
              </li>
            ))}
          </ul>
        </details>
      )}
      <Dialog open={open} onClose={() => setOpen(false)} title="Brainstorm">
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            void start();
          }}
        >
          <Field label="Think about something specific (optional)">
            <textarea className={inputClass} rows={3} maxLength={1000} value={topic} onChange={(e) => setTopic(e.target.value)} placeholder="A problem, a kind of user, or a half-formed idea. Leave empty to think over all the news." />
          </Field>
          <Button type="submit" variant="primary">Start</Button>
        </form>
      </Dialog>
    </Card>
  );
}

/** Real people's problems SIGNAL has collected; the most repeated ones first. Every brainstorm adds to it. */
export function ProblemBank() {
  const qc = useQueryClient();
  const toast = useToast();
  const [text, setText] = useState("");
  const [saving, setSaving] = useState(false);
  const q = useQuery({
    queryKey: ["lab", "problems"],
    queryFn: () => get<{ total: number; problems: BankProblem[] }>("/lab/problems"),
  });
  async function save(run: () => Promise<unknown>, done: string) {
    setSaving(true);
    try {
      await run();
      setText("");
      toast(done, "good");
      await qc.invalidateQueries({ queryKey: ["lab", "problems"] });
    } catch (e) {
      toast(errMsg(e), "bad");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card className="mb-4 space-y-3" data-testid="problem-bank">
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          void save(() => post("/lab/problems", { text: text.trim() }), "Saved. The next brainstorm starts from it.");
        }}
      >
        <div className="min-w-0 flex-1 basis-72">
          <Field label="I noticed…">
            <input className={inputClass} value={text} maxLength={500} onChange={(e) => setText(e.target.value)} placeholder="A problem you saw someone have. Leave out client names and private details." />
          </Field>
        </div>
        <Button type="submit" disabled={saving || text.trim().length < 10}>Save</Button>
      </form>
      {q.data && q.data.total > 0 && (
      <details className="text-sm">
        <summary className="cursor-pointer font-medium">Problem bank ({q.data.total})</summary>
        <p className="mt-1 text-xs text-muted">
          Real people&apos;s problems, most repeated first{q.data.total > q.data.problems.length ? ` (top ${q.data.problems.length} shown)` : ""}. Each brainstorm adds to it and thinks from it.
        </p>
        <ul className="mt-3 space-y-3">
          {q.data.problems.map((p) => (
            <li key={p.id} className="break-words">
              <p className="font-semibold">
                {p.who} {p.seen > 1 && <Badge tone="warn">reported on {p.seen} days</Badge>}
              </p>
              <p>{p.problem}</p>
              {p.how_often && <p className="mt-1"><span className="text-muted">How often:</span> {p.how_often}</p>}
              {p.cost && <p className="mt-1"><span className="text-muted">Cost:</span> {p.cost}</p>}
              {p.today && <p className="mt-1"><span className="text-muted">Today:</span> {p.today}</p>}
              {p.evidence[0].source === "you" && (
                <button type="button" disabled={saving} className="mt-1 text-xs text-muted hover:text-bad hover:underline" onClick={() => void save(() => del(`/lab/problems/${p.id}`), "Deleted.")}>Delete</button>
              )}
              {p.evidence.map((e) => (
                <p key={e.url} className="mt-1 text-xs text-muted">
                  {e.quote && <>“{e.quote}” </>}
                  {safeUrl(e.url) && (
                    <a href={safeUrl(e.url)} target="_blank" rel="noopener noreferrer" className="text-accent hover:underline">{e.source}</a>
                  )}
                </p>
              ))}
            </li>
          ))}
        </ul>
      </details>
      )}
    </Card>
  );
}
