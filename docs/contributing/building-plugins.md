# Building the plugins

!!! abstract "In short"
    - How to compile the SourceMod plugins yourself, and which includes you need. You do not need this to install them.


## Build

CI compiles them on every pull request (workflow *SourceMod plugins*, a warning fails the build: `spcomp -E`); the `.smx` files are in the run's `pulsestats-plugins` artifact.
The Python tests also read the plugins' source (`tests/test_plugin_contract.py`): a game plugin may keep its schema in
an optional `#define FALLBACK_SCHEMA "..."`; its pack is listed in the test's `PACKS`, and every event and info it
sends must be registered with the pack. Plugins with a fallback are also checked without it.

To build them yourself with SourceMod 1.12, put these includes next to SourceMod's:
- [sm-json](https://github.com/clugg/sm-json) v5.0.2 (`json.inc` and `json/`),
- [`socket.inc`](https://github.com/srcdslab/sm-ext-socket) of srcdslab/sm-ext-socket,
- [`multicolors.inc` and its `multicolors/` includes](https://github.com/srcdslab/sm-plugin-MultiColors/tree/master/addons/sourcemod/scripting/include) for the two CSS plugins (CI pins commit `2788ce59971727980285444f952d87a67d3640d3`),
- for the zombie and the ZE plugins, [`zombiereloaded.inc` and `zr/`](https://github.com/srcdslab/sm-plugin-zombiereloaded/tree/master/src/addons/sourcemod/scripting/include),
- for the three forked plugins, their own includes and the includes they are built on: `BossHP.inc`,
  `CBoss.inc`, `CConfig.inc`, `TopDefenders.inc`, `TopInfectors.inc`, and
  [basic](https://github.com/srcdslab/sm-plugin-basic),
  [smlib](https://github.com/srcdslab/sm-plugin-smlib),
  [LogHelper](https://github.com/srcdslab/sm-plugin-LogHelper),
  [UtilsHelper](https://github.com/srcdslab/sm-plugin-UtilsHelper),
  [outputinfo](https://github.com/srcdslab/sm-ext-outputinfo),
  [DynamicChannels](https://github.com/srcdslab/sm-plugin-DynamicChannels),
  [AFKManager](https://github.com/srcdslab/sm-plugin-AFKManager) and
  [KnifeMode](https://github.com/srcdslab/sm-plugin-KnifeMode) — the same list their own CI installs
  (`.github/workflows/sourcemod.yml` pins every one of them by commit; BossHud is no longer needed, BossHP
  ranks the hitters of a fight itself),

then `spcomp pulsestats_core.sp -i include` (same for the two others).
