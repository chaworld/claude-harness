"""hx 自我測試:在暫存假 repo 植入每一類缺陷,確認都被攔截、輸出符合預算、成功只印一行。"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HX_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HX_DIR))

from core import estimate_tokens  # noqa: E402
import gate  # noqa: E402

CLEAN_SETTINGS = {
    "hooks": {
        "PreToolUse": [{"matcher": "Bash", "hooks": [
            {"type": "command", "command": "python hooks/guard.py", "timeout": 5}
        ]}]
    }
}
GUARD_OK = (
    'import json\nprint(json.dumps({"hookSpecificOutput": '
    '{"hookEventName": "PreToolUse", "permissionDecision": "allow"}}))\n'
)


def _make_repo(tmp: Path) -> Path:
    repo = tmp / "repo"
    (repo / "scripts" / "harness" / "contracts").mkdir(parents=True)
    for f in HX_DIR.glob("*.py"):
        shutil.copy(f, repo / "scripts" / "harness" / f.name)
    cfg = {
        "host_roots": ["C:\\Users\\X\\.claude"],
        "include": ["hooks/*", "scripts/*", ".claude/*", "settings.json"],
        "exclude": ["*/__pycache__/*", "scripts/harness/tests/*"], "py_paths": ["hooks"],
        "hookmap": False, "residue": False, "budget": {"lines": 15, "tokens": 250},
    }
    (repo / "scripts/harness/config.json").write_text(json.dumps(cfg), encoding="utf-8")
    (repo / "scripts/harness/contracts/env.json").write_text(
        json.dumps({"vars": {"HOME": {"source": "system"}, "HX_ROOT": {"source": "user"}}}),
        encoding="utf-8",
    )
    (repo / "scripts/harness/contracts/ports.json").write_text(
        json.dumps({"ports": {"8900": "fleet"}}), encoding="utf-8"
    )
    (repo / "hooks").mkdir()
    (repo / "hooks/guard.py").write_text(GUARD_OK, encoding="utf-8")
    (repo / "hooks/util.py").write_text(
        "def add(a, b, *, scale=1):\n    return (a + b) * scale\n", encoding="utf-8"
    )
    (repo / "hooks/user.py").write_text(
        "from util import add\nimport os\nx = add(1, 2)\nh = os.environ.get('HOME')\n",
        encoding="utf-8",
    )
    (repo / "settings.json").write_text(json.dumps(CLEAN_SETTINGS, indent=1), encoding="utf-8")
    (repo / ".claude").mkdir()
    (repo / ".claude/quality.json").write_text(
        json.dumps({"unit": "python hooks/util.py"}), encoding="utf-8"
    )
    return repo


def _hx(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-S", "-X", "utf8", str(repo / "scripts/harness/hx.py"), *args],
        cwd=repo, capture_output=True, text=True, encoding="utf-8",
    )


def _issues(repo: Path) -> list[dict]:
    return json.loads((repo / ".harness/last.json").read_text(encoding="utf-8"))["issues"]


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    return _make_repo(tmp_path)


def test_clean_repo_prints_one_line(repo: Path) -> None:
    p = _hx(repo, "fast")
    assert p.returncode == 0, p.stdout + p.stderr
    lines = p.stdout.strip().splitlines()
    assert (len(lines) == 1 and lines[0].startswith("OK fast ")
            and lines[0].split()[2].endswith("ms"))


SEEDS = {
    "PY-SYNTAX": ("hooks/bad.py", "def f(:\n    pass\n"),
    "PY-UNDEF": ("hooks/undef.py", "def g():\n    return lenght([1])\n"),
    "PY-IMPORT-NAME": ("hooks/imp.py", "from util import nothere\n"),
    "PY-ARITY": ("hooks/arity.py",
                 "from util import add\nadd(1)\nadd(1, 2, 3)\nadd(1, 2, scal=2)\n"),
    "PY-CYCLE": ("hooks/cyc_a.py", "import cyc_b\n"),
    "PY-DEP": ("hooks/dep.py", "import definitely_not_installed_pkg_xyz\n"),
    "ENV-UNDECLARED": ("hooks/envy.py", "import os\nv = os.environ['NEW_SECRET_TOKEN']\n"),
    "EOL-MIXED": ("hooks/eol.py", "a = 1\r\nb = 2\nc = 3\n"),
    "JSON-SYNTAX": ("hooks/broken.json", '{"a": 1,,}\n'),
}


@pytest.mark.parametrize("check", sorted(SEEDS))
def test_each_seed_is_caught_with_location(repo: Path, check: str) -> None:
    path, body = SEEDS[check]
    (repo / path).write_bytes(body.encode("utf-8"))
    if check == "PY-CYCLE":
        (repo / "hooks/cyc_b.py").write_text("import cyc_a\n", encoding="utf-8")
    p = _hx(repo, "fast")
    assert p.returncode == 1
    found = [i for i in _issues(repo) if i["check"] == check]
    assert found, p.stdout
    assert found[0]["path"].startswith("hooks/")
    if check not in ("JSON-SYNTAX",):
        assert found[0]["line"] >= 1
    assert f"{found[0]['path']}:{found[0]['line']}" in p.stdout


def test_arity_variants(repo: Path) -> None:
    (repo / "hooks/arity.py").write_text(
        "from util import add\nadd(1)\nadd(1, 2, 3)\nadd(1, 2, scal=2)\nadd(1, 2, scale=3)\n",
        encoding="utf-8",
    )
    _hx(repo, "fast")
    msgs = sorted(i["line"] for i in _issues(repo) if i["check"] == "PY-ARITY")
    assert msgs == [2, 3, 4]


def test_hook_contract_and_schema(repo: Path) -> None:
    (repo / "hooks/guard.py").write_text(
        GUARD_OK.replace('"PreToolUse"', '"PostToolUse"').replace('"allow"', '"yes"'),
        encoding="utf-8",
    )
    s = json.loads(json.dumps(CLEAN_SETTINGS))
    s["hooks"]["PreToolUse"].append({
        "matcher": "Edit(",
        "hooks": [{"type": "command", "command": "python hooks/missing.py"}],
    })
    (repo / "settings.json").write_text(json.dumps(s, indent=1), encoding="utf-8")
    p = _hx(repo, "fast")
    checks = {i["check"] for i in _issues(repo)}
    assert {"HOOK-CONTRACT", "HOOK-SCRIPT", "HOOK-SCHEMA"} <= checks, p.stdout


def test_quality_and_port_conflict(repo: Path) -> None:
    (repo / ".claude/quality.json").write_text(
        json.dumps({"gone": "python C:\\Users\\X\\.claude\\hooks\\gone.py"}), encoding="utf-8"
    )
    (repo / ".claude/launch.json").write_text(
        json.dumps({"configurations": [{"name": "a", "port": 8900}, {"name": "b", "port": 8900}]}),
        encoding="utf-8",
    )
    _hx(repo, "fast")
    checks = {i["check"] for i in _issues(repo)}
    assert {"QUALITY-REF", "PORT-CONFLICT"} <= checks


def test_many_failures_respect_budget(repo: Path) -> None:
    for k in range(40):
        (repo / f"hooks/u{k}.py").write_text(f"x = undefined_{k}\n" * 3, encoding="utf-8")
    p = _hx(repo, "fast")
    out = p.stdout.strip()
    assert p.returncode == 1
    assert len(out.splitlines()) <= 15
    assert estimate_tokens(out) <= 250
    assert "more -> .harness/last.json" in out


def test_baseline_ratchet(repo: Path) -> None:
    (repo / "hooks/undef.py").write_text("x = legacy_name\n", encoding="utf-8")
    assert _hx(repo, "baseline").returncode == 0
    assert _hx(repo, "fast").returncode == 0
    (repo / "hooks/undef2.py").write_text("y = brand_new\n", encoding="utf-8")
    assert _hx(repo, "fast").returncode == 1


PS_SEEDS = {
    "unclosed brace": ("function f {\n  $a = 1\n", 1),
    "wrong closer": ("$x = @(1, 2}\n", 1),
    "unterminated string": ("$a = 'x\n$b = 2\n", 2),
    "unterminated here-string": ("$h = @'\nabc\n  '@ not at start\n", 3),
    "sub-expression": ('$s = "v=$($x.Name"\n', 1),
}
PS_GOOD = ("$s = \"a $($x.Name) `\"q`\" b\"\n$h = @\"\nline $(Get-Date) ( {\n\"@\n"
           "# comment ( {\n<# block ( #>\n"
           "$t = 'it''s'\nif ($a) { $b = [int[]]@(1,2) }\n")


@pytest.mark.parametrize("name", sorted(PS_SEEDS))
def test_ps1_lexer_catches_structure_errors(repo: Path, name: str) -> None:
    body, _ = PS_SEEDS[name]
    (repo / "hooks/bad.ps1").write_text(body, encoding="utf-8")
    p = _hx(repo, "fast")
    found = [i for i in _issues(repo) if i["check"] == "PS1-STRUCT"]
    assert found and found[0]["line"] >= 1, p.stdout


def test_ps1_lexer_accepts_valid_constructs(repo: Path) -> None:
    (repo / "hooks/good.ps1").write_text(PS_GOOD, encoding="utf-8")
    p = _hx(repo, "fast")
    assert p.returncode == 0, p.stdout


@pytest.mark.skipif(shutil.which("pwsh") is None, reason="pwsh not installed")
def test_ps1_syntax_cached(repo: Path) -> None:
    cfgp = repo / "scripts/harness/config.json"
    cfg = json.loads(cfgp.read_text(encoding="utf-8"))
    cfg["ps1_parser"] = "pwsh"
    cfgp.write_text(json.dumps(cfg), encoding="utf-8")
    (repo / "hooks/bad.ps1").write_text("function f {\n  if ($x { }\n", encoding="utf-8")
    _hx(repo, "fast")
    assert any(i["check"] == "PS1-SYNTAX" for i in _issues(repo))
    # 第二次走快取,不再呼叫 pwsh
    _hx(repo, "fast")
    notes = json.loads((repo / ".harness/last.json").read_text(encoding="utf-8"))["notes"]
    assert not any("pwsh parsed" in n for n in notes)


def test_where_and_slice(repo: Path) -> None:
    p = _hx(repo, "where", "add")
    assert p.returncode == 0 and "hooks/util.py:1 def" in p.stdout
    p = _hx(repo, "slice", "hooks/util.py:2", "-n", "1")
    assert "    2| " in p.stdout


def test_run_gate_compresses_traceback(repo: Path) -> None:
    (repo / "hooks/boom.py").write_text(
        "import json\n\ndef f():\n    json.loads('{bad')\n\nf()\n", encoding="utf-8"
    )
    p = _hx(repo, "run", "--", sys.executable, "hooks/boom.py")
    out = p.stdout.strip().splitlines()
    assert p.returncode == 1 and len(out) <= 15
    assert any("hooks/boom.py:4 in f" in ln for ln in out)
    assert any(ln.startswith("json.decoder.JSONDecodeError") for ln in out)
    assert not any("json/decoder.py" in ln or "json\\decoder.py" in ln for ln in out)


def test_test_tier_locates_free_text_failure_in_script(repo: Path) -> None:
    (repo / "hooks/t_case.py").write_text(
        "import sys\n\nCASES = ['ok-case', 'missing-folder-check']\n"
        "for c in CASES:\n    if c == 'missing-folder-check':\n"
        "        print(f'[{c}] FAIL folder gone')\n        sys.exit(1)\n",
        encoding="utf-8")
    (repo / ".claude/quality.json").write_text(
        json.dumps({"case test": "python hooks/t_case.py"}), encoding="utf-8"
    )
    p = _hx(repo, "test")
    assert p.returncode == 1
    iss = [i for i in _issues(repo) if i["check"] == "TEST"]
    assert iss and iss[0]["path"] == "hooks/t_case.py" and iss[0]["line"] in (3, 5), iss


def test_locate_rejects_unverifiable_positions() -> None:
    real = Path(gate.__file__).resolve().relative_to(gate.REPO_ROOT).as_posix()
    assert gate.locate(f"see {real}:3 here") == (real, 3)
    for bad in (f"{real}:999999 x", "node_modules/foo/index.js:10",
                "lib/site-packages/pkg/mod.py:44",
                "../up/x.py:7", "v1.2.json:3", "no_such_file.py:5", f"{real}:0"):
        assert gate.locate(bad) is None, bad


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_gitignored_quality_contract_is_still_checked(repo: Path) -> None:
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / ".gitignore").write_text("/*\n!/hooks\n!/scripts\n!/settings.json\n", encoding="utf-8")
    (repo / ".claude/quality.json").write_text(
        json.dumps({"gone": "python C:\\Users\\X\\.claude\\hooks\\gone.py"}),
        encoding="utf-8",
    )
    _hx(repo, "fast")
    assert any(i["check"] == "QUALITY-REF" for i in _issues(repo))


def test_gate_strips_ansi_and_dedupes() -> None:
    raw = "\x1b[31mERROR: boom happened\x1b[0m\n" * 5 + "ok line\n"
    assert gate.compress(raw, []) == ["ERROR: boom happened (x5)"]


def test_gate_pytest_and_powershell() -> None:
    raw = ("____ test_x ____\n"
           "tests/test_a.py:12: in test_x\n    assert f() == 2\nE   assert 1 == 2\n"
           "E    +  where 1 = f()\nE   extra\n"
           "FAILED tests/test_a.py::test_x - assert 1 == 2\n")
    out = gate.compress(raw, [])
    assert (out[0] == "tests/test_a.py:12 in" and "assert 1 == 2" in out[1]
            and len([o for o in out if o.startswith("  ")]) == 2)
    ps = ("Write-Error: something bad\n"
          "At C:\\Users\\X\\.claude\\hooks\\t.ps1:7 char:3\n+ throw 'x'\n")
    out = gate.compress(ps, ["C:\\Users\\X\\.claude"])
    assert any(o.startswith("hooks/t.ps1:7") for o in out)
