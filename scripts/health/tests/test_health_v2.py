"""health v2 新指標測試:用暫存目錄的假資料,只含彙總數字。
例外:TestLessonsThresholdConsistency 會讀正式的 harness 條文,檢查蒸餾門檻和 thresholds.json 是同一個數字。
"""
import contextlib, io, json, os, re, shutil, subprocess, sys, tempfile, time, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import usage_scan, health_check


def asst(mid, model, inp, cc, cr, sidechain=False, ts="2026-11-01T00:00:00Z"):
    d = {"type": "assistant", "timestamp": ts,
         "message": {"id": mid, "model": model,
                     "usage": {"input_tokens": inp, "cache_creation_input_tokens": cc,
                               "cache_read_input_tokens": cr, "output_tokens": 1}}}
    if sidechain:
        d["isSidechain"] = True
    return d


def write_jsonl(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.proj = os.path.join(self.tmp, "projects", "p1")
        self.cut = time.time() - 30 * 86400
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    @property
    def pdir(self):
        return os.path.join(self.tmp, "projects")


class TestMainCtxMedianOpus(Base):
    def test_no_samples_returns_none(self):
        os.makedirs(self.proj)
        self.assertIsNone(usage_scan.main_ctx_median_opus(self.pdir, self.cut))

    def test_one_sample(self):
        write_jsonl(os.path.join(self.proj, "s1.jsonl"),
                    [asst("m1", "claude-opus-5", 10, 200, 3000)])
        self.assertEqual(usage_scan.main_ctx_median_opus(self.pdir, self.cut), 3210)

    def test_three_samples_median(self):
        write_jsonl(os.path.join(self.proj, "s1.jsonl"), [
            asst("m1", "claude-opus-5", 0, 0, 100),
            asst("m2", "claude-opus-5", 0, 0, 900),
            asst("m3", "claude-opus-5", 0, 0, 500)])
        self.assertEqual(usage_scan.main_ctx_median_opus(self.pdir, self.cut), 500)

    def test_duplicate_id_counted_once_with_max_per_field(self):
        write_jsonl(os.path.join(self.proj, "s1.jsonl"), [
            asst("m1", "claude-opus-5", 5, 100, 50),
            asst("m1", "claude-opus-5", 2, 400, 10)])
        # 各欄取最大值: 5 + 400 + 50 = 455,且只有 1 個樣本
        self.assertEqual(usage_scan.main_ctx_median_opus(self.pdir, self.cut), 455)

    def test_sonnet_sidechain_and_subagent_files_excluded(self):
        write_jsonl(os.path.join(self.proj, "s1.jsonl"), [
            asst("m1", "claude-opus-5", 0, 0, 1000),
            asst("m2", "claude-sonnet-5-5", 0, 0, 99999),
            asst("m3", "claude-opus-5", 0, 0, 88888, sidechain=True)])
        write_jsonl(os.path.join(self.proj, "s1", "subagents", "agent-a1.jsonl"),
                    [asst("m4", "claude-opus-5", 0, 0, 77777)])
        self.assertEqual(usage_scan.main_ctx_median_opus(self.pdir, self.cut), 1000)


class TestEditKind(unittest.TestCase):
    """改檔目標分類(M1 元工程占比的分子與分母)。"""

    def test_kinds(self):
        home = "C:\\Users\\USER\\.claude"
        for path, want in (
                (home + "\\hooks\\a.py", "harness"),
                ("c:/users/user/.claude/CLAUDE.md", "harness"),
                (home + "\\worktrees\\x\\harness\\a.md", "harness"),
                (home + "\\projects\\C--\\memory\\a.md", None),
                (home + "\\progress\\a.md", None),
                ("D:\\onedream\\30-39 Resources\\Claude Memory\\a.md", None),
                ("C:\\Users\\USER\\AppData\\Local\\Temp\\claude\\x.py", None),
                ("C:\\Users\\USER\\sample-fleet\\.claude\\worktrees\\w\\a.py", "project"),
                ("C:\\Users\\USER\\.claude-other\\a.py", "project"),
                ("", None)):
            self.assertEqual(usage_scan.edit_kind(path, home), want, path)


class TestDispatches(Base):
    def _agent(self, name, atype, model=None):
        base = os.path.join(self.proj, "s1", "subagents", f"agent-{name}")
        os.makedirs(os.path.dirname(base), exist_ok=True)
        with open(base + ".meta.json", "w", encoding="utf8") as f:
            json.dump({"agentType": atype}, f)
        if model:
            write_jsonl(base + ".jsonl", [asst("x" + name, model, 1, 1, 1)])

    def test_general_purpose_count(self):
        self._agent("a", "general-purpose")
        self._agent("b", "general-purpose")
        self._agent("c", "scout")
        self.assertEqual(usage_scan.dispatch_counts(self.pdir, self.cut), (2, 0))

    def test_non_sonnet_verifier_count(self):
        self._agent("a", "verifier", "claude-opus-5")
        self._agent("b", "verifier", "claude-haiku-4-5")
        self._agent("c", "verifier", "claude-sonnet-5-5")
        self.assertEqual(usage_scan.dispatch_counts(self.pdir, self.cut), (0, 2))

    def test_verifier_uses_earliest_message(self):
        base = os.path.join(self.proj, "s1", "subagents", "agent-z")
        os.makedirs(os.path.dirname(base))
        with open(base + ".meta.json", "w", encoding="utf8") as f:
            json.dump({"agentType": "verifier"}, f)
        write_jsonl(base + ".jsonl", [
            asst("late", "claude-opus-5", 1, 1, 1, ts="2026-11-02T00:00:00Z"),
            asst("early", "claude-sonnet-5-5", 1, 1, 1, ts="2026-11-01T00:00:00Z")])
        self.assertEqual(usage_scan.dispatch_counts(self.pdir, self.cut), (0, 0))


class TestStaleProposals(Base):
    def _prop(self, name, text, age_days, sub="proposals"):
        d = os.path.join(self.tmp, sub)
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, name)
        with open(p, "w", encoding="utf8") as f:
            f.write(text)
        t = time.time() - age_days * 86400
        os.utime(p, (t, t))

    def _stale(self, *subs):
        return health_check.stale_proposal_files(
            [os.path.join(self.tmp, s) for s in subs or ("proposals",)])

    def test_cases(self):
        self._prop("old-open.md", "# t\n\n內容\n", 20)
        self._prop("old-done.md", "# t\n狀態:已併入 某文件\n內容\n", 20)
        self._prop("new-open.md", "# t\n\n內容\n", 1)
        self.assertEqual(len(self._stale()), 1)

    def test_done_word_after_line5_does_not_count_as_done(self):
        self._prop("late-word.md", "1\n2\n3\n4\n5\n已結案\n", 30)
        self.assertEqual(len(self._stale()), 1)

    def test_missing_dir_is_zero(self):
        self.assertEqual(len(self._stale("nope")), 0)

    def test_two_dirs_return_sorted_file_names(self):
        self._prop("b-open.md", "# t\n狀態:草稿\n", 20)
        self._prop("a-open.md", "# t\n狀態:草稿\n", 20, sub="designs")
        self._prop("c-done.md", "# t\n狀態:已實作\n", 20, sub="designs")
        self.assertEqual(self._stale("proposals", "designs"), ["a-open.md", "b-open.md"])

    def test_one_missing_dir_does_not_hide_the_other(self):
        self._prop("a-open.md", "# t\n狀態:草稿\n", 20, sub="designs")
        self.assertEqual(self._stale("nope", "designs"), ["a-open.md"])

    def test_applied_and_approved_implemented_count_as_done(self):
        self._prop("applied.md", "# t\n狀態:已套用(2026-11-24)\n", 20)
        self._prop("approved-impl.md", "# t\n狀態:已核准並實作\n", 20)
        self.assertEqual(self._stale(), [])

    def test_approved_alone_is_not_done(self):
        self._prop("approved.md", "# t\n狀態:已核准(第 3 版)\n", 20)
        self.assertEqual(self._stale(), ["approved.md"])

    def test_require_status_skips_files_without_status_line(self):
        # 專案 docs/designs 也放派工單;沒有狀態行的不算,有狀態行的照舊判
        self._prop("brief.md", "# 派工單\n【背景】\n", 20, sub="designs")
        self._prop("design.md", "# t\n狀態:已核准 ・ 日期:2026-12-01\n", 20, sub="designs")
        d = [os.path.join(self.tmp, "designs")]
        self.assertEqual(health_check.stale_proposal_files(d, require_status=True), ["design.md"])
        self.assertEqual(health_check.stale_proposal_files(d), ["brief.md", "design.md"])


