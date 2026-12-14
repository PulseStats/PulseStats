# Look and feel

Everything here is on the **Website** page (permission `settings.view` to open, `settings.manage` to save). Unlike
the other settings, these take effect **immediately**, with no restart.

| Setting | |
|---|---|
| **Title** | The site's name, in the sidebar and the browser tab. |
| **Tagline** | A line under the title on the dashboard. |
| **Logo** | The picture beside the title (a path or a URL). Empty: the PulseStats logo. |
| **Icon** | The browser tab's icon (`.png`, `.ico` or `.svg`). |
| **Theme** | What a visitor gets before choosing one: one of the [themes](#themes) below (`armory` unless you pick another), `system` (Dark or Light, as their device prefers), or a theme you imported. |
| **Force the theme** | Everyone gets the theme above and the visitors' theme picker is hidden. |
| **Accent** | A colour (`#4c8dff`) for links, buttons and charts. |
| **Message** | A notice on the dashboard (an announcement, a maintenance window), in the tone *info*, *warn* or *danger*. |
| **Dashboard and server pages** | Every section of the dashboard and of a server's page, in order. Drag a section (or use its arrows) to move it, and set each to **Shown**, **Folded** (only its title shows, and a visitor opens it with a click) or **Hidden**. **Newcomers first** (the default) opens a server's page on what is happening right now and how to join, then who is playing, its best, its periods and its badges, with the graphs and the all-time numbers folded behind their titles; the dashboard leads with who is online and the servers to join, the last day and the graphs folded. **Original** is the pages as they were before; **Numbers at the bottom** keeps every figure and gathers the all-time numbers last; **Compact** leads with who is playing and how to join, and folds the numbers. Start from any of them and change anything. Hiding *Games* or *Graphs per server* also turns off the older Show games / Show charts settings. |
| **Games page: fold each game's servers** | Off by default (every game lists its servers). On, each game has a **Show servers** button instead; a single game, or one a search matched, starts open. |
| **Players' Activity bar** | The Activity bar of the players page and of every profile: full while they play and for **Full for … days** after they were last here (2), then **… % a day** less (5: a week away is 75%, three weeks empty, 0 never empties it); its tooltip counts the days they played of **the last … days** (14). `Website.ActivityGraceDays`, `Website.ActivityDecayPerDay`, `Website.ActivityDays`. A bar chosen for the Activity column (**Ranking table → Bar**, [How stats are presented](../guides/stat-presentation.md)) replaces it. |

**Picking a stat or an info.** Everywhere the panel asks for one - a ranking's stat, a type's main stat, a column or a
tile to add, the stats a schedule resets, a rule's **Insert…** - it opens a search: type part of the name *or* of the
key (`kil` finds *Kills* `kills`, `kills p90` finds *P90 kills*), then ↑ / ↓ and Enter, or click.

## Themes

PulseStats ships **eight themes**, six dark and two light. A new site is in **Pulse** until you choose another
default above. A visitor can pick their own with the theme picker, unless you force the theme. The picker is at the
foot of the sidebar, or in the account menu at the top right in Horizon. Their choice is kept in their browser.

The picker opens as a panel over the page with a small preview of each theme, and the new theme spreads over the
old one from the preview you clicked. Both the picker and the Website page list the themes in three groups, so nobody mistakes a new layout for a new
colour: **PulseStats** (Pulse and Aurora, its own look), **Colours** (Dark, Light, Nebula, Sandstone: the usual layout in another palette), **Armory style** (restyles
every panel) and **Horizon layout** (moves the menu to a header across the top). An imported theme is listed in its
base's group.

| Theme | |
|---|---|
| **Pulse** (the default) | Dark. PulseStats' own look: deep navy, every panel lit along its top edge from the logo's indigo into the accent (a soft violet, `#9085e9`), the logo's cyan as a second light, a glowing bar on the page you are on, number tiles with an icon each (players, bots, sessions...), and the logo's pulse drawn under a page's title. **Accent** above recolours every glow of it. |
| **Aurora** | Dark. Pulse lit up: the page itself is an aurora (violet, magenta, cyan) with the panels as dark glass over it, headings set large in Inter, and first place on every podium ringed by a slowly turning band of the aurora, the places rising into it as the page opens. Not the default: pick it as the site's theme above, or let visitors pick it. |
| **Armory** | Dark. Gunmetal and brass, panels cut square with a brass edge on the cut, condensed headings and numbers. |
| **Horizon** | Dark, and laid out as a different site. There is no sidebar: a header across the top holds the main pages, a **Servers** and an **Administration** menu, and the account menu. The pages of the server being looked at are a row of tabs under it, with their clans, countries and entity types in small drop-downs. Open panels, big type. |
| **Dark** | Blue on near-black, the original. |
| **Nebula** | Dark. Deep violet with a cyan edge and a soft glow. |
| **Light** | Blue on white, for bright rooms. |
| **Sandstone** | Light. Warm paper, terracotta links, serif headings. |

`system` is not a ninth theme. It gives each visitor Dark or Light, whichever their device prefers.

**The sidebar.** In every theme with a sidebar, the **Icons only** button at its foot folds it into a narrow rail
of icons. Each entry's name shows beside it on hover, and the same button opens the names again. The choice is
kept per browser, and the sidebar has its names by default. On a phone every theme, Horizon included, has the menu
button and a drawer instead.

!!! note "Upgrading from before Armory was the default"
    A site keeps the theme it already had: `system`, unless you had picked another. Armory is only the default of
    a new installation. To switch, choose **Armory** as the theme on the Website page.

## Your own theme

On the Website page you can **import a `.css` theme**, or start from the starter file (every colour variable with
the values of the theme it is based on). Edit it with a live check and a preview, try it on the page, then save:
it joins the theme picker.

An imported theme is based on one of the built-in ones, and whatever it does not set comes from that base, layout
included. A theme based on **Horizon** has Horizon's header instead of a sidebar, and one based on **Armory** has
its cut panels. If you delete the imported theme that was your default, the site goes back to Armory.

## Pictures

A game, a server, an entity type and any entity (a map, a weapon, a player...) can have a picture. Set it on its
page. A picture is a URL, or a path under the images folder the daemon serves at `/api/images/`:

- the repository ships country flags and hit groups (`/api/images/flags/h32/fr.png`...), and for every game a pack
  exists for, the HLstatsX:CE weapon icons, map screenshots and class pictures under `/api/images/games/<game>/`
  (`/api/images/games/tf2/weapons/rocketlauncher.png`). Each pack's weapon and map types already point at their
  game's folder, so weapons and maps get their pictures without setting one by hand (run **Load a pack** again on a
  server set up before 1.3.0);
- pictures you **upload** on the website go into `/api/images/uploads/` (with Docker: the `pulsestats_uploads`
  volume). A picture may be at most 2 MB.

## Steam avatars and country flags

See the FAQ: [Steam avatars](../help/faq.md#how-do-i-show-the-players-steam-avatars) and
[country flags](../help/faq.md#how-do-i-show-the-players-country-and-flag).
