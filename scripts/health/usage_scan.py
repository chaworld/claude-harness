"""Claude 健檢:掃最近 N 天 transcript,量 skill/agent/hook/harness 的實際使用與 token 成本。
用法: python -X utf8 usage_scan.py [--days 30] [--json out.json] [--projects-dir DIR]
只讀不寫(除了 --json 指定的輸出檔)。
"""
import argparse, collections, glob, json, math, os, re, statistics, time
from collections.abc import Iterator

ROOT = r"C:\Users\USER\.claude"
HARN = re.compile(
    r"harness[\\/]+([0-9]{2}-[\w-]+\.md)|(CLAUDE\.md)|agents[\\/]+(\w[\w-]*\.md)", re.I)
USAGE_KEYS = (
    "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")


def walk(o: object) -> Iterator[dict]:
    """遞迴走訪巢狀結構,逐一產出其中的 dict。"""
    if isinstance(o, dict):
        yield o
        for v in o.values(): yield from walk(v)
    elif isinstance(o, list):
        for v in o: yield from walk(v)


def read_jsonl(path: str) -> Iterator[object]:
    """逐行讀取 JSONL,壞行略過。"""
    with open(path, encoding="utf8", errors="ignore") as fh:
        for line in fh:
            try: yield json.loads(line)
            except Exception: continue


def main_ctx_median_opus(projects_dir: str, cut: float) -> int | None:
    """主對話(不含 subagents、不含 isSidechain)opus 助理訊息的 context 大小中位數;無樣本回 None。"""
    seen = {}  # message.id -> 各 usage 欄位最大值;沒有 id 的訊息各算一則
    for f in glob.glob(os.path.join(projects_dir, "*", "*.jsonl")):
        if os.path.getmtime(f) < cut:
            continue
        for d in read_jsonl(f):
            if d.get("type") != "assistant" or d.get("isSidechain"):
                continue
            m = d.get("message") or {}
            if "opus" not in str(m.get("model") or "").lower():
                continue
            u = m.get("usage") or {}
            vals = {k: u.get(k) or 0 for k in USAGE_KEYS[:3]}
            cur = seen.setdefault(m.get("id") or f"anon-{len(seen)}", dict.fromkeys(vals, 0))
            for k, v in vals.items(): cur[k] = max(cur[k], v)
    sizes = [sum(v.values()) for v in seen.values()]
    return int(statistics.median(sizes)) if sizes else None


def first_assistant_model(path: str) -> str | None:
    """該 agent 檔時間最早的助理訊息的 model(無 timestamp 時以檔內順序)。"""
    best = None
    for i, d in enumerate(read_jsonl(path)):
        if d.get("type") != "assistant":
            continue
        key = (str(d.get("timestamp") or ""), i)
        if best is None or key < best[0]:
            best = (key, str((d.get("message") or {}).get("model") or ""))
    return best[1] if best else None


def dispatch_counts(projects_dir: str, cut: float) -> tuple[int, int]:
    """回傳 (general-purpose 派工數, 模型不含 sonnet 的 verifier 派工數)。"""
    gp = nonsonnet = 0
    pattern = os.path.join(projects_dir, "*", "*", "subagents", "agent-*.meta.json")
    for mp in glob.glob(pattern):
        if os.path.getmtime(mp) < cut:
            continue
        try:
            with open(mp, encoding="utf8") as fh:
                atype = json.load(fh).get("agentType")
        except Exception: continue
        if atype == "general-purpose":
            gp += 1
        elif atype == "verifier":
            model = first_assistant_model(mp[:-len(".meta.json")] + ".jsonl")
            if model is not None and "sonnet" not in model.lower():
                nonsonnet += 1
    return gp, nonsonnet


def dispatch_stats(counts: list[int]) -> dict:
    """每個 session 派工數的分布摘要。

    Args:
        counts: 每個 session 的 Agent/Task 派工次數。

    Returns:
        dispatch_median、dispatch_mean(四捨五入 2 位)、dispatch_p90(排序後第 ceil(0.9×n) 個)、
        sessions_over_20(派工數大於 20 的 session 數);清單為空時前三項為 None、最後一項為 0。
    """
    if not counts:
        return {
            "dispatch_median": None, "dispatch_mean": None,
            "dispatch_p90": None, "sessions_over_20": 0,
        }
    v = sorted(counts)
    return {
        "dispatch_median": statistics.median(v),
        "dispatch_mean": round(sum(v) / len(v), 2),
        "dispatch_p90": v[math.ceil(0.9 * len(v)) - 1],
        "sessions_over_20": sum(1 for x in v if x > 20),
    }