class TestProjectDesignDirs(Base):
    def _cfg(self, globs):
        p = os.path.join(self.tmp, "design_dirs.json")
        with open(p, "w", encoding="utf8") as f:
            json.dump({"globs": globs}, f)
        return p

    def test_missing_config_returns_empty(self):
        self.assertEqual(health_check.project_design_dirs(
            os.path.join(self.tmp, "nope.json"), []), [])

    def test_labels_dedupes_and_skips(self):
        for name in ("alpha", "beta", "home"):
            os.makedirs(os.path.join(self.tmp, "w", name, "docs", "designs"))
        os.makedirs(os.path.join(self.tmp, "w", "gamma", "docs"))  # 沒有 designs 子目錄
        pat = os.path.join(self.tmp, "w", "*", "docs", "designs")
        skip = [os.path.join(self.tmp, "w", "home", "docs", "designs").upper()]
        got = health_check.project_design_dirs(self._cfg([pat, pat]), skip)
        self.assertEqual([p for p, _ in got], ["alpha", "beta"])
        self.assertTrue(all(os.path.isabs(d) for _, d in got))


class TestDispatchStats(unittest.TestCase):
    def test_empty_gives_none_and_zero(self):
        self.assertEqual(usage_scan.dispatch_stats([]), {
            "dispatch_median": None, "dispatch_mean": None, "dispatch_p90": None,
            "sessions_over_20": 0})

    def test_single_value(self):
        self.assertEqual(usage_scan.dispatch_stats([4]), {
            "dispatch_median": 4, "dispatch_mean": 4.0, "dispatch_p90": 4, "sessions_over_20": 0})

    def test_even_count_median_is_midpoint(self):
        self.assertEqual(usage_scan.dispatch_stats([2, 0])["dispatch_median"], 1.0)

    def test_median_ignores_a_few_huge_sessions(self):
        st = usage_scan.dispatch_stats([0, 0, 0, 1, 1, 1, 2, 2, 40, 60])
        self.assertEqual(st["dispatch_median"], 1.0)
        self.assertEqual(st["dispatch_mean"], 10.7)

    def test_p90_is_nearest_rank(self):
        # ceil(9.0) = 第 9 個
        self.assertEqual(
            usage_scan.dispatch_stats(list(range(1, 11)))["dispatch_p90"], 9)
        # ceil(9.9) = 第 10 個
        self.assertEqual(
            usage_scan.dispatch_stats(list(range(1, 12)))["dispatch_p90"], 10)

    def test_over_20_is_strictly_greater(self):
        self.assertEqual(usage_scan.dispatch_stats([20, 21, 30])["sessions_over_20"], 2)


