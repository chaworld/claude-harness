"""每月檢查清單的程式版(harness\\90-handover.md §4 前六項與 §6 的設定快照)。

用法: python -X utf8 monthly_audit.py [--root DIR]
每項印 OK 或 FAIL 與修法;有 FAIL 回 1。只讀,不改任何東西。
第七項「抽一個對話看有沒有驗收」要讀懂內容,不在這裡。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys

ROOT: str = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REQUIRED: tuple[str, ...] = (
    "CLAUDE.md", "AGENTS.md",
    *(f"harness/{n}.md" for n in (
        "00-diagnosis", "10-dispatch", "20-judgment", "30-templates", "40-evolution",
        "41-lessons", "90-handover")),
    "agents/scout.md", "agents/verifier.md", "agents/code-test.md",
    "hooks/code_test_write_guard.py", "hooks/verifier_write_guard.py",
    "skills/web-research/SKILL.md", "skills/playwright-cli/SKILL.md")
MAX_SKILLS: int = 30
PLUGINS_OFF: tuple[str, ...] = ("superpowers", "playwright", "github")
JUNCTIONS: tuple[str, ...] = (
    "C--", "C--Users-USER", "C--Users-USER-Desktop", "D--onedream",
    "--wsl-localhost-Ubuntu-home-user")
CLAUDE_REF: re.Pattern[str] = re.compile(r"harness\\(\d\d-[a-z]+\.md)")


def check_files(root: str) -> list[str]:
    """必要檔案與 CLAUDE.md 指到的 harness 檔都要存在。"""
    names = list(REQUIRED)
    claude = os.path.join(root, "CLAUDE.md")
    if os.path.isfile(claude):
        with open(claude, encoding="utf-8-sig") as handle:
            names += [f"harness/{n}" for n in CLAUDE_REF.findall(handle.read())]
    return [f"缺檔 {n}:用 git -C {root} log -- \"{n}\" 找回"
            for n in dict.fromkeys(names) if not os.path.isfile(os.path.join(root, n))]


def check_skills(root: str) -> list[str]:
    """skill 資料夾太多,代表刪掉的又長回來。"""
    base = os.path.join(root, "skills")
    count = sum(os.path.isdir(os.path.join(base, n)) for n in os.listdir(base)) \
        if os.path.isdir(base) else 0
    return [f"skills 有 {count} 個資料夾,上限 {MAX_SKILLS}:找出最近新增的,確認是不是自己要的"] \
        if count > MAX_SKILLS else []


def check_settings(root: str) -> list[str]:
    """設定檔要和 90 §6 的快照一致。"""
    try:
        with open(os.path.join(root, "settings.json"), encoding="utf-8-sig") as handle:
            settings = json.load(handle)
    except (OSError, ValueError) as error:
        return [f"settings.json 讀不到:{error}"]
    problems = []
    if "model" in settings:
        problems.append(f"settings.json 多了 model={settings['model']!r}:"
                        "預設模型不由此檔設定,確認是誰改的再拿掉這個鍵")
    if settings.get("effortLevel") != "xhigh":
        problems.append(f"effortLevel 是 {settings.get('effortLevel')!r},應為 'xhigh'")
    for name, enabled in (settings.get("enabledPlugins") or {}).items():
        if enabled and name.split("@")[0] in PLUGINS_OFF:
            problems.append(f"plugin {name} 被打開了,應為 false")
    return problems


def check_hook_map(root: str) -> list[str]:
    """hook 掛載要和對照表一致。"""
    script = os.path.join(root, "scripts", "hook_map.py")
    done = subprocess.run([sys.executable, "-X", "utf8", script, "--check"],
                          capture_output=True, timeout=60, check=False)
    return [] if done.returncode == 0 else [
        f"hook-map.md 和 settings.json 不一致:執行 python -X utf8 {script} 重新產生"]


def check_playwright(_root: str) -> list[str]:
    """playwright-cli 要能印出版本。"""
    exe = shutil.which("playwright-cli")
    if not exe:
        return ["找不到 playwright-cli:npm install -g @playwright/cli"]
    done = subprocess.run([exe, "--version"], capture_output=True, timeout=60, check=False)
    return [] if done.returncode == 0 and done.stdout.strip() else [
        "playwright-cli --version 沒有印出版本:重新安裝 @playwright/cli"]


def check_lessons(root: str) -> list[str]:
    """踩坑紀錄太長就該蒸餾;門檻和健檢共用同一個數字。"""
    with open(os.path.join(root, "scripts", "health", "thresholds.json"),
              encoding="utf-8-sig") as handle:
        limit = int(json.load(handle)["lessons_lines"])
    with open(os.path.join(root, "harness", "41-lessons.md"), encoding="utf-8-sig") as handle:
        count = sum(1 for _ in handle)
    return [f"41-lessons.md 有 {count} 行,門檻 {limit}:看 _每日體檢.md 的蒸餾提案"] \
        if count > limit else []


def check_junctions(root: str) -> list[str]:
    """五個記憶連結都要還是連結,而且指得到東西。"""
    problems = []
    for name in JUNCTIONS:
        path = os.path.join(root, "projects", name, "memory")
        if not os.path.isjunction(path):
            problems.append(f"{path} 不是連結:照 90-handover.md §2 的指令重建")
        elif not os.path.isdir(os.path.realpath(path)):
            problems.append(f"{path} 指到的資料夾不存在")
    return problems


CHECKS = (
    ("必要檔案", check_files), ("skill 數量", check_skills), ("設定快照", check_settings),
    ("hook 對照表", check_hook_map), ("Playwright CLI", check_playwright),
    ("踩坑紀錄長度", check_lessons), ("記憶連結", check_junctions))


def main(argv: list[str] | None = None) -> int:
    """命令列進入點;有任何一項不過就回 1。"""
    parser = argparse.ArgumentParser(description="每月檢查清單")
    parser.add_argument("--root", default=ROOT)
    root = parser.parse_args(argv).root
    failed = 0
    for title, check in CHECKS:
        try:
            problems = check(root)
        except (OSError, ValueError, KeyError, TypeError, AttributeError,
                subprocess.SubprocessError) as error:
            problems = [f"檢查本身失敗:{error}"]
        failed += bool(problems)
        print(f"{'FAIL' if problems else 'OK  '} {title}")
        for problem in problems:
            print(f"       {problem}")
    print(f"每月檢查:{len(CHECKS) - failed} 項通過,{failed} 項不過")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
