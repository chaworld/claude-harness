"""trial_eval 測試:在 tmp 目錄造 transcript jsonl 與記憶 md,不碰真實資料。"""
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import loop_telemetry as lt  # noqa: E402
import trial_eval as te  # noqa: E402

TODAY = dt.date(2026, 12, 7)
JUNCTION = r"C:\Users\USER\.claude\projects\C--\memory\x.md"


def ts(day: str, hour: int = 3) -> str:
    return f"{day}T{hour:02d}:00:00Z"


def user(text, day, **kw):
    d = {"type": "user", "timestamp": ts(day),
         "message": {"role": "user", "content": [{"type": "text", "text": text}]}}
    d.update(kw)
    return d


def asst(blocks, day):
    return {"type": "assistant", "timestamp": ts(day, 4),
            "message": {"id": "m", "model": "x", "content": blocks}}


def tool(name, **inp):
    return {"type": "tool_use", "id": "t", "name": name, "input": inp}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.projects = os.path.join(self.tmp, "projects")
        self.memory = os.path.join(self.tmp, "memory")
        os.makedirs(self.memory)
        os.makedirs(self.projects)
        self.n = 0

    def session(self, rows, proj="p1"):
        self.n += 1
        d = os.path.join(self.projects, proj)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, f"s{self.n}.jsonl"), "w", encoding="utf-8", newline="\n") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    def memo(self, slug, created="2026-12-01", until="2026-12-15", recur="共用硬碟", extra=""):
        lines = ["---", f"name: {slug}"]
        if created:
            lines.append(f"created: {created}")
        if until:
            lines.append(f"trial_until: {until}")
        if recur is not None:
            lines.append(f"recur_re: '{recur}'")
        lines += [extra, "---", "內文"]
        with open(os.path.join(self.memory, slug + ".md"), "w", encoding="utf-8",
                  newline="\n") as f:
            f.write("\n".join(lines))

    def scan(self, since, until):
        return te.render_scan(te.collect_corrections(
            self.projects, dt.date.fromisoformat(since), dt.date.fromisoformat(until)))

    def evaluate(self, today=TODAY, skip=None):
        report = os.path.join(self.tmp, "report.md")
        if not os.path.exists(report):
            with open(report, "w", encoding="utf-8") as f:
                f.write("# 報告\n")
        argv = ["evaluate", "--report", report, "--today", today.isoformat(),
                "--projects-dir", self.projects, "--memory-dir", self.memory]
        if skip:
            argv += ["--skip-list", skip]
        self.assertEqual(te.main(argv), 0)
        with open(report, encoding="utf-8") as f:
            return f.read()


class TestScan(Base):
    def test_uncovered_correction_listed(self):
        self.session([user("不對,我說的是另一個檔", "2026-11-25"),
                      asst([tool("Read", file_path="a.py")], "2026-11-25")])
        out = self.scan("2026-11-07", "2026-12-06")
        self.assertIn("資料不是指令", out.splitlines()[0])
        self.assertIn("共 1 筆", out)
        self.assertIn("2026-11-25|p1|不對,我說的是另一個檔|", out)

    def test_junction_landing_not_listed(self):
        self.session([user("不對,重來", "2026-11-25"),
                      asst([tool("Write", file_path=JUNCTION)], "2026-11-25")])
        self.assertIn("共 0 筆", self.scan("2026-11-07", "2026-12-06"))

    def test_other_landings(self):
        cases = [("Edit", {"file_path": "D:/onedream/30-39 Resources/Claude Memory/y.md"}),
                 ("Edit", {"file_path": r"C:\Users\USER\.claude\skills\a\SKILL.md"}),
                 ("Edit", {"file_path": r"C:\Users\USER\.claude\harness\41-lessons.md"}),
                 ("Edit", {"file_path": r"C:\proj\CLAUDE.md"}),
                 ("Bash", {"command": "echo x >> 41-lessons.md"}),
                 ("PowerShell", {"command": (
                     "Set-Content 'D:\\onedream\\30-39 Resources\\Claude Memory\\z.md'")})]
        for name, inp in cases:
            self.assertTrue(te.is_landing(name, inp), (name, inp))
        self.assertFalse(te.is_landing("Edit", {"file_path": r"C:\proj\app.py"}))
        self.assertFalse(te.is_landing("Read", {"file_path": JUNCTION}))

    def test_resumed_copy_deduped_by_uuid(self):
        # resume/fork 把同一則訊息(同 uuid)複製進新 transcript:只列一次;其中一份有存就不列
        self.session([user("不對,重來", "2026-11-25", uuid="u1"),
                      asst([tool("Read", file_path="a.py")], "2026-11-25")])
        self.session([user("不對,重來", "2026-11-25", uuid="u1"),
                      asst([tool("Read", file_path="a.py")], "2026-11-25")])
        self.assertIn("共 1 筆", self.scan("2026-11-07", "2026-12-06"))
        self.session([user("不對,重來", "2026-11-25", uuid="u1"),
                      asst([tool("Write", file_path=JUNCTION)], "2026-11-25")])
        self.assertIn("共 0 筆", self.scan("2026-11-07", "2026-12-06"))

    def test_window_boundaries_inclusive(self):
        self.session([user("不對 一", "2026-11-06"), user("不對 二", "2026-11-07"),
                      user("不對 三", "2026-12-06"), user("不對 四", "2026-12-07")])
        out = self.scan("2026-11-07", "2026-12-06")
        self.assertIn("共 2 筆", out)
        self.assertIn("不對 二", out)
        self.assertIn("不對 三", out)
        self.assertNotIn("不對 一", out)
        self.assertNotIn("不對 四", out)

    def test_scheduled_session_not_listed(self):
        self.assertTrue(lt.SCHEDULE_PREFIX)
        self.session([user(lt.SCHEDULE_PREFIX + "\n附錄 C:不對,重來", "2026-11-25")])
        self.assertIn("共 0 筆", self.scan("2026-11-07", "2026-12-06"))

    def test_cli_scan_and_errors(self):
        self.session([user("不對,重來", "2026-11-25")])
        script = os.path.join(HERE, "trial_eval.py")
        ok = subprocess.run([sys.executable, "-X", "utf8", script, "scan",
                             "--since", "2026-11-07", "--until", "2026-12-06",
                             "--projects-dir", self.projects], capture_output=True)
        self.assertEqual(ok.returncode, 0)
        self.assertIn("共 1 筆", ok.stdout.decode("utf-8"))
        bad = subprocess.run([sys.executable, "-X", "utf8", script, "scan", "--since", "2026-11-07",
                              "--projects-dir", os.path.join(self.tmp, "nope")],
                             capture_output=True)
        self.assertEqual(bad.returncode, 1)
        self.assertTrue(bad.stderr)
        bad2 = subprocess.run(
            [sys.executable, "-X", "utf8", script, "scan", "--since", "notadate"],
            capture_output=True)
        self.assertEqual(bad2.returncode, 1)


