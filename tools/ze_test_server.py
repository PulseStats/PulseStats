#!/usr/bin/env python3
"""
A virtual Zombie Escape server to try the points of games/css_ze.json by hand, in the browser:

    python tools/ze_test_server.py            then open http://127.0.0.1:5055

The daemon and the pack are the real ones, in memory: nothing is written to a database, and every restart begins again.
The game is played by the page's buttons, which send what pulsestats_zombie and BossHP send. The SourceMod plugins
themselves do not run here: how the plugin finds who was alive when a nuke wins a round is imitated.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import random
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import uvicorn                                                                  # noqa: E402
from fastapi import FastAPI, HTTPException, Request                             # noqa: E402
from fastapi.responses import HTMLResponse                                      # noqa: E402

from tests.packs import load_pack, start_pack_server                            # noqa: E402
from tests.test_integration import FakeGameServer                               # noqa: E402

NAMES = ("Alice Bob Carl Dave Eve Frank Grace Hugo Iris Jack Kira Leo Mona Nick Olga Paul Quinn Rosa Sam Tina Umar Vera Will "
         "Xena Yuri Zoe").split()
LOST = (ConnectionError, asyncio.IncompleteReadError, asyncio.TimeoutError)
KINDS = {"Normal": "", "Nemesis": "Nemesis", "Knife": "Knife", "MG": "MG"}


def whole(data: dict[str, Any], key: str, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(data.get(key, default))))
    except (TypeError, ValueError):
        raise HTTPException(400, f"{key} is a whole number") from None


class Game:
    """One map of a server: its players, who is what, and what the chat said."""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.handler: Any = None
        self.client: Any = None

    async def start(self, data: dict[str, Any]) -> None:
        if self.client is not None:
            await self.client.close()
            await self.handler.shutdown()
        count, kind = whole(data, "players", 24, 2, 64), str(data.get("kind", "Normal"))
        zombies = whole(data, "zombies", max(1, count // 8), 1, count - 1)
        rank, played = whole(data, "rank", 91, 1, 100), whole(data, "played", 50, 0, 10_000)
        self.map, self.kind = f"ze_test_{kind.lower()}", kind if kind in KINDS else "Normal"
        self.handler, _repo = await start_pack_server(load_pack("css_ze.json"))
        self.server = self.handler.server_manager.get_server_by_id(1)
        self.entities = self.server.entity_manager
        self.client = await FakeGameServer.connect(self.handler.server.bound_port)
        self.seq = 0
        self.chat: list[dict[str, str]] = []
        self.players = [{"id": f"765611980000{n:05d}", "userid": n + 2, "alive": True, "last": 0,
                         "name": NAMES[n % len(NAMES)] + (str(n // len(NAMES) + 1) if n >= len(NAMES) else "")} for n in range(count)]
        # the maps this one is ranked among: the first "rank" - 1 of them were played more
        for n in range(1, 101):
            name = f"ze_other_{n}"
            await self.entities.get_or_create_entity("map", name)
            await self.entities.edit_values("map", name, {"played": played + 1000 if n < rank else max(0, played - 1)}, {}, {})
        await self.entities.get_or_create_entity("map", self.map)
        await self.entities.edit_values("map", self.map, {"played": played}, {}, {})
        names = [self.map, *(f"ze_other_{n}" for n in range(1, 101))]
        for at in range(0, len(names), 50):
            await self.ask("push", {"type": "entity", "entity_type": "map", "entities": [
                {"target_name": name, "infos": {"description": KINDS[self.kind]}} for name in names[at:at + 50]]})
        for player in self.players:
            await self.client.connect_player(player["id"], player["name"], userid=player["userid"])
        await self.push("map_start", map=self.map)
        for player in self.players:
            await self.team(player, "humans", "none")
        await self.new_round(zombies)

    # ---- talking to the daemon -----------------------------------------------------------------------------------
    async def ask(self, method: str, body: dict[str, Any]) -> dict[str, Any]:
        reply = await self.client.request({"method": method, method: body})
        if not reply["success"]:
            raise HTTPException(400, str(reply.get("error")))
        return reply["data"]

    async def push(self, event: str, **data: Any) -> None:
        self.seq += 1
        reply = (await self.client.push_events({"name": event, "seq": self.seq, "data": data}))["data"]
        if reply["errors"]:
            raise HTTPException(400, f"{event}: {reply['errors']}")
        await self.client.request({"method": "ping"})                  # what the daemon sends on its own has come by then
        sent = [note for frame in self.client.notified for note in frame.get("notifications") or []]
        self.client.notified.clear()
        sent += [note for report in reply.get("reports") or [] for note in report.get("notifications") or []]
        names = {player["id"]: player["name"] for player in self.players}
        self.chat += [{"to": names.get(note.get("target_name"), "everybody"), "text": note["message"]} for note in sent]
        self.chat = self.chat[-400:]

    async def alive(self, player: dict[str, Any], alive: bool) -> None:
        player["alive"] = alive
        await self.ask("push", {"type": "player", "action": "alive", "player": {"unique_id": player["id"], "alive": alive}})

    async def team(self, player: dict[str, Any], team: str, old: str) -> None:
        player["team"] = team
        await self.push("player_team", player=player["id"], team=team, oldteam=old)

    async def new_round(self, zombies: int) -> None:
        """Everybody is a human when a round starts; then the first ones of the list turn into the Mother Zombies."""
        for player in self.players:
            player["mother"], player["by"] = False, None
            if player["team"] != "humans":
                await self.team(player, "humans", player["team"])
            await self.alive(player, True)
        await self.push("round_start", map=self.map)
        for player in self.players[:zombies]:
            player["mother"] = True
            await self.push("player_infect", victim=player["id"], mother=True)
            await self.team(player, "zombies", "humans")

    # ---- reading ---------------------------------------------------------------------------------------------------
    def side(self, team: str) -> list[dict[str, Any]]:
        return [player for player in self.players if player["team"] == team]

    def counts(self) -> dict[str, int]:
        return {"humans_count": len(self.side("humans")), "zombies_count": len(self.side("zombies"))}

    def skill(self, player: dict[str, Any]) -> int:
        return int(self.entities.get_entity_stat("player", player["id"], "skill"))

    def one(self, data: dict[str, Any], key: str) -> dict[str, Any]:
        for player in self.players:
            if player["id"] == data.get(key):
                return player
        raise HTTPException(400, f"Choose the {key} first")

    async def view(self) -> dict[str, Any]:
        entity = self.entities.get_entity_type(code="map").get_entity_by_targetname(self.map)
        info = await self.ask("get", {"type": "points"})
        boss = self.entities.get_entity_type(code="boss").get_entity_by_targetname("Test boss")
        return {"map": self.map, "kind": self.kind, "worth": round(entity.get_stat_value("worth") * 100),
                "reason": self.server.counting_context()["reason"],
                "boss": None if boss is None else {"wins": boss.get_stat_value("wins"), "defeats": boss.get_stat_value("fights_count"),
                                                   "worth": boss.get_stat_value("worth")},
                "players": [{**player, "skill": self.skill(player)} for player in self.players], "chat": self.chat,
                "points": info["groups"], **self.counts()}

    # ---- playing -----------------------------------------------------------------------------------------------------
    async def do(self, action: str, data: dict[str, Any]) -> None:
        before = {player["id"]: self.skill(player) for player in self.players}
        handler = getattr(self, f"do_{action}", None)
        if handler is None:
            raise HTTPException(400, "Unknown action")
        await handler(data)
        for player in self.players:
            player["last"] = self.skill(player) - before[player["id"]]

    async def do_round(self, data: dict[str, Any]) -> None:
        await self.new_round(whole(data, "zombies", len(self.side("zombies")), 1, len(self.players) - 1))

    async def do_alive(self, data: dict[str, Any]) -> None:
        player = self.one(data, "player")
        await self.alive(player, not player["alive"])

    async def do_infect(self, data: dict[str, Any]) -> None:
        zombie, human = self.one(data, "zombie"), self.one(data, "human")
        if zombie["team"] != "zombies" or human["team"] != "humans":
            raise HTTPException(400, "A zombie infects a human")
        if not zombie["alive"] or not human["alive"]:
            raise HTTPException(400, "Both have to be alive")
        killed = data.get("killed") is True
        # who infected this zombie is paid too (the plugin: within 30 seconds, here: in the same round), not for a kill
        chain = {"super": zombie["by"]} if zombie["by"] and not killed else {}
        await self.push("player_infect", attacker=zombie["id"], victim=human["id"], mother=False, killed=killed, **chain)
        if killed:
            await self.alive(human, False)
        else:
            human["by"] = zombie["id"]
            await self.team(human, "zombies", "humans")

    async def do_damage(self, data: dict[str, Any]) -> None:
        human, zombie = self.one(data, "human"), self.one(data, "zombie")
        if zombie["team"] != "zombies" or human["team"] != "humans":
            raise HTTPException(400, "A human damages a zombie")
        damage = whole(data, "damage", 5000, 1, 10_000_000)
        await self.push("player_hurt", attacker=human["id"], victim=zombie["id"], weapon="knife" if data.get("knife") else "p90",
                        hitgroup="1", damage=damage, hits=max(1, damage // 30), **self.counts())

    async def do_slay(self, data: dict[str, Any]) -> None:
        """A human kills a zombie, with a gun or the knife."""
        human, zombie = self.one(data, "human"), self.one(data, "zombie")
        if zombie["team"] != "zombies" or human["team"] != "humans":
            raise HTTPException(400, "A human kills a zombie")
        if not zombie["alive"] or not human["alive"]:
            raise HTTPException(400, "Both have to be alive")
        await self.push("player_death", attacker=human["id"], victim=zombie["id"], weapon="knife" if data.get("knife") else "p90",
                        headshot=False)
        await self.alive(zombie, False)

    async def do_boss(self, data: dict[str, Any]) -> None:
        """A whole fight. "hits" is {player id: hits}; "won": the humans took it down."""
        wins, defeats = whole(data, "wins", 0, 0, 10_000), whole(data, "defeats", 0, 0, 10_000)
        await self.entities.get_or_create_entity("boss", "Test boss")
        await self.entities.edit_values("boss", "Test boss", {"wins": wins, "fights_count": defeats}, {}, {})
        asked = data.get("hits") if isinstance(data.get("hits"), dict) else {}
        hits = {player["id"]: whole(asked, player["id"], 0, 0, 1_000_000) for player in self.side("humans")}
        hits = {key: value for key, value in sorted(hits.items(), key=lambda one: -one[1]) if value > 0}
        total = sum(hits.values())
        base = {"boss": "Test boss", "map": self.map, **self.counts()}
        await self.push("boss_start", **base, max_health=max(1, total), kind="counter", unit="hits")
        end = {"kind": "counter", "unit": "hits", "max_health": max(1, total), "dealt": total, "total_hits": total,
               "hitters": len(hits), "duration": 60}
        if data.get("won") is False:
            await self.push("boss_win", **base, **end, health_left=max(1, total // 3), team="zombies")
            return
        await self.push("boss_dead", **base, **end, health_left=0, team="humans")
        for rank, (player, count) in enumerate(hits.items(), start=1):
            await self.push("boss_fight_end", attacker=player, **base, **end, health_left=0, share=count / total, rank=rank, hits=count)

    async def do_podium(self, data: dict[str, Any]) -> None:
        for event, side, key in (("round_top_defender", "humans", "defenders"), ("round_top_infector", "zombies", "infectors")):
            for rank, player in enumerate((data.get(key) or [])[:3], start=1):
                await self.push(event, player=self.one({"player": player}, "player")["id"], team=side, map=self.map, rank=rank,
                                winner="zombies" if data.get("winner") == "zombies" else "humans", **self.counts())

    async def do_end(self, data: dict[str, Any]) -> None:
        """
        The round is won. "nuked": the humans the winning nuke kills right after the last zombie; "respawn": the dead
        humans are alive again before the daemon hears of the win, as on a server that respawns at once.
        """
        winner = "zombies" if data.get("winner") == "zombies" else "humans"
        nuked = {str(one) for one in data.get("nuked") or []}
        winners = [player for player in self.side(winner) if player["alive"] and player["id"] not in nuked]
        ids = [str(player["userid"]) for player in winners]
        alive, more = "," + "".join(f"{one}," for one in ids[:41]), "," + "".join(f"{one}," for one in ids[41:])
        for player in self.players:
            if player["id"] in nuked:
                await self.alive(player, False)
            elif data.get("respawn") is True and not player["alive"]:
                await self.alive(player, True)
        await self.push("round_end", winner=winner, team=winner, map=self.map, duration=whole(data, "duration", 300, 0, 7200),
                        alive=alive, **({"alive_more": more} if len(ids) > 41 else {}))


    async def stay(self) -> None:
        """The daemon drops a game server that says nothing for two minutes: ping as often as the plugin does."""
        while True:
            await asyncio.sleep(40)
            async with self.lock:
                try:
                    await self.client.request({"method": "ping"})
                except LOST:
                    pass                                                # the next click says so


game = Game()
app = FastAPI()


@app.get("/")
async def page() -> HTMLResponse:
    return HTMLResponse(PAGE)


@app.post("/api/{action}")
async def act(action: str, request: Request) -> dict[str, Any]:
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HTTPException(415, "JSON only")                           # no other website can press these buttons
    data = await request.json()
    async with game.lock:
        try:
            if action == "start":
                await game.start(data)
            elif action != "view":
                await game.do(action, data)
            return await game.view()
        except LOST:
            raise HTTPException(503, "The daemon dropped the connection (did the PC sleep?): click Start a new map") from None


PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ZE test server</title><style>
:root{--bg:#10181d;--panel:#18232a;--fg:#e4ecf0;--dim:#9bacb6;--line:#2e3e48;--human:#73b6ec;--zombie:#eb9672;--boss:#bd9ce8;--good:#8fd694;color-scheme:dark}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.45 system-ui,sans-serif;padding:18px}
h1{font-size:1.4rem;margin:0}h2{font-size:1rem;margin:0 0 8px}button,input,select{font:inherit;color:inherit}
button{background:#24333d;border:1px solid var(--line);border-radius:4px;padding:6px 11px;cursor:pointer}button:hover{border-color:var(--human)}
button:focus-visible,input:focus-visible,select:focus-visible{outline:2px solid var(--human)}
button.go{background:#1f5f94;border-color:#1f5f94}input,select{background:#0c1317;border:1px solid var(--line);border-radius:4px;padding:5px 7px}
input[type=number]{width:84px}.bar,.row{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:14px}
#top{margin:14px 0}.cols{display:grid;grid-template-columns:minmax(0,1.25fr) minmax(0,1fr);gap:14px;align-items:start}.stack{display:grid;gap:14px}
@media(max-width:900px){.cols{grid-template-columns:minmax(0,1fr)}}
.scroll{overflow:auto;max-height:640px}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{text-align:left;padding:4px 8px;border-bottom:1px solid var(--line);white-space:nowrap}th{color:var(--dim);font-size:.82rem;position:sticky;top:0;background:var(--panel)}
td input[type=number]{width:74px;padding:2px 5px}.humans{color:var(--human)}.zombies{color:var(--zombie)}.dead{opacity:.5}.up{color:var(--good);font-weight:600}
#chat{height:330px;overflow:auto;font-size:.92rem}#chat div{padding:3px 0;border-bottom:1px solid #22303a}.to{color:var(--dim);font-size:.8rem;margin-right:6px}
#error{color:var(--zombie);min-height:1.3em}.dim{color:var(--dim)}dl{display:grid;grid-template-columns:1fr auto;gap:2px 14px;margin:0 0 10px}dd{margin:0;text-align:right}
</style></head><body>
<h1>Zombie Escape test server</h1>
<div class="dim">The real daemon and css_ze pack, in memory. The buttons play the game; the SourceMod plugins are imitated.</div>
<div id="top" class="panel bar">
<label>Players <input id="players" type="number" min="2" max="64" value="24"></label>
<label>Zombies <input id="zombies" type="number" min="1" max="63" value="4"></label>
<label>Map <select id="kind"><option>Normal<option>Nemesis<option>Knife<option>MG</select></label>
<label title="1 is the most played map">Popularity rank <input id="rank" type="number" min="1" max="100" value="91"></label>
<label>Times played <input id="played" type="number" min="0" value="50"></label>
<button class="go" id="start">Start a new map</button><button id="round">Next round</button><span id="status" class="dim"></span></div>
<div id="error" role="alert"></div>
<div class="cols"><div class="stack">
<section class="panel"><h2>Players</h2><div class="scroll"><table><thead><tr><th>Player<th>Side<th>Alive<th>Points<th>Last action<th>Boss hits<th>Nuked</tr></thead><tbody id="list"></tbody></table></div></section>
</div><div class="stack">
<section class="panel"><h2>Boss fight</h2><div class="row"><label>It won <input id="wins" type="number" min="0" value="0"></label><label>It lost <input id="defeats" type="number" min="0" value="0"></label><span id="bossinfo" class="dim"></span></div>
<div class="row" style="margin-top:8px"><button id="deal">Random hits</button><button class="go" id="bosswin">Humans beat it</button><button id="bosslose">It wipes the humans</button></div></section>
<section class="panel"><h2>End the round</h2><div class="row"><label>Lasted <input id="duration" type="number" min="0" value="300"> s</label><label><input id="respawn" type="checkbox"> The dead respawn right after</label></div>
<div class="row" style="margin-top:8px"><button class="go" id="hwin">Humans win</button><button id="zwin">Zombies win</button></div><div class="dim" style="margin-top:6px">Tick <b>Nuked</b> for the humans the winning nuke kills. Click Alive to kill or revive somebody before.</div></section>
<section class="panel"><h2>Fight</h2><div class="row"><label>Human <select id="human"></select></label><label>Zombie <select id="zombie"></select></label></div>
<div class="row" style="margin-top:8px"><button id="infect">Zombie infects</button><button id="kill">Zombie kills</button><label>Damage <input id="damage" type="number" min="1" value="5000"></label><button id="hurt">Human shoots</button><button id="knife">Human knifes</button></div>
<div class="row" style="margin-top:8px"><button id="slay">Human kills the zombie</button><button id="knifekill">Knife kill</button></div>
<div class="dim" style="margin-top:6px">Let somebody who was infected infect another: who infected them is paid too.</div></section>
<section class="panel"><h2>Top 3 of the round</h2><div class="row">Defenders <select id="d1"></select><select id="d2"></select><select id="d3"></select></div><div class="row" style="margin-top:8px">Infectors <select id="i1"></select><select id="i2"></select><select id="i3"></select></div><div class="row" style="margin-top:8px"><select id="pwin"><option value="humans">The humans won</option><option value="zombies">The zombies won</option></select><button id="podium">Crown them</button></div></section>
<section class="panel"><h2>Chat <label class="dim" style="font-weight:400">seen by <select id="viewer"></select></label></h2><div id="chat"></div></section>
<section class="panel"><h2>!pointsinfo</h2><div id="info"></div></section>
</div></div>
<script>
const $=id=>document.getElementById(id),num=id=>+$(id).value;let state=null,hits={},nuked=new Set();
const COLORS={green:'#8fd694',lightgreen:'#b6f0a0',olive:'#c3cf6b',yellow:'#ffd866',grey:'#9bacb6',gray:'#9bacb6',purple:'#bd9ce8',red:'#eb6f6f',blue:'#73b6ec',default:''};
async function send(action,body={}){$('error').textContent='';const wait=document.querySelectorAll('button');wait.forEach(b=>b.disabled=true);
 try{const r=await fetch('/api/'+action,{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(body)});const d=await r.json();if(!r.ok)throw new Error(d.detail||r.statusText);state=d;draw()}
 catch(e){$('error').textContent=e.message}finally{wait.forEach(b=>b.disabled=false)}}
function el(tag,text,cls){const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e}
function options(id,list,first,at=0){const s=$(id),old=s.value;s.replaceChildren(...(first?[new Option(first,'')]:[]),...list.map(p=>new Option(p.name,p.id)));if([...s.options].some(o=>o.value===old&&old))s.value=old;else s.selectedIndex=Math.min(at,s.options.length-1)}
function line(text){const box=el('span');let color='';for(const part of text.split(/(\{#?\w+\})/)){const m=part.match(/^\{(#?\w+)\}$/);if(m){color=m[1][0]==='#'?m[1]:(COLORS[m[1].toLowerCase()]??'');continue}if(part){const s=el('span',part);if(color)s.style.color=color;box.append(s)}}return box}
function draw(){const h=state.players.filter(p=>p.team==='humans'),z=state.players.filter(p=>p.team==='zombies');
 $('status').textContent=state.map+' pays '+state.worth+'%. '+h.length+' humans, '+z.length+' zombies.'+(state.reason?' Stats paused: '+state.reason:'');
 $('bossinfo').textContent=state.boss?'last fight: x'+state.boss.worth:'';
 $('list').replaceChildren(...[...state.players].sort((a,b)=>b.skill-a.skill).map(p=>{const tr=el('tr',undefined,p.alive?'':'dead');tr.append(el('td',p.name),el('td',p.team==='humans'?'Human':p.mother?'Mother Zombie':'Zombie',p.team));
  const a=el('td'),b=el('button',p.alive?'Alive':'Dead');b.onclick=()=>send('alive',{player:p.id});a.append(b);tr.append(a,el('td',p.skill),el('td',p.last>0?'+'+p.last:p.last||'',p.last>0?'up':''));
  const c=el('td'),n=el('td');if(p.team==='humans'){const i=el('input');i.type='number';i.min=0;i.value=hits[p.id]??0;i.setAttribute('aria-label','Boss hits of '+p.name);i.oninput=()=>hits[p.id]=+i.value;c.append(i);const k=el('input');k.type='checkbox';k.checked=nuked.has(p.id);k.setAttribute('aria-label',p.name+' dies to the nuke');k.onchange=()=>k.checked?nuked.add(p.id):nuked.delete(p.id);n.append(k)}tr.append(c,n);return tr}));
 options('human',h);options('zombie',z);[1,2,3].forEach(n=>{options('d'+n,state.players,'nobody',z.length+n);options('i'+n,state.players,'nobody',n<=z.length?n:0)});options('viewer',state.players,'everybody (all lines)');chat();
 $('info').replaceChildren(...state.points.flatMap(g=>{const d=el('dl');g.lines.forEach(l=>d.append(el('dt',l.label),el('dd',l.value)));return[el('b',g.name),d]}))}
function chat(){const who=$('viewer').value,name=state.players.find(p=>p.id===who)?.name,box=$('chat');box.replaceChildren(...state.chat.filter(c=>!name||c.to==='everybody'||c.to===name).map(c=>{const d=el('div');if(!name)d.append(el('span','to '+c.to,'to'));d.append(line(c.text));return d}));box.scrollTop=box.scrollHeight}
$('viewer').onchange=chat;
$('start').onclick=async()=>{hits={};nuked.clear();await send('start',{players:num('players'),zombies:num('zombies'),kind:$('kind').value,rank:num('rank'),played:num('played')});deal()};
function deal(){if(!state)return;hits={};state.players.filter(p=>p.team==='humans').forEach(p=>hits[p.id]=Math.random()<.15?0:Math.round(20+Math.random()**2*480));draw()}
$('deal').onclick=deal;$('round').onclick=()=>{nuked.clear();send('round',{zombies:num('zombies')})};
const boss=won=>send('boss',{won,hits,wins:num('wins'),defeats:num('defeats')});$('bosswin').onclick=()=>boss(true);$('bosslose').onclick=()=>boss(false);
const end=winner=>send('end',{winner,duration:num('duration'),nuked:winner==='humans'?[...nuked]:[],respawn:$('respawn').checked});$('hwin').onclick=()=>end('humans');$('zwin').onclick=()=>end('zombies');
const pair=()=>({human:$('human').value,zombie:$('zombie').value});$('infect').onclick=()=>send('infect',pair());$('kill').onclick=()=>send('infect',{...pair(),killed:true});
$('hurt').onclick=()=>send('damage',{...pair(),damage:num('damage')});$('knife').onclick=()=>send('damage',{...pair(),damage:num('damage'),knife:true});
$('slay').onclick=()=>send('slay',pair());$('knifekill').onclick=()=>send('slay',{...pair(),knife:true});
$('podium').onclick=()=>send('podium',{winner:$('pwin').value,defenders:['d1','d2','d3'].map(i=>$(i).value).filter(Boolean),infectors:['i1','i2','i3'].map(i=>$(i).value).filter(Boolean)});
send('view').then(deal);
</script></body></html>"""


async def main() -> None:
    parser = argparse.ArgumentParser(description="A virtual Zombie Escape server to try the points in the browser.")
    parser.add_argument("--port", type=int, default=5055)
    port = parser.parse_args().port
    logging.disable(logging.WARNING)
    random.seed()
    await game.start({})
    print(f"Open http://127.0.0.1:{port}  (Ctrl+C stops it)", flush=True)
    pings = asyncio.create_task(game.stay())
    await uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")).serve()
    pings.cancel()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
