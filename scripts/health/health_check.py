"""Claude 定期健檢:量測 token 常駐成本、肥大檔案、無用 skill/hook,產出報告並推播摘要。
用法: python -X utf8 health_check.py [--days 30] [--no-notify] [--out-dir DIR]
      [--claude-home DIR] [--projects-dir DIR] [--proposals-dir DIR] [--designs-dir DIR]
輸出: 預設 C:\\Users\\USER\\.claude\\docs\\metrics\\health\\<日期>.md 與 history.jsonl(趨勢)
C4 另掃各專案的 docs\\designs(目錄樣式在 <claude-home>\\scripts\\health\\design_dirs.json)。
只讀 .claude 設定;唯一寫入:報告目錄。不會修改或刪除任何設定、skill、hook。
"""
import argparse, datetime, glob, json, os, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor

import repeat_failures

ROOT = r"C:\Users\USER\.claude"
HERE = os.path.dirname(os.path.abspath(__file__))
MEM = r"D:\onedream\30-39 Resources\Claude Memory\MEMORY.md"
DONE_WORDS = ("已併入", "已執行", "已落地", "已實作", "已結案", "已套用", "已核准並實作")

def size(p: str) -> int:
    """檔案位元組數;檔案不存在回 0。"""
    return os.path.getsize(p) if os.path.exists(p) else 0


def lines(p: str) -> int:
    """檔案行數;檔案不存在回 0。"""
    if not os.path.exists(p):
        return 0
    return sum(1 for _ in open(p, encoding="utf8", errors="ignore"))

def stale_proposal_files(dirs: list[str], now: float | None = None, days: int = 14,
                         require_status: bool = False) -> list[str]:
    """找出過期未結案的提案檔。

    Args:
        dirs: 要掃的目錄清單(只掃各目錄第一層的 *.md;目錄不存在就略過)。
        now: 現在時間的 epoch 秒數;None 表示用系統時間。
        days: 修改時間早於幾天前才算過期。
        require_status: True 時前 5 行沒有「狀態」二字的檔不算(專案的 docs\\designs
            也放派工單等非 T8 文件,沒有狀態行就無從判斷是否結案)。

    Returns:
        前 5 行不含結案字樣、且已過期的檔名(不含路徑),依檔名排序。
    """
    cut = (now if now is not None else time.time()) - days * 86400
    names = []
    for d in dirs:
        for p in glob.glob(os.path.join(d, "*.md")):
            if os.path.getmtime(p) >= cut:
                continue
            with open(p, encoding="utf8", errors="ignore") as fh:
                top = "".join(fh.readline() for _ in range(5))
            if require_status and "狀態" not in top:
                continue
            if not any(w in top for w in DONE_WORDS):
                names.append(os.path.basename(p))
    return sorted(names)


def project_design_dirs(config_path: str, skip: list[str]) -> list[tuple[str, str]]:
    """依設定檔的 glob 找出各專案的設計文件目錄。

    Args:
        config_path: design_dirs.json 路徑,內容為 {"globs": ["<專案根樣式>/docs/designs", ...]};
            檔案不存在回空清單(測試用的假 claude-home 就沒有這個檔)。
        skip: 已另外掃過的目錄(例如 .claude 自己的 docs/designs),比對時不分大小寫,避免重複計算。

    Returns:
        (專案資料夾名稱, 目錄絕對路徑) 清單,依路徑排序、去重。
    """
    if not os.path.exists(config_path):
        return []
    with open(config_path, encoding="utf8") as fh:
        globs = json.load(fh).get("globs", [])
    seen = {os.path.normcase(os.path.abspath(s)) for s in skip}
    out: list[tuple[str, str]] = []
    for pattern in globs:
        for d in glob.glob(pattern):
            key = os.path.normcase(os.path.abspath(d))
            if key in seen or not os.path.isdir(d):
                continue
            seen.add(key)
            project = os.path.basename(os.path.dirname(os.path.dirname(os.path.abspath(d))))
            out.append((project, os.path.abspath(d)))
    return sorted(out, key=lambda x: x[1].lower())

