/**
 * The charts: one series, drawn as SVG, with no charting library.
 *
 * A dependency would be more bytes than the whole panel, and everything here is one series over an ordered axis
 * — map sessions, hours, periods — which is a path and a few ticks. The rules it follows are the ones that make
 * a chart readable rather than decorative:
 *
 * * **One series, one hue.** The line is the accent colour with a 10% wash under it; nothing is coloured by its
 *   rank, and there is no second y-axis — two measures are two charts (see the server page).
 * * **Nothing is labelled twice.** The axis carries the values, the end of the line carries the latest one, and
 *   the hover tooltip carries the rest. A number on every point is noise.
 * * **The numbers are reachable without the picture.** Every chart has a "numbers" toggle that renders the same
 *   series as a table, which is also what a screen reader and a printer get.
 * * **One point is a figure, not a chart.** A single value has no trend to draw, and drawing it anyway puts a
 *   lone dot in the middle of an empty plot — which reads as broken rather than as "one session so far". It is
 *   shown as the number it is, and becomes a chart when there is a second point to compare it to.
 * * **It is measured, not scaled.** The SVG is drawn at the pixel width the container actually has (a
 *   ResizeObserver), because stretching a viewBox would stretch the strokes and the text with it.
 *
 * Marks follow the house specs: 2px line with round joins, bars capped at 24px with a 4px rounded top and a 2px
 * gap between them, >=8px end markers with a 2px surface ring, hairline gridlines one step off the surface.
 */
import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";

/** One point of a series. `key` identifies it across re-renders, `hint` is the tooltip's second line. */
export interface ChartPoint {
  key: string | number;
  label: string;
  value: number;
  hint?: string;
}

interface ChartProps {
  points: ChartPoint[];
  /** "line" for something continuous (attendance over sessions), "bar" for counted buckets (joins per hour). */
  kind?: "line" | "bar";
  /** What one value is, for the tooltip and the table ("Players"). */
  valueLabel?: string;
  /** What the x axis is, for the table's header ("Map session"). */
  axisLabel?: string;
  height?: number;
  /** Shown instead of the chart when there is nothing to draw yet. */
  empty?: ReactNode;
  /** Formats a value for the axis, the tooltip and the table. */
  format?: (value: number) => string;
  /** A short description of what is plotted, for the accessible name. */
  caption?: string;
  /**
   * Where the y axis starts. `"auto"` (the default) frames a line on its own values and a bar on zero, which is
   * the honest reading of each: a bar's length is the value, a line's position is. `"zero"` forces a zero floor
   * on a line too, for a series where "how big" matters more than "which way".
   */
  baseline?: "auto" | "zero";
}

const PADDING = { top: 14, right: 16, bottom: 26, left: 44 };
const MIN_WIDTH = 240;

/** A step people can read: 1 / 2 / 2.5 / 5 / 10 times a power of ten, never 3.7. */
function niceStep(span: number, count = 4): number {
  const rough = Math.abs(span) / Math.max(1, count);
  if (!(rough > 0)) return 1;
  const magnitude = 10 ** Math.floor(Math.log10(rough));
  return [1, 2, 2.5, 5, 10].map((factor) => factor * magnitude).find((candidate) => candidate >= rough) ?? magnitude * 10;
}

/**
 * The x labels that fit, and how much of each one fits (#206).
 *
 * A fixed "every nth point, cut to 14 characters" collides as soon as the labels are long or the chart is
 * narrow, which is exactly the case it is used for most: map names on a card half the page wide. Instead the
 * axis is divided by the width of the longest label, which says how many can stand side by side; the points are
 * thinned to that many, and each label is cut to what one slot holds.
 *
 * Two details that a simple "every nth" gets wrong. The last point is always labelled - it is the newest map,
 * the one the eye goes to - but only if it does not land on top of the label before it, so the stride is
 * measured backwards from the end rather than forwards from zero. And both ends are anchored inwards (start and
 * end rather than middle), so neither overhangs the plot.
 *
 * CHAR_PX is the average advance of the 10px axis font. Measuring the real text would mean a canvas per chart
 * for the sake of a label budget, and being one character out only ever costs one ellipsis.
 */
