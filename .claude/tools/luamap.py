#!/usr/bin/env python3
"""luamap - code map for the koch Luau scripts (extensionless files + UI/*.lua).

graphify's AST pass cannot see extensionless files and knows nothing about the
`NS.fn` namespace-table style used here, so this tool builds the map itself:
functions with line ranges, call graph, state-table fields, strings handed to
remote/instance lookups. Output is committed under .claude/map/ (survives fresh
containers) and mirrored to graphify-out/graph.json so `graphify query` works.

  luamap.py build [--quiet]     rebuild .claude/map/* and graphify-out/graph.json
  luamap.py brief               what a new/compacted session should read first
  luamap.py q NAME [-s]         where is it, who calls it, what it calls (-s prints source)
  luamap.py ns NS               every function and field of a namespace table
  luamap.py who NS.field        readers/writers of a state field
  luamap.py find TEXT           search names, strings, doc lines
  luamap.py chain A B           shortest call path A -> B
  luamap.py diff [REV]          functions touched by `git diff REV` (default HEAD)
  luamap.py outline FILE        functions of one file, in order
  luamap.py check               exit 1 when the map is older than the sources
"""
import sys, os, re, json, hashlib, subprocess, collections, signal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAPDIR = ROOT / ".claude" / "map"
GRAPH = ROOT / "graphify-out" / "graph.json"
SKIP_NAMES = {"CLAUDE.md", "README.md", "LICENSE"}
EXT_CALLS = {"Fire", "FireServer", "InvokeServer", "FindFirstChild", "WaitForChild",
             "FindFirstChildOfClass", "GetService", "FindFirstDescendant", "IsA"}
OPS3 = ("...", "..=", "//=")
OPS2 = ("..", "==", "~=", "<=", ">=", "::", "->", "+=", "-=", "*=", "/=", "%=", "^=", "//")
EXPR_PREV = {"=", "(", ",", "{", "..", "+", "-", "*", "/", "%", "^", "==", "~=", "<", ">", "<=", ">=",
             "[", ":", "+=", "-=", "*=", "/=", "..=", "//", "#"}
EXPR_PREV_NAMES = {"return", "and", "or", "not", "in"}


def source_files():
    out = []
    for p in sorted(ROOT.iterdir()):
        if p.is_file() and p.name not in SKIP_NAMES and not p.name.startswith("."):
            if p.suffix in ("", ".lua", ".luau"):
                try:
                    head = p.read_bytes()[:4096].decode("utf-8")
                except Exception:
                    continue
                if re.search(r"\b(local|function)\b", head):
                    out.append(p)
    for sub in ("UI",):
        d = ROOT / sub
        if d.is_dir():
            out += sorted(x for x in d.iterdir() if x.suffix in (".lua", ".luau"))
    return out


def tokenize(src):
    toks, comments = [], {}
    i, n, line = 0, len(src), 1
    num_re = re.compile(r"0[xX][0-9a-fA-F_]+|\d[\d_]*(?:\.(?!\.)\d*)?(?:[eE][+-]?\d+)?|\.\d+")
    name_re = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
    while i < n:
        c = src[i]
        if c == "\n":
            line += 1; i += 1; continue
        if c in " \t\r":
            i += 1; continue
        if c == "-" and src.startswith("--", i):
            m = re.match(r"--\[(=*)\[", src[i:i + 40])
            if m:
                close = "]" + m.group(1) + "]"
                j = src.find(close, i + len(m.group(0)))
                j = n if j < 0 else j + len(close)
                text = src[i:j]
                comments.setdefault(line, text.split("\n")[0][:120])
                line += text.count("\n"); i = j; continue
            j = src.find("\n", i)
            j = n if j < 0 else j
            comments[line] = src[i + 2:j].strip()
            i = j; continue
        if c in "\"'`":
            q, start, j = c, line, i + 1
            while j < n and src[j] != q:
                if src[j] == "\\":
                    j += 1
                if j < n and src[j] == "\n":
                    line += 1
                j += 1
            toks.append(("str", src[i + 1:j], start)); i = j + 1; continue
        if c == "[":
            m = re.match(r"\[(=*)\[", src[i:i + 40])
            if m:
                close = "]" + m.group(1) + "]"
                j = src.find(close, i + len(m.group(0)))
                j = n if j < 0 else j + len(close)
                text = src[i:j]
                toks.append(("str", text, line)); line += text.count("\n"); i = j; continue
        m = name_re.match(src, i)
        if m:
            toks.append(("name", m.group(0), line)); i = m.end(); continue
        if c.isdigit() or (c == "." and i + 1 < n and src[i + 1].isdigit()):
            m = num_re.match(src, i)
            if m:
                toks.append(("num", m.group(0), line)); i = m.end(); continue
        for L, group in ((3, OPS3), (2, OPS2)):
            if src[i:i + L] in group:
                toks.append(("op", src[i:i + L], line)); i += L; break
        else:
            toks.append(("op", c, line)); i += 1
    return toks, comments