def rule_audit(projects_dir: str, out_dir: str, today: str, offline: bool) -> dict | None:
    """以子行程跑守衛規則稽核(近 7 天),讀回摘要。

    Args:
        projects_dir: 對話紀錄目錄。
        out_dir: 報告目錄(rules-<日期>.md 也寫在這裡)。
        today: 今天日期字串,用來命名暫存摘要。
        offline: 是否加 --offline。

    Returns:
        摘要 dict;子行程失敗、逾時或摘要讀不到時回 None(健檢照常產出,R0 記 1)。
    """
    tmp = os.path.join(out_dir, f"_rules-{today}.json")
    cmd = [sys.executable, "-X", "utf8", os.path.join(HERE, "rule_audit.py"), "--days", "7",
           "--projects-dir", projects_dir, "--rules", os.path.join(HERE, "rules.json"),
           "--out-dir", out_dir, "--json", tmp] + (["--offline"] if offline else [])
    try:
        proc = subprocess.run(cmd, check=False, timeout=900, stdout=subprocess.DEVNULL)
        if proc.returncode != 0:
            return None
        with open(tmp, encoding="utf8") as fh:
            return json.load(fh)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def rule_checks(home: str, projects_dir: str, scripts: str) -> list[str]:
    """跑規則檔檢查、每月清單、對話違規掃描,回傳要放進報告的行。

    Args:
        home: 要檢查的 .claude 目錄。
        projects_dir: 對話紀錄目錄。
        scripts: 檢查腳本所在的 scripts 目錄。

    Returns:
        每支一個小節;跑不起來的寫明原因,健檢照常產出。
    """
    jobs = (("規則檔文字", ["rule_text_lint.py", "--root", home]),
            ("每月檢查清單", ["monthly_audit.py", "--root", home]),
            ("近 7 天對話裡的違規", [os.path.join("health", "transcript_rules.py"), "--days", "7",
                                     "--show", "0", "--projects-dir", projects_dir]))

    def run(args: list[str]) -> str:
        """跑一支檢查,回傳它印的文字或失敗原因。"""
        cmd = [sys.executable, "-X", "utf8", os.path.join(scripts, args[0]), *args[1:]]
        try:
            done = subprocess.run(cmd, check=False, timeout=300, capture_output=True)
        except (OSError, subprocess.TimeoutExpired) as error:
            return f"沒有跑成:{error}"
        text = done.stdout.decode("utf-8", "replace").strip("\r\n")
        why = done.stderr.decode("utf-8", "replace")
        # 這幾支找到違規時結束碼是 1;中途出錯也是 1,要看 stderr 才分得出來
        if text and done.returncode in (0, 1) and "Traceback" not in why:
            return text
        return f"{text}\n沒有跑成(結束碼 {done.returncode}):{why[-300:]}".lstrip("\n")

    with ThreadPoolExecutor(len(jobs)) as pool:
        outputs = list(pool.map(run, [args for _, args in jobs]))
    md: list[str] = []
    for (title, _), text in zip(jobs, outputs):
        md += [f"### {title}", "", "```text", *text.splitlines(), "```", ""]
    return md


checks = []  # (id, 名稱, 實測, 門檻, 狀態, 建議);實測為 None = 無資料,算 OK
def chk(
    cid: str,
    name: str,
    val: float | None,
    limit: float,
    tip: str,
    higher_bad: bool = True,
) -> None:
    """登記一項檢查;超標記 WARN,val 為 None 算 OK。"""
    bad = False if val is None else (val > limit if higher_bad else val < limit)
    checks.append((cid, name, val, limit, "WARN" if bad else "OK", tip if bad else ""))

