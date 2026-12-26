/**
 * The icons, as inline SVG.
 *
 * No icon font and no icon package: there are twenty of them, they are three hundred bytes each, and an inline
 * `<svg>` inherits `currentColor` and the font size of whatever it sits in — which is what makes the sidebar's
 * glyphs follow the active state and the buttons' follow their label.
 *
 * All of them are 24x24 line icons with the same stroke, so they sit on the same optical weight. They are
 * decorative: every one is `aria-hidden`, and whatever they sit in carries the text or the label.
 */
import type { SVGProps } from "react";

type IconProps = SVGProps<SVGSVGElement>;

function Icon({ children, ...props }: IconProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      // An SVG with no intrinsic size falls back to 300x150 scaled by its viewBox, and the only reason that was
      // never obvious is that `.button svg`, `.nav-item svg` and friends size it. An icon dropped into plain
      // text — the pencil in front of "Type a new value to correct one" on an entity's Stats card — had no such
      // rule and rendered at about 150px tall, which is the "pencil logo bug". 1em is both a sane default and
      // the right one: an inline icon should be the size of the words around it. CSS still wins where a rule
      // exists, so nothing that looked right before changes.
      width="1em"
      height="1em"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      {...props}
    >
      {children}
    </svg>
  );
}

export function IconDashboard(props: IconProps) {
  return (
    <Icon {...props}>
      <rect x="3" y="3" width="7" height="9" rx="1.5" />
      <rect x="14" y="3" width="7" height="5" rx="1.5" />
      <rect x="14" y="10" width="7" height="11" rx="1.5" />
      <rect x="3" y="14" width="7" height="7" rx="1.5" />
    </Icon>
  );
}

export function IconGames(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M6 11h4M8 9v4M15.5 10.5h.01M18 13h.01" />
      <path d="M17.5 6h-11A4.5 4.5 0 0 0 2 10.5v3A4.5 4.5 0 0 0 6.5 18h11a4.5 4.5 0 0 0 4.5-4.5v-3A4.5 4.5 0 0 0 17.5 6Z" />
    </Icon>
  );
}

export function IconServer(props: IconProps) {
  return (
    <Icon {...props}>
      <rect x="3" y="4" width="18" height="7" rx="2" />
      <rect x="3" y="13" width="18" height="7" rx="2" />
      <path d="M7 7.5h.01M7 16.5h.01" />
    </Icon>
  );
}

export function IconPlayers(props: IconProps) {
  return (
    <Icon {...props}>
      <circle cx="9" cy="8" r="3.2" />
      <path d="M2.5 20a6.5 6.5 0 0 1 13 0" />
      <path d="M16.5 5.5a3 3 0 0 1 0 5.8M18 19.5a6 6 0 0 0-2-4.4" />
    </Icon>
  );
}

export function IconTypes(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M12 2.5 21 7l-9 4.5L3 7l9-4.5Z" />
      <path d="m3 12 9 4.5 9-4.5M3 17l9 4.5 9-4.5" />
    </Icon>
  );
}

export function IconPeriods(props: IconProps) {
  return (
    <Icon {...props}>
      <rect x="3" y="5" width="18" height="16" rx="2" />
      <path d="M3 10h18M8 3v4M16 3v4" />
    </Icon>
  );
}

export function IconAwards(props: IconProps) {
  return (
    <Icon {...props}>
      <circle cx="12" cy="9" r="5.5" />
      <path d="m8.5 13.8-1 7.2 4.5-2.6 4.5 2.6-1-7.2" />
    </Icon>
  );
}

export function IconEvents(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M3 12h4l2.5-6 4 13L16 12h5" />
    </Icon>
  );
}

export function IconSchedules(props: IconProps) {
  return (
    <Icon {...props}>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7.5V12l3.2 2" />
    </Icon>
  );
}

/** An hourglass: a clock says "what time is it", an hourglass says "how long is left". */
export function IconCountdown(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M7 3h10M7 21h10" />
      <path d="M8 3v3.2c0 1.1.5 2.1 1.4 2.8L12 11l2.6-2a3.5 3.5 0 0 0 1.4-2.8V3" />
      <path d="M8 21v-3.2c0-1.1.5-2.1 1.4-2.8L12 13l2.6 2a3.5 3.5 0 0 1 1.4 2.8V21" />
    </Icon>
  );
}

export function IconSettings(props: IconProps) {
  return (
    <Icon {...props}>
      <circle cx="12" cy="12" r="3" />
      <path d="M12 2.5v2.2M12 19.3v2.2M4.2 7.2l1.9 1.1M17.9 15.7l1.9 1.1M4.2 16.8l1.9-1.1M17.9 8.3l1.9-1.1" />
    </Icon>
  );
}