class Frame:
    __slots__ = ("kind", "start", "end", "sline", "eline", "name", "field", "params",
                 "children_named", "transparent", "owner_idx")

    def __init__(self, kind, start, sline):
        self.kind, self.start, self.sline = kind, start, sline
        self.end = self.eline = None
        self.name = self.field = None
        self.params = ""
        self.children_named = 0
        self.transparent = False
        self.owner_idx = None


def is_expr_if(toks, i):
    if i == 0:
        return False
    k, t, _ = toks[i - 1]
    return (k == "op" and t in EXPR_PREV) or (k == "name" and t in EXPR_PREV_NAMES)


def chain_back(toks, f):
    """name chain ending right before `= function` / `function`; returns (names, startidx)."""
    j = f - 1
    if j < 0 or toks[j][:2] != ("op", "="):
        return None, None
    j -= 1
    parts = []
    while j >= 0 and toks[j][0] == "name":
        parts.append(toks[j][1])
        if j - 1 >= 0 and toks[j - 1][0] == "op" and toks[j - 1][1] in (".", ":") and j - 2 >= 0 and toks[j - 2][0] == "name":
            j -= 2
        else:
            break
    if not parts:
        return None, None
    return list(reversed(parts)), j


def parse_params(toks, p):
    """toks[p] is '('; returns param-name string."""
    depth, names, cur_first = 0, [], True
    j = p
    while j < len(toks):
        k, t, _ = toks[j]
        if k == "op" and t in "([{":
            depth += 1
        elif k == "op" and t in ")]}":
            depth -= 1
            if depth == 0:
                break
        elif depth == 1:
            if k == "op" and t == ",":
                cur_first = True
            elif cur_first and (k == "name" or t == "..."):
                names.append(t); cur_first = False
        j += 1
    return ", ".join(names)


