"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { PenLine } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Button, buttonClass } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { useToast } from "@/components/ui/toast";
import { get, post } from "@/lib/api";
import { errMsg } from "@/lib/hooks";

type Proposal = { draft_id: string; platform: string; status: string; thesis: string; needs_answer: boolean };

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const WAIT_MS = 5 * 60 * 1000;

/** GOALS step 3: the post SIGNAL prepared for you (Tue/Fri), or one on demand. You review, edit and publish. */
export function PostProposal() {
  const qc = useQueryClient();
  const toast = useToast();
  const [working, setWorking] = useState(false);
  const q = useQuery({ queryKey: ["proposals"], queryFn: () => get<Proposal[]>("/studio/proposals") });
  const p = q.data?.[0];

  async function draftNow() {
    setWorking(true);
    try {
      const before = q.data?.[0]?.draft_id ?? null;
      await post("/actions/post");
      const start = Date.now();
      while (Date.now() - start < WAIT_MS) {
        await sleep(5000);
        const list = await get<Proposal[]>("/studio/proposals").catch(() => null);
        if (list?.[0] && list[0].draft_id !== before) {
          qc.setQueryData(["proposals"], list);
          toast("Your post is ready to review", "good");
          return;
        }
      }
      toast("No post this time: no recent brief story had a fresh angle. Try after your next Refresh.", "bad");
    } catch (e) {
      toast(errMsg(e), "bad");
    } finally {
      setWorking(false);
    }
  }

  if (q.isLoading) return null;
  return (
    <Card className="mb-3.5 flex flex-wrap items-center justify-between gap-3">
      <div className="min-w-0 flex-1">
        <p className="label flex items-center gap-1.5">
          <PenLine size={13} aria-hidden /> Your next post
        </p>
        {p ? (
          <p className="mt-1 text-[15px] font-medium leading-snug">{p.thesis || "A post drafted from your brief"}</p>
        ) : (
          <p className="mt-1 text-sm text-muted">
            SIGNAL drafts one from your best brief story on Tuesday and Friday mornings. Never posts by itself.
          </p>
        )}
      </div>
      {p ? (
        <Link href={`/studio/drafts/${p.draft_id}`} className={buttonClass("primary")}>
          {p.needs_answer ? "Answer 1 question" : "Review & publish"}
        </Link>
      ) : (
        <Button variant="secondary" onClick={draftNow} disabled={working}>
          {working ? "Writing your post… (~2 min)" : "Draft a post for me"}
        </Button>
      )}
    </Card>
  );
}
