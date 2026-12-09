# Durable notes (hand-written, keep short, update when something is learned)

## Workflow
- Repos: koch (scripts, this one) and diamondHub (`script` loader; GameId 4778845442 -> Legacy_TD, 6069634717 -> Sorcerer_TD).
- Push both: `git push -q origin HEAD:main HEAD:claude/diamond-hub-sorcerer-td-6tos6x`. Stop hook wants no uncommitted changes.
- Commit trailers: `Co-Authored-By: Claude <noreply@anthropic.com>` + `Claude-Session: <session url>`.
- Macros (`workspace/LegacyTD/Macros/*.json`) are NOT on GitHub; convert in scratchpad and hand to the user with SendUserFile.
- Syntax check (no Luau compiler here): `python3 .claude/tools/lint.py [File...]` (luaparse, installs itself via npm).
- Code map: `python3 .claude/tools/luamap.py q NAME -s` before reading files. `diff` shows which functions a change touched.
- The user dislikes repeated log requests and half-fixes. On failures: try several hypotheses/sources in parallel
  (compare working vs broken files, raw packets, the dump) and add diagnostics instead of blind fixes.
- The auto-mode classifier sometimes blocks commits/pushes without an explicit "yes" from the user: ask once, then apply.

## Legacy TD (GameId 4778845442), file Legacy_TD
- Network is BridgeNet2: everything goes through `ReplicatedStorage.dataRemoteEvent:FireServer({{data..., id}, ...})`,
  incoming `{[id]={...}}`, handled by `ClientProcess.addToQueue(id, data)`.
  Ids are StringValues in `ReplicatedStorage.identifierStorage` (`UR_`/`FR_` + hash); the short id CHANGES PER SERVER,
  entry order is stable (signature `NRN UUF...`). Hence `NET.*`: learn the id per JobId, then send directly.
- Packets: place `{name, Vector3, 1}` | upgrade `{Model}` | sell `{Model}` | target `{Model}` | skip `{}`.
  Game side: `Network.Fire("UpgradeTroop"|"SellTroop"|"ChangeTargetting", model)`, `Fire("VoteSkipWave")`.
  Auto skip in the game is client-side only.
- Placement param (3rd element) is the rotation: 1/3/5/7. Replay sends the recorded one; if the server refuses it at the
  exact point, it retries with 1 and caches that per unit+spot in `genv.ld_badPr`.
- A character standing on the spot blocks the placement (Legacy only). `MX.clearSelf` walks off (MoveTo, CFrame fallback).
  Still refused: `MX.spots` = free points around, closest first (rings 0.6..4.5, same ground height, clear of players/units).
  Rejection verdict after `MX.QUICK`=2 s with no unit and no money taken; money taken = laggy server, wait up to 12 s.
- Anti-cheat: a `__namecall` hook or a `newcclosure` wrapper made the server ignore actions. Only plain Lua wrappers over addToQueue.
- `MultiboxFramework` is MoonSec-obfuscated: dumping its table crashes the client (Dumper skips it).
- Stunned troops move to `workspace.StunnedTroops` (UTK has no stun protection below level 4); keep them alive in `TR.live`.
- Macro v2: `{v=2, replay="Hybrid"|"Money"|"Time", map, steps=[{t,k,p,n,lv,pr,w,wt,rt,ts,m,c,mode}]}`.
  Macro keys are bound to models via `mc.k2m`; `mc.kFail` marks failed keys; reset in `MT.newMatch`.
- Debug: `LegacyTD/debug.txt` via `DBG`, "Copy Debug Log" button, SNAP every 5 s. Server notifications are logged as `SERVER <kind>: <text>`.
- Time replay: w=0 steps use `pt` (seconds after matchReady(), recorded since this change; old macros fall back to rt),
  later steps wave + `wt` seconds into the wave. While a Time replay runs, Auto Skip is paused (`mc.timeOwn`) and the
  recorded skips are used, so the match pace matches the recording.

- Places of GameId 4778845442: Legacy lobby 93712201161812, Legacy match 131703399727686, Toilet Tower Defense (main game,
  has the same MultiboxFramework) 13775256536. In TTD `toLegacy` presses `Lobby/GameModes/Modes/Legacy/Card/PlayButton`
  (the game fires `TeleportToLegacyLobby`), then falls back to `TeleportService:Teleport`. Toggle `autoLegacy`.
- Lobby lifts: `workspace.Lifts.<MapId>` (4 copies per map, parts Area+Base), queue events via `QueueLeaderChanged`.
  Current maps: ToiletCity, Desert, CameramanHQ, ToiletHQ, PalmParadise, NorthPole (Christmas). PumpkinPatch/TurkeyTown/Graveyard have no lifts.
  Vote modes: Easy/Medium/Hard/Nightmare (Endless removed). Auto teleport logs `LIFT try ...` and `QLC ...` lines to debug.txt.

## Dumper
- `Stage(text)` writes `_progress.txt` (last line shows where it died). Order: scan, remotes.txt, tree, decompile, getgc,
  remote_usage, info.txt, signatures hook, bridges, modules. `HOOK_OUTGOING=false` by default; wrapper is a plain Lua function.
- `bridges.txt` = identifierStorage list, traffic per id, Timeline of the last 300 packets.

## Loader (diamondHub/script)
- Rejects HTML error pages (`looksLikeCode`), 3 retries to GitHub with `?t=`, then jsDelivr mirror, then cached `<Folder>/Hub.lua`.

## Doors God Mode (PositionSpoof)
- Lowers root 2.346 + HipHeight 0.05, fires `Crouch(true,true)` every 0.1s, offsets Collision* parts per frame. Not used on Fools/OldHotel (those use the 200-stud FakeOffset path).
- `Util.GodApply(On)` does the lowering; a per-frame "god hold" guard re-applies it when HipHeight > 1 (report 2026-12: god mode did nothing, Rush killed; client scripts in the new dump were unchanged, cause never confirmed, so a warn `god mode: hip height was ...` is printed when something resets it).
- New April-fools floor `Fools26` ("Rush mode") is treated as a normal floor by the script.
