"""Python AST 掃描器:語法、未定義名稱、匯入解析、循環匯入、呼叫參數個數、環境變數、hook 輸出契約。

每檔只解析一次,摘要存進快取;跨檔檢查只吃摘要,不重新解析。
"""

from __future__ import annotations

import ast
import builtins
import os
import sys
from pathlib import Path

from core import REPO_ROOT, Cache, Issue

BUILTIN_NAMES: frozenset[str] = frozenset(dir(builtins)) | {
    "__file__", "__name__", "__doc__", "__spec__", "__loader__", "__package__",
    "__builtins__", "__path__", "__annotations__", "__dict__", "__class__", "__module__",
    "__qualname__",
}
STDLIB: frozenset[str] = frozenset(sys.stdlib_module_names)
ENV_FUNCS = {("os", "getenv"), ("os.environ", "get"), ("environ", "get")}


def _sig(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> dict:
    a = fn.args
    pos = [x.arg for x in a.posonlyargs + a.args]
    return {
        "pos": pos,
        "posonly": len(a.posonlyargs),
        "ndef": len(a.defaults),
        "var": a.vararg is not None,
        "kwonly": [x.arg for x in a.kwonlyargs],
        "kwreq": [x.arg for x, d in zip(a.kwonlyargs, a.kw_defaults) if d is None],
        "kw": a.kwarg is not None,
        "deco": bool(fn.decorator_list),
    }


def _in_try_importerror(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> bool:
    cur = parents.get(node)
    while cur is not None:
        if isinstance(cur, ast.Try):
            for h in cur.handlers:
                names = []
                if h.type is None:
                    return True
                for t in (h.type.elts if isinstance(h.type, ast.Tuple) else [h.type]):
                    if isinstance(t, ast.Name):
                        names.append(t.id)
                if {"ImportError", "ModuleNotFoundError", "Exception",
                        "BaseException"} & set(names):
                    return True
        cur = parents.get(cur)
    return False


def _is_toplevel(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> bool:
    cur = parents.get(node)
    while cur is not None:
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            return False
        if (isinstance(cur, ast.If) and isinstance(cur.test, ast.Name)
                and cur.test.id == "TYPE_CHECKING"):
            return False
        cur = parents.get(cur)
    return True


def _const_str(node: ast.AST | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def summarize(source: str) -> dict:
    """把一個 Python 檔解析成可快取的摘要。

    Args:
        source: 檔案內容。

    Returns:
        摘要 dict;語法錯誤時只含 ``syntax`` 欄位。
    """
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return {"syntax": [exc.lineno or 0, f"{exc.msg}"]}
    except ValueError as exc:  # 例如含 NUL 位元組
        return {"syntax": [0, str(exc)]}

    parents: dict[ast.AST, ast.AST] = {}
    for p in ast.walk(tree):
        for c in ast.iter_child_nodes(p):
            parents[c] = p

    bound: set[str] = set()
    loads: dict[str, int] = {}
    star = False
    imports: list[list] = []
    env: list[list] = []
    hook_lits: list[list] = []
    calls: list[list] = []
    alias_mod: dict[str, str] = {}   # 別名 -> 模組
    alias_name: dict[str, list] = {}  # 本地名 -> [模組, 原名]
    defs: dict[str, dict] = {}
    top_names: set[str] = set()
    assign_count: dict[str, int] = {}

    def _top_stmts(body: list[ast.stmt]):
        for st in body:
            yield st
            if isinstance(st, ast.If):
                yield from _top_stmts(st.body)
                yield from _top_stmts(st.orelse)
            elif isinstance(st, ast.Try):
                yield from _top_stmts(st.body)
                for h in st.handlers:
                    yield from _top_stmts(h.body)
                yield from _top_stmts(st.orelse)
                yield from _top_stmts(st.finalbody)
            elif isinstance(st, (ast.With, ast.For, ast.While)):
                yield from _top_stmts(st.body)

    for n in _top_stmts(tree.body):
        if True:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                top_names.add(n.name)
                assign_count[n.name] = assign_count.get(n.name, 0) + 1
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    defs[n.name] = {"line": n.lineno, "kind": "def", "sig": _sig(n)}
                else:
                    defs[n.name] = {"line": n.lineno, "kind": "class"}
            elif isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                for t in targets:
                    for nn in ast.walk(t):
                        if isinstance(nn, ast.Name):
                            top_names.add(nn.id)
                            assign_count[nn.id] = assign_count.get(nn.id, 0) + 1
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                for a in n.names:
                    top_names.add((a.asname or a.name).split(".")[0])

    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, (ast.Store, ast.Del)):
                bound.add(node.id)
            elif node.id not in loads:
                loads[node.id] = node.lineno
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
            for tp in getattr(node, "type_params", []) or []:
                bound.add(tp.name)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            bound.update(node.names)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
            bound.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            bound.add(node.rest)
        elif isinstance(node, ast.TypeAlias) if hasattr(ast, "TypeAlias") else False:
            bound.add(node.name.id)
        elif isinstance(node, ast.Import):
            top = _is_toplevel(node, parents)
            guarded = _in_try_importerror(node, parents)
            for a in node.names:
                local = a.asname or a.name.split(".")[0]
                bound.add(local)
                alias_mod[a.asname or a.name] = a.name
                imports.append([a.name, [], node.lineno, 0, guarded, top])
        elif isinstance(node, ast.ImportFrom):
            top = _is_toplevel(node, parents)
            guarded = _in_try_importerror(node, parents)
            names = []
            for a in node.names:
                if a.name == "*":
                    star = True
                    continue
                bound.add(a.asname or a.name)
                names.append(a.name)
                alias_name[a.asname or a.name] = [node.module or "", a.name, node.level]
            imports.append([node.module or "", names, node.lineno, node.level, guarded, top])
        elif isinstance(node, ast.Subscript):
            v = node.value
            if ((isinstance(v, ast.Attribute) and v.attr == "environ")
                    or (isinstance(v, ast.Name) and v.id == "environ")):
                if isinstance(node.ctx, ast.Load):
                    key = _const_str(node.slice)
                    if key:
                        env.append([key, node.lineno, False])
        elif isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Attribute):
                owner = f.value
                owner_s = (owner.id if isinstance(owner, ast.Name)
                           else f"{owner.value.id}.{owner.attr}"
                           if isinstance(owner, ast.Attribute) and isinstance(owner.value, ast.Name)
                           else "")
                if (owner_s, f.attr) in ENV_FUNCS and node.args:
                    key = _const_str(node.args[0])
                    if key:
                        env.append([key, node.lineno, True])  # .get/getenv 不會拋例外,視為非必填
            has_star = (any(isinstance(a, ast.Starred) for a in node.args)
                        or any(k.arg is None for k in node.keywords))
            if not has_star:
                target = None
                if isinstance(f, ast.Name):
                    target = f.id
                elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
                    target = f"{f.value.id}.{f.attr}"
                if target:
                    calls.append([target, node.lineno, len(node.args),
                                  [k.arg for k in node.keywords]])
        elif isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                ks = _const_str(k)
                if ks in ("hookEventName", "permissionDecision"):
                    vs = _const_str(v)
                    if vs is not None:
                        hook_lits.append([ks, vs, node.lineno])
        elif isinstance(node, ast.comprehension):
            for nn in ast.walk(node.target):
                if isinstance(nn, ast.Name):
                    bound.add(nn.id)
        elif isinstance(node, ast.NamedExpr):
            bound.add(node.target.id)

    undef: list[list] = []
    if not star:
        for name, line in loads.items():
            if name not in bound and name not in BUILTIN_NAMES:
                undef.append([name, line])

    redefined = sorted(n for n, c in assign_count.items() if c > 1)
    return {
        "undef": undef, "imports": imports, "env": env, "hook": hook_lits, "calls": calls,
        "defs": defs, "top": sorted(top_names), "dyn": "__getattr__" in defs or star,
        "alias_mod": alias_mod, "alias_name": alias_name, "redef": redefined,
    }


def scan(files: list[str], cache: Cache) -> dict[str, dict]:
    """取得所有 .py 檔的摘要(先查快取)。"""
    out: dict[str, dict] = {}
    for f in files:
        if not f.endswith(".py"):
            continue
        s = cache.get(f, "py")
        if s is None:
            try:
                src = (REPO_ROOT / f).read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            s = summarize(src)
            cache.put(f, "py", s)
        out[f] = s
    return out


def _resolve_module(
    mod: str, level: int, src: str, pyfiles: set[str], extra_paths: list[str]
) -> str | None:
    """把匯入的模組名對應到專案內的檔案;找不到回傳 None(純字串運算並記憶,避開 pathlib 成本)。"""
    key = (mod, level, src.rpartition("/")[0])
    if key in _RESOLVE_MEMO:
        return _RESOLVE_MEMO[key]
    segs = src.split("/")[:-1]
    if level:
        segs = segs[: len(segs) - (level - 1)] if level > 1 else segs
        search = ["/".join(segs)]
    else:
        search = ["/".join(segs[:k]) for k in range(len(segs), 0, -1)] + extra_paths + [""]
    tail = mod.replace(".", "/") if mod else ""
    found = None
    for d in search:
        stem = f"{d}/{tail}" if d and tail else (d or tail)
        if not stem:
            continue
        if f"{stem}.py" in pyfiles:
            found = f"{stem}.py"
            break
        if f"{stem}/__init__.py" in pyfiles:
            found = f"{stem}/__init__.py"
            break
    _RESOLVE_MEMO[key] = found
    return found


_RESOLVE_MEMO: dict[tuple[str, int, str], str | None] = {}


def _installed(mod: str, cache_found: dict[str, bool]) -> bool:
    top = mod.split(".")[0]
    if top in STDLIB:
        return True
    if top not in cache_found:
        import importlib.util
        try:
            ok = importlib.util.find_spec(top) is not None
        except (ImportError, ValueError):
            ok = False
        if not ok and sys.flags.no_site:
            # 以 -S 啟動時 site-packages 不在 sys.path:直接看目錄,不付 site 的啟動成本
            import glob
            import sysconfig
            for key in ("purelib", "platlib"):
                d = sysconfig.get_paths().get(key, "")
                if d and (os.path.isdir(os.path.join(d, top))
                          or glob.glob(os.path.join(d, top + ".*"))):
                    ok = True
                    break
        cache_found[top] = ok
    return cache_found[top]


def check(summ: dict[str, dict], cfg: dict) -> tuple[list[Issue], dict[str, list[str]]]:
    """執行所有 Python 靜態檢查。

    Returns:
        (問題清單, 專案內模組匯入圖)。
    """
    issues: list[Issue] = []
    pyfiles = set(summ)
    extra = cfg.get("py_paths", [])
    optional_mods = set(cfg.get("optional_modules", []))
    found_cache: dict[str, bool] = {}
    graph: dict[str, list[str]] = {f: [] for f in summ}
    edge_line: dict[tuple[str, str], int] = {}

    for f, s in summ.items():
        if "syntax" in s:
            issues.append(Issue("PY-SYNTAX", f, s["syntax"][0], s["syntax"][1]))
            continue
        for name, line in s["undef"]:
            issues.append(Issue("PY-UNDEF", f, line, f"undefined name '{name}'"))
        local_mod: dict[str, str] = {}
        for mod, names, line, level, guarded, top in s["imports"]:
            target = _resolve_module(mod, level, f, pyfiles, extra)
            if target is None and level == 0:
                # from pkg import submodule 的情況
                if not names or not mod:
                    pass
            if target is None:
                if level or not (_installed(mod, found_cache)
                                 or mod.split(".")[0] in optional_mods):
                    if not guarded:
                        kind = "PY-IMPORT" if level else "PY-DEP"
                        what = ("unresolved import" if level
                                else "module not found (local or installed)")
                        issues.append(Issue(kind, f, line, f"{what} '{'.' * level}{mod}'"))
                continue
            if top:
                graph[f].append(target)
                edge_line.setdefault((f, target), line)
            tsum = summ.get(target, {})
            if "syntax" in tsum:
                continue
            for n in names:
                sub = _resolve_module(f"{mod}.{n}" if mod else n, level, f, pyfiles, extra)
                if sub:
                    continue
                if n not in tsum.get("top", []) and not tsum.get("dyn"):
                    issues.append(
                        Issue("PY-IMPORT-NAME", f, line, f"'{n}' not defined in {target}")
                    )
            local_mod[mod] = target
        # 參數個數檢查
        for target, line, nargs, kws in s["calls"]:
            sig, where = None, None
            if "." not in target:
                if target in s["defs"] and target not in s.get("redef", []):
                    d = s["defs"][target]
                    sig, where = d.get("sig"), f
                elif target in s["alias_name"]:
                    mod, orig, level = s["alias_name"][target]
                    tf = _resolve_module(mod, level, f, pyfiles, extra)
                    if tf and tf in summ and orig not in summ[tf].get("redef", []):
                        d = summ[tf].get("defs", {}).get(orig)
                        if d:
                            sig, where = d.get("sig"), tf
            else:
                head, attr = target.split(".", 1)
                mod = s["alias_mod"].get(head)
                if mod:
                    tf = _resolve_module(mod, 0, f, pyfiles, extra)
                    if tf and tf in summ and attr not in summ[tf].get("redef", []):
                        d = summ[tf].get("defs", {}).get(attr)
                        if d:
                            sig, where = d.get("sig"), tf
            if not sig or sig.get("deco"):
                continue
            msg = _arity_problem(sig, nargs, kws)
            if msg:
                issues.append(Issue("PY-ARITY", f, line, f"{target}(): {msg}"))

    issues += _cycles(graph, edge_line)
    return issues, graph


def _arity_problem(sig: dict, nargs: int, kws: list[str]) -> str | None:
    pos: list[str] = sig["pos"]
    if not sig["var"] and nargs > len(pos):
        return f"{nargs} positional args, accepts {len(pos)}"
    filled = set(pos[:nargs])
    allowed_kw = set(pos[sig["posonly"]:]) | set(sig["kwonly"])
    for k in kws:
        if k not in allowed_kw and not sig["kw"]:
            return f"unexpected keyword '{k}'"
        if k in filled:
            return f"multiple values for '{k}'"
        filled.add(k)
    required = pos[: len(pos) - sig["ndef"]]
    missing = [p for p in required if p not in filled and p not in ("self", "cls")]
    if missing:
        return f"missing arg '{missing[0]}'"
    miss_kw = [k for k in sig["kwreq"] if k not in filled]
    if miss_kw:
        return f"missing keyword '{miss_kw[0]}'"
    return None


def _cycles(graph: dict[str, list[str]], edge_line: dict[tuple[str, str], int]) -> list[Issue]:
    """Tarjan 強連通分量:大小 >1 或自我匯入即為循環匯入。"""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on: set[str] = set()
    out: list[Issue] = []
    counter = [0]
    sys.setrecursionlimit(max(10000, sys.getrecursionlimit()))

    def strong(v: str) -> None:
        """Tarjan 演算法的遞迴步驟:從 v 出發找強連通元件。"""
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        for w in graph.get(v, []):
            if w not in index:
                strong(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on.discard(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1 or v in graph.get(v, []):
                comp.sort()
                a = comp[0]
                b = next((x for x in graph[a] if x in comp), comp[-1])
                chain = " -> ".join(Path(x).stem for x in comp) + f" -> {Path(a).stem}"
                out.append(Issue("PY-CYCLE", a, edge_line.get((a, b), 0), f"import cycle {chain}"))

    for v in list(graph):
        if v not in index:
            strong(v)
    return out
