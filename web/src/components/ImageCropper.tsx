/**
 * Crop a picture before it is uploaded, or crop one that is already set (#196).
 *
 * The thing this exists for: a picture is drawn in a box of a shape the person choosing it did not pick. A
 * map's screenshot is 16:9 and an entity's avatar is square, so the whole shot letterboxed into it is a thin
 * band with empty space above and below — the complaint that opened the issue. Cropping is the honest fix,
 * because it is the only one where a person decides *which part* of the picture is the picture.
 *
 * Written by hand on a `<canvas>` rather than with a cropping library: the panel's runtime dependencies are
 * react and react-router and nothing else, and a crop rectangle over an `<img>` is a hundred lines.
 *
 * How it works, and the three things that are easy to get wrong:
 *
 * * **The rectangle is kept in the SOURCE image's pixels**, not the preview's. The preview is whatever width
 *   the dialog happens to be, so storing the selection in screen pixels would move the crop when the window
 *   is resized, and would cap the output at the preview's size.
 * * **An SVG is never cropped.** Rasterising it throws away the one thing it is good for, and a 22px icon
 *   drawn from a cropped PNG is worse than the same icon drawn from the drawing. Such a file goes up as it is.
 * * **A picture hosted somewhere else cannot be cropped here.** Drawing a cross-origin image onto a canvas
 *   taints it, and `toDataURL` then throws `SecurityError` — the browser refusing to let a page read pixels it
 *   was only allowed to display. It is loaded with `crossOrigin="anonymous"` so a server that permits it works
 *   anyway, and when that fails the dialog says so instead of showing a broken crop.
 */
import { useCallback, useEffect, useRef, useState } from "react";

import { Field, Modal } from "./ui";

/** The long edge of what comes out. A 4K screenshot cropped to a 46px avatar need not be 4K. */
const MAX_OUTPUT = 1024;
/** The upload endpoint's own cap. A PNG over it is re-encoded as a JPEG rather than refused on arrival. */
const MAX_BYTES = 2 * 1024 * 1024;
/** Below this the handles have nothing to grab and the output is not a picture. */
const MIN_SOURCE_PIXELS = 16;

/** The shapes worth offering, as width / height. `null` is "whatever I drag". */
const ASPECTS: { value: string; label: string; ratio: number | null }[] = [
  { value: "1", label: "Square", ratio: 1 },
  { value: "3", label: "Banner (3:1)", ratio: 3 },
  { value: "1.777", label: "Wide (16:9)", ratio: 16 / 9 },
  { value: "free", label: "Free", ratio: null },
];