def parse_file(path):
    src = path.read_text(encoding="utf-8", errors="replace")
    nlines = src.count("\n") + 1
    toks, comments = tokenize(src)
    lines = src.split("\n")
    tokline = {t[2] for t in toks}
    frames, stack, warn = [], [], []
    for i, (k, t, ln) in enumerate(toks):
        if k != "name":
            continue
        if t == "function":
            fr = Frame("function", i, ln)
            nm = None
            if i + 1 < len(toks) and toks[i + 1][0] == "name":
                parts, j = [], i + 1
                while j < len(toks) and toks[j][0] == "name":
                    parts.append(toks[j][1])
                    if j + 2 < len(toks) and toks[j + 1][0] == "op" and toks[j + 1][1] in (".", ":") and toks[j + 2][0] == "name":
                        j += 2
                    else:
                        break
                nm = parts
                fr.params = parse_params(toks, j + 1) if j + 1 < len(toks) and toks[j + 1][1] == "(" else ""
            else:
                parts, cs = chain_back(toks, i)
                if parts:
                    before = toks[cs - 1] if cs > 0 else None
                    if len(parts) == 1 and before and before[0] == "op" and before[1] in ("{", ","):
                        fr.field = parts[0]
                    else:
                        nm = parts
                if i + 1 < len(toks) and toks[i + 1][1] == "(":
                    fr.params = parse_params(toks, i + 1)
            fr.name = ".".join(nm) if nm else None
            frames.append(fr); stack.append(fr)
        elif t == "if":
            if is_expr_if(toks, i):
                continue
            stack.append(Frame("if", i, ln))
        elif t in ("do", "repeat"):
            stack.append(Frame(t, i, ln))
        elif t in ("end", "until"):
            if not stack:
                warn.append(f"stray '{t}' at L{ln}"); continue
            fr = stack.pop(); fr.end, fr.eline = i, ln
    for fr in stack:
        warn.append(f"unclosed {fr.kind} from L{fr.sline}")
        fr.end, fr.eline = len(toks) - 1, nlines
    funcs = [f for f in frames if f.end is not None]
    # transparent wrappers: anonymous frames that hold >=5 named functions (xpcall(function() ... end), IIFEs)
    for fr in funcs:
        fr.children_named = sum(1 for g in funcs if g.name and g.start > fr.start and g.end <= fr.end)
        span = fr.eline - fr.sline + 1
        if fr.children_named >= 5 and ((fr.name is None and fr.field is None) or span >= 300):
            fr.transparent = True
    # owner per token: outermost non-transparent function frame
    owner = [None] * len(toks)
    fstack, fi = [], 0
    order = sorted(funcs, key=lambda f: f.start)
    for i in range(len(toks)):
        while fstack and fstack[-1].end < i:
            fstack.pop()
        while fi < len(order) and order[fi].start == i:
            fstack.append(order[fi]); fi += 1
        for fr in fstack:
            if not fr.transparent:
                owner[i] = fr; break
    # brace depth
    bdepth, d = [0] * len(toks), 0
    for i, (k, t, _) in enumerate(toks):
        if k == "op" and t == "}":
            d = max(0, d - 1)
        bdepth[i] = d
        if k == "op" and t == "{":
            d += 1

    def doc_for(line):
        txt = []
        l = line - 1
        while l >= 1 and l in comments and l not in tokline:
            txt.append(comments[l]); l -= 1
        txt.reverse()
        d = " ".join(x for x in txt if x and not re.match(r"^[=\-_ ]+$", x))
        if not d and line in comments:
            d = comments[line]
        return d[:140]

    entries = {}
    elist = []
    for fr in funcs:
        if owner[fr.start] is not fr:
            continue
        if fr.transparent:
            continue
        if fr.name is None and (fr.eline - fr.sline + 1 < 5):
            continue
        if fr.name:
            key = fr.name.replace(":", ".")
        else:
            key = f"anon@L{fr.sline}"
        if key in entries:
            entries[key]["shadowed"] = True
            key = f"{key}@L{fr.sline}"
        ctx = lines[fr.sline - 1].strip()[:70]
        e = dict(key=key, file=path.name, a=fr.sline, b=fr.eline, params=fr.params,
                 doc=doc_for(fr.sline), ctx=ctx if not fr.name else "", field=fr.field or "",
                 calls=collections.OrderedDict(), fields={}, ext=[])
        entries[key] = e; elist.append(e)
        fr.owner_idx = e
    # namespaces: top-level `NAME = {`
    spaces = {}
    for i in range(len(toks) - 2):
        k, t, ln = toks[i]
        if k == "name" and owner[i] is None and bdepth[i] == 0 and toks[i + 1][:2] == ("op", "=") and toks[i + 2][:2] == ("op", "{"):
            if i > 0 and toks[i - 1][0] == "op" and toks[i - 1][1] in (".", ":"):
                continue
            if i > 0 and toks[i - 1][2] == ln and not (toks[i - 1][0] == "name" and toks[i - 1][1] == "local"):
                continue
            keys, j, d = [], i + 2, 0
            while j < len(toks):
                kk, tt, _ = toks[j]
                if kk == "op" and tt in "{([":
                    d += 1
                elif kk == "op" and tt in "})]":
                    d -= 1
                    if d == 0:
                        break
                elif d == 1 and kk == "name" and toks[j + 1][:2] == ("op", "=") and toks[j - 1][0] == "op" and toks[j - 1][1] in ("{", ","):
                    keys.append(tt)
                j += 1
            if t not in spaces:
                spaces[t] = dict(name=t, file=path.name, line=ln, end=toks[min(j, len(toks) - 1)][2], keys=keys[:40], local=(i > 0 and toks[i - 1][1] == "local"))
    # refs inside owners
    symbols_ns = set(spaces)
    for i, (k, t, ln) in enumerate(toks):
        fr = owner[i]
        if fr is None or k != "name" or fr.owner_idx is None:
            continue
        if i > 0 and toks[i - 1][0] == "op" and toks[i - 1][1] in (".", ":"):
            continue
        parts, j = [t], i
        while j + 2 < len(toks) and toks[j + 1][0] == "op" and toks[j + 1][1] in (".", ":") and toks[j + 2][0] == "name":
            parts.append(toks[j + 2][1]); j += 2
        nxt = toks[j + 1] if j + 1 < len(toks) else ("", "", 0)
        is_call = nxt[:2] == ("op", "(") or nxt[0] == "str" or nxt[:2] == ("op", "{")
        is_write = nxt[:2] == ("op", "=") or (nxt[0] == "op" and nxt[1] in ("+=", "-=", "*=", "/=", "..="))
        if not is_write and nxt[:2] == ("op", "[") and len(parts) >= 2:
            d, q = 0, j + 1                       # NS.field[key] = value counts as a write to NS.field
            while q < len(toks):
                if toks[q][0] == "op" and toks[q][1] == "[":
                    d += 1
                elif toks[q][0] == "op" and toks[q][1] == "]":
                    d -= 1
                    if d == 0:
                        break
                q += 1
            if q + 1 < len(toks) and toks[q + 1][0] == "op" and (toks[q + 1][1] == "=" or toks[q + 1][1] in ("+=", "-=", "..=")):
                is_write = True
        e = fr.owner_idx
        if len(parts) >= 2:
            ref = parts[0] + "." + parts[1]
            if is_call and len(parts) == 2:
                e["calls"].setdefault(ref, ln)
            elif len(parts) == 2:
                # member read/write; could also be a function passed as callback (resolved later)
                f = e["fields"].setdefault(ref, [0, 0, ln])
                f[1 if is_write else 0] += 1
            else:
                f = e["fields"].setdefault(ref, [0, 0, ln])
                f[1 if (is_write and False) else 0] += 1
            if parts[-1] in EXT_CALLS and is_call and nxt[:2] == ("op", "(") and j + 2 < len(toks) and toks[j + 2][0] == "str":
                s = f"{parts[-1]}:{toks[j + 2][1][:40]}"
                if s not in e["ext"] and len(e["ext"]) < 12:
                    e["ext"].append(s)
        else:
            if is_call:
                e["calls"].setdefault(t, ln)
            else:
                e["fields"].setdefault(t, [0, 0, ln])[0 + (1 if is_write else 0)] += 1
    top_locals = []
    for i, (k, t, ln) in enumerate(toks):
        if k == "name" and t == "local" and owner[i] is None and bdepth[i] == 0 and i + 1 < len(toks) and toks[i + 1][0] == "name" and toks[i + 1][1] != "function":
            top_locals.append(toks[i + 1][1])
    return dict(path=path, nlines=nlines, entries=elist, spaces=spaces, locals=top_locals[:80], warn=warn,
                sha=hashlib.sha1(src.encode()).hexdigest()[:12])


