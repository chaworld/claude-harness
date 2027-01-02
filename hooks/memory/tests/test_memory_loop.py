"""記憶迴圈 hook 與 memory_index 的測試:hook 一律用子行程餵 stdin JSON,環境變數把路徑導到暫存資料夾。"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
HOOKS = os.path.dirname(HERE)
sys.path.insert(0, HOOKS)
# 匯入前就把 log 導走,測試不寫真的 memory-hooks.log
os.environ["MEMORY_HOOK_LOG"] = os.path.join(tempfile.gettempdir(), "memory-hooks-test.log")
import memory_common as mc  # noqa: E402
import memory_index as mi  # noqa: E402
import recall_hook as rh  # noqa: E402

TODAY = dt.date(2026, 12, 1)
HEADER = "# Memory Index\n> ⚠️ = 說明行\n\n"


def note(slug: str, **fm: str) -> tuple[str, str]:
    lines = ["---", f"name: {slug}"]
    meta = {k[5:]: v for k, v in fm.items() if k.startswith("meta_")}
    lines += [f"{k}: {v}" for k, v in fm.items() if not k.startswith("meta_")]
    if meta:
        lines.append("metadata:")
        lines += [f"  {k}: {v}" for k, v in meta.items()]
    lines += ["---", "", "內文"]
    return f"{slug}.md", "\n".join(lines) + "\n"


class Env(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.mem = os.path.join(self.tmp, "Claude Memory")
        self.prog = os.path.join(self.tmp, "progress")
        self.proj = os.path.join(self.tmp, "projects")
        for d in (self.mem, self.prog, self.proj):
            os.makedirs(d)
        self.env = {**os.environ, "MEMORY_HOOK_MEMORY_DIR": self.mem,
                    "MEMORY_HOOK_PROGRESS_DIR": self.prog,
                    "MEMORY_HOOK_LOG": os.path.join(self.tmp, "hooks.log"), "PYTHONUTF8": "1"}

    def write(self, path: str, text: str) -> str:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        return path

    def add(self, slug: str, **fm: str) -> None:
        name, text = note(slug, **fm)
        self.write(os.path.join(self.mem, name), text)

    def hook(self, script: str, payload: object, *args: str, env: dict | None = None,
             timeout: float = 30) -> tuple[int, str, float]:
        raw = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        t = time.monotonic()
        r = subprocess.run([sys.executable, "-X", "utf8", os.path.join(HOOKS, script), *args],
                           input=raw.encode("utf-8"), capture_output=True, env=env or self.env,
                           timeout=timeout)
        return r.returncode, r.stdout.decode("utf-8"), time.monotonic() - t

    def ctx(self, out: str) -> str:
        return json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else ""


class TestCommon(unittest.TestCase):
    def test_frontmatter_nested_top_wins_and_comment(self) -> None:
        text = "---\nupdated: 2026-01-02\nmetadata:\n  type: project\n  updated: 2025-01-01\n" \
               "review_by: 2026-09-22    # 註解\n---\nupdated: 1999-01-01\n"
        fm = mc.parse_frontmatter(text)
        self.assertEqual((fm["updated"], fm["type"], fm["review_by"]),
                         ("2026-01-02", "project", "2026-09-22"))
        self.assertEqual(mc.parse_frontmatter("沒有 frontmatter"), {})

    def test_memory_names(self) -> None:
        s = (r"D:\onedream\30-39 Resources\Claude Memory\a-b.md "
             r"qmd://onedream/30-39-Resources/Claude-Memory/c.md "
             r"C:\Users\USER\.claude\projects\C--\memory\d.md "
             r"D:\onedream\30-39 Resources\Claude Memory\agent-logs\x\e.md")
        self.assertEqual(mc.memory_names(s), ["a-b.md", "c.md", "d.md"])
        self.assertEqual(mc.memory_names(json.dumps({"p": r"Claude Memory\f.md"})), ["f.md"])
        # 2026-12-02 07:03 實際誤報:索引與體檢檔沒有 frontmatter,被當成「沒有查證日」的記憶提醒
        s = (r"D:\onedream\30-39 Resources\Claude Memory\MEMORY.md "
             r"D:\onedream\30-39 Resources\Claude Memory\_每日體檢.md "
             r"D:\onedream\30-39 Resources\Claude Memory\_體檢略過清單.md "
             r"D:\onedream\30-39 Resources\Claude Memory\g.md")
        self.assertEqual(mc.memory_names(s), ["g.md"])

    def test_progress_path_case_insensitive(self) -> None:
        a, b = mc.progress_path(r"C:\Repo\X"), mc.progress_path(r"c:\repo\x\\")
        self.assertEqual(os.path.basename(a)[-11:], os.path.basename(b)[-11:])
        self.assertTrue(a.endswith(".md"))

    def test_recall_re_hits_and_misses(self) -> None:
        import re
        hits = ["我之前是不是寫過 qmd 的設定", "11/23~11/29 工作週報\uff0c參考之前格式", "看的到之前的session嗎",
                "統整我10/12~18做了甚麼 用之前那種條列式", "我對 Mem0 的看法", "上次跑了 e4b 100筆測試"]
        misses = ["在那之前先pull", "剛剛之前的 E2E 數字", "幫我修這個 bug", "之前提到的那個函式"]
        self.assertTrue(all(re.search(mc.RECALL_RE, h) for h in hits))
        self.assertFalse(any(re.search(mc.RECALL_RE, m) for m in misses))


class TestMemoryIndex(Env):
    def run_index(self, *args: str) -> int:
        return mi.main(["--memory-dir", self.mem, "--projects", self.proj,
                        "--today", TODAY.isoformat(), *args])

    def index(self) -> str:
        return open(os.path.join(self.mem, "MEMORY.md"), encoding="utf-8").read()

    def test_rebuild_keeps_order_and_text(self) -> None:
        self.add("b", title="B", description="新描述不覆蓋", updated="2026-10-01")
        self.add("a", title="A", description="a", updated="2026-10-01", review_by="2026-11-01")
        self.add("off", index="false")
        self.add("old", superseded_by='"[[b]]"')
        self.add("n2", title="N2", description="新2", updated="2026-11-02")
        self.add("n1", title="N1", description="新1", updated="2026-11-01")
        self.write(os.path.join(self.mem, "MEMORY.md"), HEADER +
                   "- [B 舊標題](b.md) — 舊 hook\n- [A](a.md) — a ⚠️過期待查(review_by 2026-01-01)\n"
                   "- [Off](off.md) — x\n- [Old](old.md) — y\n- [Gone](gone.md) — z\n")
        self.write(os.path.join(self.mem, "_每日體檢.md"), "# 每日體檢\n")
        self.assertEqual(self.run_index("--write"), 0)
        self.assertEqual(self.index(), HEADER + "- [B 舊標題](b.md) — 舊 hook\n"
                         "- [A](a.md) — a ⚠️過期待查(review_by 2026-11-01)\n"
                         "- [N1](n1.md) — 新1\n- [N2](n2.md) — 新2\n")

    def test_no_change_no_write_and_idempotent(self) -> None:
        self.add("a", title="A", description="a")
        p = self.write(os.path.join(self.mem, "MEMORY.md"), HEADER + "- [A](a.md) — a\n")
        os.utime(p, (1, 1))
        self.assertEqual(self.run_index("--write"), 0)
        self.assertEqual(os.path.getmtime(p), 1)

    def test_empty_index_gets_default_header(self) -> None:
        self.add("a", title="A", description="d")
        self.assertEqual(self.run_index("--write"), 0)
        self.assertTrue(self.index().startswith("# Memory Index\n> ⚠️"))
        self.assertIn("- [A](a.md) — d", self.index())

    def test_missing_dir(self) -> None:
        self.assertEqual(
            mi.main(["--memory-dir", os.path.join(self.tmp, "無"), "--today", "2026-12-01"]), 1)

    def test_report_candidates_broken_and_skip(self) -> None:
        self.add("ref", meta_type="reference", updated="2026-07-01")
        self.add("proj", meta_type="project")  # 沒有日期
        self.add("pref", meta_type="feedback", updated="2026-01-01")  # 偏好不判年齡
        self.add("fresh", meta_type="project", updated="2026-11-20")
        self.add("skipme", meta_type="project", updated="2026-01-01")
        self.add("old", superseded_by="[[不存在]]")
        ts = "2026-11-25T01:00:00Z"
        rows = []
        for slug in ("ref", "ref", "proj", "pref", "fresh", "skipme"):
            path = rf"D:\onedream\30-39 Resources\Claude Memory\{slug}.md"
            rows.append({"type": "assistant", "timestamp": ts, "message": {"content": [
                {"type": "tool_use", "name": "Read", "input": {"file_path": path}}]}})
        rows.append({"type": "assistant", "timestamp": "2026-09-01T00:00:00Z",
                     "message": {"content": [
                         {"type": "tool_use", "name": "Read",
                          "input": {"file_path": r"Claude Memory\proj.md"}}]}})
        self.write(os.path.join(self.proj, "p", "sub", "s.jsonl"),
                   "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n")
        skip = self.write(os.path.join(self.mem, "_體檢略過清單.md"),
                          "# x\n\n- memory-reverify:skipme — y — z\n")
        rep = self.write(os.path.join(self.mem, "_每日體檢.md"), "# 每日體檢\n\n## 提案\n- p\n")
        for _ in range(2):  # 重跑要換掉同一節,不能重複
            self.assertEqual(self.run_index("--report", rep, "--skip-list", skip), 0)
        text = open(rep, encoding="utf-8").read()
        self.assertEqual(text.count(mi.REPORT_HEADING), 1)
        self.assertTrue(text.startswith("# 每日體檢\n\n## 提案\n- p\n\n## 記憶時效"))
        self.assertIn("superseded_by 指向不存在的筆:old → 不存在", text)
        self.assertIn("memory-reverify:ref — 讀過 2 次", text)
        self.assertIn("memory-reverify:proj — 讀過 1 次,查證日 無日期", text)
        for absent in ("reverify:pref", "reverify:fresh", "reverify:skipme"):
            self.assertNotIn(absent, text)
        self.assertIn("- hook 撤除判定日 2026-12-29(還有 28 天)", text)

    def test_hook_counts_and_review(self) -> None:
        log = self.write(os.path.join(self.tmp, "hooks.log"),
                         # 掛載前
                         "2026-11-30 10:00:00,000 INFO memory_loop.read_hook "
                         "read_hook.py:67 提醒 x.md\n"
                         "2026-12-03 10:00:00,000 INFO memory_loop.recall_hook "
                         "recall_hook.py:152 注入 3 筆:['a']\n"
                         "2026-12-04 10:00:00,000 INFO memory_loop.recall_hook "
                         "recall_hook.py:150 命中回想但沒有結果:['b']\n"
                         "垃圾行\n")
        self.write(log + ".1", "2026-12-05 10:00:00,000 INFO memory_loop.recall_hook "
                                "recall_hook.py:152 注入 1 筆:['c']\n")
        counts = mi.hook_counts(log, dt.date(2026, 12, 10))
        self.assertEqual(counts, {"recall_inject": 2, "recall_empty": 1, "read_notice": 0})
        before = "\n".join(mi.hook_review(counts, set(), dt.date(2026, 12, 10)))
        self.assertIn("hook 撤除判定日 2026-12-29(還有 19 天)", before)
        self.assertNotIn("hook-retire", before)
        after = "\n".join(mi.hook_review(counts, set(), dt.date(2026, 12, 29)))
        self.assertIn("hook-retire:read_hook — 提醒 0 次", after)
        self.assertIn("recall_hook 保留:注入 2 次", after)
        skipped = "\n".join(
            mi.hook_review(counts, {"hook-retire:read_hook"}, dt.date(2026, 12, 29)))
        self.assertNotIn("hook-retire:read_hook", skipped)
        # 28 天窗:2026-12-31 的起日是 12-04,12-03 那筆不算
        late = mi.hook_counts(log, dt.date(2026, 12, 31))
        self.assertEqual((late["recall_inject"], late["recall_empty"]), (1, 1))


class TestReadHook(Env):
    def test_superseded_stale_and_quiet(self) -> None:
        self.add("old", superseded_by='"[[new]]"')
        self.add("ref", meta_type="reference", updated="2025-01-01")
        self.add("pref", meta_type="feedback", updated="2025-01-01")
        self.add("due", meta_type="feedback", review_by="2026-01-01")
        rc, out, _ = self.hook("read_hook.py", {"tool_name": "Read", "tool_input": {
            "file_path": os.path.join(self.mem, "old.md")}})
        self.assertEqual(rc, 0)
        self.assertIn("[[new]]", self.ctx(out))
        _, out, _ = self.hook("read_hook.py", {
            "tool_name": "mcp__qmd__get", "tool_input": {"file": "#abc"},
            "tool_response": "qmd://onedream/30-39-Resources/Claude-Memory/ref.md"})
        self.assertIn("ref.md 查證日 2025-01-01", self.ctx(out))
        _, out, _ = self.hook("read_hook.py", {"tool_name": "Read", "tool_input": {
            "file_path": os.path.join(self.mem, "due.md")}})
        self.assertIn("已過 review_by 2026-01-01", self.ctx(out))
        for payload in ({"tool_name": "Read",
                         "tool_input": {"file_path": os.path.join(self.mem, "pref.md")}},
                        {"tool_name": "Read", "tool_input": {"file_path": r"C:\x\y.md"}},
                        "不是 JSON", ""):
            rc, out, _ = self.hook("read_hook.py", payload)
            self.assertEqual((rc, out), (0, ""))


class TestFastPath(Env):
    """快速路徑:無關的事件不載入 memory_common(不會建 log 檔);相關的事件照常處理。"""

    def log_made(self) -> bool:
        return os.path.exists(self.env["MEMORY_HOOK_LOG"])

    def test_irrelevant_events_exit_early(self) -> None:
        ev = {"tool_name": "Write", "tool_input": {"file_path": r"C:\x\y.py", "content": "z"}}
        for script, args in (("read_hook.py", ()), ("progress_hook.py", ("--event", "post-tool"))):
            rc, out, _ = self.hook(script, ev, *args)
            self.assertEqual((rc, out, self.log_made()), (0, "", False), script)

    def test_relevant_events_still_handled(self) -> None:
        self.add("old", superseded_by='"[[new]]"')
        raw = json.dumps({"tool_name": "Read", "tool_input": {
            "file_path": os.path.join(self.mem, "old.md")}}).replace("Memory", "\\u004demory")
        _, out, _ = self.hook("read_hook.py", raw)
        self.assertIn("[[new]]", self.ctx(out))
        path = self.write(os.path.join(self.prog, "a.md"), "# x\n")
        _, out, _ = self.hook("progress_hook.py", {"tool_name": "Edit", "tool_input": {
            "file_path": path.upper()}}, "--event", "post-tool")
        self.assertIn("缺少段落", self.ctx(out))
        self.hook("progress_hook.py", {"tool_name": "Agent", "session_id": "s9", "tool_input": {}},
                  "--event", "post-tool")
        self.assertTrue(os.path.isfile(os.path.join(self.prog, ".state", "s9.json")))


FAKE_QMD = ('''import json, sys, time
q = sys.argv[2]
if q == "sleep":
    time.sleep(10)
print(json.dumps([{"docid": "#ab12", "score": 0.9, "title": "命中 " + q,
                   "file": "qmd://onedream/30-39-Resources/'''
             '''Claude-Memory/x.md"}] if q != "none" else []))
''')


class TestRecallHook(Env):
    def setUp(self) -> None:
        super().setUp()
        self.env["MEMORY_HOOK_QMD"] = self.write(os.path.join(self.tmp, "fake_qmd.py"), FAKE_QMD)

    def test_hit_injects(self) -> None:
        rc, out, _ = self.hook("recall_hook.py", {"prompt": "我之前是不是寫過 qmd 的設定"})
        ctx = self.ctx(out)
        self.assertEqual(rc, 0)
        self.assertTrue(ctx.startswith(mc.RECALL_MARK))
        self.assertIn("#ab12", ctx)
        self.assertNotIn("##ab12", ctx)

    def test_no_trigger_cases(self) -> None:
        for payload in ({"prompt": "幫我修這個 bug"}, {"prompt": "在那之前先pull"},
                        {"prompt": "看 <pasted_content id=\"1\">我之前是不是寫過</pasted_content id=\"1\">"},
                        # 2026-12-01 實際事故:子代理回報以 queued prompt 進來,觸發了回想搜尋
                        {"prompt": "<agent-message from=\"a6fe\">\n  上次跑了 58 passed\n"
                                   "</agent-message>"},
                        {"prompt": "<system-reminder id=\"61a1\">\n我之前是不是寫過\n"
                                   "</system-reminder id=\"61a1\">"},
                        {"prompt": "<task-notification>\n我之前是不是寫過\n"
                                   "</task-notification>"},
                        "", "垃圾"):
            rc, out, _ = self.hook("recall_hook.py", payload)
            self.assertEqual((rc, out), (0, ""))

    def test_correction_only_skips_qmd(self) -> None:
        marker = os.path.join(self.tmp, "qmd_called.txt")
        self.env["MEMORY_HOOK_QMD"] = self.write(
            os.path.join(self.tmp, "marker_qmd.py"),
            f"open({marker!r}, 'w').close()\nprint('[]')\n")
        rc, out, _ = self.hook("recall_hook.py", {"prompt": "你少考慮 CI/CD"})
        self.assertEqual(rc, 0)
        self.assertIn(mc.CORRECTION_MARK, self.ctx(out))
        self.assertNotIn(mc.RECALL_MARK, self.ctx(out))
        self.assertFalse(os.path.exists(marker))

    def test_correction_and_recall_both_emitted_once(self) -> None:
        rc, out, _ = self.hook("recall_hook.py", {"prompt": "不對,我之前是不是寫過 qmd 的設定"})
        ctx = self.ctx(out)
        self.assertEqual(rc, 0)
        self.assertEqual(out.count("additionalContext"), 1)
        self.assertIn(mc.CORRECTION_MARK, ctx)
        self.assertIn(mc.RECALL_MARK, ctx)
        self.assertIn("#ab12", ctx)

    def test_neither_hit_is_silent(self) -> None:
        rc, out, _ = self.hook("recall_hook.py", {"prompt": "幫我列檔案"})
        self.assertEqual((rc, out), (0, ""))

    def test_timeout_is_silent(self) -> None:
        rc, out, sec = self.hook("recall_hook.py", {"prompt": "我之前是不是寫過 sleep"})
        self.assertEqual((rc, out), (0, ""))
        self.assertLess(sec, 8)

    def test_keywords_and_plan(self) -> None:
        self.assertEqual(rh.keywords("我之前是不是寫過 qmd 的設定"), ["qmd", "設定"])
        self.assertEqual(rh.query_plan(["週報彙整"]), ["週報彙整", "週報", "彙整"])


class TestProgressHook(Env):
    CWD = r"C:\Repo\Demo"

    def agent(self, n: int, sid: str = "s1", **extra: str) -> list[str]:
        outs = []
        for _ in range(n):
            rc, out, _ = self.hook(
                "progress_hook.py",
                {"tool_name": "Agent", "session_id": sid, "cwd": self.CWD, **extra},
                "--event", "post-tool")
            self.assertEqual(rc, 0)
            outs.append(out)
        return outs

    def test_nudge_at_20_and_30_only_main_line(self) -> None:
        self.agent(5, agent_id="sub")
        outs = self.agent(30)
        nudges = [i + 1 for i, o in enumerate(outs) if o]
        self.assertEqual(nudges, [20, 30])
        ctx = self.ctx(outs[19])
        self.assertIn(self.own(), ctx)
        self.assertIn("## 阻塞", ctx)

    def own(self, sid: str = "s1") -> str:
        """session 專屬進度檔路徑(放在測試的暫存資料夾)。"""
        return os.path.join(self.prog, os.path.basename(mc.progress_path(self.CWD, sid)))

    def transcript(self, *calls: tuple[str, dict], sidechain: bool = False) -> str:
        """造一份對話紀錄,每個 (工具名, input) 一行。"""
        rows = [{"type": "assistant", "isSidechain": sidechain, "message": {"content": [
            {"type": "tool_use", "name": n, "input": i}]}} for n, i in calls]
        return self.write(os.path.join(self.tmp, "t", "s1.jsonl"),
                          "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))

    def resume(self, transcript: str, source: str = "resume", sid: str = "s1") -> str:
        os.makedirs(os.path.join(self.mem), exist_ok=True)
        rc, out, _ = self.hook("progress_hook.py", {
            "source": source, "cwd": self.CWD, "session_id": sid,
            "transcript_path": transcript}, "--event", "session-start")
        self.assertEqual(rc, 0)
        return self.ctx(out)

    def test_no_nudge_when_own_file_exists_but_nudge_when_only_shared(self) -> None:
        shared = os.path.join(self.prog, os.path.basename(mc.progress_path(self.CWD)))
        self.write(shared, "x")
        self.assertEqual(len([o for o in self.agent(20) if o]), 1)  # 別人的共用檔不算自己的
        self.write(self.own("s2"), "x")
        self.assertEqual([o for o in self.agent(20, "s2") if o], [])
        t = self.transcript(("Write", {"file_path": shared}))  # 沿用舊制共用檔的 session 不重複提醒
        self.assertEqual([o for o in self.agent(20, "s3", transcript_path=t) if o], [])

    def test_only_own_progress_is_injected(self) -> None:
        """2026-12-02 至 12-17 的 39 次注入有 17 次送到不相干的工作:同資料夾共用一份。"""
        mine = self.write(self.own("s1"), "## 目標\n- 我的工作\n## 已完成\n- 甲\n")
        other = self.write(self.own("s2"), "## 目標\n- 別件工作\n## 已完成\n- 乙的細節\n")
        ctx = self.resume(self.transcript(("Write", {"file_path": mine})))
        self.assertIn("- 甲", ctx)
        self.assertNotIn("別件工作", ctx)
        ctx = self.resume(self.transcript(
            ("Read", {"file_path": other}), ("Write", {"file_path": "C:/a.py"})))
        self.assertIn("別件工作", ctx)  # 只列目標一行
        self.assertNotIn("乙的細節", ctx)
        self.assertIn(self.own("s1"), ctx)

    def test_fork_with_new_session_id_keeps_progress(self) -> None:
        mine = self.write(self.own("old1"), "## 目標\n- g\n## 已完成\n- 甲\n")
        self.assertIn("- 甲", self.resume(
            self.transcript(("Edit", {"file_path": mine})), sid="brandnew"))

    def test_last_written_wins_and_deleted_file_is_skipped(self) -> None:
        a = self.write(self.own("a"), "## 已完成\n- 甲\n")
        b = self.write(self.own("b"), "## 已完成\n- 乙\n")
        t = self.transcript(("Write", {"file_path": a}), ("Edit", {"file_path": b}),
                            ("Bash", {"command": "ls"}))
        self.assertIn("- 乙", self.resume(t))
        os.remove(b)
        self.assertIn("- 甲", self.resume(t))

    def test_shell_read_is_not_write(self) -> None:
        """容器重播抓到的缺陷:cat 進度檔 2>/dev/null 被當成寫過。"""
        p = self.write(self.own("other"), "## 目標\n- g\n## 已完成\n- 乙的細節\n")
        for cmd in (f'cat "{p}" 2>/dev/null | head -60',
                    f"head -15 {p}; ls > /tmp/x",
                    f"Get-Content '{p}' 2>$null",
                    f"cat {p} | tee /tmp/copy.txt", f"cat {p}; sed -i s/a/b/ /tmp/other.txt",
                    f"cat {p} > /tmp/copy.txt", f"sed -i s/a/b/ /tmp/o.txt && cat {p}",
                    f"Set-Content D:/o.txt (Get-Content '{p}')",
                    f"P='{p}'; cat \"$P\" | tee /tmp/o; echo x > /tmp/o",
                    f"python -c \"print(open('{p}','r').read())\""):
            self.assertNotIn("乙的細節", self.resume(self.transcript(("Bash", {"command": cmd}))), cmd)
        for cmd in (f'echo x >> "{p}"', f"echo x > {p}", f"Add-Content '{p}' x",
                    f"P=\"{p}\"; sed -i 's/a/b/' \"$P\"",
                    f"sed -i 's/a;b|c/d/' {p}", f"echo x | tee -a {p}",
                    f"$p='{p}'; [IO.File]::WriteAllText($p, 'x')",
                    f"python - <<'E'\nfrom pathlib import Path\n"
                    f"p=Path(\"{p}\")\np.write_text('x')\nE",
                    f"python -c \"open('{p}','a').write('x')\"", f"p='{p}'; echo x >> \"$p\""):
            self.assertIn("乙的細節", self.resume(self.transcript(("Bash", {"command": cmd}))), cmd)

    def test_bad_transcripts_fail_open(self) -> None:
        p = self.write(self.own("other"), "## 目標\n- g\n## 已完成\n- 乙的細節\n")
        self.assertNotIn("乙的細節", self.resume(
            self.transcript(("Write", {"file_path": p}), sidechain=True)))
        bad = os.path.join(self.tmp, "t", "bad.jsonl")
        name = os.path.basename(p)
        for text in ("", "垃圾 " + name, '{"type":"assistant","x":"tool_use" ' + name,
                     json.dumps({"type": "assistant", "message": {"content": [
                         {"type": "tool_use", "name": "Write", "input": None}, name, None]}})):
            self.write(bad, text)
            self.assertNotIn("乙的細節", self.resume(bad))
        self.assertNotIn("乙的細節", self.resume(os.path.join(self.tmp, "不存在.jsonl")))

    def test_scan_time_does_not_grow_with_progress_files(self) -> None:
        """驗收抓到的缺陷:耗時是「進度檔數 × 提到的行數」,檔案變多後會超過 hook 的 10 秒上限。"""
        for i in range(300):
            self.write(self.own(f"f{i}"), "## 目標\n- g\n")
        row = json.dumps({"type": "user", "message": {"content": [
            {"type": "tool_result", "content": self.own("f7") + " " + "x" * 100_000}]}}) + "\n"
        t = self.write(os.path.join(self.tmp, "t", "big.jsonl"), row * 300)  # 約 30MB、300 行提到檔名
        start = time.monotonic()
        self.assertIsNone(
            mc.owned_progress(t) if mc.PROGRESS_DIR == self.prog else self.owned_in(t))
        self.assertLess(time.monotonic() - start, 3)

    def owned_in(self, transcript: str) -> str | None:
        """在測試的暫存進度資料夾上呼叫 owned_progress。"""
        before, mc.PROGRESS_DIR = mc.PROGRESS_DIR, self.prog
        try:
            return mc.owned_progress(transcript)
        finally:
            mc.PROGRESS_DIR = before

    def test_broken_bytes_do_not_drop_output(self) -> None:
        self.write(os.path.join(self.mem, "MEMORY.md"), self.INDEX)
        p = self.own()
        with open(p, "wb") as f:
            f.write("## 目標\n- 我的工作 ".encode() + b"\xff\xfe\n")
        self.assertIn("我的工作", self.resume(self.transcript(("Write", {"file_path": p}))))
        ctx = self.resume(self.transcript(("Bash", {"command": "ls"})), "startup")
        self.assertIn("我的工作", ctx)
        self.assertIn("〔記憶索引〕", ctx)

    def test_listing_without_session_id_does_not_point_to_shared_file(self) -> None:
        shared = os.path.join(self.prog, os.path.basename(mc.progress_path(self.CWD)))
        self.write(self.own("s9"), "## 目標\n- g\n")
        self.assertNotIn(shared, self.resume(
            self.transcript(("Bash", {"command": "ls"})), "startup", sid=""))

    def test_listing_is_bounded(self) -> None:
        for i in range(12):
            self.write(self.own(f"w{i}"), "## 目標\n- " + "長" * 500 + "\n")
        stale = self.write(self.own("stale"), "## 目標\n- 過期的\n")
        os.utime(stale, (time.time() - 30 * 86400,) * 2)
        ctx = self.resume(self.transcript(("Bash", {"command": "ls"})), "startup")
        self.assertEqual(ctx.count("天前更新"), 5)
        self.assertLess(len(ctx), 1800)
        self.assertNotIn("過期的", ctx)

    def test_session_start_and_write_check(self) -> None:
        path = self.own()
        rc, out, _ = self.hook("progress_hook.py", {"source": "compact", "cwd": self.CWD},
                               "--event", "session-start")
        self.assertEqual((rc, out), (0, ""))
        self.write(path, "## 目標\n- g\n## 已完成\n## 下一步\n")
        _, out, _ = self.hook("progress_hook.py", {"source": "startup", "cwd": self.CWD},
                              "--event", "session-start")
        self.assertIn("天前更新", self.ctx(out))
        _, out, _ = self.hook(
            "progress_hook.py",
            {"tool_name": "Write", "cwd": self.CWD, "tool_input": {"file_path": path}},
            "--event", "post-tool")
        self.assertIn("缺少段落:## 阻塞。", self.ctx(out))

    def test_bad_args_and_input_fail_open(self) -> None:
        for args in ((), ("--event", "zzz"), ("--bogus",)):
            rc, out, _ = self.hook("progress_hook.py", "{}", *args)
            self.assertEqual((rc, out), (0, ""))

    # ---- 記憶索引補送(L360)----
    INDEX = "# Memory Index\n- [語氣](tone.md) — 不准用中文縮寫\n"

    def start(self, transcript: str | None, source: str = "startup") -> str:
        payload = {"source": source, "cwd": self.CWD}
        if transcript is not None:
            payload["transcript_path"] = transcript
        rc, out, _ = self.hook("progress_hook.py", payload, "--event", "session-start")
        self.assertEqual(rc, 0)
        return self.ctx(out)

    def test_index_injected_when_memory_not_vault(self) -> None:
        self.write(os.path.join(self.mem, "MEMORY.md"), self.INDEX)
        transcript = os.path.join(self.proj, "D--other", "s1.jsonl")
        ctx = self.start(transcript)  # memory 目錄還不存在
        self.assertTrue(ctx.startswith("〔記憶索引〕"))
        self.assertIn("不准用中文縮寫", ctx)
        self.assertIn(self.mem, ctx)
        os.makedirs(os.path.join(self.proj, "D--other", "memory"))  # 專案自己的記憶目錄
        self.assertIn("不准用中文縮寫", self.start(transcript, "compact"))

    def test_no_index_when_memory_is_vault(self) -> None:
        self.write(os.path.join(self.mem, "MEMORY.md"), self.INDEX)
        env = {**self.env, "MEMORY_HOOK_MEMORY_DIR": os.path.join(self.proj, "C--", "memory")}
        self.write(os.path.join(self.proj, "C--", "memory", "MEMORY.md"), self.INDEX)
        rc, out, _ = self.hook("progress_hook.py",
                               {"source": "startup", "cwd": self.CWD,
                                "transcript_path": os.path.join(self.proj, "C--", "s1.jsonl")},
                               "--event", "session-start", env=env)
        self.assertEqual((rc, out), (0, ""))

    def test_no_index_when_memory_is_junction_to_vault(self) -> None:
        self.write(os.path.join(self.mem, "MEMORY.md"), self.INDEX)
        link = os.path.join(self.proj, "C--Linked", "memory")
        os.makedirs(os.path.dirname(link))
        r = subprocess.run(["cmd", "/c", "mklink", "/J", link, self.mem], capture_output=True)
        if r.returncode != 0:
            self.skipTest("mklink /J 失敗,無法建立 junction")
        self.assertEqual(self.start(os.path.join(self.proj, "C--Linked", "s1.jsonl")), "")

    def test_no_index_without_transcript_or_index(self) -> None:
        self.write(os.path.join(self.mem, "MEMORY.md"), self.INDEX)
        self.assertEqual(self.start(None), "")
        os.remove(os.path.join(self.mem, "MEMORY.md"))
        self.assertEqual(self.start(os.path.join(self.proj, "D--other", "s1.jsonl")), "")

    def test_progress_and_index_in_one_output(self) -> None:
        self.write(os.path.join(self.mem, "MEMORY.md"), self.INDEX)
        path = self.write(self.own(), "## 目標\n- g\n## 已完成\n## 下一步\n## 阻塞\n")
        transcript = os.path.join(self.proj, "D--other", "s1.jsonl")
        self.write(transcript, json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Write", "input": {"file_path": path}}]}}) + "\n")
        ctx = self.start(transcript, "compact")
        self.assertTrue(ctx.startswith(mc.PROGRESS_MARK))
        self.assertIn("- g", ctx)
        self.assertIn("〔記憶索引〕", ctx)
        self.assertIn("不准用中文縮寫", ctx)


if __name__ == "__main__":
    unittest.main()
