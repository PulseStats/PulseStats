/**
 * Where a player's time went: playing, AFK, spectating. One bar and its three figures under the total playtime, so
 * "120 hours" and "80 of them playing" are read together.
 */
import { formatDuration } from "./ui";

const PARTS = [
  { key: "active", label: "Playing" },
  { key: "afk", label: "AFK" },
  { key: "spec", label: "Spectating" },
] as const;

export default function PlaytimeSplit({ seconds }: { seconds: Record<string, number> | undefined }) {
  const parts = PARTS.map((part) => ({ ...part, value: Math.max(0, seconds?.[part.key] ?? 0) }));
  const total = parts.reduce((sum, part) => sum + part.value, 0);
  if (total <= 0) return null;
  return (
    <span className="playtime-split">
      <span className="playtime-split-bar" aria-hidden="true">
        {parts.map((part) => part.value > 0 && <span key={part.key} className={part.key} style={{ flexGrow: part.value }} />)}
      </span>
      {parts.map((part) => (
        <span key={part.key} className="playtime-split-part">
          <i className={part.key} aria-hidden="true" /> {part.label} {formatDuration(part.value)}{" "}
          <span className="muted">{Math.round((part.value * 100) / total)}%</span>
        </span>
      ))}
    </span>
  );
}
