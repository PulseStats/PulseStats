/**
 * The dialogs that add or edit a game and a server — what the README's "Add a game and a server" used to do with
 * `INSERT` statements by hand.
 *
 * Two things are specific to these two:
 *
 * * **A new server's token is shown once.** The API generates it, stores only its SHA-256 and returns it in the
 *   creation response. There is no second chance to read it, so the dialog stays open on a panel that says so
 *   (and `POST .../token` is how to get a new one later).
 * * **A PATCH only sends the fields that were touched.** Which is what lets an image be *removed*: an untouched
 *   field is absent, a cleared one is `null`. Sending every field on every save would make "clear this" and
 *   "leave this alone" the same request.
 */
import { useState } from "react";

import { api } from "../api/client";
import type { Game, ServerSummary } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { ImageInput } from "./ImageInput";
import { CopyButton, Field, Modal, SwitchRow, errorText, useToast } from "./ui";
import { SearchPicker, statOptions } from "./SearchPicker";

/** The value a PATCH should carry for a text field: untouched → absent, emptied → null. */
function cleared(next: string, current: string | null | undefined): string | null | undefined {
  const before = current ?? "";
  if (next === before) return undefined;
  return next === "" ? null : next;
}

function withoutUndefined(fields: Record<string, unknown>): Record<string, unknown> {
  return Object.fromEntries(Object.entries(fields).filter(([, value]) => value !== undefined));
}

