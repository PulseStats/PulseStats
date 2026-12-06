# Look and feel

Everything here is on the **Website** page (permission `settings.view` to open, `settings.manage` to save). Unlike
the other settings, these take effect **immediately**, with no restart.

| Setting | |
|---|---|
| **Title** | The site's name, in the sidebar and the browser tab. |
| **Tagline** | A line under the title on the dashboard. |
| **Logo** | The picture beside the title (a path or a URL). Empty: the PulseStats logo. |
| **Icon** | The browser tab's icon (`.png`, `.ico` or `.svg`). |
| **Theme** | What a visitor gets before choosing one, `armory` unless you pick another: `system` (dark or light like their device), `dark`, `light`, `nebula`, `sandstone`, `armory`, `horizon`, or an imported theme. Horizon is a different site altogether: the navigation is a header across the top with the server's pages as tabs, the panels are open and the type is big. Armory is the one with a layout of its own: panels cut square, condensed numbers. In every theme a visitor can fold the sidebar into a rail of icons with the button at its foot (remembered in their browser). |
| **Force the theme** | Everyone gets the theme above and the visitors' theme picker is hidden. |
| **Accent** | A colour (`#4c8dff`) for links, buttons and charts. |
| **Message** | A notice on the dashboard (an announcement, a maintenance window), in the tone *info*, *warn* or *danger*. |
| **Show games / Show charts** | Whether the dashboard has its games section and its per-server charts. |

## Your own theme

On the Website page you can **import a `.css` theme**, or start from the starter file (every colour variable with
the values of the theme it is based on). Edit it with a live check and a preview, try it on the page, then save:
it joins the theme picker.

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