def build_model():
    files = [parse_file(p) for p in source_files()]
    by_key, by_bare = {}, {}
    for fm in files:
        for e in fm["entries"]:
            e["id"] = f"{e['file']}::{e['key']}"
            if e["key"].startswith("anon@"):
                continue
            if "." in e["key"]:
                by_key[(e["file"], e["key"])] = e
            else:
                by_bare[(e["file"], e["key"])] = e
    for fm in files:
        f = fm["path"].name
        for e in fm["entries"]:
            res = collections.OrderedDict()
            for ref, ln in e["calls"].items():
                tgt = by_key.get((f, ref)) if "." in ref else by_bare.get((f, ref))
                if tgt and tgt is not e:
                    res[tgt["id"]] = ln
            for ref in list(e["fields"]):
                tgt = by_key.get((f, ref))
                if tgt and tgt is not e:   # function used as value / callback
                    res.setdefault(tgt["id"], e["fields"][ref][2])
                    del e["fields"][ref]
            # keep fields only for known top-level tables
            e["fields"] = {k: v for k, v in e["fields"].items() if k.split(".")[0] in fm["spaces"]}
            e["callees"] = res
    callers = collections.defaultdict(set)
    for fm in files:
        for e in fm["entries"]:
            for t in e["callees"]:
                callers[t].add(e["id"])
    for fm in files:
        for e in fm["entries"]:
            e["callers"] = sorted(callers.get(e["id"], ()))
    return files


def short(i):
    return i.split("::", 1)[1]


def fmt_entry(e):
    sig = f"{e['key']}({e['params']})" if not e["key"].startswith("anon@") else f"{e['key']} {e['ctx']}"
    s = f"L{e['a']}-{e['b']} {sig}"
    if e["field"]:
        s += f"  [field {e['field']}]"
    if e["doc"]:
        s += f"  -- {e['doc']}"
    lines = [s]
    if e["callees"]:
        lines.append("    -> " + ", ".join(short(x) for x in e["callees"]))
    if e["callers"]:
        lines.append("    <- " + ", ".join(short(x) for x in e["callers"]))
    if e["fields"]:
        lines.append("    fields " + " ".join(f"{k}{'(w)' if v[1] else ''}" for k, v in e["fields"].items()))
    if e["ext"]:
        lines.append("    ext " + " ".join(e["ext"]))
    return lines