const CHAR_PX = 6.1;
const LABEL_GAP_PX = 10;

function xLabels(points: ChartPoint[], innerWidth: number, kind: "line" | "bar",
                 band: number): { index: number; text: string }[] {
  const longest = points.reduce((most, point) => Math.max(most, point.label.length), 0);
  const slot = Math.max(1, longest * CHAR_PX + LABEL_GAP_PX);
  const fits = Math.max(2, Math.floor(innerWidth / slot));
  const stride = Math.max(1, Math.ceil(points.length / fits));

  // backwards from the last point, so the newest one is always named and nothing crowds it
  const chosen: number[] = [];
  for (let index = points.length - 1; index >= 0; index -= stride) chosen.unshift(index);
  if (chosen[0] !== 0 && chosen[0] >= stride) chosen.unshift(0);

  // what one label may be: its own slot for a bar, half the gap to its neighbours for a line
  const room = kind === "bar" ? Math.max(band, slot) * stride : innerWidth / Math.max(1, chosen.length);
  const budget = Math.max(4, Math.floor((room - LABEL_GAP_PX) / CHAR_PX));
  return chosen.map((index) => {
    const label = points[index].label;
    return { index, text: label.length > budget ? `${label.slice(0, budget - 1)}…` : label };
  });
}


/**
 * The band the y axis covers, and the ticks on it.
 *
 * **A bar starts at zero and that is not negotiable**: its length *is* the value, so a cut-off baseline misstates
 * every bar on the chart. A line says nothing about length — it says where the value went — so it is framed on
 * the values it actually has. That matters here more than it usually does: a skill stat that starts players at
 * 1000 and moves between 1000 and 1120 is a flat line pinned to the top of a 0-1200 chart, which hides the only
 * thing the chart was drawn to show. Both ends are rounded outwards to a readable step, so the floor is a number
 * like 950 rather than 1004.
 */
function niceDomain(values: number[], zeroBased: boolean): { lo: number; hi: number; ticks: number[] } {
  const max = values.length ? Math.max(...values) : 1;
  const min = values.length ? Math.min(...values) : 0;
  if (zeroBased || min < 0) {
    const step = niceStep(Math.max(max, 1));
    const hi = Math.max(step, Math.ceil(max / step) * step);
    const lo = min < 0 ? Math.floor(min / step) * step : 0;
    return { lo, hi, ticks: ticksBetween(lo, hi, step) };
  }
  // a flat series has no span of its own: give it a band around its value so it is a line, not the axis
  const span = max - min || Math.max(Math.abs(max) * 0.1, 1);
  const step = niceStep(span);
  const lo = Math.max(0, Math.floor(min / step) * step - (max === min ? step : 0));
  const hi = Math.ceil(max / step) * step + (max === min ? step : 0);
  return { lo, hi: hi > lo ? hi : lo + step, ticks: ticksBetween(lo, hi > lo ? hi : lo + step, step) };
}

function ticksBetween(lo: number, hi: number, step: number): number[] {
  const ticks: number[] = [];
  for (let value = lo; value <= hi + step / 2 && ticks.length < 12; value += step) {
    ticks.push(Number(value.toFixed(6)));
  }
  return ticks.length > 1 ? ticks : [lo, hi];
}

function defaultFormat(value: number): string {
  if (!Number.isFinite(value)) return "—";
  if (Number.isInteger(value)) return value.toLocaleString();
  return value.toLocaleString(undefined, { maximumFractionDigits: 2 });
}

/** The width the container actually has: the SVG is drawn at it, never stretched to it. */
function useWidth(): [React.RefObject<HTMLDivElement | null>, number] {
  const ref = useRef<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    const observer = new ResizeObserver((entries) => {
      const measured = entries[0]?.contentRect.width ?? 0;
      setWidth(Math.max(MIN_WIDTH, Math.round(measured)));
    });
    observer.observe(element);
    setWidth(Math.max(MIN_WIDTH, Math.round(element.clientWidth)));
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}

