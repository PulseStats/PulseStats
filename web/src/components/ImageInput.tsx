/**
 * The field every picture in the panel is set in: the path, and a way to put a file there (#170).
 *
 * Nothing about how a picture is *stored* changes — the daemon keeps a path or a URL as text on an entity's
 * `data.image`, a type's `data.type_image`, an award, a game, a server, and that is still all this writes. What
 * was missing was the other half: somebody who had a PNG of a weapon had to find a web host for it, or drop it
 * into the daemon's images folder over SSH, before they could paste anything here. So the field now carries the
 * two actions that make the text typeable by a person:
 *
 * * **Upload** reads the file in the browser, posts it to `/api/images-manage/upload`, and writes the path the
 *   API answers into the field. The API decides what is acceptable (what the bytes really are, a size cap, an
 *   SVG that carries no script); this side only refuses what it can tell without asking, so a mistake does not
 *   cost a round trip.
 * * **Choose** lists what has already been uploaded, because the second server wants the same icon as the first
 *   and uploading it twice is how a folder ends up with `ak47.png` and `ak47-2.png` side by side.
 * * **Crop** (#196) opens the picture in `ImageCropper` on the way up, and again later on one already set. A
 *   picture is drawn in a box of a shape the person choosing it did not pick — a map's 16:9 screenshot in a
 *   square avatar — and cropping is the only fix where a person decides which part of it is the picture. The
 *   `aspect` a caller passes is the shape its box actually is, so the dialog opens on that; nothing is forced,
 *   since the cropper offers "Use as is".
 *
 * The field itself stays a plain text input, which matters: a pattern (`…/{target_name_lower}.svg`), an absolute
 * URL and a path to something uploaded long ago are all still just typed, and nothing here makes the upload the
 * only way in.
 */
import { useEffect, useRef, useState } from "react";

import { api } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import ImageCropper, { isCroppable, type Cropped } from "./ImageCropper";
import { IconImage, IconTrash } from "./icons";
import { Modal, Spinner, Thumb, errorText, useConfirm, useToast } from "./ui";

/** What `POST /api/images-manage/upload` answers: `path` is what goes in the field. */
interface Uploaded {
  path: string;
  name: string;
  bytes: number;
}

/** The permissions the upload endpoint accepts — a picture belongs to whatever that role may edit. */
const UPLOADERS = ["entities.manage", "definitions.manage", "servers.manage", "games.manage", "periods.manage"];

/** What the browser is allowed to offer in the file picker: the same list the API checks the bytes against. */
const ACCEPT = ".png,.jpg,.jpeg,.gif,.webp,.svg";
const MAX_BYTES = 2 * 1024 * 1024;

export function ImageInput({
  id,
  value,
  onChange,
  placeholder,
  maxLength = 256,
  rounded = false,
  preview = true,
  previewName = "",
  aspect = 1,
}: {
  id?: string;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  maxLength?: number;
  /** A circle in the preview: for a person rather than a thing. */
  rounded?: boolean;
  /**
   * The shape of the box this picture is drawn in, as width / height: the crop dialog opens on it. 1 for an
   * avatar or an icon, 3 for a banner. A suggestion only — the dialog offers the other shapes, and free.
   */
  aspect?: number;
  /** Off where the caller draws its own preview beside the field (the entity media dialog does). */
  preview?: boolean;
  previewName?: string;
}) {
  const { canAny } = useAuth();
  const file = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [choosing, setChoosing] = useState(false);
  /** A picture waiting to be cropped: a file just picked, or the one in the field being re-cropped. */
  const [cropping, setCropping] = useState<{ source: string; name: string; file?: File } | null>(null);
  const toast = useToast();
  const mayUpload = canAny(...UPLOADERS);
  // a drawing is never rasterised, and an empty field has nothing to re-crop
  const mayCrop = mayUpload && Boolean(value) && isCroppable(value);

  /** Put bytes in the images folder and point the field at the path the API answers. */
  async function send(name: string, data: string) {
    setBusy(true);
    try {
      const result = await api.post<Uploaded>("/api/images-manage/upload", { name, data });
      onChange(result.path);
      toast.success(`${result.name} uploaded`, "The field now points at it. Save to keep it.");
    } catch (caught) {
      toast.failure("Could not upload that picture", caught);
    } finally {
      setBusy(false);
      if (file.current) file.current.value = "";          // the same file can be picked again after a failure
    }
  }

  /**
   * A file was picked. An SVG goes straight up — cropping one would rasterise a drawing — and anything else
   * opens the cropper first, where "Use as is" still sends the original untouched.
   */
  async function picked(chosen: File | undefined) {
    if (!chosen) return;
    // the one refusal the browser can make on its own; the API makes the rest, on the bytes themselves
    if (chosen.size > MAX_BYTES) {
      toast.failure("That picture is too large", `At most ${MAX_BYTES / 1024} KB; this one is ${Math.round(chosen.size / 1024)} KB.`);
      if (file.current) file.current.value = "";
      return;
    }
    if (!isCroppable(chosen.name)) {
      await send(chosen.name, await readAsDataUrl(chosen));
      return;
    }
    setCropping({ source: URL.createObjectURL(chosen), name: chosen.name, file: chosen });
  }

  function closeCropper() {
    // an object URL holds the whole file in memory until it is revoked
    setCropping((current) => {
      if (current?.file) URL.revokeObjectURL(current.source);
      return null;
    });
    if (file.current) file.current.value = "";
  }

  function useAsIs(chosen: File) {
    closeCropper();
    void readAsDataUrl(chosen).then((data) => send(chosen.name, data));
  }

  return (
    <>
      <div className="image-input">
        {preview && <Thumb src={value} name={previewName || "picture"} size="sm" rounded={rounded} />}
        <input
          id={id}
          className="input"
          maxLength={maxLength}
          placeholder={placeholder}
          value={value}
          onChange={(event) => onChange(event.target.value)}
        />
        {mayUpload && (
          <div className="row nowrap">
            <input
              ref={file}
              type="file"
              accept={ACCEPT}
              className="visually-hidden"
              aria-hidden="true"
              tabIndex={-1}
              onChange={(event) => void picked(event.target.files?.[0])}
            />
            <button
              type="button"
              className="button ghost small"
              disabled={busy}
              onClick={() => file.current?.click()}
            >
              <IconImage /> {busy ? "Uploading…" : "Upload"}
            </button>
            {/* the issue's "with the ability to edit the image and crop it again": the picture that is already
                here, re-cropped, without going to find the original file again */}
            {mayCrop && (
              <button
                type="button"
                className="button ghost small"
                disabled={busy}
                onClick={() => setCropping({ source: value, name: value.split("/").pop() || "picture" })}
              >
                Crop
              </button>
            )}
            <button type="button" className="button ghost small" onClick={() => setChoosing(true)}>
              Choose
            </button>
          </div>
        )}
      </div>
      {cropping && (
        <ImageCropper
          source={cropping.source}
          name={cropping.name}
          aspect={aspect}
          onCancel={closeCropper}
          onDone={(result: Cropped) => {
            closeCropper();
            void send(result.name, result.data);
          }}
          // only a file on its way up can be sent untouched; a picture being re-cropped is already stored
          onSkip={cropping.file ? () => useAsIs(cropping.file!) : undefined}
        />
      )}
      {choosing && (
        <UploadPicker
          onClose={() => setChoosing(false)}
          onPick={(path) => {
            onChange(path);
            setChoosing(false);
          }}
        />
      )}
    </>
  );
}