def tool_use(name, subagent_type=None):
    inp = {"subagent_type": subagent_type} if subagent_type else {}
    return {"type": "assistant", "timestamp": "2026-11-01T00:00:00Z",
            "message": {"model": "claude-opus-5", "usage": {"input_tokens": 1, "output_tokens": 1},
                        "content": [{"type": "tool_use", "name": name, "input": inp}]}}


class TestUsageScanMain(Base):
    def test_per_session_dispatch_fields_written_to_json(self):
        # usage_scan 會排除路徑含這兩個詞的檔;暫存目錄踩到就直接失敗,不靜默略過
        self.assertNotIn("scratch", self.tmp)
        self.assertNotIn("Temp-claude", self.tmp)
        write_jsonl(os.path.join(self.proj, "s1.jsonl"), [tool_use("Read")])
        write_jsonl(os.path.join(self.proj, "s2.jsonl"), [tool_use("Agent", "verifier")])
        write_jsonl(os.path.join(self.proj, "s3.jsonl"),
                    [tool_use("Agent", "scout")] * 4 + [tool_use("Task")])
        out = os.path.join(self.tmp, "scan.json")
        argv = ["usage_scan.py", "--projects-dir", self.pdir, "--json", out]
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()):
            usage_scan.main()
        with open(out, encoding="utf8") as f:
            scan = json.load(f)
        self.assertEqual(scan["sessions"], 3)
        self.assertEqual(scan["dispatch_median"], 1)
        self.assertEqual(scan["dispatch_mean"], 2.0)
        self.assertEqual(scan["dispatch_p90"], 5)
        self.assertEqual(scan["sessions_over_20"], 0)
        self.assertEqual(sum(n for _, n in scan["agents"]), 6)  # 各 session 加總等於 agents 總和
        self.assertIsNone(scan["harness_edit_pct"])  # 沒有改檔紀錄 = 無資料

    def test_harness_edit_pct(self):
        rows = []
        for path in [usage_scan.ROOT + "\\hooks\\a.py"] + ["C:\\work\\b.py"] * 3 + [""]:
            row = tool_use("Edit")
            row["message"]["content"][0]["input"] = {"file_path": path}
            rows.append(row)
        write_jsonl(os.path.join(self.proj, "s1.jsonl"), rows)
        out = os.path.join(self.tmp, "scan.json")
        argv = ["usage_scan.py", "--projects-dir", self.pdir, "--json", out]
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()):
            usage_scan.main()
        with open(out, encoding="utf8") as f:
            self.assertEqual(json.load(f)["harness_edit_pct"], 25.0)