export function IconUsers(props: IconProps) {
  return (
    <Icon {...props}>
      <circle cx="12" cy="8" r="3.5" />
      <path d="M5 20a7 7 0 0 1 14 0" />
    </Icon>
  );
}

export function IconRoles(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M12 2.8 20 6v5.5c0 4.4-3.2 8.2-8 9.7-4.8-1.5-8-5.3-8-9.7V6l8-3.2Z" />
      <path d="m9 12 2.2 2.2L15.5 10" />
    </Icon>
  );
}

export function IconAudit(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M6 2.5h8l5 5v14a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1v-18a1 1 0 0 1 1-1Z" />
      <path d="M14 2.5v5h5M8.5 13h7M8.5 17h5" />
    </Icon>
  );
}

export function IconConfig(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M4 7h10M18 7h2M4 17h4M12 17h8" />
      <circle cx="16" cy="7" r="2.2" />
      <circle cx="10" cy="17" r="2.2" />
    </Icon>
  );
}

export function IconSearch(props: IconProps) {
  return (
    <Icon {...props}>
      <circle cx="10.5" cy="10.5" r="6.5" />
      <path d="m15.5 15.5 4.5 4.5" />
    </Icon>
  );
}

export function IconFilter(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M3.5 5.5h17l-6.5 7.5v6l-4 2v-8L3.5 5.5Z" />
    </Icon>
  );
}

export function IconPlus(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M12 5v14M5 12h14" />
    </Icon>
  );
}

export function IconTrash(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M4 7h16M9.5 7V4.5h5V7M6.5 7l1 13h9l1-13M10.5 11v6M13.5 11v6" />
    </Icon>
  );
}

export function IconEdit(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M4 20h4L19.5 8.5a2.1 2.1 0 0 0-3-3L5 17v3Z" />
      <path d="m14.5 6.5 3 3" />
    </Icon>
  );
}

export function IconRefresh(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M20 12a8 8 0 1 1-2.6-5.9" />
      <path d="M20 4v4.5h-4.5" />
    </Icon>
  );
}

export function IconMenu(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M4 7h16M4 12h16M4 17h16" />
    </Icon>
  );
}

export function IconClose(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="m6 6 12 12M18 6 6 18" />
    </Icon>
  );
}

/** A panel with its left column: the sidebar, folded to icons or open with its names. */
export function IconSidebar(props: IconProps) {
  return (
    <Icon {...props}>
      <rect x="3" y="4" width="18" height="16" rx="2" />
      <path d="M9 4v16" />
    </Icon>
  );
}

/** An arrow going in at a door: signing in. */
export function IconSignIn(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M14 4h4a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-4M10 16l4-4-4-4M14 12H4" />
    </Icon>
  );
}

export function IconChevronDown(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="m6 9.5 6 6 6-6" />
    </Icon>
  );
}

export function IconCode(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="m8.5 7.5-5 4.5 5 4.5M15.5 7.5l5 4.5-5 4.5M13.5 4.5l-3 15" />
    </Icon>
  );
}

export function IconCopy(props: IconProps) {
  return (
    <Icon {...props}>
      <rect x="9" y="9" width="11" height="11" rx="2" />
      <path d="M15 6.5V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v9a1 1 0 0 0 1 1h1.5" />
    </Icon>
  );
}

export function IconCheck(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="m5 13 4.5 4.5L19 7" />
    </Icon>
  );
}

export function IconImage(props: IconProps) {
  return (
    <Icon {...props}>
      <rect x="3" y="4.5" width="18" height="15" rx="2" />
      <circle cx="8.5" cy="10" r="1.8" />
      <path d="m3.5 17.5 5-4.5 4 3.5 3-2.5 5 4" />
    </Icon>
  );
}

export function IconTheme(props: IconProps) {
  return (
    <Icon {...props}>
      <circle cx="12" cy="12" r="8" />
      <path d="M12 4a8 8 0 0 0 0 16Z" fill="currentColor" stroke="none" />
    </Icon>
  );
}

export function IconSignOut(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M14.5 4.5H6a1.5 1.5 0 0 0-1.5 1.5v12A1.5 1.5 0 0 0 6 19.5h8.5" />
      <path d="M17 8.5l3.5 3.5L17 15.5M20 12h-9" />
    </Icon>
  );
}

export function IconWebsite(props: IconProps) {
  return (
    <Icon {...props}>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M3.5 12h17M12 3.5c2.2 2.4 3.3 5.3 3.3 8.5S14.2 18.1 12 20.5c-2.2-2.4-3.3-5.3-3.3-8.5S9.8 5.9 12 3.5Z" />
    </Icon>
  );
}