def write_map(files):
    MAPDIR.mkdir(parents=True, exist_ok=True)
    for old in MAPDIR.glob("*.md"):
        if old.name not in ("KNOWLEDGE.md",):
            old.unlink()
    idx = ["# Code map (generated by .claude/tools/luamap.py, do not edit)", "",
           "Lookup instead of reading whole files: `python3 .claude/tools/luamap.py q NAME -s`  (also: ns, who, find, chain, diff, outline).",
           "Per-file detail (grep it): .claude/map/<File>.md. Durable notes: .claude/map/KNOWLEDGE.md.", ""]
    for fm in files:
        p = fm["path"]
        rel = p.relative_to(ROOT).as_posix()
        mp = MAPDIR / (rel.replace("/", "_") + ".md")
        body = [f"# {rel}  ({fm['nlines']} lines, {len(fm['entries'])} indexed blocks, sha {fm['sha']})", ""]
        if fm["warn"]:
            body += ["PARSE WARNINGS: " + "; ".join(fm["warn"][:8]), ""]
        body += ["## Namespaces / state tables"]
        for ns in sorted(fm["spaces"].values(), key=lambda s: s["line"]):
            body.append(f"{ns['name']}  L{ns['line']}  keys: {', '.join(ns['keys'])}")
        body += ["", "## Blocks (line order)"]
        for e in fm["entries"]:
            body += fmt_entry(e)
        mp.write_text("\n".join(body) + "\n", encoding="utf-8")
        is_ui = rel.startswith("UI/")
        idx.append(f"## {rel}  {fm['nlines']}L  -> map/{mp.name}" + (f"  !! parse: {fm['warn'][0]}" if fm["warn"] else ""))
        if is_ui:
            idx.append(f"{len(fm['entries'])} blocks (UI library)")
            idx.append("")
            continue
        grouped = collections.defaultdict(list)
        loose = []
        for e in fm["entries"]:
            h = e["key"].split(".")[0] if "." in e["key"] else None
            (grouped[h].append(e) if h in fm["spaces"] else loose.append(e))
        for ns in sorted(fm["spaces"].values(), key=lambda s: s["line"]):
            es = grouped.get(ns["name"], [])
            if not es and not ns["keys"]:
                continue
            a = min([ns["line"]] + [e["a"] for e in es]); b = max([ns["end"]] + [e["b"] for e in es])
            names = ",".join(e["key"].split(".", 1)[1] for e in es)
            keys = ",".join(ns["keys"][:14]) + ("…" if len(ns["keys"]) > 14 else "")
            idx.append(f"{ns['name']} L{a}-{b} {len(es)}fn{' state{' + keys + '}' if keys else ''}" + (f" fns:{names}" if es and len(names) < 110 else (f" fns:{names[:110]}…" if es else "")))
        bare = [e for e in loose if not e["key"].startswith("anon@")]
        anon = [e for e in loose if e["key"].startswith("anon@")]
        if bare:
            idx.append("local fns: " + ", ".join(f"{e['key']}@{e['a']}" for e in bare[:25]) + ("…" if len(bare) > 25 else ""))
        if anon:
            idx.append(f"{len(anon)} anon blocks (loops/callbacks), see map file")
        idx.append("")
    (MAPDIR / "INDEX.md").write_text("\n".join(idx), encoding="utf-8")
    sig = hashlib.sha1("".join(fm["sha"] for fm in files).encode()).hexdigest()
    (MAPDIR / ".stamp").write_text(sig)