/** A rectangle in the source image's own pixels. */
interface Box {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface Cropped {
  /** A `data:` URL, which is exactly what the upload endpoint takes. */
  data: string;
  /** A file name whose extension matches the bytes: the API refuses a .png that is really a JPEG. */
  name: string;
}

/** Whether a picture can be cropped at all: an SVG is a drawing, and we do not rasterise one. */
export function isCroppable(nameOrUrl: string): boolean {
  const clean = nameOrUrl.split("?")[0].split("#")[0].toLowerCase();
  return Boolean(clean) && !clean.endsWith(".svg") && !clean.startsWith("data:image/svg");
}

export default function ImageCropper({
  source,
  name,
  aspect = 1,
  onCancel,
  onDone,
  onSkip,
}: {
  /** What to crop: an object URL for a file just picked, or the path of a picture already set. */
  source: string;
  /** The file name to base the output's on. */
  name: string;
  /** The shape this field wants, so the dialog opens on it. */
  aspect?: number;
  onCancel: () => void;
  onDone: (cropped: Cropped) => void;
  /** Offered only for a file being uploaded: send it exactly as it is. Absent when re-cropping. */
  onSkip?: () => void;
}) {
  const [image, setImage] = useState<HTMLImageElement | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [box, setBox] = useState<Box | null>(null);
  const [choice, setChoice] = useState(() => closestAspect(aspect));
  const frame = useRef<HTMLDivElement>(null);
  const shown = useRef<HTMLImageElement>(null);
  const ratio = ASPECTS.find((entry) => entry.value === choice)?.ratio ?? null;

  // The source, decoded. `crossOrigin` is set before `src` on purpose: a server that sends
  // Access-Control-Allow-Origin then lets the canvas be read, and one that does not fails here rather than
  // at toDataURL, which is a better place to explain it.
  useEffect(() => {
    const element = new Image();
    element.crossOrigin = "anonymous";
    element.onload = () => setImage(element);
    element.onerror = () => {
      // a picture from another origin that refuses CORS still DISPLAYS: retry without the attribute, so the
      // crop can at least be drawn, and let the export be the thing that explains the refusal
      const plain = new Image();
      plain.onload = () => setImage(plain);
      plain.onerror = () => setError("That picture could not be loaded, so there is nothing to crop.");
      plain.src = source;
    };
    element.src = source;
  }, [source]);

  // The starting selection: the largest rectangle of the chosen shape, centred. Re-run when the shape changes,
  // because a square selection on a 16:9 picture and a 16:9 one are not adjustments of each other.
  useEffect(() => {
    if (!image) return;
    setBox(centred(image.naturalWidth, image.naturalHeight, ratio));
  }, [image, ratio]);

  const drag = useRef<{ mode: string; startX: number; startY: number; box: Box } | null>(null);

  const onPointerDown = (mode: string) => (event: React.PointerEvent) => {
    if (!box) return;
    event.preventDefault();
    event.stopPropagation();
    (event.target as HTMLElement).setPointerCapture?.(event.pointerId);
    drag.current = { mode, startX: event.clientX, startY: event.clientY, box };
  };

  const onPointerMove = useCallback(
    (event: React.PointerEvent) => {
      const current = drag.current;
      if (!current || !image || !shown.current) return;
      // source pixels per screen pixel, from the picture's OWN rendered width: the container may be wider
      // than it (a tall picture is limited by max-height), and the drag would then be scaled wrongly
      const factor = image.naturalWidth / (shown.current.clientWidth || 1);
      const dx = (event.clientX - current.startX) * factor;
      const dy = (event.clientY - current.startY) * factor;
      setBox(moved(current.mode, current.box, dx, dy, image.naturalWidth, image.naturalHeight, ratio));
    },
    [image, ratio],
  );

  const endDrag = () => {
    drag.current = null;
  };

  function finish() {
    if (!image || !box) return;
    try {
      onDone(render(image, box, name));
    } catch (caught) {
      setError(
        caught instanceof Error && caught.name === "SecurityError"
          ? "This picture is hosted on another site, and a browser will not let a page read the pixels of one. " +
            "Download it and upload the file instead, and it can be cropped here."
          : `That crop could not be produced: ${caught instanceof Error ? caught.message : String(caught)}`,
      );
    }
  }

  const preview = box && image ? box : null;

  return (
    <Modal
      open
      onClose={onCancel}
      title="Crop the picture"
      footer={
        <>
          <button type="button" className="button ghost" onClick={onCancel}>
            Cancel
          </button>
          {onSkip && (
            <button type="button" className="button ghost" onClick={onSkip}>
              Use as is
            </button>
          )}
          <button type="button" className="button" onClick={finish} disabled={!preview}>
            Crop and upload
          </button>
        </>
      }
    >
      {error && (
        <div className="notice danger" role="alert">
          {error}
        </div>
      )}

      <Field
        label="Shape"
        htmlFor="crop-aspect"
        hint="The box this picture is drawn in. Square is what an avatar and an icon are; a banner is wide."
      >
        <select
          id="crop-aspect"
          className="input"
          value={choice}
          onChange={(event) => setChoice(event.target.value)}
        >
          {ASPECTS.map((entry) => (
            <option key={entry.value} value={entry.value}>
              {entry.label}
            </option>
          ))}
        </select>
      </Field>

      <div
        className="cropper"
        ref={frame}
        onPointerMove={onPointerMove}
        onPointerUp={endDrag}
        onPointerCancel={endDrag}
      >
        {image ? (
          <>
            <img ref={shown} src={image.src} alt="" draggable={false} />
            {preview && (
              <div
                className="cropper-box"
                style={{
                  left: `${(preview.x / image.naturalWidth) * 100}%`,
                  top: `${(preview.y / image.naturalHeight) * 100}%`,
                  width: `${(preview.width / image.naturalWidth) * 100}%`,
                  height: `${(preview.height / image.naturalHeight) * 100}%`,
                }}
                onPointerDown={onPointerDown("move")}
                role="presentation"
              >
                {(["nw", "ne", "sw", "se"] as const).map((corner) => (
                  <span
                    key={corner}
                    className={`cropper-handle ${corner}`}
                    onPointerDown={onPointerDown(corner)}
                    role="presentation"
                  />
                ))}
              </div>
            )}
          </>
        ) : (
          !error && <p className="field-hint">Reading the picture…</p>
        )}
      </div>

      <p className="field-hint">
        Drag inside the frame to move it, a corner to resize it.
        {image && preview
          ? ` Keeping ${Math.round(preview.width)}×${Math.round(preview.height)} of ${image.naturalWidth}×${image.naturalHeight}.`
          : ""}
      </p>
    </Modal>
  );
}

/** Which of the offered shapes a caller's ratio means, so the dialog opens on it. */
function closestAspect(ratio: number): string {
  let best = ASPECTS[0];
  for (const entry of ASPECTS) {
    if (entry.ratio === null) continue;
    if (Math.abs(entry.ratio - ratio) < Math.abs((best.ratio ?? 1) - ratio)) best = entry;
  }
  return best.value;
}

/** The largest rectangle of `ratio` that fits in the picture, centred. The whole picture when free. */
function centred(width: number, height: number, ratio: number | null): Box {
  if (ratio === null) return { x: 0, y: 0, width, height };
  const boxWidth = Math.min(width, height * ratio);
  const boxHeight = boxWidth / ratio;
  return { x: (width - boxWidth) / 2, y: (height - boxHeight) / 2, width: boxWidth, height: boxHeight };
}

/**
 * The rectangle after a drag, clamped inside the picture.
 *
 * Resizing with a locked shape moves one corner and derives the other side from the ratio, so the shape is
 * never momentarily wrong; moving never shrinks the box at an edge, it stops against it — a crop that silently
 * got smaller because the pointer went past the picture is a crop nobody chose.
 */
function moved(mode: string, box: Box, dx: number, dy: number, width: number, height: number, ratio: number | null): Box {
  if (mode === "move") {
    return {
      ...box,
      x: clamp(box.x + dx, 0, width - box.width),
      y: clamp(box.y + dy, 0, height - box.height),
    };
  }
  const right = mode.includes("e");
  const bottom = mode.includes("s");
  let nextWidth = clamp(right ? box.width + dx : box.width - dx, MIN_SOURCE_PIXELS, width);
  let nextHeight = clamp(bottom ? box.height + dy : box.height - dy, MIN_SOURCE_PIXELS, height);
  if (ratio !== null) {
    // the dominant axis of the drag decides, so a diagonal drag does not fight itself
    if (Math.abs(dx) >= Math.abs(dy)) nextHeight = nextWidth / ratio;
    else nextWidth = nextHeight * ratio;
  }
  let x = right ? box.x : box.x + box.width - nextWidth;
  let y = bottom ? box.y : box.y + box.height - nextHeight;
  // against an edge: keep the shape and give up the growth rather than letting the box leave the picture
  if (x < 0 || y < 0 || x + nextWidth > width || y + nextHeight > height) {
    const limit = Math.min(
      nextWidth,
      right ? width - box.x : box.x + box.width,
      (bottom ? height - box.y : box.y + box.height) * (ratio ?? nextWidth / nextHeight),
    );
    nextWidth = Math.max(MIN_SOURCE_PIXELS, limit);
    nextHeight = ratio !== null ? nextWidth / ratio : nextHeight;
    x = right ? box.x : box.x + box.width - nextWidth;
    y = bottom ? box.y : box.y + box.height - nextHeight;
  }
  return {
    x: clamp(x, 0, width - nextWidth),
    y: clamp(y, 0, height - nextHeight),
    width: nextWidth,
    height: nextHeight,
  };
}

function clamp(value: number, low: number, high: number): number {
  return Math.min(Math.max(value, low), Math.max(low, high));
}

/**
 * The crop, as a `data:` URL and a matching file name.
 *
 * The format is chosen rather than fixed. PNG keeps transparency, which a logo needs; a photograph as a PNG is
 * several times the size of the same picture as a JPEG, and the endpoint caps an upload at 2 MB — so a source
 * that was already a JPEG stays one, and a PNG that comes out over the cap is re-encoded instead of being
 * refused on arrival. The name carries the extension of whatever was produced, because the API checks that a
 * file's name and its actual bytes agree.
 */
function render(image: HTMLImageElement, box: Box, name: string): Cropped {
  const longest = Math.max(box.width, box.height);
  const factor = longest > MAX_OUTPUT ? MAX_OUTPUT / longest : 1;
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(box.width * factor));
  canvas.height = Math.max(1, Math.round(box.height * factor));
  const context = canvas.getContext("2d");
  if (!context) throw new Error("this browser gave no 2d canvas");
  context.imageSmoothingQuality = "high";
  context.drawImage(
    image,
    Math.round(box.x),
    Math.round(box.y),
    Math.round(box.width),
    Math.round(box.height),
    0,
    0,
    canvas.width,
    canvas.height,
  );

  const wasJpeg = /\.jpe?g$/i.test(name) || /^data:image\/jpe?g/i.test(image.src);
  let data = canvas.toDataURL(wasJpeg ? "image/jpeg" : "image/png", 0.9);
  let extension = wasJpeg ? "jpg" : "png";
  if (!wasJpeg && approximateBytes(data) > MAX_BYTES) {
    data = canvas.toDataURL("image/jpeg", 0.9);
    extension = "jpg";
  }
  const stem = name.replace(/\.[^.]+$/, "").replace(/[^a-zA-Z0-9._-]+/g, "-").slice(0, 48) || "picture";
  return { data, name: `${stem}-crop.${extension}` };
}

/** base64 carries 3 bytes in every 4 characters: enough to decide whether to re-encode, without decoding. */
function approximateBytes(dataUrl: string): number {
  const base64 = dataUrl.slice(dataUrl.indexOf(",") + 1);
  return Math.floor((base64.length * 3) / 4);
}
