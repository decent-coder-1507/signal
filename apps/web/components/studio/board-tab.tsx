"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { Trash2 } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { useToast } from "@/components/ui/toast";
import { del, get } from "@/lib/api";
import { fmtDateTime, humanize } from "@/lib/labels";
import { PLATFORM_LABEL, textOf, type Board, type ContentIdea } from "@/lib/studio-types";
import { AnglePicker } from "./angles-dialog";

const COLS = [
  { id: "idea", label: "Idea" },
  { id: "drafting", label: "Drafting" },
  { id: "ready", label: "Ready" },
  { id: "scheduled", label: "Scheduled" },
  { id: "published", label: "Published" },
  { id: "measured", label: "Measured" },
] as const;

export function BoardTab() {
  const q = useQuery({ queryKey: ["studio", "board"], queryFn: () => get<Board>("/studio/board") });
  const [idea, setIdea] = useState<ContentIdea | null>(null);
  const qc = useQueryClient();
  const toast = useToast();
  const refresh = () => qc.invalidateQueries({ queryKey: ["studio"] });
  const onError = () => toast("Couldn't delete. Try again.", "bad");
  const remove = useMutation({
    mutationFn: (c: { kind: string; id: string }) => del(`/studio/${c.kind === "idea" ? "ideas" : "drafts"}/${c.id}`),
    onSuccess: refresh,
    onError,
  });
  const empty = useMutation({
    mutationFn: () => del<{ drafts: number; ideas: number }>("/studio/board"),
    onSuccess: (r) => {
      toast(`Studio emptied: ${r.ideas} ideas and ${r.drafts} drafts deleted.`);
      refresh();
    },
    onError,
  });
  if (!q.data) return <p className="text-sm text-muted">Loading…</p>;
  const total = COLS.reduce((n, c) => n + (q.data[c.id]?.length ?? 0), 0);
  const ask = (what: string, c: { kind: string; id: string }) => {
    if (window.confirm(`Delete this ${what}? This can't be undone.`)) remove.mutate(c);
  };
  return (
    <>
      <div className="mb-3 flex items-center justify-end">
        <Button
          size="sm"
          variant="danger"
          data-testid="empty-studio"
          disabled={total === 0 || empty.isPending}
          onClick={() => {
            if (window.confirm("Empty the Studio? Every idea and draft (including Ready, Scheduled and Published) is deleted. Your raw-material bank, voice examples and series are kept. This can't be undone."))
              empty.mutate();
          }}
        >
          <Trash2 size={14} aria-hidden /> {empty.isPending ? "Emptying…" : "Empty Studio"}
        </Button>
      </div>
      <div className="-mx-4 overflow-x-auto px-4 pb-2 md:mx-0 md:px-0">
        <div className="grid min-w-[1080px] grid-cols-6 gap-3">
          {COLS.map((c) => {
            const cards = q.data[c.id] ?? [];
            return (
              <section key={c.id} aria-label={c.label} data-testid={`column-${c.id}`} className="min-h-48 min-w-0 rounded-[18px] border border-border bg-sidebar p-2.5">
                <h2 className="mb-2 flex items-center justify-between px-1 font-mono text-[11px] font-medium uppercase tracking-wider text-muted">
                  {c.label}
                  <span className="chip num">{cards.length}</span>
                </h2>
                <ul className="space-y-2">
                  {cards.map((card) =>
                    card.kind === "idea" ? (
                      <li key={card.id} className="group relative">
                        <DeleteButton label="Delete idea" onClick={() => ask("idea", card)} />
                        <button
                          type="button"
                          onClick={() => setIdea(card)}
                          className="block w-full rounded-xl border border-border bg-surface p-3 text-left text-sm shadow-[var(--card-shadow)] transition-colors hover:border-accent"
                        >
                          <span className="block pr-6"><Badge tone="accent">{humanize(card.angle_type)}</Badge></span>
                          <span className="mt-1 line-clamp-3 block">{card.thesis}</span>
                        </button>
                      </li>
                    ) : (
                      <li key={card.id} className="group relative">
                        <DeleteButton label="Delete draft" onClick={() => ask("draft", card)} />
                        <Link
                          href={`/studio/drafts/${card.id}`}
                          data-testid="board-draft"
                          className="block rounded-xl border border-border bg-surface p-3 text-sm shadow-[var(--card-shadow)] transition-colors hover:border-accent"
                        >
                          <span className="flex flex-wrap items-center gap-1 pr-6">
                            <Badge tone="muted">{PLATFORM_LABEL[card.platform] ?? card.platform}</Badge>
                            {card.post_within_24h && <Badge tone="warn">24 h</Badge>}
                            {card.current?.grade && (
                              <span className={clsx("num text-xs font-semibold", card.current.grade.total >= 8 ? "text-good" : "text-muted")}>
                                {card.current.grade.total.toFixed(1)}
                              </span>
                            )}
                          </span>
                          <span className="mt-1 line-clamp-3 block">
                            {card.idea?.thesis ?? (textOf(card.current).slice(0, 120) || "Waiting for your answers")}
                          </span>
                          {card.scheduled_for && <span className="mt-1 block text-xs text-muted">{fmtDateTime(card.scheduled_for)}</span>}
                        </Link>
                      </li>
                    ),
                  )}
                </ul>
              </section>
            );
          })}
        </div>
      </div>
      <Dialog open={!!idea} onClose={() => setIdea(null)} title="Draft this idea" wide>
        {idea && <AnglePicker ideas={[idea]} onDone={() => setIdea(null)} />}
      </Dialog>
    </>
  );
}

function DeleteButton({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      onClick={onClick}
      className="absolute right-1.5 top-1.5 z-10 rounded-md p-1 text-muted opacity-60 transition hover:bg-sidebar hover:text-bad hover:opacity-100 focus-visible:opacity-100 group-hover:opacity-100"
    >
      <Trash2 size={13} aria-hidden />
    </button>
  );
}