def write_graph(files):
    nodes, links, comm, cn = [], [], {}, {}
    def cid(name):
        if name not in comm:
            comm[name] = len(comm); cn[comm[name]] = name
        return comm[name]
    seen = set()
    for fm in files:
        f = fm["path"].name
        rel = fm["path"].relative_to(ROOT).as_posix()
        for ns in fm["spaces"].values():
            nid = f"{f}::{ns['name']}"
            seen.add(nid)
            nodes.append(dict(id=nid, label=ns["name"], source_file=rel, source_location=f"L{ns['line']}", file_type="code",
                              _origin="ast", community=cid(f"{f}:{ns['name']}"), community_name=f"{f}:{ns['name']}",
                              norm_label=ns["name"].lower(), kind="table", fields=ns["keys"]))
        for e in fm["entries"]:
            h = e["key"].split(".")[0] if "." in e["key"] else "(local)"
            nodes.append(dict(id=e["id"], label=e["key"] + "()", source_file=rel, source_location=f"L{e['a']}-{e['b']}",
                              file_type="code", _origin="ast", _callable=True,
                              community=cid(f"{f}:{h}"), community_name=f"{f}:{h}", norm_label=e["key"].lower() + "()",
                              doc=e["doc"], ext=e["ext"]))
            seen.add(e["id"])
    def edge(s, t, rel, ln, rel_file):
        links.append(dict(source=s, target=t, relation=rel, _origin="ast", confidence="EXTRACTED", confidence_score=1.0,
                          context=rel, source_file=rel_file, source_location=f"L{ln}", weight=1.0))
    for fm in files:
        f = fm["path"].name
        rel = fm["path"].relative_to(ROOT).as_posix()
        for e in fm["entries"]:
            h = e["key"].split(".")[0] if "." in e["key"] else None
            if h and f"{f}::{h}" in seen:
                edge(f"{f}::{h}", e["id"], "contains", e["a"], rel)
            for t, ln in e["callees"].items():
                edge(e["id"], t, "calls", ln, rel)
            for fld, v in e["fields"].items():
                ns = fld.split(".")[0]
                if f"{f}::{ns}" in seen:
                    edge(e["id"], f"{f}::{ns}", "writes" if v[1] else "uses", v[2], rel)
    GRAPH.parent.mkdir(exist_ok=True)
    GRAPH.write_text(json.dumps(dict(directed=False, multigraph=False, graph={}, nodes=nodes, links=links, hyperedges=[],
                                      built_at_commit=git("rev-parse", "HEAD").strip()), ensure_ascii=False), encoding="utf-8")
    (GRAPH.parent / ".graphify_labels.json").write_text(json.dumps({str(k): v for k, v in cn.items()}, ensure_ascii=False), encoding="utf-8")


def git(*a):
    try:
        return subprocess.run(["git", "-C", str(ROOT), *a], capture_output=True, text=True).stdout
    except Exception:
        return ""


def load():
    return build_model()


def cmd_build(quiet=False):
    files = load()
    write_map(files); write_graph(files)
    n = sum(len(f["entries"]) for f in files)
    warn = [f"{f['path'].name}: {f['warn'][0]}" for f in files if f["warn"]]
    if not quiet or warn:
        print(f"luamap: {len(files)} files, {n} blocks -> .claude/map/, graphify-out/graph.json" + (("  WARN " + "; ".join(warn)) if warn else ""))


def find_entries(files, name):
    nl = name.lower()
    ex = [e for fm in files for e in fm["entries"] if e["key"].lower() == nl or e["id"].lower() == nl]
    if ex:
        return ex
    return [e for fm in files for e in fm["entries"] if nl in e["key"].lower()][:12]


def cmd_q(name, src=False):
    files = load()
    hits = find_entries(files, name)
    if not hits:
        print("no match; try: find", name); return
    byid = {e["id"]: e for fm in files for e in fm["entries"]}
    for e in hits:
        print(f"{e['file']}  " + "\n".join(fmt_entry(e)))
        if src:
            p = ROOT / e["file"]
            if not p.exists():
                p = ROOT / "UI" / e["file"]
            ls = p.read_text(encoding="utf-8", errors="replace").split("\n")[e["a"] - 1:e["b"]]
            for i, l in enumerate(ls[:160]):
                print(f"{e['a'] + i:5d}  {l}")
            if len(ls) > 160:
                print(f"      … {len(ls) - 160} more lines (L{e['a'] + 160}-{e['b']})")
        print()


def cmd_ns(name):
    files = load()
    for fm in files:
        ns = fm["spaces"].get(name)
        if not ns:
            continue
        print(f"{fm['path'].name} {name} L{ns['line']}  state keys: {', '.join(ns['keys'])}")
        for e in fm["entries"]:
            if e["key"].startswith(name + "."):
                for l in fmt_entry(e):
                    print(l)


