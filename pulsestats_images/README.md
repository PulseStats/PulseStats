# PulseStats images

Everything the website needs for weapons, maps, classes, hit groups and country flags. File names match the keys
your daemon and plugin already use, so a CS:S `weapon = "ak47"` means `games/css/weapons/ak47.png`.

## What is inside

| Folder | Content |
|---|---|
| `games/<game>/` | the pictures of HLstatsX:CE for every game a pack ships for (see below): `weapons/<name>.png` kill icons, `maps/<name>.jpg` screenshots, `roles/<name>.png` classes and characters, `game.png` the game's icon. Each pack's `weapon` and `map` types point at their game's folder. |
| `hitgroups/` | 8 body images + an `overview`: `head chest stomach left_arm right_arm left_leg right_leg generic`. `png/` 256px, `png_64/`, `svg/`. Left/right is the PLAYER'S left/right (the viewer's opposite side). Works on light and dark backgrounds. |
| `weapons/light/` | the older drawn CS:S set: 34 silhouettes for DARK backgrounds: `png/` 480x180, `png_240/` 240x90, `svg/`. No pack uses them any more. |
| `weapons/dark/` | the same set for LIGHT backgrounds. |
| `flags/h128` `h64` `h32` | 259 country/territory flags as PNG, named by lower-case ISO 3166-1 alpha-2 code (`us.png`, `ps.png`, `xk.png`...), plus `unknown.png` for "no GeoIP result". Height is 128 / 64 / 32 px. |
| `countries.json` | `[{"code": "us", "name": "United States"}, ...]` sorted by name (for dropdowns and filters). |
| `weapons.json` | per weapon: display_name, category, slot, price, team, kill_award, image: the values for the weapon infos in `games/css_default.json`. |
| `hitgroups.json` | display name and damage multiplier per hit group. |
| `awards/` | one medal per award of the packs, `<award_key>.svg`, drawn by `tools/award_images.py` (of the repository): the frame is the period it is given for, the colour what kind of thing it is for, the symbol the thing. Symbols from game-icons.net, see below. |
| `types/` | one icon per entity type a pack defines - `player server country map team weapon boss chat` - as the picture of the TYPE (`data.type_image`), not of its entities. One neutral palette for all of them, because an `<img>` cannot inherit the page's colour and the same file has to read on a light and on a dark panel. |
| `previews/` | contact sheets so you can see everything at a glance. |
| `tools/import_hlstats_images.py` | copies `games/` again from an HLstatsX:CE checkout (see below). |
| `tools/download_flat_flags.py` | optional: downloads rectangular flags (see below). |

Weapon names are the CS:S event names without the `weapon_` prefix: knife glock usp p228 deagle elite fiveseven m3 xm1014
mac10 tmp mp5navy ump45 p90 galil famas ak47 m4a1 sg552 aug scout awp sg550 g3sg1 m249 hegrenade flashbang smokegrenade c4,
plus equipment `kevlar assaultsuit defuser nvgs` and a fallback `unknown` for anything else.

## Using them

```html
<img src="flags/h32/ps.png" height="32" alt="Palestine">
<img src="weapons/light/svg/ak47.svg" height="60" onerror="this.src='weapons/light/svg/unknown.svg'">
<img src="hitgroups/svg/head.svg" height="96">
```

The daemon's web API serves this folder under `/api/images/` (`WebAPI.ImagesPath`), so from the panel the same files
are `/api/images/flags/h32/ps.png`. An entity type's default image can name the entity, which is how every country
gets its flag from one setting: `/api/images/flags/h32/{target_name_lower}.png` (see "Images" in the main README).

## The game pictures (`games/`)

From HLstatsX Community Edition (`web/hlstatsimg/games`, https://github.com/NomisCZ/hlstatsx-community-edition),
copied by `tools/import_hlstats_images.py`:

| Folder | HLstatsX:CE folder | Weapons | Maps | Roles |
|---|---|---|---|---|
| `css` (css_default, css_ze, css_zombie) | `css` | 29 | 32 | |
| `tf2` | `tf` | 158 | 50 | 9 classes |
| `csgo`, `csp`, `dods`, `dinodday`, `ges`, `hidden`, `hl2mp`, `hl2ctf`, `insmod`, `l4d`, `l4d2`, `nd`, `nts`, `pvkii` | same name | yes | yes | where the game has them |
| `bg2`, `ff`, `zps` | same name | yes | | |
| `fof` | `fof` | | yes | |
| `aoc`, `dystopia`, `sgtls` | same name | only `game.png`: HLstatsX:CE has no pictures of their weapons or maps | | |

The names are made the pack's target names (lower case, without the `#` some files start with, GoldenEye:
Source's `#ge_` and Insurgency's `weapon_`) and each kind is one format (PNG icons, JPEG screenshots), because a type's pattern cannot guess an extension.
`l4d2` also has the Left 4 Dead pictures it has none of its own for, and `hl2ctf` the Half-Life 2: Deathmatch ones.
A weapon or map without a file shows its initials on the website. To refresh them:

```bash
git clone --depth 1 https://github.com/NomisCZ/hlstatsx-community-edition.git
python pulsestats_images/tools/import_hlstats_images.py hlstatsx-community-edition/web/hlstatsimg
```

The kill icons are drawn with their name in light ink, for a dark background like HLstatsX's own pages.
Credits are HLstatsX:CE's (its `IMAGES` file, copied to `games/CREDITS.txt`): the images remain the property of
their respective owners, and HLstatsX:CE is distributed under the GNU GPL v2.

## Please read: what the other images are

* **Awards**: the medals are drawn here, the symbols on them are from https://game-icons.net, under
  [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/), recoloured. Icons made by Lorc, Delapouite, John Colburn,
  Felbrigg, John Redman, Carl Olsen, Sbed, PriorBlue, Willdabeast, Viscious Speed, Lord Berandas, Irongamer, HeavenlyDog,
  Lucas, Faithtoken, Skoll, Andy Meneely, Cathelineau, Kier Heyl, Aussiesim, Sparker, Zeromancer, Rihlsul, Quoting,
  Guard13007, DarkZaitzev, SpencerDub, GeneralAce135, Zajkonur, Catsu, Starseeker, Pepijn Poolman, Pierre Leducq,
  Caro Asercion and SeregaCthtuf. Keep this credit where you share them; each file names its symbol.
* **Flags** were extracted from Google's Noto Color Emoji font (all 259 flag glyphs it contains, including territories,
  `eu`, `un` and `xk` Kosovo). They are the glossy "waving" emoji style, not flat rectangles. License: Noto Color Emoji
  is open source (SIL OFL 1.1 for the font, Apache 2.0 for the emoji images); keep a credit line such as
  "Flag images: Google Noto Color Emoji". For flat flags run `tools/download_flat_flags.py` on a machine with internet
  (it uses flagcdn.com and the MIT-licensed flag-icons project; I could not test it from my environment).
* **Weapons and hit groups are drawings I made from scratch** as simplified silhouettes. They are recognisable, but they
  are not exact replicas and they are not Valve's artwork (that is copyrighted, so I did not use or copy it). If you want
  the real look, replace the files keeping the same names.
* `weapons.json` prices and kill awards are the CS:S defaults from memory, check them before relying on them.