def edit_kind(path: str, claude_dir: str = ROOT) -> str | None:
    """把改檔目標分成 harness(本設定資料夾)或 project(其他專案)。

    暫存區、對話紀錄、記憶與進度檔不算任何一邊,回 None。

    Args:
        path: Write/Edit 的目標路徑。
        claude_dir: 設定資料夾。

    Returns:
        "harness"、"project" 或 None。
    """
    p = path.replace("\\", "/").lower()
    home = claude_dir.replace("\\", "/").lower().rstrip("/") + "/"
    if p.startswith(home):
        top = p[len(home):].split("/")[0]
        return None if top in ("projects", "progress", "plans") else "harness"
    if not p or "/appdata/local/temp/" in p or "scratchpad" in p or "claude memory/" in p:
        return None
    return "project"


def main() -> None:
    """掃描 transcript 並輸出使用量摘要。"""
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--json")
    ap.add_argument("--projects-dir", default=os.path.join(ROOT, "projects"))
    a = ap.parse_args()
    cut = time.time() - a.days * 86400

    skills = collections.Counter(); agents = collections.Counter()
    reads = collections.Counter(); hook_chars = collections.Counter()
    hook_n = collections.Counter()
    listing_chars = []; first_ctx = []; sessions = 0
    per_session = []  # 每個 session 的派工次數(T8 取中位數用)
    tok = collections.Counter()
    edits = collections.Counter()  # 改檔次數:harness / project

    for f in glob.glob(os.path.join(a.projects_dir, "*", "*.jsonl")):
        if os.path.getmtime(f) < cut or "scratch" in f or "Temp-claude" in f:
            continue  # 排除評測/暫存工作區
        sessions += 1; first = None; n_disp = 0
        for d in read_jsonl(f):
            t = d.get("type")
            if t == "attachment":
                at = d.get("attachment") or {}
                ty = at.get("type", "")
                n = len(json.dumps(at, ensure_ascii=False))
                if "hook" in ty:
                    hook_key = at.get("hookName") or at.get("hookEvent") or ty
                    hook_chars[hook_key] += n; hook_n[hook_key] += 1
                if ty == "skill_listing": listing_chars.append(n)
            if t == "assistant":
                m = d.get("message") or {}
                u = m.get("usage") or {}
                for k in USAGE_KEYS:
                    tok[k] += u.get(k) or 0
                if first is None and u:
                    first = ((u.get("cache_creation_input_tokens") or 0)
                             + (u.get("cache_read_input_tokens") or 0)
                             + (u.get("input_tokens") or 0))
                for c in m.get("content") or []:
                    if c.get("type") != "tool_use": continue
                    nm, inp = c.get("name"), c.get("input") or {}
                    if nm == "Skill": skills[inp.get("skill", "?")] += 1
                    elif nm in ("Agent", "Task"):
                        agents[inp.get("subagent_type", "general-purpose")] += 1; n_disp += 1
                    elif nm in ("Write", "Edit"):
                        kind = edit_kind(str(inp.get("file_path") or ""))
                        if kind: edits[kind] += 1
                    s = json.dumps(inp, ensure_ascii=False)
                    for mm in HARN.finditer(s):
                        reads[next(x for x in mm.groups() if x)] += 1
            if t == "user":
                m = d.get("message") or {}
                s = m.get("content") if isinstance(m.get("content"), str) else ""
                mm = re.search(r"<command-name>/?([\w:-]+)</command-name>", s or "")
                if mm: skills["/" + mm.group(1)] += 1
        if first: first_ctx.append(first)
        per_session.append(n_disp)

    # 已安裝 skill 清單(使用者層 + 啟用中的 plugin)
    inst = sorted(
        os.path.basename(p.rstrip("\\/"))
        for p in glob.glob(os.path.join(ROOT, "skills", "*", ""))
        if os.path.exists(os.path.join(p, "SKILL.md")))
    unused = [s for s in inst if not any(k.split(":")[-1].lstrip("/") == s for k in skills)]
    gp_n, nonsonnet_n = dispatch_counts(a.projects_dir, cut)

    out = {
        "days": a.days, "sessions": sessions,
        "tokens": dict(tok),
        "edits": dict(edits),
        "harness_edit_pct": (round(100 * edits["harness"] / sum(edits.values()), 1)
                             if edits else None),
        "first_turn_context_median": sorted(first_ctx)[len(first_ctx)//2] if first_ctx else None,
        "skill_listing_chars_median": (
            sorted(listing_chars)[len(listing_chars)//2] if listing_chars else None),
        "main_ctx_median_opus": main_ctx_median_opus(a.projects_dir, cut),
        "general_purpose_dispatches": gp_n,
        "non_sonnet_verifier_dispatches": nonsonnet_n,
        **dispatch_stats(per_session),
        "skills_used": skills.most_common(), "user_skills_never_used": unused,
        "agents": agents.most_common(), "harness_refs": reads.most_common(),
        "hook_injection": sorted(
            ((k, hook_n[k], hook_chars[k]) for k in hook_chars), key=lambda x: -x[2]),
    }
    if a.json:
        with open(a.json, "w", encoding="utf8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=1)
    for k, v in out.items():
        print(f"## {k}: {v if not isinstance(v, list) else ''}")
        if isinstance(v, list):
            for row in v[:40]: print("  ", row)


if __name__ == "__main__":
    main()
