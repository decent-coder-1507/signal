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
}: {
  ring: string;
  update?: boolean;
  hype?: string | null;
  durability?: string | null;
  exploration?: boolean;
  degraded?: boolean;
  postType?: string | null;
  nearMiss?: boolean;
}) {
  return (
    <div className="flex flex-wrap gap-1">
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
      {degraded && (
        <Badge tone="warn" title="AI analysis was unavailable; ranked by deterministic scores">
          Degraded
        </Badge>
      )}
    </div>
  );
}