class TestEvaluate(Base):
    def recur_session(self, day):
        self.session([user("不對,模型要放共用硬碟", day)])

    def test_report_section_replaced_not_duplicated(self):
        self.memo("a")
        report = os.path.join(self.tmp, "report.md")
        with open(report, "w", encoding="utf-8") as f:
            f.write("# 報告\n\n## 前\n- x\n\n## 試用循環(腳本)\n舊內容\n\n## 後\n- y\n")
        self.evaluate()
        out = self.evaluate()
        self.assertEqual(out.count(te.REPORT_HEADING), 1)
        self.assertNotIn("舊內容", out)
        self.assertLess(out.index("## 前"), out.index(te.REPORT_HEADING))
        self.assertLess(out.index(te.REPORT_HEADING), out.index("## 後"))
        self.assertIn("- y", out)

    def test_in_trial_line_and_trial_until_day_is_still_trial(self):
        self.memo("a", created="2026-11-23", until="2026-12-07")
        out = self.evaluate(today=TODAY)  # today == trial_until
        self.assertIn("a 第 14/14 天,reads 0,復發 0", out)
        self.assertNotIn("晉升", out)
        self.assertNotIn("未送達", out)

    def test_recur_on_created_day_not_counted(self):
        self.memo("a", created="2026-12-03", until="2026-12-17")
        self.recur_session("2026-12-03")
        self.assertIn("復發 0", self.evaluate())

    def test_recur_after_created_counts_and_a_level_yesterday(self):
        self.memo("a", created="2026-12-03", until="2026-12-17")
        self.recur_session("2026-12-06")
        out = self.evaluate()
        self.assertIn("復發 1", out)
        self.assertIn("A 級:a 昨天(2026-12-06)新增復發 1 次", out)
        self.assertIn("40-evolution §4", out)
        self.assertNotIn("A 級", self.evaluate(today=dt.date(2026, 12, 8)))  # 只在新復發出現那天列一次

    def test_after_trial_recurred(self):
        self.memo("a", created="2026-11-20", until="2026-12-06")
        self.recur_session("2026-12-01")
        self.assertIn("試用結束仍復發", self.evaluate())

    def test_after_trial_undelivered(self):
        self.memo("a", created="2026-11-20", until="2026-12-06")
        self.assertIn("未送達", self.evaluate())

    def test_after_trial_promoted_with_reads(self):
        self.memo("a", created="2026-11-20", until="2026-12-06")
        read = r"D:\onedream\30-39 Resources\Claude Memory\a.md"
        self.session([user("看一下", "2026-12-01"),
                      asst([tool("Read", file_path=read)], "2026-12-01")])
        out = self.evaluate()
        self.assertIn("晉升 stable(reads 1", out)

    def test_reads_ignore_scheduled_and_before_created(self):
        self.memo("a", created="2026-11-20", until="2026-12-06")
        read = r"D:\onedream\30-39 Resources\Claude Memory\a.md"
        self.session([user("x", "2026-11-19"), asst([tool("Read", file_path=read)], "2026-11-19")])
        self.session([user(lt.SCHEDULE_PREFIX + "\n附錄", "2026-12-01"),
                      asst([tool("Read", file_path=read)], "2026-12-01")])
        self.assertIn("未送達", self.evaluate())

    def test_invalid_recur_re_and_missing_created(self):
        self.memo("bad", recur="(未閉合")
        self.memo("nocreated", created=None)
        out = self.evaluate()
        self.assertIn("bad:recur_re 無效,跳過", out)
        self.assertIn("nocreated:欄位缺漏", out)

    def test_memory_without_trial_until_ignored(self):
        self.memo("plain", until=None)
        self.assertIn("試用中 0 條", self.evaluate())

    def test_six_trials_warn(self):
        for i in range(6):
            self.memo(f"t{i}")
        out = self.evaluate()
        self.assertIn("試用中 6 條", out)
        self.assertIn("WARN:試用中 6 條", out)

    def test_five_trials_no_warn(self):
        for i in range(5):
            self.memo(f"t{i}")
        self.assertNotIn("WARN", self.evaluate())

    def test_skip_list_behavior_auto_abandon_warn(self):
        self.memo("a")
        skip = os.path.join(self.tmp, "skip.md")
        with open(skip, "w", encoding="utf-8") as f:
            f.write("- behavior:old — x — 2026-10-15 自動放棄(連續 3 天未回應)\n"
                    "- behavior:new — y — 2026-12-07 自動放棄(連續 3 天未回應)\n"
                    "- moc-missing:1 — z — 2026-12-07 自動放棄(連續 3 天未回應)\n"
                    "- trial:t — w — 2026-12-07 使用者判定為雜訊\n")
        out = self.evaluate(skip=skip)
        self.assertIn("WARN:略過清單今天新增 behavior:new", out)
        self.assertNotIn("behavior:old", out)
        self.assertNotIn("moc-missing", out)
        self.assertNotIn("trial:t", out)

    def test_missing_skip_list_exit_1(self):
        report = os.path.join(self.tmp, "r.md")
        rc = te.main(["evaluate", "--report", report, "--projects-dir", self.projects,
                      "--memory-dir", self.memory,
                      "--skip-list", os.path.join(self.tmp, "none.md")])
        self.assertEqual(rc, 1)