/**
 * The GitHub mark — the one icon here that is not a line drawing.
 *
 * It is a wordmark, so it is reproduced as the filled glyph it is rather than redrawn in this file's 1.8pt
 * stroke: a traced outline of the Octocat reads as a mistake, not as a house style. It still inherits
 * `currentColor` and the font size of whatever it sits in, like every other icon.
 */
export function IconGithub(props: IconProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      width="1em"
      height="1em"
      fill="currentColor"
      stroke="none"
      aria-hidden="true"
      focusable="false"
      {...props}
    >
      <path d="M12 1.5a10.5 10.5 0 0 0-3.32 20.46c.52.1.71-.22.71-.44v-1.68c-2.9.63-3.52-1.23-3.52-1.23-.47-1.21-1.16-1.53-1.16-1.53-.95-.65.07-.64.07-.64 1.05.08 1.6 1.08 1.6 1.08.93 1.6 2.44 1.14 3.03.87.1-.68.37-1.15.66-1.41-2.31-.26-4.75-1.16-4.75-5.16 0-1.14.41-2.07 1.08-2.8-.11-.26-.47-1.32.1-2.75 0 0 .87-.28 2.86 1.07a9.96 9.96 0 0 1 5.21 0c1.99-1.35 2.86-1.07 2.86-1.07.57 1.43.21 2.49.1 2.75.67.73 1.08 1.66 1.08 2.8 0 4.01-2.44 4.89-4.76 5.15.38.33.72.97.72 1.95v2.89c0 .22.19.55.72.44A10.5 10.5 0 0 0 12 1.5Z" />
    </svg>
  );
}

/** A megaphone: where a server announces its closed periods (webhooks). */
export function IconAnnounce(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M4 10v4a1 1 0 0 0 1 1h2l6 4V5L7 9H5a1 1 0 0 0-1 1Z" />
      <path d="M17 9a4 4 0 0 1 0 6M19.5 6.5a7.5 7.5 0 0 1 0 11" />
    </Icon>
  );
}

/** A plug: the "Connect" action that hands a `steam://connect/` link to the game client. */
export function IconConnect(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M9 3v5M15 3v5" />
      <path d="M6.5 8h11v3a5.5 5.5 0 0 1-11 0V8Z" />
      <path d="M12 16.5V21" />
    </Icon>
  );
}

/* ---- the number tiles' icons (Stat's `icon`): what each count is of ---------------------------------- */

export function IconPlayerOnline(props: IconProps) {
  return (
    <Icon {...props}>
      <circle cx="10" cy="8" r="3.5" />
      <path d="M3.5 20a6.5 6.5 0 0 1 11.6-4" />
      <circle cx="18" cy="17" r="2.6" fill="currentColor" stroke="none" />
    </Icon>
  );
}

export function IconBot(props: IconProps) {
  return (
    <Icon {...props}>
      <rect x="4" y="8" width="16" height="11" rx="3" />
      <path d="M12 4v4M9 13h.01M15 13h.01M9.5 16.5h5M2 12.5v2M22 12.5v2" />
      <circle cx="12" cy="3.5" r="1" fill="currentColor" stroke="none" />
    </Icon>
  );
}

export function IconSessions(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M4 20V14M9.3 20V10M14.6 20V12.5M20 20V6" />
    </Icon>
  );
}

export function IconLog(props: IconProps) {
  return (
    <Icon {...props}>
      <rect x="4" y="4" width="16" height="17" rx="2.5" />
      <path d="M8 2.5v3M16 2.5v3M8 11h8M8 15h5" />
    </Icon>
  );
}

export function IconPlayerNew(props: IconProps) {
  return (
    <Icon {...props}>
      <circle cx="10" cy="8" r="3.5" />
      <path d="M3.5 20a6.5 6.5 0 0 1 11.2-4.5M18.5 14v6M15.5 17h6" />
    </Icon>
  );
}

export function IconPause(props: IconProps) {
  return (
    <Icon {...props}>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M10 9v6M14 9v6" />
    </Icon>
  );
}

export function IconClock(props: IconProps) {
  return (
    <Icon {...props}>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 7.5V12l3 2" />
    </Icon>
  );
}

export function IconDatabase(props: IconProps) {
  return (
    <Icon {...props}>
      <ellipse cx="12" cy="5.5" rx="7.5" ry="2.8" />
      <path d="M4.5 5.5v13c0 1.5 3.4 2.8 7.5 2.8s7.5-1.3 7.5-2.8v-13M4.5 12c0 1.5 3.4 2.8 7.5 2.8s7.5-1.3 7.5-2.8" />
    </Icon>
  );
}

