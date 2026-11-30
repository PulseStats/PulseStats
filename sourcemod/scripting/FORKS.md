# The three forked plugins

`BossHP.sp`, `TopDefenders.sp` and `TopInfectors.sp` in this folder are **copies of srcdslab's plugins with
PulseStats pushes added**. They are not ours: they are GPL-3.0 (`LICENSE.GPL-3.0`), and every line of them
except the ones marked `// PulseStats` is upstream's.

| Our file | Upstream | Pinned at | Added |
|---|---|---|---|
| `BossHP.sp` + `BossHP/` | [srcdslab/sm-plugin-BossHP](https://github.com/srcdslab/sm-plugin-BossHP) | `c9ccadf00a8603f0920fc730d7205a707700cac4` | `BossHP/pulsestats.sp`, and 37 lines across `BossHP.sp`, `BossHP/boss.sp` and `BossHP/hits.sp` |
| `TopDefenders.sp` | [srcdslab/sm-plugin-TopDefenders](https://github.com/srcdslab/sm-plugin-TopDefenders) | `ede742d79afeddd6ec5f75e2c2234c99541066d9` | 55 lines |
| `TopInfectors.sp` | [srcdslab/sm-plugin-TopInfectors](https://github.com/srcdslab/sm-plugin-TopInfectors) | `2ad3ee77015f2d8f8ca62c18aee8c267ea105173` | 54 lines |

(Line endings are normalised to LF, as `.gitattributes` asks of every file here. `TopInfectors.sp` is CRLF
upstream, so `diff` it with `tr -d '\r'` or it reads as a rewritten file.)

## Why they are forked and not driven from outside

Because a Zombie Escape server's stats are **their** stats, and the three of them already know everything
the daemon needs — which an outside plugin does not:

* **The hits table.** `BossHP/hits.sp` is the one place every hit on a boss goes through, with the right
  number for the kind of boss it is (the health a breakable one lost, 1 per hit of a counter one). The push
  hangs off `Hits_Add()`, so it counts what BossHP counts, and `boss_fight_end`'s `rank` is BossHP's own
  ranking of the hitters rather than a second opinion.
* **The podium.** TopDefenders and TopInfectors each crown a podium at the end of a round, by their own
  measure (damage or kills, by cvar) and announce it on everybody's screen. The player who is announced has
  to be the player the daemon gives the points to, and the only way to be sure of that is to push the event
  from the same loop that crowns them.

## What it means for a server

Each one compiles to the **same `.smx` name** and registers the same library, natives and forwards as
upstream, so it is a **replacement**, not a second plugin:

1. install the upstream package as usual (its configs, translations, models and sounds are unchanged and
   still needed);
2. then copy our `.smx` over the one in `addons/sourcemod/plugins/`.

Its cvars are upstream's plus the `sm_bosshp_pulsestats_*` ones ([Zombie Escape](https://pulsestats.github.io/PulseStats-docs/game-servers/zombie-escape/)), and
the generated `cfg/sourcemod/plugin.*.cfg` keeps its name because the plugin's filename does. Running ours
*and* upstream's at the same time does not work — two plugins cannot register the same natives.

**Without `pulsestats_core` loaded, each one is upstream's plugin and nothing else**: `<pulsestats>` marks
its natives optional, `PS_Ready()` is false, and no push is attempted. `sm_bosshp_pulsestats 0` turns the
boss events off on a server that does run the core.

None of them implements `PulseStats_OnNotify`: the core fires that forward in **every** plugin that has it,
so a second one would print the daemon's messages twice. `pulsestats_zombie` is the one that shows them.

## Merging a new upstream version

```bash
# from the repository root, with <sha> the new upstream commit
curl -sL "https://github.com/srcdslab/sm-plugin-BossHP/archive/<sha>.tar.gz" | tar -xz -C /tmp
diff -u /tmp/sm-plugin-BossHP-<sha>/addons/sourcemod/scripting/BossHP.sp sourcemod/scripting/BossHP.sp
```

The `// PulseStats` comments are what to keep; everything else takes upstream's side. Then bump the pin in the
table above and in `.github/workflows/sourcemod.yml`, and compile — CI builds every `.sp` in this folder with
`spcomp -E`, so a warning upstream introduced fails the build.
