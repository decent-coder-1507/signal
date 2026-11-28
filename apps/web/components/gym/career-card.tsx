"use client";

import { useQuery } from "@tanstack/react-query";
import { Briefcase } from "lucide-react";
import { Card } from "@/components/ui/card";
import { get } from "@/lib/api";
import { fmtDateTime } from "@/lib/labels";

type Quote = { posting_id: string; quote: string };
type Row = { skill: string; share: number; evidence: Quote[]; level?: number; target?: number; gap?: number };
type CareerMap = {
  built_at: string;
  thread: string;
  postings: number;
  roles: string[];
  tracked: Row[];
  new_skills: Row[];
  market_note: string;
};

const pct = (x: number) => `${Math.round(x * 100)}%`;

/** GOALS step 5: what employers hiring for your next role ask for, vs your levels. Awareness only; updated monthly. */
export function CareerCard() {
  const q = useQuery({ queryKey: ["gym", "career"], queryFn: () => get<CareerMap | null>("/gym/career") });
  const c = q.data;
  if (!c) return null;
  return (
    <Card className="mb-3.5 space-y-3">
      <div>
        <p className="label flex items-center gap-1.5">
          <Briefcase size={13} aria-hidden /> Your next role · {c.roles.join(" · ")}
        </p>
        <p className="mt-1 text-sm text-muted">
          From {c.postings} real AI engineering postings ({c.thread || "Hacker News: Who is hiring?"}), updated{" "}
          {fmtDateTime(c.built_at)}. For awareness only; it doesn't steer what SIGNAL shows or teaches you.
        </p>
      </div>
      {c.market_note && <p className="text-sm leading-relaxed">{c.market_note}</p>}
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left text-xs text-muted">
            <th className="py-1 font-medium">In demand</th>
            <th className="py-1 font-medium">Asked in</th>
            <th className="py-1 font-medium">You</th>
            <th className="py-1 font-medium">Gap</th>
          </tr>
        </thead>
        <tbody>
          {c.tracked.slice(0, 8).map((r) => (
            <tr key={r.skill} className="border-t border-border" title={r.evidence.map((e) => `“${e.quote}”`).join("\n")}>
              <td className="py-1.5 pr-2 font-medium">{r.skill}</td>
              <td className="num py-1.5 pr-2">{pct(r.share)}</td>
              <td className="num py-1.5 pr-2">
                {r.level?.toFixed(1)} / {r.target}
              </td>
              <td className={`num py-1.5 ${r.gap && r.gap >= 2 ? "font-semibold text-warn" : ""}`}>{r.gap?.toFixed(1)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {c.new_skills.length > 0 && (
        <p className="text-sm">
          <span className="text-muted">Also asked for, not in your skill map yet: </span>
          {c.new_skills.map((n) => `${n.skill} (${pct(n.share)})`).join(", ")}
        </p>
      )}
      <p className="text-xs text-muted">Hover a skill to see the job-post quotes behind it.</p>
    </Card>
  );
}