export function IconBell(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M6 9.5a6 6 0 0 1 12 0c0 5 2 6.5 2 6.5H4s2-1.5 2-6.5Z" />
      <path d="M10 19.5a2.2 2.2 0 0 0 4 0" />
    </Icon>
  );
}

export function IconBellOff(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M8.2 4.9A6 6 0 0 1 18 9.5c0 2.2.4 3.7.9 4.7M6.2 8a6 6 0 0 0-.2 1.5c0 5-2 6.5-2 6.5h12" />
      <path d="M10 19.5a2.2 2.2 0 0 0 4 0M4 4l16 16" />
    </Icon>
  );
}

export function IconPulse(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M2.5 12.5h4l2-5 3.5 10 2.5-7 1.5 2h5.5" />
    </Icon>
  );
}

export function IconEye(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M2 12s3.6-6.5 10-6.5S22 12 22 12s-3.6 6.5-10 6.5S2 12 2 12Z" />
      <circle cx="12" cy="12" r="2.8" />
    </Icon>
  );
}

export function IconTrophy(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M8 4h8v5a4 4 0 0 1-8 0V4ZM8 6H4.5a3 3 0 0 0 3.5 4M16 6h3.5a3 3 0 0 1-3.5 4M12 13v4M8.5 20.5h7M10 17h4l.5 3.5h-5Z" />
    </Icon>
  );
}

export function IconLadder(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M5 19 9 15l3 2.5 7-9" />
      <path d="M15 8.5h4v4" />
      <path d="M4 4v16h16" />
    </Icon>
  );
}

/** An "i" in a circle: something worth knowing. */
export function IconInfo(props: IconProps) {
  return (
    <Icon {...props}>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 11v5.5" />
      <path d="M12 7.6v.2" />
    </Icon>
  );
}

/** An exclamation mark in a circle: something went wrong. */
export function IconAlert(props: IconProps) {
  return (
    <Icon {...props}>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7.5v5.5" />
      <path d="M12 16.2v.2" />
    </Icon>
  );
}

/** An eye with a line through it: hide what is shown. */
export function IconEyeOff(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M3 3l18 18" />
      <path d="M10.6 6.1A9.8 9.8 0 0 1 12 6c5 0 8.5 4.2 9.5 6-.4.8-1.3 2.1-2.6 3.3M6.4 7.4C4.6 8.6 3.2 10.4 2.5 12c1 1.8 4.5 6 9.5 6 1.6 0 3-.4 4.3-1.1" />
      <path d="M9.9 9.9a3 3 0 0 0 4.2 4.2" />
    </Icon>
  );
}

/** A crown: first place, on a gold medal. */
export function IconCrown(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M3.5 8.5 7.5 12l4.5-6.5L16.5 12l4-3.5-1.8 9.5H5.3Z" />
      <path d="M5.5 20.5h13" />
    </Icon>
  );
}

/** A formula: an italic f with its bar. */
export function IconFormula(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M8 20c2 0 2.6-1.8 3.2-5l1.6-8.4C13.4 3.8 14.2 3 16 3" />
      <path d="M7.5 9.5h8" />
      <path d="M15 14l5 5M20 14l-5 5" />
    </Icon>
  );
}

/** A kill: a crosshair. */
export function IconKill(props: IconProps) {
  return (
    <Icon {...props}>
      <circle cx="12" cy="12" r="6.5" />
      <path d="M12 2.5v5M12 16.5v5M2.5 12h5M16.5 12h5" />
    </Icon>
  );
}

/** An infection: a cell with its spikes. */
export function IconInfection(props: IconProps) {
  return (
    <Icon {...props}>
      <circle cx="12" cy="12" r="5" />
      <path d="M12 3v4M12 17v4M3 12h4M17 12h4M5.6 5.6l2.9 2.9M15.5 15.5l2.9 2.9M18.4 5.6l-2.9 2.9M8.5 15.5l-2.9 2.9" />
    </Icon>
  );
}

/** A boss: a skull. */
export function IconBoss(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M5 12a7 7 0 1 1 14 0c0 2.4-1.2 4-3 5v3H8v-3c-1.8-1-3-2.6-3-5Z" />
      <path d="M9 11.5h.01M15 11.5h.01M11 20v-2.5M13 20v-2.5" />
    </Icon>
  );
}

/** A map: a folded one. */
export function IconMap(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="m3 6 6-2.5 6 2.5 6-2.5V18l-6 2.5L9 18l-6 2.5V6ZM9 3.5V18M15 6v14.5" />
    </Icon>
  );
}

/** A round, an objective: a flag. */
export function IconFlag(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M5 21.5V3.5M5 4.5h13l-2.5 4 2.5 4H5" />
    </Icon>
  );
}