/**
 * What has been uploaded already, to pick one or to tidy up.
 *
 * Deleting is here rather than on a page of its own because this is the only place the files are ever seen. It
 * does not rewrite whatever pointed at the file: a picture that is gone draws the same fallback as one that was
 * never set, and silently blanking somebody's `image` fields would be the worse surprise — so the confirmation
 * says exactly that.
 */
function UploadPicker({ onPick, onClose }: { onPick: (path: string) => void; onClose: () => void }) {
  const [items, setItems] = useState<Uploaded[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirmDialog, confirm] = useConfirm();
  const toast = useToast();

  // one request when the dialog opens; it is a folder listing, so there is nothing to keep in sync
  useEffect(() => {
    let alive = true;
    api
      .get<{ items: Uploaded[] }>("/api/images-manage/uploads")
      .then((payload) => alive && setItems(payload.items))
      .catch((caught: unknown) => alive && setError(errorText(caught)));
    return () => {
      alive = false;
    };
  }, []);

  async function remove(item: Uploaded) {
    const confirmed = await confirm({
      title: `Delete ${item.name}?`,
      body: "Anything still pointing at it draws its fallback instead — the picture is removed, the fields that named it are left alone.",
      confirmLabel: "Delete the file",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api.delete(`/api/images-manage/uploads/${encodeURIComponent(item.name)}`);
      setItems((current) => (current ?? []).filter((one) => one.name !== item.name));
    } catch (caught) {
      toast.failure("Could not delete it", caught);
    }
  }

  return (
    <Modal
      open
      onClose={onClose}
      title="Pictures already uploaded"
      footer={
        <button type="button" className="button ghost" onClick={onClose}>
          Close
        </button>
      }
    >
      {confirmDialog}
      {error ? (
        <div className="notice danger" role="alert">
          {error}
        </div>
      ) : items === null ? (
        <Spinner />
      ) : items.length === 0 ? (
        <p className="field-hint">
          Nothing has been uploaded yet. “Upload” on the field takes a PNG, JPEG, GIF, WebP or plain SVG.
        </p>
      ) : (
        <ul className="upload-grid">
          {items.map((item) => (
            <li key={item.name}>
              <button type="button" className="upload-pick" onClick={() => onPick(item.path)} title={item.path}>
                <Thumb src={item.path} name={item.name} size="md" />
                <span className="truncate">{item.name}</span>
                <span className="muted">{Math.max(1, Math.round(item.bytes / 1024))} KB</span>
              </button>
              <button
                type="button"
                className="button quiet small"
                aria-label={`Delete ${item.name}`}
                onClick={() => void remove(item)}
              >
                <IconTrash />
              </button>
            </li>
          ))}
        </ul>
      )}
    </Modal>
  );
}

/**
 * The file as a `data:` URL, which is what the upload endpoint takes.
 *
 * `FileReader` rather than reading the bytes and encoding them here: it is what the browser already does for
 * this, and the API accepts the `data:image/png;base64,…` prefix it produces as-is.
 */
function readAsDataUrl(chosen: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(reader.error ?? new Error("the file could not be read"));
    reader.readAsDataURL(chosen);
  });
}
