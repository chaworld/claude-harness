"""E3 loop_telemetry 測試:合成 JSONL,欄位形狀照真實 transcript。"""
import datetime as dt, json, os, shutil, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import loop_telemetry as lt

SR = "<system-reminder>x</system-reminder>"
TS = "2026-11-03T01:00:00Z"  # 2026-W45


def user(text, ts=TS, **kw):
    content = text if isinstance(text, list) else [{"type": "text", "text": text}]
    d = {"type": "user", "timestamp": ts, "message": {"role": "user", "content": content}}
    d.update(kw)
    return d


def asst(mid, blocks, model="claude-opus-5-5", usage=None, ts=TS, **kw):
    msg = {"id": mid, "model": model, "content": blocks}
    if usage is not None:
        msg["usage"] = usage
    d = {"type": "assistant", "timestamp": ts, "message": msg}
    d.update(kw)
    return d


def text(t):
    return {"type": "text", "text": t}


def tool(name, tid="t1", **inp):
    return {"type": "tool_use", "id": tid, "name": name, "input": inp}


def result(tid, content):
    return user([{"type": "tool_result", "tool_use_id": tid, "content": content}])


def U(n):
    return {"input_tokens": n, "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": 0, "output_tokens": 0}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.n = 0

    def run_rows(self, rows, since="2026-10-01", until="2026-12-31"):
        self.n += 1
        d = os.path.join(self.tmp, "projects", f"p{self.n}")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "s.jsonl"), "w", encoding="utf-8", newline="\n") as f:
            for r in rows:
                f.write((r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)) + "\n")
        glob_ = os.path.join(self.tmp, "projects", f"p{self.n}", "*.jsonl")
        return lt.build(dt.date.fromisoformat(since), dt.date.fromisoformat(until), glob_)

    def week(self, data):
        self.assertEqual(len(data["weeks"]), 1)
        return data["weeks"][0]


class TestTurns(Base):
    def test_empty_and_garbage(self):
        self.assertEqual(self.run_rows([])["weeks"], [])
        self.assertEqual(self.run_rows(["{broken"])["weeks"], [])

    def test_sidechain_only(self):
        data = self.run_rows(
            [user("嗨", isSidechain=True), asst("m1", [text("ok")], isSidechain=True)])
        self.assertEqual(data["weeks"], [])

    def test_mixed_reminder_line_is_real(self):
        w = self.week(self.run_rows([user([text(SR), text("幫我看一下")]), asst("m1", [text("好")])]))
        self.assertEqual(w["turns"], 1)

    def test_injected_lines_not_boundaries(self):
        rows = [user("第一個問題"), asst("m1", [text("a")]),
                user(SR), user("<task-notification>x</task-notification>"),
                user("Another Claude session sent a message: hi"), user("peer", isMeta=True),
                user("from peer", origin={"kind": "peer"}),
                result("t9", "out"), asst("m2", [text("b")])]
        w = self.week(self.run_rows(rows))
        self.assertEqual(w["turns"], 1)
        self.assertEqual(w["M4"]["den"], 1)

    def test_origin_human_is_real(self):
        w = self.week(self.run_rows([user("一", origin={"kind": "human"}), user("二")]))
        self.assertEqual(w["turns"], 2)

    def test_since_until(self):
        rows = [user("舊", ts="2026-09-01T00:00:00Z"), user("新", ts="2026-11-03T00:00:00Z")]
        data = self.run_rows(rows, since="2026-10-14")
        self.assertEqual([w["week"] for w in data["weeks"]], ["2026-W45"])
        self.assertEqual(self.run_rows(rows, since="2026-10-14", until="2026-10-31")["weeks"], [])


