/**
 * The charts of the Export page's sheet. They are drawn with boxes and percentages rather than components/Chart.tsx's
 * measured SVG: a printed page is another width than the window, and nothing measures again while it prints.
 *
 * One series each, in the theme's accent, from a zero floor: a bar's length is its value. The title says what is
 * counted, so there is no legend; ranked bars carry their value, columns an axis and a value on hover.
 */
import type { CSSProperties, ReactNode } from "react";

export interface SheetPoint {
  key: string | number;
  label: string;
  value: number;
  /** more of it, on hover: when a map was played */
  hint?: string;
}

const plain = (value: number) => value.toLocaleString();

function Figure({ title, note, children }: { title: string; note?: string; children: ReactNode }) {
  return (
    <figure className="sheet-chart">
      <figcaption>
        {title}
        {note && <span className="muted"> {note}</span>}
      </figcaption>
      {children}
    </figure>
  );
}

/** A ranking, or the few parts of a day: a bar a row, its name before it and its value after. */
export function SheetBars({
  title,
  note,
  points,
  format = plain,
}: {
  title: string;
  note?: string;
  points: SheetPoint[];
  format?: (value: number) => string;
}) {
  const top = Math.max(...points.map((point) => point.value), 0);
  if (points.length === 0 || top <= 0) return null;
  return (
    <Figure title={title} note={note}>
      <div className="sheet-bars">
        {points.map((point) => (
          <div key={point.key} className="sheet-bar" title={[point.label, point.hint, format(point.value)].filter(Boolean).join(" · ")}>
            <span className="sheet-bar-label">{point.label}</span>
            <span className="sheet-bar-track">
              <span style={{ width: `${Math.max(0, (point.value * 100) / top)}%` }} />
            </span>
            <span className="sheet-bar-value">{format(point.value)}</span>
          </div>
        ))}
      </div>
    </Figure>
  );
}

/** The top of the axis: the first readable number (1 to 10 times a power of ten) that holds every value. */
function ceiling(value: number): number {
  const power = 10 ** Math.floor(Math.log10(Math.max(1, value)));
  return [1, 2, 3, 4, 5, 6, 8, 10].map((factor) => factor * power).find((one) => one >= value) ?? power * 10;
}

/** Something over time: a column a day, a map, a round. */
export function SheetColumns({ title, note, points }: { title: string; note?: string; points: SheetPoint[] }) {
  const most = Math.max(...points.map((point) => point.value), 0);
  if (points.length < 2 || most <= 0) return null;
  const top = ceiling(most);
  // the labels that fit: the first, the last, and a few between
  const every = Math.max(1, Math.ceil((points.length - 1) / 5));
  const last = points.length - 1;
  const labelled = points.filter((_, index) => index === last || (index % every === 0 && last - index >= every * 0.7));
  const at = (point: SheetPoint) => ((points.indexOf(point) + 0.5) * 100) / points.length;
  return (
    <Figure title={title} note={note}>
      <div className="sheet-columns">
        {[top, top / 2, 0].map((value) => (
          <span key={value} className="sheet-grid" style={{ bottom: `${(value * 100) / top}%` }}>
            <i>{Number.isInteger(value) ? plain(value) : ""}</i>
          </span>
        ))}
        <div className="sheet-plot">
          {points.map((point) => (
            <span
              key={point.key}
              className="sheet-column"
              title={[point.label, point.hint, plain(point.value)].filter(Boolean).join(" · ")}
              style={{ "--height": `${(point.value * 100) / top}%` } as CSSProperties}
            />
          ))}
        </div>
      </div>
      <div className="sheet-axis">
        {labelled.map((point) => (
          <span key={point.key} style={{ left: `${at(point)}%` }}>
            {point.label}
          </span>
        ))}
      </div>
    </Figure>
  );
}