export function Chart({
  points,
  kind = "line",
  valueLabel = "Value",
  axisLabel = "Point",
  height = 180,
  empty = "Nothing to chart yet.",
  format = defaultFormat,
  caption,
  baseline = "auto",
}: ChartProps) {
  const [container, width] = useWidth();
  const [hover, setHover] = useState<number | null>(null);
  const [showTable, setShowTable] = useState(false);
  const tableId = useId();

  const plot = useMemo(() => {
    const innerWidth = Math.max(10, width - PADDING.left - PADDING.right);
    const innerHeight = Math.max(10, height - PADDING.top - PADDING.bottom);
    // bars are measured from zero; a line is framed on its own values unless the caller insists otherwise
    const zeroBased = baseline === "zero" || (baseline === "auto" && kind === "bar");
    const { lo, hi, ticks } = niceDomain(points.map((point) => point.value), zeroBased);
    const x = (index: number) =>
      PADDING.left + (points.length <= 1 ? innerWidth / 2 : (index * innerWidth) / (points.length - 1));
    const y = (value: number) =>
      PADDING.top + innerHeight - ((Math.min(Math.max(value, lo), hi) - lo) / (hi - lo || 1)) * innerHeight;
    // bars sit in the middle of their own band, so the first and the last one are not half outside the plot
    const band = innerWidth / Math.max(1, points.length);
    const barX = (index: number) => PADDING.left + band * index;
    return { innerWidth, innerHeight, ticks, lo, hi, x, y, band, barX };
  }, [points, width, height, kind, baseline]);

  if (points.length === 0) {
    return <div className="chart-empty">{empty}</div>;
  }

  // One point is not a trend, and drawing it as one is why a server with a single map session looked like a
  // broken chart: a lone dot in the middle of an empty plot. A single value's form is a figure — the number,
  // what it is, and which point it came from — and it becomes a chart on its own as soon as there is a second
  // one to compare it to.
  if (points.length === 1) {
    const only = points[0];
    return (
      <div className="chart chart-single" ref={container}>
        <div className="chart-single-value">{format(only.value)}</div>
        <div className="chart-single-label">
          {valueLabel.toLowerCase()} · {only.label}
        </div>
        {only.hint && <div className="chart-single-hint muted">{only.hint}</div>}
        <p className="muted chart-single-note">Only one {axisLabel.toLowerCase()} so far — a second one draws a line.</p>
      </div>
    );
  }

  const last = points[points.length - 1];
  const describedBy = `${tableId}-table`;
  const coordinates = points.map((point, index) => [plot.x(index), plot.y(point.value)] as const);
  const line = coordinates.map(([x, y]) => `${x},${y}`).join(" ");
  const floor = plot.y(plot.lo);
  const area = [
    `M ${coordinates[0][0]},${floor}`,
    ...coordinates.map(([x, y]) => `L ${x},${y}`),
    `L ${coordinates[coordinates.length - 1][0]},${floor}`,
    "Z",
  ].join(" ");
  // Which x labels to draw, measured rather than guessed (#206). Six labels is fine for "14:00" and
  // overlapping mush for "ze_bathroom_escape_v3", so the budget is how many of the widest label the axis can
  // actually fit side by side, and the labels themselves are cut to the width one slot has.
  const labels = xLabels(points, plot.innerWidth, kind, plot.band);
  const barWidth = Math.min(24, Math.max(2, plot.band - 2));
  const hovered = hover === null ? null : points[hover];

  function pointerAt(event: React.PointerEvent<SVGSVGElement>) {
    const box = event.currentTarget.getBoundingClientRect();
    const offset = event.clientX - box.left;
    const index =
      kind === "bar"
        ? Math.floor((offset - PADDING.left) / Math.max(1, plot.band))
        : Math.round(((offset - PADDING.left) / Math.max(1, plot.innerWidth)) * (points.length - 1));
    setHover(index >= 0 && index < points.length ? index : null);
  }

  return (
    <div className="chart" ref={container}>
      {width > 0 && (
        <div className="chart-plot">
          <svg
            width={width}
            height={height}
            role="img"
            aria-label={`${caption ?? valueLabel}. ${points.length} points, the latest is ${format(last.value)}.`}
            aria-describedby={describedBy}
            onPointerMove={pointerAt}
            onPointerLeave={() => setHover(null)}
          >
            {plot.ticks.map((tick) => (
              <g key={tick}>
                <line
                  className="chart-grid"
                  x1={PADDING.left}
                  x2={width - PADDING.right}
                  y1={plot.y(tick)}
                  y2={plot.y(tick)}
                />
                <text className="chart-tick" x={PADDING.left - 8} y={plot.y(tick) + 4} textAnchor="end">
                  {format(tick)}
                </text>
              </g>
            ))}

            {kind === "line" ? (
              <>
                <path className="chart-area" d={area} />
                <polyline className="chart-line" points={line} />
                <circle className="chart-end" cx={plot.x(points.length - 1)} cy={plot.y(last.value)} r={4} />
              </>
            ) : (
              points.map((point, index) => (
                <rect
                  key={point.key}
                  className={`chart-bar${hover === index ? " hovered" : ""}`}
                  x={plot.barX(index) + (plot.band - barWidth) / 2}
                  y={plot.y(point.value)}
                  width={barWidth}
                  height={Math.max(point.value > plot.lo ? 2 : 0, plot.y(plot.lo) - plot.y(point.value))}
                  rx={Math.min(4, barWidth / 2)}
                />
              ))
            )}

            {labels.map(({ index, text }) => (
              <text
                key={`label-${points[index].key}`}
                className="chart-tick"
                x={kind === "bar" ? plot.barX(index) + plot.band / 2 : plot.x(index)}
                y={height - 8}
                textAnchor={index === 0 ? "start" : index === points.length - 1 ? "end" : "middle"}
              >
                {text}
              </text>
            ))}

            {hovered && kind === "line" && (
              <>
                <line
                  className="chart-crosshair"
                  x1={plot.x(hover!)}
                  x2={plot.x(hover!)}
                  y1={PADDING.top}
                  y2={PADDING.top + plot.innerHeight}
                />
                <circle className="chart-end" cx={plot.x(hover!)} cy={plot.y(hovered.value)} r={4} />
              </>
            )}
          </svg>

          {hovered && (
            <div
              className="chart-tooltip"
              style={{
                left: Math.min(
                  Math.max(0, (kind === "bar" ? plot.barX(hover!) + plot.band / 2 : plot.x(hover!)) - 70),
                  Math.max(0, width - 148),
                ),
              }}
              role="presentation"
            >
              <strong>{format(hovered.value)}</strong> {valueLabel.toLowerCase()}
              <span className="chart-tooltip-label">{hovered.label}</span>
              {hovered.hint && <span className="chart-tooltip-label muted">{hovered.hint}</span>}
            </div>
          )}
        </div>
      )}

      <div className="chart-foot">
        <button
          type="button"
          className="button quiet small"
          aria-expanded={showTable}
          aria-controls={describedBy}
          onClick={() => setShowTable(!showTable)}
        >
          {showTable ? "Hide the numbers" : "Show the numbers"}
        </button>
      </div>
      <div id={describedBy} className={showTable ? "chart-table" : "visually-hidden"}>
        <table>
          <caption>{caption ?? valueLabel}</caption>
          <thead>
            <tr>
              <th scope="col">{axisLabel}</th>
              <th scope="col">{valueLabel}</th>
            </tr>
          </thead>
          <tbody>
            {points.map((point) => (
              <tr key={point.key}>
                <th scope="row">{point.label}</th>
                <td className="numeric">{format(point.value)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/**
 * The 12-point line a stat tile carries: no axes, no labels, no interaction — it is the shape of the trend, and
 * the number beside it is the value. Anything more belongs in a real chart.
 */
export function Sparkline({ values, width = 108, height = 28 }: { values: number[]; width?: number; height?: number }) {
  if (values.length < 2) return null;
  const max = Math.max(...values);
  const min = Math.min(...values);
  const span = max - min || 1;
  const points = values
    .map((value, index) => {
      const x = (index / (values.length - 1)) * (width - 2) + 1;
      const y = height - 2 - ((value - min) / span) * (height - 4);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  return (
    <svg className="sparkline" width={width} height={height} aria-hidden="true" focusable="false">
      <polyline className="chart-line" points={points} />
    </svg>
  );
}