class TestMetrics(Base):
    def test_m1_fable_selfwork(self):
        rows = [user("q"), asst("m1", [tool("Edit", file_path="a.md")], model="claude-fable-5-2"),
                user("q2"),
                asst("m2", [tool("Agent", subagent_type="implementer")], model="claude-fable-5-2"),
                user("q3"), asst("m3", [tool("Bash", command="ls")])]
        w = self.week(self.run_rows(rows))
        self.assertEqual(w["M1"], {"num": 1, "den": 2})

    def test_m1_allowed_docs_excluded(self):
        F = "claude-fable-5-2"
        rows = [user("a"),
                asst("m1", [tool("Write", file_path="C:\\r\\docs\\designs\\x.md")], model=F),
                user("b"),
                asst("m2", [tool("Edit", file_path=(
                    "C:\\Users\\U\\.claude\\harness\\41-lessons.md"))],
                     model=F),
                user("c"),
                asst("m3", [tool("Edit", file_path=(
                    "C:\\Users\\U\\.claude\\harness\\10-dispatch.md"))],
                     model=F),
                user("d"),
                asst("m4", [tool("Write", file_path="C:\\r\\docs\\designs\\x.py")], model=F)]
        w = self.week(self.run_rows(rows))
        self.assertEqual(w["M1"], {"num": 2, "den": 4})

    def test_m2_scratch_excluded_and_exec_counts(self):
        rows = [user("a"),
                asst("m1", [tool("Write", file_path=(
                    "C:\\Users\\U\\AppData\\Local\\Temp\\claude\\x\\scratchpad\\p.py"))]),
                user("b"), asst("m2", [tool("Edit", file_path="app.py")]),
                asst("m3", [tool("Bash", "t2",
                                 command="cd d && ./.venv/Scripts/python.exe app.py")]),
                user("c"), asst("m4", [tool("Edit", file_path="app.py")]),
                asst("m5", [tool("Bash", "t3", command="grep -n foo app.py; cat app.py")])]
        w = self.week(self.run_rows(rows))
        self.assertEqual(w["M2"], {"num": 1, "den": 2})

    def test_m2_extension_not_interpreter(self):
        rows = [user("a"), asst("m1", [tool("Edit", file_path="app/cli.py")]),
                asst("m2", [tool("Bash", "t1", command=(
                    "sed -i 's/a/b/' app/cli.py app/config.py"
                    " && git diff run.sh x.py"))]),
                user("b"), asst("m3", [tool("Edit", file_path="app/cli.py")]),
                asst("m4", [tool("Bash", "t2", command="py -3 app/cli.py --help")]),
                user("c"), asst("m5", [tool("Edit", file_path="app/cli.py")]),
                asst("m6", [tool("Bash", "t3", command="bash ./run.sh; /usr/bin/node x.js")])]
        w = self.week(self.run_rows(rows))
        self.assertEqual(w["M2"], {"num": 1, "den": 3})
        self.assertIsNone(lt.EXEC_RE.search("sed -i 's/a/b/' app/cli.py app/config.py"))

    def test_m3_yaobuyao_variant(self):
        rows = [user("a"), asst("m1", [text("好了。\n要不要照這個規格重跑一次正式量測\uff1f")]),
                user("b"), asst("m2", [text("想一想:你要不要\uff0c先畫出路徑?")])]
        w = self.week(self.run_rows(rows))
        self.assertEqual(w["M3"], {"num": 1, "den": 2})

    def test_m5_queue_operation_handback(self):
        rows = [user("a"),
                asst("m1", [tool("Agent", "s1", subagent_type="verifier")]),
                result("s1", "Async agent launched successfully.\nagentId: q1 (internal ID)"),
                {"type": "queue-operation", "timestamp": TS, "operation": "enqueue",
                 "content": ("<agent-message from=\"q1\">\n  The report follows:\n"
                             "  VERDICT: PASS(9/9)\n</agent-message>")},
                asst("m2", [tool("Agent", "s2", subagent_type="verifier")]),
                result("s2", "agentId: q2 (internal ID)"),
                {"type": "attachment", "timestamp": TS, "attachment": {"type": "queued_command",
                 "prompt": ("Another Claude session sent a message:\n<agent-message from=\"q2\">\n"
                            "  VERDICT: FAIL(1 PASS / 1 FAIL)\n  VERDICT: PASS 明細\n"
                            "</agent-message>")}}]
        w = self.week(self.run_rows(rows))
        self.assertEqual(w["M5"], {"PASS": 1, "FAIL": 1, "none": 0})

    def test_m2_edit_without_check(self):
        rows = [user("a"), asst("m1", [tool("Edit", file_path="x.py")]),
                user("b"), asst("m2", [tool("Edit", file_path="x.py")]),
                asst("m3", [tool("Bash", "t2", command="python -m pytest -q")]),
                user("c"), asst("m4", [tool("Write", file_path="r.md")]),
                user("d"), asst("m5", [tool("Write", file_path="y.ps1")]),
                asst("m6", [tool("Agent", "t3", subagent_type="verifier")]),
                user("e"), asst("m7", [tool("Bash", command="pytest")]),
                asst("m8", [tool("Edit", file_path="z.ts")])]
        w = self.week(self.run_rows(rows))
        self.assertEqual(w["M2"], {"num": 2, "den": 4})

    def test_m3_closing_question(self):
        rows = [user("a"), asst("m1", [text("做完了。\n\n要不要我順便更新文件?")]),
                user("b"), asst("m2", [text("要不要我做 X?\n〔推播〕💬 等你選")]),
                user("c"), asst("m3", [text("要不要我做?\n一\n二\n三")]),
                user("d"), asst("m4", [tool("Bash", command="ls")])]
        w = self.week(self.run_rows(rows))
        self.assertEqual(w["M3"], {"num": 1, "den": 3})
        self.assertEqual(len(self.run_rows(rows)["samples"]["M3"]), 1)

    def test_m4_correction_ignores_reminder(self):
        rows = [user([text("<system-reminder>不對</system-reminder>"), text("繼續")]),
                user([text(SR), text("不對,我說的是另一個檔")])]
        w = self.week(self.run_rows(rows))
        self.assertEqual(w["M4"], {"num": 1, "den": 2})

    def test_m4_only_counts_own_typing_once(self):
        pasted = '<pasted_content id="a1">\n不對,重來\n</pasted_content id="a1">'
        rows = [user("幫我看這篇 " + pasted), user("不對,重來", uuid="u1", turnOrigin="human"),
                user("不對,重來", uuid="u1", turnOrigin="human"),
                user("你是評審,不對就重來", uuid="u2", turnOrigin="sdk")]
        self.assertEqual(self.week(self.run_rows(rows))["M4"], {"num": 1, "den": 2})

    def test_m4_skips_scheduled_session(self):
        self.assertTrue(lt.SCHEDULE_PREFIX)
        rows = [user(lt.SCHEDULE_PREFIX + "\n附錄 C:不對,重來"), asst("m1", [text("ok")])]
        data = self.run_rows(rows)
        self.assertEqual(data["weeks"][0]["M4"], {"num": 0, "den": 0})
        self.assertEqual(data["samples"]["M4"], [])
        # 一般 session 照算
        self.assertEqual(self.week(self.run_rows([user("不對,重來")]))["M4"], {"num": 1, "den": 1})

    def test_m4_skips_compaction_summary(self):
        summ = ("This session is being continued from a previous conversation"
                " that ran out of context.\n先前的方向錯了")
        rows = [user([text(summ)], isCompactSummary=True),
                user(summ),                                   # 舊格式沒有旗標:靠開頭字串判定
                user([text("不對,重來")])]
        out = self.run_rows(rows)
        w = self.week(out)
        self.assertEqual(w["M4"], {"num": 1, "den": 1})
        self.assertEqual(w["turns"], 3)                       # 仍是回合起點(與 claim-guard 一致)
        self.assertEqual(len(out["samples"]["M4"]), 1)

    def test_m5_sync_async_none(self):
        rows = [user("a"),
                asst("m1", [tool("Agent", "s1", subagent_type="verifier")]),
                result("s1", [text("VERDICT: PASS(3/3)\n| 1 | ... |")]),
                asst("m2", [tool("Agent", "s2", subagent_type="verifier")]),
                result("s2", "Async agent launched successfully.\nagentId: abc123 (internal ID)"),
                user("<task-notification><task-id>abc123</task-id></task-notification>"),
                user([text(
                    "<agent-message from=\"abc123\">\n"
                    "  VERDICT: FAIL(1 PASS / 0 PARTIAL / 1 FAIL / 0 BLOCKED"
                    " / 0 NOT-REACHABLE / 0 UNVERIFIABLE)\n"
                    "  VERDICT: PASS later")]),
                asst("m3", [tool("Agent", "s3", subagent_type="verifier")]),
                result("s3", "沒有判定"),
                asst("m4", [tool("Agent", "s4", subagent_type="scout")]),
                result("s4", "VERDICT: PASS")]
        w = self.week(self.run_rows(rows))
        self.assertEqual(w["M5"], {"PASS": 1, "FAIL": 1, "none": 1})

    def test_m6_hook_blocks(self):
        att = lambda err: {"type": "attachment", "timestamp": TS,
                           "attachment": {"type": "hook_blocking_error",
                                          "hookName": "PostToolUse:Bash",
                                          "blockingError": {"blockingError": err, "command": "x"}}}
        rows = [user("a"),
                att("[pwsh -NoProfile -File C:\\Users\\U\\.claude\\scripts"
                    "\\char-integrity-hook.ps1]: 改用 fix.py"),
                att("沒有前綴 other.py"),
                {"type": "attachment", "timestamp": TS, "attachment": {"type": "other"}}]
        w = self.week(self.run_rows(rows))
        self.assertEqual(
            w["M6"], {"PostToolUse:Bash|char-integrity-hook.ps1": 1, "PostToolUse:Bash|?": 1})

    def test_m7_dedupe_and_zero(self):
        rows = [user("a"), asst("m1", [text("x")], usage=U(100)),
                asst("m1", [tool("Bash", command="ls")], usage=U(100)),
                asst("m2", [text("y")], usage=U(50)),
                user("b"), asst("m3", [text("z")], usage=U(0)),
                user("c"), asst("m4", [text("w")], usage=U(400))]
        w = self.week(self.run_rows(rows))
        self.assertEqual(w["M7_median"], 275)  # median(150, 400);0 的回合不入

    def test_samples_last5_and_files_written(self):
        rows = []
        for i in range(7):
            rows += [user(f"q{i}", ts=f"2026-11-03T0{i}:00:00Z"),
                     asst(f"m{i}", [text("要不要我繼續?")], ts=f"2026-11-03T0{i}:00:01Z")]
        data = self.run_rows(rows)
        self.assertEqual(len(data["samples"]["M3"]), 5)
        self.assertTrue(data["samples"]["M3"][-1]["line"] > data["samples"]["M3"][0]["line"])
        out = os.path.join(self.tmp, "out")
        glob_ = os.path.join(self.tmp, "projects", "p1", "*.jsonl")
        self.assertEqual(lt.main(["--since", "2026-10-01", "--until", "2026-12-31",
                                  "--projects", glob_, "--out", out]), 0)
        names = sorted(os.listdir(out))
        self.assertEqual(len(names), 2)
        md = open(os.path.join(out, names[1]), encoding="utf-8").read()
        self.assertIn("2026-W45", md)


