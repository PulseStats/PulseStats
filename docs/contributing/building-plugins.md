# Build the plugins

You need this until ready-made `.smx` files are published with the releases. It takes about ten minutes the first
time.

## 1. Get the SourceMod compiler

Download SourceMod **1.12 or newer** for your computer's system from
[sourcemod.net/downloads.php](https://www.sourcemod.net/downloads.php) and extract it anywhere. The compiler is
`addons/sourcemod/scripting/spcomp` (`spcomp.exe` on Windows), and SourceMod's own includes are next to it in
`addons/sourcemod/scripting/include/`.

## 2. Get the PulseStats sources

```bash
git clone https://github.com/PulseStats/PulseStats.git
```

The plugins are in `sourcemod/scripting/`, and PulseStats' own includes (`pulsestats.inc`, `pulsestats_game.inc`) in
`sourcemod/scripting/include/`.

## 3. Add the includes the plugins need

Copy these into SourceMod's `addons/sourcemod/scripting/include/` folder. You only need the ones of the plugins
you build:

| Include | Where to get it | Needed by |
|---|---|---|
| `json.inc` and `json/` | [clugg/sm-json](https://github.com/clugg/sm-json) **v5.0.2** | every plugin |
| `socket.inc` | [srcdslab/sm-ext-socket](https://github.com/srcdslab/sm-ext-socket) | `pulsestats_core` |
| `multicolors.inc` and `multicolors/` | [srcdslab/sm-plugin-MultiColors](https://github.com/srcdslab/sm-plugin-MultiColors/tree/master/addons/sourcemod/scripting/include) | `pulsestats_css`, `pulsestats_zombie`, the three Zombie Escape plugins |
| `zombiereloaded.inc` and `zr/` | [srcdslab/sm-plugin-zombiereloaded](https://github.com/srcdslab/sm-plugin-zombiereloaded/tree/master/src/addons/sourcemod/scripting/include) | `pulsestats_zombie`, `TopDefenders`, `TopInfectors` |

For **Zombie Escape** (`BossHP`, `TopDefenders`, `TopInfectors`) you also need the includes of the original plugins
and of the libraries they use: `BossHP.inc`, `CBoss.inc`, `CConfig.inc` from
[sm-plugin-BossHP](https://github.com/srcdslab/sm-plugin-BossHP), `TopDefenders.inc` and `TopInfectors.inc` from
their repositories, and [basic](https://github.com/srcdslab/sm-plugin-basic),
[smlib](https://github.com/srcdslab/sm-plugin-smlib),
[LogHelper](https://github.com/srcdslab/sm-plugin-LogHelper),
[UtilsHelper](https://github.com/srcdslab/sm-plugin-UtilsHelper),
[outputinfo](https://github.com/srcdslab/sm-ext-outputinfo),
[DynamicChannels](https://github.com/srcdslab/sm-plugin-DynamicChannels),
[AFKManager](https://github.com/srcdslab/sm-plugin-AFKManager) and
[KnifeMode](https://github.com/srcdslab/sm-plugin-KnifeMode). The exact versions are pinned in the repository's
`.github/workflows/sourcemod.yml`.

## 4. Compile

From PulseStats' `sourcemod/scripting/` folder, with `SM` being the folder you extracted SourceMod into:

```bash
SM=~/sourcemod/addons/sourcemod/scripting
for plugin in pulsestats_core pulsestats_css pulsestats_zombie pulsestats_commands; do
    "$SM/spcomp" "$plugin.sp" -i include -i "$SM/include" -o "$plugin.smx"
done
```

On Windows (PowerShell):

```powershell
$SM = "C:\sourcemod\addons\sourcemod\scripting"
foreach ($plugin in "pulsestats_core", "pulsestats_css", "pulsestats_zombie", "pulsestats_commands") {
    & "$SM\spcomp.exe" "$plugin.sp" -i include -i "$SM\include" -o "$plugin.smx"
}
```

Add `BossHP`, `TopDefenders` and `TopInfectors` to the list for Zombie Escape. Each one prints `Done.` when it
worked; an error names the include that is missing. Then [install the plugins](../game-servers/install.md).

## For contributors

- CI compiles every plugin with `spcomp -E` (a warning is an error) on every pull request.
- `tests/test_plugin_contract.py` reads the plugins' source and checks that every event and info they send is
  declared in their game pack.
