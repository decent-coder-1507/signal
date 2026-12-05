import { Badge } from "@/components/ui/badge";
import { DURABILITY, HYPE, hypeTone, POST_TYPE, RING } from "@/lib/labels";

export function StoryBadges({
  ring,
  update,
  hype,
  durability,
  exploration,
  degraded,
  postType,
  nearMiss,
  topPick,
  flags,
  pending,
}: {
  ring: string;
  update?: boolean;
  hype?: string | null;
  durability?: string | null;
  exploration?: boolean;
  degraded?: boolean;
  postType?: string | null;
  nearMiss?: boolean;
  topPick?: boolean;
  flags?: string[];
  pending?: boolean;
}) {
  return (
    <div className="flex flex-wrap gap-1">
      {topPick && (
        <Badge tone="accent" title="SIGNAL ranked this among the best for you today">
          Top pick
        </Badge>
      )}
      {flags?.includes("low_relevance") && (
        <Badge tone="muted" title="Scored well below the bar for you; shown so nothing is hidden">
          Low relevance
        </Badge>
      )}
      {flags?.includes("hype") && (
        <Badge tone="warn" title="Looks like engagement bait: restates others' news, little substance">
          Hype
        </Badge>
      )}
      {flags?.includes("wide") && (
        <Badge tone="muted" title="Outside tech (wide lens)">
          Wide lens
        </Badge>
      )}
      {postType && postType !== "other" && (
        <Badge tone="muted" title="What kind of post this is">
          {POST_TYPE[postType] ?? postType}
        </Badge>
      )}
      <Badge tone={ring === "core" ? "accent" : "muted"}>{RING[ring] ?? ring}</Badge>
      {update && <Badge tone="info">UPDATE</Badge>}
      {hype && (
        <Badge tone={hypeTone(hype)} title="Hype check">
          {HYPE[hype] ?? hype}
        </Badge>
      )}
      {durability && (
        <Badge tone="muted" title="Durability">
          {DURABILITY[durability] ?? durability}
        </Badge>
      )}
      {nearMiss && (
        <Badge tone="muted" title="Scored just under the bar; added so a thin day still gets a full brief">
          Close call
        </Badge>
      )}
      {exploration && (
        <Badge tone="info" title="A deliberate pick from outside your usual topics">
          Outside your usual
        </Badge>
      )}
      {pending && (
        <Badge tone="info" title="SIGNAL is writing the full analysis for this one now; it fills in on its own">
          Analysing…
        </Badge>
      )}
      {degraded && !pending && (
        <Badge tone="warn" title="AI analysis was unavailable; ranked by deterministic scores">
          Degraded
        </Badge>
      )}
    </div>
  );
}
