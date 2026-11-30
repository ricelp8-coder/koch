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
- Placement param (3rd element): always 1. A recorded 3 (also 5, 7) gets rejected by the server (Chef stopped placing).
- Anti-cheat: a `__namecall` hook or a `newcclosure` wrapper made the server ignore actions. Only plain Lua wrappers over addToQueue.
- `MultiboxFramework` is MoonSec-obfuscated: dumping its table crashes the client (Dumper skips it).
- Stunned troops move to `workspace.StunnedTroops` (UTK has no stun protection below level 4); keep them alive in `TR.live`.
- Macro v2: `{v=2, replay="Hybrid"|"Money"|"Time", map, steps=[{t,k,p,n,lv,pr,w,wt,rt,ts,m,c,mode}]}`.
  Macro keys are bound to models via `mc.k2m`; `mc.kFail` marks failed keys; reset in `MT.newMatch`.
- Debug: `LegacyTD/debug.txt` via `DBG`, "Copy Debug Log" button, SNAP every 5 s. Server notifications are logged as `SERVER <kind>: <text>`.
- OPEN: Chef T7 point (-49.97, 4.70, -99.94) is rejected (ok=true, plenty of money, "no unit seen"). `MX.around` logs what is
  at the point and `MX.NUDGE` retries nearby after 2 rejections. Need a fresh debug.txt (look for `SERVER` and `around point:` lines).

## Dumper
- `Stage(text)` writes `_progress.txt` (last line shows where it died). Order: scan, remotes.txt, tree, decompile, getgc,
  remote_usage, info.txt, signatures hook, bridges, modules. `HOOK_OUTGOING=false` by default; wrapper is a plain Lua function.
- `bridges.txt` = identifierStorage list, traffic per id, Timeline of the last 300 packets.

## Loader (diamondHub/script)
- Rejects HTML error pages (`looksLikeCode`), 3 retries to GitHub with `?t=`, then jsDelivr mirror, then cached `<Folder>/Hub.lua`.
