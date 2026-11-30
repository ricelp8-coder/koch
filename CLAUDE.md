# koch

Roblox Luau scripts (Cameraman_TD, Sorcerer_TD, Doors, Dumper, RemoteLog) plus the UI libraries in `UI/`.
Game scripts have no file extension; the loader in the diamondHub repo maps `game.GameId` to a file here.

## Defaults

- Skills in `.claude/skills/` are kept minimal to save tokens: `graphify`, `humanizer`, `debugging-and-error-recovery`, `code-review-and-quality`. Use them when they fit.
- Subagent in `.claude/agents/`: `code-reviewer`, for review-type work only.
- Code map for the Luau scripts: `.claude/tools/luamap.py` (graphify's AST pass cannot see extensionless files, so it is not used for them).
  A SessionStart hook prints `.claude/map/KNOWLEDGE.md` + `INDEX.md` at start/resume/compact, a PostToolUse hook rebuilds the map after every edit.
  Before reading a script, look the symbol up: `python3 .claude/tools/luamap.py q NAME -s` (source + callers/callees), `ns NS`, `who NS.field`, `find TEXT`, `chain A B`, `diff [REV]`.
  The same data is mirrored to `graphify-out/graph.json`, so `graphify query/path/explain` work too (use `File::NS.fn` ids for ambiguous names).
  Learned something durable (packet shapes, pitfalls, open bugs)? Put it in `.claude/map/KNOWLEDGE.md`, not only in the chat.
- Syntax check after edits: `python3 .claude/tools/lint.py [File...]`.
- Use `humanizer` when writing prose for the user (README text, release notes).
