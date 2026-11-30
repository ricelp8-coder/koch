#!/usr/bin/env python3
"""Syntax check for the Luau scripts without a Luau compiler.
Rewrites Luau-only bits (compound assignment, continue) and parses with luaparse (Lua 5.3).
  python3 .claude/tools/lint.py Legacy_TD [Dumper ...] [--scope]   # default: all game scripts; --scope lists undefined names
Installs luaparse into .claude/tools/node_modules on first use (needs npm)."""
import re, sys, subprocess, tempfile, os
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]

def pre(s):
    # syntax check only: `x += a * b` becomes `x = x + a * b`, precedence does not matter here
    s = re.sub(r'([A-Za-z_][\w\.]*(?:\[[^\]\n]*\])*)\s*(\+|-|\*|/|\.\.)=\s*', r'\1 = \1 \2 ', s)
    return re.sub(r'\bcontinue\b', 'local _c_ = 0', s)

JS = """const fs=require('fs'),lp=require('luaparse');const f=process.argv[1];const src=fs.readFileSync(f,'utf8');
try{lp.parse(src,{luaVersion:'5.3',comments:false,locations:true});console.log('OK');}
catch(e){console.log('SYNTAX ERROR '+e.message);process.exit(1);}"""

def main():
    if not (HERE / "node_modules" / "luaparse").exists():
        subprocess.run(["npm", "install", "--prefix", str(HERE), "luaparse", "--silent", "--no-audit", "--no-fund"], check=True)
    flags = [a for a in sys.argv[1:] if a.startswith("--")]
    names = [a for a in sys.argv[1:] if not a.startswith("--")] or ["Legacy_TD", "Cameraman_TD", "Sorcerer_TD", "Doors", "Dumper"]
    bad = 0
    for n in names:
        src = pre((ROOT / n).read_text(encoding="utf-8"))
        with tempfile.NamedTemporaryFile("w", suffix=".lua", delete=False, encoding="utf-8") as t:
            t.write(src)
        r = subprocess.run(["node", "-e", JS, t.name], capture_output=True, text=True, env={**os.environ, "NODE_PATH": str(HERE / "node_modules")})
        out = (r.stdout + r.stderr).strip()
        if r.returncode == 0 and "--scope" in flags:
            r2 = subprocess.run(["node", str(HERE / "scope.js"), t.name], capture_output=True, text=True, env={**os.environ, "NODE_PATH": str(HERE / "node_modules")})
            out += " | scope: " + ((r2.stdout + r2.stderr).strip() or "clean")
        os.unlink(t.name)
        print(f"{n}: {out}")
        bad += r.returncode != 0
    sys.exit(1 if bad else 0)

main()