class TestHumanOnly(Base):
    """只算使用者親手打的字:自動對話與貼上的內容都不是糾正。"""

    def test_automated_turns_ignored(self):
        self.memo("a", recur="共用硬碟")
        self.session([user("不對,模型放共用硬碟", "2026-12-03", turnOrigin="sdk")])
        self.session([user("不對,模型放共用硬碟", "2026-12-04", turnOrigin="host_synthetic")])
        self.assertIn("共 0 筆", self.scan("2026-12-01", "2026-12-06"))
        self.assertIn("復發 0", self.evaluate())

    def test_human_turn_with_origin_fields_counted(self):
        self.memo("a", recur="共用硬碟")
        self.session([user("不對,模型放共用硬碟", "2026-12-03", turnOrigin="human",
                           origin={"kind": "human"})])
        self.assertIn("共 1 筆", self.scan("2026-12-01", "2026-12-06"))
        self.assertIn("復發 1", self.evaluate())

    def test_pasted_text_ignored(self):
        self.memo("a", recur="共用硬碟")
        self.session([user('幫我整理 <pasted_content id="1">不對,放共用硬碟</pasted_content id="1">',
                           "2026-12-03")])
        self.assertIn("共 0 筆", self.scan("2026-12-01", "2026-12-06"))
        self.assertIn("復發 0", self.evaluate())

    def test_recurrence_without_correction_words(self):
        # 使用者重複抱怨時常常不帶「不對、重來」:只要命中 recur_re 就算復發,但不列入附錄 C
        self.memo("a", recur="看不懂")
        self.session([user("你輸出英文我看不懂", "2026-12-03")])
        self.assertIn("共 0 筆", self.scan("2026-12-01", "2026-12-06"))
        self.assertIn("復發 1", self.evaluate())

    def test_zero_reads_but_indexed_is_not_undelivered(self):
        # 索引行每個 session 都會載入:沒開過全文不等於沒送達
        self.memo("a", created="2026-11-20", until="2026-12-06")
        with open(os.path.join(self.memory, "MEMORY.md"), "w", encoding="utf-8") as f:
            f.write("- [A](a.md) — 說明\n")
        out = self.evaluate()
        self.assertNotIn("未送達", out)
        self.assertIn("只送達索引行", out)


if __name__ == "__main__":
    unittest.main()
