"""deploy.py 的 CLI 黑箱測試；所有部署都在 tmp_path 下進行，不碰真正的 skills 目錄。

涵蓋範圍：全新部署、target 父目錄與路徑合法性檢查、既有 target 的拒絕與 --replace
備份、排除 .claude／__pycache__／.pytest_cache／*.pyc、lint 閘門（FAIL 擋下、
--no-lint 略過、WARN 不擋），以及用 monkeypatch 模擬複製失敗回滾與雜湊不符。
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest

from conftest import CliResult


DEPLOYED_FILE_COUNT = 8


@pytest.fixture
def stage(make_skill: Callable[..., Path], tmp_path: Path) -> Path:
    """在暫存目錄建立一份要部署的最小 skill（tutor 模式、含 distill.json）。

    Args:
        make_skill: conftest 提供的 skill 產生函式。
        tmp_path: pytest 提供的本測試暫存目錄。

    Returns:
        stage 目錄 ``<tmp_path>/stage``，內含 8 個會被部署的檔案。
    """
    return make_skill(tmp_path / "stage")


@pytest.fixture
def target(tmp_path: Path) -> Path:
    """準備部署目標路徑：先建立父目錄 skills，但目標目錄本身還不存在。

    Args:
        tmp_path: pytest 提供的本測試暫存目錄。

    Returns:
        目標路徑 ``<tmp_path>/skills/demo-skill``。
    """
    (tmp_path / "skills").mkdir()
    return tmp_path / "skills" / "demo-skill"


def test_fresh_deploy_copies_everything(
    run_cli: Callable[..., CliResult],
    stage: Path,
    target: Path,
) -> None:
    """目標不存在時部署成功，輸出 DEPLOYED files=8、backup=none，檔案內容逐位元組相同。

    確認 SKILL.md 與 source/ch01.pdf 和 stage 完全一致，章節檔也有複製過去。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        stage: 要部署的 skill 目錄。
        target: 尚不存在的部署目標。
    """
    result = run_cli("deploy", str(stage), str(target))
    assert result.code == 0
    assert result.lines == [f"DEPLOYED files={DEPLOYED_FILE_COUNT} target={target} backup=none"]
    assert (target / "SKILL.md").read_bytes() == (stage / "SKILL.md").read_bytes()
    pdf_rel = Path("source") / "ch01.pdf"
    assert (target / pdf_rel).read_bytes() == (stage / pdf_rel).read_bytes()
    assert (target / "chapters" / "ch01-demo.md").is_file()


def test_parent_not_skills_exits_2(
    run_cli: Callable[..., CliResult],
    stage: Path,
    tmp_path: Path,
) -> None:
    """target 的父目錄不叫 skills 時拒絕部署：exit 2，而且不會建立目標目錄。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        stage: 要部署的 skill 目錄。
        tmp_path: pytest 提供的暫存目錄，用來建立父目錄名為 other 的目標路徑。
    """
    other = tmp_path / "other" / "demo-skill"
    other.parent.mkdir()
    result = run_cli("deploy", str(stage), str(other))
    assert result.code == 2
    assert not other.exists()


def test_allow_any_parent_overrides(
    run_cli: Callable[..., CliResult],
    stage: Path,
    tmp_path: Path,
) -> None:
    """加上 --allow-any-parent 後，父目錄不叫 skills 也能部署成功，SKILL.md 有複製過去。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        stage: 要部署的 skill 目錄。
        tmp_path: pytest 提供的暫存目錄，用來建立父目錄名為 other 的目標路徑。
    """
    other = tmp_path / "other" / "demo-skill"
    other.parent.mkdir()
    result = run_cli("deploy", str(stage), str(other), "--allow-any-parent")
    assert result.code == 0
    assert (other / "SKILL.md").is_file()


def test_missing_stage_exits_2(
    run_cli: Callable[..., CliResult],
    tmp_path: Path,
    target: Path,
) -> None:
    """stage 目錄不存在時，deploy 以 exit 2 結束。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        tmp_path: pytest 提供的暫存目錄，用來組出不存在的 stage 路徑 nostage。
        target: 部署目標。
    """
    assert run_cli("deploy", str(tmp_path / "nostage"), str(target)).code == 2


def test_target_inside_stage_exits_2(run_cli: Callable[..., CliResult], stage: Path) -> None:
    """target 位於 stage 之內時拒絕部署並 exit 2，即使它的父目錄名稱就是 skills。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        stage: 要部署的 skill 目錄；測試在它底下建立 skills/demo-skill 當目標。
    """
    inside = stage / "skills" / "demo-skill"
    inside.parent.mkdir()
    assert run_cli("deploy", str(stage), str(inside)).code == 2


def test_existing_target_without_replace_refused(
    run_cli: Callable[..., CliResult],
    stage: Path,
    target: Path,
) -> None:
    """target 已存在又沒加 --replace 時拒絕部署，舊內容原封不動。

    預期 exit 1、只輸出 ``REFUSED target-exists <target>``；target 內仍只有原本的
    old.txt 且內容不變，也不會產生 demo-skill.bak-* 備份目錄。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        stage: 要部署的 skill 目錄。
        target: 部署目標；測試先建立它並放入 old.txt。
    """
    target.mkdir()
    (target / "old.txt").write_text("old", encoding="utf-8")
    result = run_cli("deploy", str(stage), str(target))
    assert result.code == 1
    assert result.lines == [f"REFUSED target-exists {target}"]
    assert sorted(p.name for p in target.iterdir()) == ["old.txt"]
    assert (target / "old.txt").read_text(encoding="utf-8") == "old"
    assert not list(target.parent.glob("demo-skill.bak-*"))


def test_replace_makes_backup_and_new_content(
    run_cli: Callable[..., CliResult],
    stage: Path,
    target: Path,
) -> None:
    """加上 --replace 覆蓋既有 target 時，先把舊目錄改名成備份，再部署新內容。

    預期 exit 0，恰好產生一個 demo-skill.bak-* 備份且保有舊的 old.txt；新 target
    不再有 old.txt、SKILL.md 與 stage 相同，DEPLOYED 那一行帶出備份路徑。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        stage: 要部署的 skill 目錄。
        target: 部署目標；測試先建立它並放入 old.txt。
    """
    target.mkdir()
    (target / "old.txt").write_text("old", encoding="utf-8")
    result = run_cli("deploy", str(stage), str(target), "--replace")
    assert result.code == 0
    backups = list(target.parent.glob("demo-skill.bak-*"))
    assert len(backups) == 1
    assert (backups[0] / "old.txt").read_text(encoding="utf-8") == "old"
    assert not (target / "old.txt").exists()
    assert (target / "SKILL.md").read_bytes() == (stage / "SKILL.md").read_bytes()
    assert result.lines == [
        f"DEPLOYED files={DEPLOYED_FILE_COUNT} target={target} backup={backups[0]}"
    ]


def test_excluded_entries_are_not_copied(
    run_cli: Callable[..., CliResult],
    stage: Path,
    target: Path,
) -> None:
    """stage 裡的 .claude、__pycache__、.pytest_cache 與 *.pyc 都不會被部署。

    在 stage 放進這幾類檔案後部署，預期檔案數仍是 8，target 下不出現 .claude、
    scripts（裡面只有 __pycache__）、.pytest_cache 與 stray.pyc。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        stage: 要部署的 skill 目錄。
        target: 尚不存在的部署目標。
    """
    (stage / ".claude").mkdir()
    (stage / ".claude" / "quality.json").write_text("{}", encoding="utf-8")
    (stage / "scripts" / "__pycache__").mkdir(parents=True)
    (stage / "scripts" / "__pycache__" / "x.cpython-312.pyc").write_bytes(b"\x00")
    (stage / ".pytest_cache").mkdir()
    (stage / ".pytest_cache" / "README.md").write_text("cache", encoding="utf-8")
    (stage / "stray.pyc").write_bytes(b"\x00")
    result = run_cli("deploy", str(stage), str(target))
    assert result.code == 0
    assert result.lines == [f"DEPLOYED files={DEPLOYED_FILE_COUNT} target={target} backup=none"]
    assert not (target / ".claude").exists()
    assert not (target / "scripts").exists()
    assert not (target / ".pytest_cache").exists()
    assert not (target / "stray.pyc").exists()


def test_lint_fail_refuses_deploy(
    run_cli: Callable[..., CliResult],
    stage: Path,
    target: Path,
) -> None:
    """lint 有 FAIL 時拒絕部署：把 SKILL.md 的 description 改名，造成 SKILL-FM 錯誤。

    預期 exit 1，先印出該筆 FAIL，最後一行是 ``REFUSED lint-fail count=1``，
    而且不會建立 target。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        stage: 要部署的 skill 目錄。
        target: 尚不存在的部署目標。
    """
    skill_md = stage / "SKILL.md"
    skill_md.write_text(skill_md.read_text(encoding="utf-8").replace("description:", "desc:"),
                        encoding="utf-8", newline="\n")
    result = run_cli("deploy", str(stage), str(target))
    assert result.code == 1
    assert "FAIL SKILL-FM SKILL.md:1 缺少 description 或為空" in result.lines
    assert result.lines[-1] == "REFUSED lint-fail count=1"
    assert not target.exists()


def test_no_lint_skips_the_gate(
    run_cli: Callable[..., CliResult],
    stage: Path,
    target: Path,
) -> None:
    """加上 --no-lint 時略過 lint 閘門，SKILL.md 缺 description 也照樣部署成功。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        stage: 要部署的 skill 目錄。
        target: 尚不存在的部署目標。
    """
    skill_md = stage / "SKILL.md"
    skill_md.write_text(skill_md.read_text(encoding="utf-8").replace("description:", "desc:"),
                        encoding="utf-8", newline="\n")
    result = run_cli("deploy", str(stage), str(target), "--no-lint")
    assert result.code == 0
    assert (target / "SKILL.md").is_file()


def test_lint_warnings_do_not_block(
    run_cli: Callable[..., CliResult],
    stage: Path,
    target: Path,
) -> None:
    """lint 只有 WARN 時不擋部署：刪掉 tests/test-questions.md 後仍部署成功。

    預期 exit 0，DEPLOYED 的檔案數因為少了這個檔而變成 7，backup=none。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        stage: 要部署的 skill 目錄。
        target: 尚不存在的部署目標。
    """
    (stage / "tests" / "test-questions.md").unlink()
    result = run_cli("deploy", str(stage), str(target))
    assert result.code == 0
    assert result.lines == [f"DEPLOYED files={DEPLOYED_FILE_COUNT - 1} target={target} backup=none"]


def _import_deploy(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """把 scripts 目錄暫時加到 sys.path 最前面，再匯入 deploy 模組。

    pytest 以 -I 執行時 sys.path 不含 scripts 目錄，所以要靠 monkeypatch 加入；
    測試結束後 monkeypatch 會自動還原 sys.path。

    Args:
        monkeypatch: pytest 提供的 monkeypatch，用來暫時修改 sys.path。

    Returns:
        匯入後的 deploy 模組。
    """
    scripts_dir = Path(__file__).resolve().parent.parent / "scripts"
    monkeypatch.syspath_prepend(str(scripts_dir))
    import deploy

    return deploy


def _tree_hashes(root: Path) -> dict[str, str]:
    """計算目錄下每個檔案的 sha256，用來比對目錄在操作前後是否完全一致。

    期望值由測試自己用 hashlib 計算，不依賴被測的 deploy 或 snapshot 模組。

    Args:
        root: 要計算的目錄。

    Returns:
        相對路徑（正斜線）對應十六進位 sha256 的字典；只含檔案，不含目錄。
    """
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


DEPLOYED_RELS = [
    "CHANGELOG.md",
    "MAINTAINING.md",
    "SKILL.md",
    "chapters/ch01-demo.md",
    "distill.json",
    "glossary.md",
    "source/ch01.pdf",
    "tests/test-questions.md",
]


def test_copy_failure_rolls_back_to_old_target(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    stage: Path,
    target: Path,
    tmp_path: Path,
) -> None:
    """用 --replace 部署到一半複製失敗時，回滾成原本的 target，也不留下備份目錄。

    把 deploy.shutil.copy2 換成第 3 次呼叫就丟 OSError 的版本，再直接呼叫
    deploy.main。預期 exit 2、只輸出 ``ERROR copy-failed``；複製只嘗試了排序後的
    前 3 個檔；target 的檔案雜湊與部署前完全相同；skills 下只剩 demo-skill，
    沒有 .bak-* 目錄。

    Args:
        monkeypatch: 用來把 scripts 加入 sys.path，並替換 shutil.copy2。
        capsys: 用來擷取 deploy.main 印到 stdout 的內容。
        stage: 要部署的 skill 目錄。
        target: 部署目標；測試先放入 old.txt 與 sub/old2.txt 當舊內容。
        tmp_path: pytest 提供的暫存目錄，存放 deploy 的 log。
    """
    deploy = _import_deploy(monkeypatch)
    target.mkdir()
    (target / "old.txt").write_text("old", encoding="utf-8")
    (target / "sub").mkdir()
    (target / "sub" / "old2.txt").write_text("old2", encoding="utf-8")
    before = _tree_hashes(target)

    real_copy2 = deploy.shutil.copy2
    calls: list[tuple[Path, Path]] = []

    def flaky_copy2(src: Path, dst: Path, *args: object, **kwargs: object) -> object:
        """模擬不穩定的 copy2：記錄每次呼叫的 (src, dst)，第 3 次呼叫時丟出 OSError。

        Args:
            src: 來源檔路徑。
            dst: 目的檔路徑。
            *args: 原樣轉給真正 copy2 的其他位置參數。
            **kwargs: 原樣轉給真正 copy2 的關鍵字參數。

        Returns:
            第 3 次以外的呼叫，回傳真正 shutil.copy2 的回傳值（目的檔路徑）。

        Raises:
            OSError: 第 3 次呼叫時，模擬磁碟已滿。
        """
        calls.append((src, dst))
        if len(calls) == 3:
            raise OSError("disk full (simulated)")
        return real_copy2(src, dst, *args, **kwargs)

    monkeypatch.setattr(deploy.shutil, "copy2", flaky_copy2)
    code = deploy.main(
        [str(stage), str(target), "--replace", "--log-dir", str(tmp_path / "_logs")]
    )
    out = capsys.readouterr().out.splitlines()
    assert code == 2
    assert out == ["ERROR copy-failed"]
    assert calls == [
        (stage / "CHANGELOG.md", target / "CHANGELOG.md"),
        (stage / "chapters" / "ch01-demo.md", target / "chapters" / "ch01-demo.md"),
        (stage / "distill.json", target / "distill.json"),
    ]
    assert _tree_hashes(target) == before
    assert not list(target.parent.glob("demo-skill.bak-*"))
    assert [p.name for p in target.parent.iterdir()] == ["demo-skill"]


def test_hash_mismatch_reports_file_and_exits_1(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    stage: Path,
    target: Path,
    tmp_path: Path,
) -> None:
    """複製後雜湊不符時輸出 MISMATCH 並 exit 1，且每個檔的來源端與目的端都有比對。

    把 deploy.sha256_of 換成會對 target 端 SKILL.md 回傳假雜湊的版本，再呼叫
    deploy.main。預期 exit 1、只輸出 ``MISMATCH SKILL.md``；被計算雜湊的路徑
    恰好是 8 個部署檔在 stage 與 target 兩端各一次，共 16 次。

    Args:
        monkeypatch: 用來把 scripts 加入 sys.path，並替換 deploy.sha256_of。
        capsys: 用來擷取 deploy.main 印到 stdout 的內容。
        stage: 要部署的 skill 目錄。
        target: 尚不存在的部署目標。
        tmp_path: pytest 提供的暫存目錄，存放 deploy 的 log。
    """
    deploy = _import_deploy(monkeypatch)
    real_sha = deploy.sha256_of
    seen: list[Path] = []

    def tampered_sha(path: Path) -> str:
        """記錄被計算雜湊的路徑，並讓 target 端的 SKILL.md 回傳 64 個 0 的假雜湊。

        Args:
            path: 要計算雜湊的檔案路徑。

        Returns:
            target 端的 SKILL.md 回傳假雜湊，其他檔案回傳真正的 sha256。
        """
        seen.append(path)
        digest = real_sha(path)
        if path.name == "SKILL.md" and target in path.parents:
            return "0" * 64
        return digest

    monkeypatch.setattr(deploy, "sha256_of", tampered_sha)
    code = deploy.main([str(stage), str(target), "--log-dir", str(tmp_path / "_logs")])
    out = capsys.readouterr().out.splitlines()
    assert code == 1
    assert out == ["MISMATCH SKILL.md"]
    expected = {stage / rel for rel in DEPLOYED_RELS} | {target / rel for rel in DEPLOYED_RELS}
    assert set(seen) == expected
    assert len(seen) == 16