def hook_att(kind, text_):
    return {"type": "attachment", "timestamp": TS, "attachment": {"type": kind, "content": [text_]}}


class TestMemoryMetrics(Base):
    RECALL = "我之前是不是寫過 qmd 的設定"

    def test_recall_re_same_as_hook(self):
        sys.path.insert(0, os.path.join(lt.CLAUDE_DIR, "hooks", "memory"))
        import memory_common
        self.assertEqual(lt.RECALL_RE, memory_common.RECALL_RE)

    def test_m4_re_same_as_hook(self):
        sys.path.insert(0, os.path.join(lt.CLAUDE_DIR, "hooks", "memory"))
        import memory_common
        self.assertEqual(lt.M4_RE.pattern, memory_common.CORRECTION_RE)

    def test_m8_no_search(self):
        w = self.week(self.run_rows([user(self.RECALL), asst("m1", [text("沒有")])]))
        self.assertEqual(w["M8"], {"num": 1, "den": 1})

    def test_m8_vault_search_or_qmd(self):
        rows = [user(self.RECALL), asst("m1", [tool("Grep", pattern="qmd", path="D:\\onedream")]),
                user("按照之前進度會報格式 報告 10/19~25"), asst("m2", [tool("mcp__qmd__query", searches=[])])]
        self.assertEqual(self.week(self.run_rows(rows))["M8"], {"num": 0, "den": 2})

    def test_m8_hook_injection_counts_other_attachment_not(self):
        rows = [user(self.RECALL), hook_att("hook_success", lt.RECALL_MARK + " x"),
                asst("m1", [text("a")]),
                user("11/16~11/22 我做啥"), hook_att("edited_text_file", lt.RECALL_MARK),
                asst("m2", [text("b")])]
        self.assertEqual(self.week(self.run_rows(rows))["M8"], {"num": 1, "den": 2})

    def test_m8_false_positive_guards(self):
        rows = [user("在那之前先pull"), user("剛剛之前的 E2E 數字"),
                user("看這段 <pasted_content id=\"a\">我之前是不是寫過</pasted_content id=\"a\">"),
                user(SR.replace("x", self.RECALL) + " 好")]
        self.assertEqual(self.week(self.run_rows(rows))["M8"], {"num": 0, "den": 0})

    def test_m8_automated_prompts_ignored(self):
        # 2026-12-01 實際事故:子代理回報以 <agent-message> 進回合,內文「上次跑了」被當成回想提問
        rows = [user('<agent-message from="a6fe">\n  VERDICT: FAIL\n'
                     '  上次跑了 58 passed\n</agent-message>'),
                user('<system-reminder id="61a1">\n' + self.RECALL
                     + '\n</system-reminder id="61a1">'),
                user("<task-notification>\n<task-id>x</task-id>\n" + self.RECALL
                     + "\n</task-notification>")]
        self.assertEqual(self.week(self.run_rows(rows))["M8"], {"num": 0, "den": 0})

    def test_cleanup_res_same_as_hook(self):
        sys.path.insert(0, os.path.join(lt.CLAUDE_DIR, "hooks", "memory"))
        import memory_common
        for name in ("PASTED_RE", "REMINDER_RE", "AUTOMATED_RE"):
            self.assertEqual(getattr(lt, name).pattern, getattr(memory_common, name).pattern, name)

    def test_m9_threshold_and_progress(self):
        calls = lambda n, p: [
            asst(f"{p}{i}", [tool("Agent", f"{p}{i}", subagent_type="scout")]) for i in range(n)]
        side = [asst(f"s{i}", [tool("Agent", f"s{i}")], isSidechain=True) for i in range(5)]
        self.assertEqual(
            self.week(self.run_rows([user("a")] + calls(19, "a") + side))["M9"],
            {"num": 0, "den": 0})
        self.assertEqual(
            self.week(self.run_rows([user("a")] + calls(20, "b")))["M9"], {"num": 1, "den": 1})
        wr = asst("w", [tool("Write", "w",
                             file_path="C:\\Users\\USER\\.claude\\progress\\x-1234abcd.md")])
        self.assertEqual(
            self.week(self.run_rows([user("a")] + calls(25, "c") + [wr]))["M9"],
            {"num": 0, "den": 1})


if __name__ == "__main__":
    unittest.main()