def main() -> None:
    """執行健檢並輸出報告。"""
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--no-notify", action="store_true")
    ap.add_argument("--claude-home", default=ROOT)
    ap.add_argument("--out-dir")
    ap.add_argument("--projects-dir")
    ap.add_argument("--proposals-dir")
    ap.add_argument("--designs-dir")
    ap.add_argument("--offline", action="store_true",
                    help="守衛規則稽核不抓網路、不跑依據指令(測試用)")
    a = ap.parse_args()
    root = a.claude_home
    OUT = a.out_dir or os.path.join(root, "docs", "metrics", "health")
    projects_dir = a.projects_dir or os.path.join(root, "projects")
    proposals_dir = a.proposals_dir or os.path.join(root, "docs", "proposals")
    designs_dir = a.designs_dir or os.path.join(root, "docs", "designs")
    TH = json.load(open(os.path.join(HERE, "thresholds.json"), encoding="utf8"))
    os.makedirs(OUT, exist_ok=True)
    today = datetime.date.today().isoformat()
    checks.clear()

    # 1) transcript 使用量
    scan_json = os.path.join(OUT, f"_scan-{today}.json")
    subprocess.run(
        [sys.executable, "-X", "utf8", os.path.join(HERE, "usage_scan.py"),
         "--days", str(a.days), "--projects-dir", projects_dir, "--json", scan_json],
        check=True, stdout=subprocess.DEVNULL)
    scan = json.load(open(scan_json, encoding="utf8"))
    audit = rule_audit(projects_dir, OUT, today, a.offline)

    # 2) hooks
    st = json.load(open(os.path.join(root, "settings.json"), encoding="utf8"))
    stop_n = sum(len(m["hooks"]) for m in st.get("hooks", {}).get("Stop", []))

    # 3) 檔案肥大
    harness = {os.path.basename(p): size(p)
               for p in glob.glob(os.path.join(root, "harness", "*.md"))}
    logs = {os.path.relpath(p, root): size(p)
            for p in glob.glob(os.path.join(root, "hooks", "*.log"))}
    baks = [os.path.relpath(p, root)
            for p in glob.glob(os.path.join(root, "**", "*.bak*"), recursive=True)
            if "plugins" not in p and "projects" not in p and "file-history" not in p]

    chk("T1", "CLAUDE.md 位元組", size(os.path.join(root, "CLAUDE.md")), TH["claude_md_bytes"],
        "每個 session 常駐;砍到只剩鐵律與路由")
    chk("T2", "MEMORY.md 行數", lines(MEM), TH["memory_index_lines"], "超過硬上限,降級或合併條目")
    chk("T3", "常駐 skill 清單字元(中位數)", scan["skill_listing_chars_median"] or 0,
        TH["skill_listing_chars"], "停用重複/沒在用的 skill 與 plugin")
    chk("T4", "第一回合 context tokens(中位數)", scan["first_turn_context_median"] or 0,
        TH["first_turn_tokens"], "常駐內容過肥:skill、MCP、CLAUDE.md、hook 注入")
    chk("T5", "41-lessons.md 行數", lines(os.path.join(root, "harness", "41-lessons.md")),
        TH["lessons_lines"], "照 40-evolution §4 蒸餾,舊條目移封存")
    big = {k: v for k, v in harness.items()
           if v > TH["harness_file_bytes"] and not k.startswith("41-")}
    chk("T6", "超大 harness 規則檔數", len(big), 0,
        "超標:" + ", ".join(f"{k} {v//1024}KB" for k, v in big.items()))
    chk("T7", f"{a.days} 天沒用過的使用者 skill 數", len(scan["user_skills_never_used"]),
        TH["unused_skills"],
        "考慮移到 skill-archive:" + ", ".join(scan["user_skills_never_used"][:12]))
    chk("T8", "每 session 派 subagent 數(中位數)", scan.get("dispatch_median"),
        TH["subagents_per_session"],
        "多數 session 都在派工:檢查小任務有沒有走 10-dispatch §0.5 快速通道")
    chk("M1", f"{a.days} 天主對話改檔中 harness 的百分比", scan.get("harness_edit_pct"),
        TH["harness_edit_pct"],
        "維護 harness 花掉太多:先停新增規則與 hook,只修壞掉的,並刪掉 30 天沒觸發的規則")
    chk("U2", "Stop hook 數", stop_n, TH["stop_hooks"], "Stop 每回合都跑,合併成一支")
    biglogs = {k: v for k, v in logs.items() if v > TH["log_bytes"]}
    chk("D1", "超過門檻的 hook log 數", len(biglogs), 0,
        "加輪替:" + ", ".join(f"{k} {v//1024}KB" for k, v in biglogs.items()))
    chk("D2", ".bak 備份檔數", len(baks), TH["bak_files"], "已有 git 版控,備份檔可清")
    chk("C1", "Opus 主對話每次呼叫 context(中位數)", scan.get("main_ctx_median_opus"),
        TH["main_ctx_median_opus"], "主對話 context 過肥:提早 /compact 或拆 session")
    chk("C2", f"{a.days} 天 general-purpose 派工數", scan.get("general_purpose_dispatches"),
        TH["general_purpose_dispatches"], "改派工具白名單的 agent(scout、implementer)")
    chk("C3", f"{a.days} 天非 sonnet 的 verifier 派工數",
        scan.get("non_sonnet_verifier_dispatches"), TH["non_sonnet_verifier_dispatches"],
        "verifier 一律用 sonnet,派工時不覆寫 model")
    stale = stale_proposal_files([proposals_dir, designs_dir])
    for project, d in project_design_dirs(
            os.path.join(root, "scripts", "health", "design_dirs.json"),
            [proposals_dir, designs_dir]):
        stale += [f"{project}/{n}" for n in stale_proposal_files([d], require_status=True)]
    more = f"(共 {len(stale)} 份,只列前 8)" if len(stale) > 8 else ""
    chk("C4", "過期未結案提案與設計文件數", len(stale), TH["stale_proposals"],
        "超過 14 天狀態沒改成已實作或已結案:已上線就改狀態行,否則執行、併入或撤回"
        + more + ":" + ", ".join(stale[:8]))
    got = (lambda k: audit.get(k)) if audit else (lambda k: None)
    chk("R0", "守衛規則稽核失敗", 0 if audit else 1, TH["rule_audit_failed"],
        "手動跑 scripts\\health\\rule_audit.py 看錯誤訊息")
    chk("R1", "依據要重新確認的守衛規則數", got("premise_flags"), TH["rule_premise_flags"],
        "看 rules 報告:依據不成立就改寫或停用規則;更新紀錄條目確認無關,就把 verified_version 往後推")
    chk("R2", "未登錄的守衛訊息數(7 天)", got("unregistered"), TH["unregistered_guard_hits"],
        "新守衛或訊息改過字:加進 scripts\\health\\rules.json")
    chk("R3", "單一守衛規則一週最多觸發數", got("max_weekly_hits"), TH["rule_weekly_hits"],
        f"最多的是 {got('top_rule')}:看 rules 報告的抽樣,誤報多就收窄或停用")

    # 趨勢
    hist_p = os.path.join(OUT, "history.jsonl")
    prev = None
    if os.path.exists(hist_p):
        rows = [json.loads(l) for l in open(hist_p, encoding="utf8") if l.strip()]
        prev = rows[-1] if rows else None
    cur = {"date": today, **{c[0]: c[2] for c in checks}}
    with open(hist_p, "a", encoding="utf8") as f:
        f.write(json.dumps(cur, ensure_ascii=False) + "\n")

    warn = [c for c in checks if c[4] == "WARN"]
    shown = lambda v: "無資料" if v is None else v
    md = [f"# Claude 健檢 {today}", "",
          f"範圍:最近 {a.days} 天、{scan['sessions']} 個 session(排除評測/暫存工作區)。"
          f"WARN {len(warn)}/{len(checks)}。", "",
          "| ID | 項目 | 實測 | 門檻 | 上次 | 狀態 | 建議 |", "|---|---|---|---|---|---|---|"]
    for c in checks:
        last = shown(prev.get(c[0], '-')) if prev else '-'
        md.append(f"| {c[0]} | {c[1]} | {shown(c[2])} | {c[3]} | {last} | {c[4]} | {c[5]} |")
    md += ["", "## 使用量", "",
           "skill 呼叫:" + ", ".join(f"{k}×{n}" for k, n in scan["skills_used"][:20]),
           "", "subagent:" + ", ".join(f"{k}×{n}" for k, n in scan["agents"]),
           "", f"派工分布:平均 {shown(scan.get('dispatch_mean'))}、"
               f"中位數 {shown(scan.get('dispatch_median'))}、"
               f"第 90 百分位 {shown(scan.get('dispatch_p90'))}、"
               f"超過 20 次派工的 session {shown(scan.get('sessions_over_20'))} 個",
           "", "守衛規則:" + (f"{audit['messages']} 則訊息,明細見 {audit['report']}"
                             if audit else "稽核失敗,見 R0"),
           "", "harness 引用:" + ", ".join(f"{k}×{n}" for k, n in scan["harness_refs"][:12]),
           "", f"tokens:cache_read {scan['tokens'].get('cache_read_input_tokens', 0):,}"
               f" / cache_write {scan['tokens'].get('cache_creation_input_tokens', 0):,}"
               f" / output {scan['tokens'].get('output_tokens', 0):,}",
           "", f"## 近 {a.days} 天跨對話重犯的錯誤(候選:做成檢查,見 40-evolution §4)", "",
           *repeat_failures.table(repeat_failures.repeats(projects_dir, a.days), 8),
           "", "## 規則檔與規則遵守情形", "",
           *rule_checks(root, projects_dir, os.path.dirname(HERE)),
           "> 本報告只量測、不修改。要動 CLAUDE.md、settings.json、agents 屬紅區,照 harness\\40-evolution.md 提案。"]
    rp = os.path.join(OUT, f"{today}.md")
    open(rp, "w", encoding="utf8").write("\n".join(md) + "\n")
    os.remove(scan_json)
    print(rp); print(f"WARN {len(warn)}/{len(checks)}: " + ", ".join(c[0] for c in warn))

    if not a.no_notify:
        msg = (f"〔推播〕{'💬' if warn else '✅'} Claude 健檢 WARN {len(warn)}/{len(checks)}:"
               + ",".join(c[0] for c in warn[:8]))
        payload = json.dumps(
            {"hook_event_name": "Stop", "last_assistant_message": msg}, ensure_ascii=False)
        subprocess.run(["pwsh", "-NoProfile", "-File",
                        os.path.join(root, "hooks", "notify-phone.ps1")],
                       input=payload.encode("utf8"), timeout=30)

if __name__ == "__main__":
    main()
