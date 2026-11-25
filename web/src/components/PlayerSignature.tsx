/**
 * The share card on a player's profile: their stats as one picture, and the snippets to paste it (#238).
 *
 * The picture itself is an SVG the API draws (`.../players/{target}/signature.svg`), so this component builds
 * no card of its own - it shows the real endpoint in an `<img>`, which is exactly how it will look wherever it
 * ends up. A hand-drawn preview that merely resembles the output is the kind of thing that stays accurate for
 * one release.
 *
 * Why snippets and not a download button: the point of the endpoint is that it is **live**. A pasted `<img>`
 * re-renders with whatever the player's stats are the next time somebody loads the thread; a downloaded file is
 * their stats on the day they downloaded it, and it is wrong forever after. So the three things offered are the
 * three ways the places people actually paste into accept a live image - HTML, BBCode for forums, Markdown -
 * each wrapped in a link back to the profile, because a signature nobody can click is a dead end.
 */
import { useState } from "react";

import { Card, CopyValue, Field, Tabs } from "./ui";

const THEMES = [
  { value: "dark" as const, label: "Dark" },
  { value: "light" as const, label: "Light" },
];

export type SignatureTheme = (typeof THEMES)[number]["value"];

/**
 * An absolute URL for a panel path.
 *
 * Absolute on purpose: a relative `/api/...` is meaningless in a forum post on another domain, and the one
 * value somebody must be able to copy and have work is the one that names this host. `VITE_API_BASE` is
 * honoured for the deployments where the API is not on the panel's origin.
 */
function absolute(path: string): string {
  const base = (import.meta.env.VITE_API_BASE ?? "").replace(/\/$/, "");
  if (/^https?:\/\//i.test(base)) return `${base}${path}`;
  if (typeof window === "undefined") return `${base}${path}`;
  return `${window.location.origin}${base}${path}`;
}

export default function PlayerSignature({
  serverRef,
  targetName,
  name,
}: {
  serverRef: string;
  targetName: string;
  /** Their display name, for the alt text — a signature that fails to load should still say whose it is. */
  name: string;
}) {
  const [theme, setTheme] = useState<SignatureTheme>("dark");

  const image = absolute(
    `/api/servers/${encodeURIComponent(serverRef)}/players/${encodeURIComponent(targetName)}/signature.svg` +
      `?theme=${theme}`,
  );
  const profile = absolute(`/servers/${encodeURIComponent(serverRef)}/players/${encodeURIComponent(targetName)}`);
  const alt = `${name} on ${serverRef}`;
  // The alt text carries a player's own name, and they typed it in-game. A `"` in it would close the attribute
  // of the HTML snippet and a `[` would break the Markdown one, so each syntax gets the name it can swallow.
  // This is about handing over a snippet that is not already broken, not about safety: it never runs here.
  const altHtml = alt.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const altMarkdown = alt.replace(/([[\]\\])/g, "\\$1");

  const snippets: { label: string; hint: string; value: string }[] = [
    {
      label: "HTML",
      hint: "A web page, or anywhere that takes HTML.",
      value: `<a href="${profile}"><img src="${image}" alt="${altHtml}" width="480" height="150"></a>`,
    },
    {
      label: "BBCode",
      hint: "Most forum signatures.",
      value: `[url=${profile}][img]${image}[/img][/url]`,
    },
    {
      label: "Markdown",
      hint: "A README, a wiki, Discord's embeds.",
      value: `[![${altMarkdown}](${image})](${profile})`,
    },
    {
      label: "The image on its own",
      hint: "For somewhere that wants only a URL.",
      value: image,
    },
  ];

  return (
    <Card
      title="Share these stats"
      action={<Tabs value={theme} onChange={setTheme} options={THEMES} label="Which palette to draw it in" asSwitch />}
    >
      <p className="muted" style={{ marginTop: 0 }}>
        One picture of this profile, drawn by the server every time it is loaded — so it keeps up with the stats instead
        of being a snapshot of today. Pick the palette that suits wherever it is going.
      </p>
      {/* the real endpoint, not a mock-up of it: what is on screen here is what will be on screen there */}
      <div className="signature-preview">
        <img src={image} alt={alt} width={480} height={150} loading="lazy" />
      </div>
      <div className="profile-identity">
        {snippets.map((snippet) => (
          <Field key={snippet.label} label={snippet.label} hint={snippet.hint}>
            <CopyValue value={snippet.value} label={`the ${snippet.label} snippet`} />
          </Field>
        ))}
      </div>
    </Card>
  );
}