export function GameDialog({
  existing,
  onClose,
  onSaved,
}: {
  existing: Game | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [name, setName] = useState(existing?.name ?? "");
  const [shortName, setShortName] = useState(existing?.short_name ?? "");
  const [image, setImage] = useState(existing?.image ?? "");
  const [thumbnail, setThumbnail] = useState(existing?.thumbnail ?? "");
  const [hidden, setHidden] = useState(existing?.hidden ?? false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const toast = useToast();

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (existing) {
        const fields = withoutUndefined({
          name: name === existing.name ? undefined : name,
          short_name: shortName === existing.short_name ? undefined : shortName,
          image: cleared(image, existing.image),
          thumbnail: cleared(thumbnail, existing.thumbnail),
          hidden: hidden === existing.hidden ? undefined : hidden,
        });
        if (Object.keys(fields).length === 0) {
          onClose();
          return;
        }
        await api.patch(`/api/games/${encodeURIComponent(existing.short_name)}`, fields);
      } else {
        await api.post("/api/games", {
          name,
          short_name: shortName,
          hidden,
          image: image || null,
          thumbnail: thumbnail || null,
        });
      }
      toast.success(existing ? `${name} saved` : `${name} added`);
      onSaved();
    } catch (caught) {
      setError(errorText(caught));
      toast.failure("Could not save the game", caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      onClose={onClose}
      title={existing ? `Edit ${existing.name}` : "New game"}
      footer={
        <>
          <button type="button" className="button ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button type="submit" form="game-form" className="button" disabled={busy}>
            {busy ? "Saving…" : existing ? "Save" : "Add the game"}
          </button>
        </>
      }
    >
      <form id="game-form" onSubmit={submit}>
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}
        <div className="field-row">
          <Field label="Name" htmlFor="game-name">
            <input
              id="game-name"
              className="input"
              required
              maxLength={64}
              placeholder="Counter-Strike: Source"
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </Field>
          <Field
            label="Short name"
            htmlFor="game-short"
            hint={existing ? "Used in URLs and by the packs in games/." : "Used in URLs and by the packs in games/: css, tf2."}
          >
            <input
              id="game-short"
              className="input mono"
              required
              pattern="[A-Za-z0-9_]+"
              maxLength={16}
              value={shortName}
              onChange={(event) => setShortName(event.target.value)}
            />
          </Field>
        </div>
        <Field
          label="Artwork"
          htmlFor="game-image"
          hint="A path or a URL, shown wide behind the game's header. Upload one, or paste a path the daemon serves — it only stores the text."
        >
          <ImageInput
            id="game-image"
            aspect={3}
            maxLength={128}
            placeholder="/images/games/css.jpg"
            value={image}
            onChange={setImage}
            previewName={name}
          />
        </Field>
        <Field label="Logo" htmlFor="game-thumbnail" hint="The small square next to the game's name.">
          <ImageInput
            id="game-thumbnail"
            maxLength={128}
            placeholder="/images/games/css-logo.png"
            value={thumbnail}
            onChange={setThumbnail}
            previewName={name}
          />
        </Field>
        <SwitchRow
          label="Hidden"
          hint="Only visible to a role with hidden.view: the public pages never list it, nor its servers."
          checked={hidden}
          onChange={setHidden}
        />
      </form>
    </Modal>
  );
}

/** A pack file as `GET /api/packs` lists it: what the New server dialog offers to load (#489). */
interface PackChoice {
  pack: string;
  display_name: string | null;
  description: string | null;
  error?: string;
}

/** The pack of a game whose short name is not the pack's own: HLstats' codes, and the CS:S packs. */
const PACK_OF_GAME: Record<string, string> = {
  css: "css_default.json",
  cstrike: "css_default.json",
  cssze: "css_ze.json",
  ze: "css_ze.json",
  zr: "css_zombie.json",
  zombie: "css_zombie.json",
  tf: "tf2.json",
  l4dii: "l4d2.json",
  nucleardawn: "nd.json",
  neotokyo: "nts.json",
  cspromod: "csp.json",
  ddd: "dinodday.json",
  source: "source_default.json",
};

/** The pack a new server of this game most likely wants: its alias, `<game>.json`, `<game>_default.json`, or none. */
export function suggestPack(game: string, packs: { pack: string }[]): string {
  const short = game.toLowerCase();
  const names = new Set(packs.map((item) => item.pack));
  return [PACK_OF_GAME[short], `${short}.json`, `${short}_default.json`].find((name) => name && names.has(name)) ?? "";
}

/** "Dino D-Day — dinodday.json": the game a pack's comment starts with, else its file-derived name. */
function packLabel(item: PackChoice): string {
  const game = item.description?.match(/^(.{2,60}?):\s(?:the|games\/|what)\b/)?.[1];
  return `${game ?? item.display_name ?? item.pack} — ${item.pack}`;
}

/** The zip of a game's plugins (`plugins` in the creation response), from the release of the daemon that runs. */
interface PluginDownload {
  key: string;
  name: string;
  file: string;
  url: string;
  plugins: string[];
  pack: string;
  requires: string[];
}

interface PackResult {
  success: boolean;
  pack: string;
  counts: Record<string, number>;
  errors: string[];
}

export function ServerDialog({
  existing,
  games,
  defaultGame,
  playerStats = [],
  onClose,
  onSaved,
}: {
  existing: ServerSummary | null;
  games: { short_name: string; name: string }[];
  defaultGame?: string;
  /** The leaderboard stats of this server's players: what `main_player_stat` may be set to. */
  playerStats?: { stat_key: string; display_name: string }[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const [game, setGame] = useState(defaultGame ?? existing?.game_short_name ?? games[0]?.short_name ?? "");
  const [name, setName] = useState(existing?.name ?? "");
  // a fixed name, or the game server's own `hostname`, followed as it changes
  const [fromHostname, setFromHostname] = useState(existing?.name_from_hostname ?? false);
  const [shortName, setShortName] = useState(existing?.short_name ?? "");
  const shownName = (fromHostname ? existing?.hostname ?? existing?.name : name) || shortName;
  const [ip, setIp] = useState(existing?.ip ?? "127.0.0.1");
  const [port, setPort] = useState(String(existing?.port ?? 27015));
  const [mainStat, setMainStat] = useState(existing?.main_player_stat ?? "");
  const [image, setImage] = useState(existing?.image ?? "");
  const [thumbnail, setThumbnail] = useState(existing?.thumbnail ?? "");
  const [hidden, setHidden] = useState(existing?.hidden ?? false);
  const [disabled, setDisabled] = useState(existing?.disabled ?? false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [token, setToken] = useState<string | null>(null);
  const [packResult, setPackResult] = useState<PackResult | null>(null);
  const [download, setDownload] = useState<PluginDownload | null>(null);
  const toast = useToast();
  // a new server can get its game's pack at once (#489): the same as Load a pack on its page, one step earlier
  const { can } = useAuth();
  const offerPacks = !existing && can("definitions.manage");
  const packList = useApi<{ items: PackChoice[] }>(offerPacks ? "/api/packs" : null);
  const packChoices = (packList.data?.items ?? []).filter((item) => !item.error);
  // null until the user picks: the suggestion follows the game until then
  const [pickedPack, setPickedPack] = useState<string | null>(null);
  const pack = pickedPack ?? suggestPack(game, packChoices);
  const packInfo = packChoices.find((item) => item.pack === pack);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (existing) {
        const fields = withoutUndefined({
          name: fromHostname || name === existing.name ? undefined : name,
          name_from_hostname: fromHostname === (existing.name_from_hostname ?? false) ? undefined : fromHostname,
          short_name: shortName === existing.short_name ? undefined : shortName,
          ip: ip === existing.ip ? undefined : ip,
          port: Number(port) === existing.port ? undefined : Number(port),
          main_player_stat: cleared(mainStat, existing.main_player_stat),
          image: cleared(image, existing.image),
          thumbnail: cleared(thumbnail, existing.thumbnail),
          hidden: hidden === existing.hidden ? undefined : hidden,
          disabled: disabled === existing.disabled ? undefined : disabled,
        });
        if (Object.keys(fields).length === 0) {
          onClose();
          return;
        }
        await api.patch(`/api/servers/${encodeURIComponent(existing.short_name)}/settings`, fields);
        toast.success(`${shownName} saved`);
        onSaved();
      } else {
        const created = await api.post<{ token?: string; pack_result?: PackResult; plugins?: PluginDownload }>("/api/servers", {
          game,
          ...(fromHostname ? { name_from_hostname: true } : { name }),
          short_name: shortName,
          ip,
          port: Number(port),
          hidden,
          disabled,
          main_player_stat: mainStat || null,
          image: image || null,
          thumbnail: thumbnail || null,
          ...(offerPacks && pack ? { pack } : {}),
        });
        // the token is returned once and only its hash is stored: do not close over it
        setToken(created.token ?? null);
        setPackResult(created.pack_result ?? null);
        setDownload(created.plugins ?? null);
        toast.success(`${shownName} added`);
      }
    } catch (caught) {
      setError(errorText(caught));
      toast.failure("Could not save the server", caught);
    } finally {
      setBusy(false);
    }
  }

  if (token) {
    return (
      <Modal
        open
        onClose={onSaved}
        title={`${shownName} is ready`}
        footer={
          <button type="button" className="button" onClick={onSaved}>
            Done
          </button>
        }
      >
        <div className="notice warn">
          <strong>Its token, shown once:</strong>
          <div className="row" style={{ marginTop: "0.4rem" }}>
            <code style={{ overflowWrap: "anywhere" }}>{token}</code>
            <CopyButton value={token} />
          </div>
        </div>
        <p>
          Set it as <code>sm_pulsestats_token</code> on the game server. Only its SHA-256 is stored here, so this
          is the only time it can be read — generate a new one from the server's configuration page if it is lost.
        </p>
        {download && (
          <div className="notice" role="note">
            <strong>The game server&rsquo;s plugins:</strong>{" "}
            <a href={download.url} target="_blank" rel="noreferrer">
              {download.file}
            </a>{" "}
            — {download.plugins.map((plugin) => `${plugin}.smx`).join(", ")}, already in{" "}
            <code>addons/sourcemod/plugins/</code>: unzip it into the game server&rsquo;s folder. It also needs the
            socket extension{download.requires.length ? `, ${download.requires.join(", ")}` : ""}.
          </div>
        )}
        {packResult ? (
          <div className={`notice ${packResult.success ? "success" : "warn"}`} role="status">
            <strong>
              {packResult.success
                ? `${packResult.pack} is loaded`
                : `${packResult.pack} was loaded with ${packResult.errors.length} problem(s)`}
            </strong>
            {": "}
            {Object.entries(packResult.counts)
              .filter(([, count]) => count)
              .map(([key, count]) => `${count} ${key.replace(/_/g, " ")}`)
              .join(", ") || "nothing to register"}
            {packResult.errors.length > 0 && (
              <ul className="pack-errors">
                {packResult.errors.map((line) => (
                  <li key={line}>
                    <code>{line}</code>
                  </li>
                ))}
              </ul>
            )}
          </div>
        ) : null}
        <p className="muted">
          If the game server is not on this machine, add its address to <code>PulseStats.WhitelistedIPs</code>.{" "}
          {packResult
            ? "Load another pack, or the same one again, from the server's page whenever you want."
            : "The new server starts with only the built-in entity types: load your game's pack from its page (Load a pack)."}
        </p>
      </Modal>
    );
  }

  return (
    <Modal
      open
      onClose={onClose}
      title={existing ? `Edit ${existing.name}` : "New server"}
      footer={
        <>
          <button type="button" className="button ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button type="submit" form="server-form" className="button" disabled={busy}>
            {busy ? "Saving…" : existing ? "Save" : "Add the server"}
          </button>
        </>
      }
    >
      <form id="server-form" onSubmit={submit}>
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}
        {!existing && (
          <Field label="Game" htmlFor="server-game">
            <select
              id="server-game"
              className="input"
              required
              value={game}
              onChange={(event) => setGame(event.target.value)}
            >
              {games.map((candidate) => (
                <option key={candidate.short_name} value={candidate.short_name}>
                  {candidate.name}
                </option>
              ))}
            </select>
          </Field>
        )}
        {offerPacks && packChoices.length > 0 && (
          <Field
            label="Game pack"
            htmlFor="server-pack"
            hint={
              packInfo?.description ??
              "Loaded into the server as soon as it is created: its teams, weapons, actions, stats and awards. You can load one later from the server's page too."
            }
          >
            <select
              id="server-pack"
              className="input"
              value={pack}
              onChange={(event) => setPickedPack(event.target.value)}
            >
              <option value="">None for now (load one later from the server's page)</option>
              {packChoices.map((item) => (
                <option key={item.pack} value={item.pack}>
                  {packLabel(item)}
                </option>
              ))}
            </select>
          </Field>
        )}
        <Field
          label="Its name is"
          htmlFor="server-name-source"
          hint={
            fromHostname
              ? "It changes here a few seconds after it changes on the game server. Needs this version's core plugin there."
              : "The same name on the website whatever the game server calls itself."
          }
        >
          <select
            id="server-name-source"
            className="input"
            value={fromHostname ? "hostname" : "fixed"}
            onChange={(event) => setFromHostname(event.target.value === "hostname")}
          >
            <option value="fixed">A fixed name, typed here</option>
            <option value="hostname">The game server's hostname</option>
          </select>
        </Field>
        <div className="field-row">
          {fromHostname ? (
            <Field label="Name" htmlFor="server-name">
              <input
                id="server-name"
                className="input"
                readOnly
                value={existing?.hostname ?? `${existing?.name ?? (shortName || "The short name")}, until the server connects`}
              />
            </Field>
          ) : (
            <Field label="Name" htmlFor="server-name">
              <input
                id="server-name"
                className="input"
                required
                maxLength={128}
                placeholder="Zombie Escape #1"
                value={name}
                onChange={(event) => setName(event.target.value)}
              />
            </Field>
          )}
          <Field label="Short name" htmlFor="server-short" hint="Used in URLs and by the plugin: css1.">
            <input
              id="server-short"
              className="input mono"
              required
              pattern="[A-Za-z0-9_]+"
              maxLength={32}
              value={shortName}
              onChange={(event) => setShortName(event.target.value)}
            />
          </Field>
        </div>
        <div className="field-row">
          <Field label="Address" htmlFor="server-ip" hint="Where the game server runs. It identifies the server with its port.">
            <input
              id="server-ip"
              className="input mono"
              required
              maxLength={45}
              value={ip}
              onChange={(event) => setIp(event.target.value)}
            />
          </Field>
          <Field label="Port" htmlFor="server-port">
            <input
              id="server-port"
              className="input mono"
              required
              type="number"
              min={1}
              max={65535}
              value={port}
              onChange={(event) => setPort(event.target.value)}
            />
          </Field>
        </div>
        {existing && playerStats.length > 0 && (
          <Field
            label="Rank players by"
            htmlFor="server-main-stat"
            hint="The default leaderboard, and what !top shows in game. Only a ranked, stored stat can be chosen."
          >
            <SearchPicker
              id="server-main-stat"
              value={mainStat}
              onChange={setMainStat}
              emptyLabel="The type's own main stat"
              options={statOptions(playerStats)}
            />
          </Field>
        )}
        <Field
          label="Banner"
          htmlFor="server-image"
          hint="A path or a URL, shown across the top of the server's pages."
        >
          <ImageInput
            id="server-image"
            aspect={3}
            maxLength={128}
            placeholder="/images/servers/css1.jpg"
            value={image}
            onChange={setImage}
            previewName={name}
          />
        </Field>
        <Field label="Icon" htmlFor="server-thumbnail" hint="The small square in the sidebar and in lists.">
          <ImageInput
            id="server-thumbnail"
            maxLength={128}
            placeholder="/images/servers/css1-icon.png"
            value={thumbnail}
            onChange={setThumbnail}
            previewName={name}
          />
        </Field>
        <div className="stack tight">
          <SwitchRow
            label="Hidden"
            hint="Only visible to a role with hidden.view. It keeps counting; the public pages just do not list it."
            checked={hidden}
            onChange={setHidden}
          />
          <SwitchRow
            label="Disabled"
            hint="It stops counting: events are accepted and dropped. This is what to use instead of deleting a server whose history you want to keep."
            checked={disabled}
            onChange={setDisabled}
          />
        </div>
      </form>
    </Modal>
  );
}