class TestHealthCheckMain(Base):
    """整支健檢跑一次假的 claude-home:確認 T8 讀中位數、C4 掃兩個目錄、報告有派工分布。"""

    def _old_md(self, sub, name):
        d = os.path.join(self.tmp, "docs", sub)
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, name)
        with open(p, "w", encoding="utf8") as f:
            f.write("# t\n狀態:草稿\n")
        t = time.time() - 20 * 86400
        os.utime(p, (t, t))

    def test_report_uses_median_and_scans_both_dirs(self):
        self.assertNotIn("scratch", self.tmp)
        self.assertNotIn("Temp-claude", self.tmp)
        with open(os.path.join(self.tmp, "settings.json"), "w", encoding="utf8") as f:
            f.write("{}")
        write_jsonl(os.path.join(self.proj, "s1.jsonl"), [tool_use("Read")])
        write_jsonl(os.path.join(self.proj, "s2.jsonl"), [tool_use("Agent", "verifier")])
        write_jsonl(os.path.join(self.proj, "s3.jsonl"), [tool_use("Agent", "scout")] * 5)
        self._old_md("proposals", "p-open.md")
        self._old_md("designs", "d-open.md")
        out = os.path.join(self.tmp, "out")
        argv = ["health_check.py", "--no-notify", "--claude-home", self.tmp, "--out-dir", out,
                "--offline"]
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()):
            health_check.main()
        with open(os.path.join(out, "history.jsonl"), encoding="utf8") as f:
            row = json.loads(f.read().strip())
        self.assertEqual(row["T8"], 1)   # 三個 session 派工 0、1、5:中位數 1,平均是 2
        self.assertEqual(row["C4"], 2)
        self.assertEqual((row["R0"], row["R1"], row["R2"], row["R3"]), (0, 0, 0, 0))
        self.assertEqual(len([n for n in os.listdir(out) if n.startswith("rules-")]), 1)
        self.assertFalse([n for n in os.listdir(out) if n.startswith("_")])  # 暫存摘要已清
        report = [n for n in os.listdir(out) if n.endswith(".md") and not n.startswith("rules-")]
        self.assertEqual(len(report), 1)
        with open(os.path.join(out, report[0]), encoding="utf8") as f:
            md = f.read()
        t8 = next(l for l in md.splitlines() if l.startswith("| T8 |"))
        self.assertIn("中位數", t8)
        self.assertIn("| OK |", t8)
        c4 = next(l for l in md.splitlines() if l.startswith("| C4 |"))
        self.assertIn("| WARN |", c4)
        self.assertIn("d-open.md, p-open.md", c4)
        self.assertIn("派工分布:平均 2.0、中位數 1、第 90 百分位 5、超過 20 次派工的 session 0 個", md)
        self.assertIn("守衛規則:0 則訊息,明細見 rules-", md)

    def test_c4_also_scans_project_design_dirs(self):
        with open(os.path.join(self.tmp, "settings.json"), "w", encoding="utf8") as f:
            f.write("{}")
        write_jsonl(os.path.join(self.proj, "s1.jsonl"), [tool_use("Read")])
        self._old_md("designs", "own-open.md")
        pdesign = os.path.join(self.tmp, "repos", "fleet", "docs", "designs")
        os.makedirs(pdesign)
        t = time.time() - 20 * 86400
        for name, text in (("m1-open.md", "# m1\n狀態:已核准 ・ 日期:2026-12-01\n"),
                           ("m2-done.md", "# m2\n狀態:已實作 ・ 日期:2026-12-01\n"),
                           ("brief.md", "# 派工單\n【背景】\n")):
            p = os.path.join(pdesign, name)
            with open(p, "w", encoding="utf8") as f:
                f.write(text)
            os.utime(p, (t, t))
        cfg_dir = os.path.join(self.tmp, "scripts", "health")
        os.makedirs(cfg_dir)
        with open(os.path.join(cfg_dir, "design_dirs.json"), "w", encoding="utf8") as f:
            json.dump({"globs": [os.path.join(self.tmp, "repos", "*", "docs", "designs"),
                                 os.path.join(self.tmp, "docs", "designs")]}, f)
        out = os.path.join(self.tmp, "out")
        argv = ["health_check.py", "--no-notify", "--claude-home", self.tmp, "--out-dir", out,
                "--offline"]
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()):
            health_check.main()
        with open(os.path.join(out, "history.jsonl"), encoding="utf8") as f:
            row = json.loads(f.read().strip())
        self.assertEqual(row["C4"], 2)  # own-open + fleet/m1-open;自家目錄不重複算,brief 不算
        report = [n for n in os.listdir(out) if n.endswith(".md") and not n.startswith("rules-")]
        with open(os.path.join(out, report[0]), encoding="utf8") as f:
            c4 = next(l for l in f.read().splitlines() if l.startswith("| C4 |"))
        self.assertIn("own-open.md, fleet/m1-open.md", c4)

    def test_rule_audit_failure_marks_r0(self):
        """稽核子行程失敗、逾時或沒寫摘要時健檢照常產出,R0 記 1、R1–R3 無資料。"""
        with open(os.path.join(self.tmp, "settings.json"), "w", encoding="utf8") as f:
            f.write("{}")
        real_run = subprocess.run
        outcomes = {
            "exit2": lambda cmd: subprocess.CompletedProcess(cmd, 2),
            "no_json": lambda cmd: subprocess.CompletedProcess(cmd, 0),
            "timeout": lambda cmd: (_ for _ in ()).throw(subprocess.TimeoutExpired(cmd, 900)),
        }
        for name, outcome in outcomes.items():
            with self.subTest(name):
                out = os.path.join(self.tmp, "out-" + name)
                argv = ["health_check.py", "--no-notify", "--claude-home", self.tmp,
                        "--out-dir", out, "--offline"]

                def fake_run(cmd, *args, outcome=outcome, **kwargs):
                    if any(str(c).endswith("rule_audit.py") for c in cmd):
                        return outcome(cmd)
                    return real_run(cmd, *args, **kwargs)

                with mock.patch.object(sys, "argv", argv), \
                        contextlib.redirect_stdout(io.StringIO()), \
                        mock.patch.object(health_check.subprocess, "run", side_effect=fake_run):
                    health_check.main()
                with open(os.path.join(out, "history.jsonl"), encoding="utf8") as f:
                    row = json.loads(f.read().strip())
                self.assertEqual(row["R0"], 1)
                self.assertIsNone(row["R1"])