def cmd_who(ref):
    files = load()
    ns = ref.split(".")[0]
    for fm in files:
        for e in fm["entries"]:
            v = e["fields"].get(ref)
            if v:
                print(f"{fm['path'].name} L{v[2]:<5} {e['key']:<28} {'READ ' * (v[0] > 0)}{'WRITE' * (v[1] > 0)}  (L{e['a']}-{e['b']})")


def cmd_find(text):
    t = text.lower()
    files = load()
    for fm in files:
        for e in fm["entries"]:
            hay = " ".join([e["key"], e["doc"], e["ctx"], " ".join(e["ext"]), " ".join(e["fields"]), " ".join(e["calls"])]).lower()
            if t in hay:
                print(f"{e['file']} L{e['a']}-{e['b']} {e['key']}  {e['doc'][:80]}")
    r = subprocess.run(["grep", "-nF", "--", text] + [str(f["path"]) for f in files], capture_output=True, text=True).stdout.split("\n")
    for l in r[:25]:
        if l:
            print("grep:", l.replace(str(ROOT) + "/", "")[:200])


def cmd_chain(a, b):
    files = load()
    ents = [e for fm in files for e in fm["entries"]]
    byid = {e["id"]: e for e in ents}
    A = find_entries(files, a); B = {e["id"] for e in find_entries(files, b)}
    for start in A:
        prev, dq = {start["id"]: None}, collections.deque([start["id"]])
        while dq:
            cur = dq.popleft()
            if cur in B:
                path = []
                while cur:
                    path.append(short(cur)); cur = prev[cur]
                print(" -> ".join(reversed(path))); return
            for t in byid[cur]["callees"]:
                if t not in prev:
                    prev[t] = cur; dq.append(t)
    print("no call path")


def cmd_diff(rev="HEAD"):
    files = load()
    out = git("diff", "-U0", rev)
    cur, touched = None, collections.OrderedDict()
    for l in out.split("\n"):
        if l.startswith("+++ b/"):
            cur = l[6:]
        m = re.match(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@", l)
        if m and cur:
            a = int(m.group(1)); n = int(m.group(2) if m.group(2) is not None else 1)
            touched.setdefault(cur, []).append((a, a + max(n, 1) - 1))
    for cur, ranges in touched.items():
        fm = next((f for f in files if f["path"].relative_to(ROOT).as_posix() == cur), None)
        if not fm:
            print(f"{cur}: (not mapped)"); continue
        hit = []
        for e in fm["entries"]:
            if any(not (r1 < e["a"] or r0 > e["b"]) for r0, r1 in ranges):
                hit.append(f"{e['key']} L{e['a']}-{e['b']}")
        print(f"{cur}: " + ("; ".join(hit) if hit else "top-level code only, ranges " + str(ranges[:6])))


def cmd_outline(name):
    for fm in load():
        if fm["path"].name.lower() == name.lower() or fm["path"].stem.lower() == name.lower():
            for e in fm["entries"]:
                print(f"L{e['a']:<5}-{e['b']:<5} {e['key']}({e['params']})  {e['doc'][:70]}")


def cmd_check():
    files = [parse_file(p) for p in source_files()]
    sig = hashlib.sha1("".join(f["sha"] for f in files).encode()).hexdigest()
    st = MAPDIR / ".stamp"
    ok = st.exists() and st.read_text() == sig
    print("map fresh" if ok else "map STALE, run: python3 .claude/tools/luamap.py build")
    sys.exit(0 if ok else 1)


def cmd_brief():
    cmd_build(quiet=True)
    for name in ("KNOWLEDGE.md", "INDEX.md"):
        p = MAPDIR / name
        if p.exists():
            print(p.read_text(encoding="utf-8"))
            print()


def main(argv):
    try:
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    except Exception:
        pass
    if not argv:
        print(__doc__); return
    c, a = argv[0], argv[1:]
    if c == "build": cmd_build("--quiet" in a)
    elif c == "brief": cmd_brief()
    elif c == "q" and a: cmd_q(a[0], "-s" in a)
    elif c == "ns" and a: cmd_ns(a[0])
    elif c == "who" and a: cmd_who(a[0])
    elif c == "find" and a: cmd_find(a[0])
    elif c == "chain" and len(a) >= 2: cmd_chain(a[0], a[1])
    elif c == "diff": cmd_diff(a[0] if a else "HEAD")
    elif c == "outline" and a: cmd_outline(a[0])
    elif c == "check": cmd_check()
    else: print(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