class TestLessonsThresholdConsistency(unittest.TestCase):
    """蒸餾門檻寫在四處條文,數字必須和 thresholds.json 的 lessons_lines 相同。"""
    PATTERNS = (
        (os.path.join("harness", "40-evolution.md"), r"`41-lessons\.md` 超過 \*\*(\d+) 行\*\*"),
        (os.path.join("scripts", "daily-vault-review-prompt.md"), r"若全文超過 (\d+) 行"),
        (os.path.join("harness", "41-lessons.md"), r"蒸餾:超過 (\d+) 行"),
        (os.path.join("harness", "90-handover.md"), r"41 超過 (\d+) 行"),
    )

    def test_four_texts_match_threshold(self):
        with open(os.path.join(health_check.HERE, "thresholds.json"), encoding="utf8") as f:
            limit = json.load(f)["lessons_lines"]
        for rel, pat in self.PATTERNS:
            with self.subTest(file=rel):
                with open(os.path.join(health_check.ROOT, rel), encoding="utf8") as f:
                    m = re.search(pat, f.read())
                self.assertIsNotNone(m, f"{rel} 找不到蒸餾門檻的寫法")
                self.assertEqual(int(m.group(1)), limit)


class TestChk(unittest.TestCase):
    def setUp(self):
        health_check.checks.clear()

    def test_equal_to_limit_is_ok(self):
        health_check.chk("X", "n", 40, 40, "tip")
        self.assertEqual(health_check.checks[-1][4], "OK")

    def test_above_limit_is_warn(self):
        health_check.chk("X", "n", 41, 40, "tip")
        self.assertEqual(health_check.checks[-1][4:], ("WARN", "tip"))

    def test_none_is_ok_without_exception(self):
        health_check.chk("X", "n", None, 40, "tip")
        self.assertEqual(health_check.checks[-1][4:], ("OK", ""))


if __name__ == "__main__":
    unittest.main()
