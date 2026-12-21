"""apply_staged.py 的測試:全部在暫存目錄裡的假 .claude 進行。"""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))
import apply_staged  # noqa: E402

OK = f'"{sys.executable}" -c "raise SystemExit(0)"'
BAD = f'"{sys.executable}" -c "raise SystemExit(1)"'


@pytest.fixture
def box(tmp_path: Path) -> Path:
    """假主機 host/ 與暫存區 stage/:改 hooks/a.py、新增 hooks/b.py。"""
    host, stage = tmp_path / 'host', tmp_path / 'stage'
    for folder in (host / 'scripts', host / 'hooks', host / 'harness',
                   stage / 'old' / 'hooks', stage / 'new' / 'hooks'):
        folder.mkdir(parents=True)
    shutil.copy2(SCRIPTS / 'quality_metrics.py', host / 'scripts')
    shutil.copy2(SCRIPTS / 'quality-baseline.json', host / 'scripts')
    for path in (host / 'hooks' / 'a.py', stage / 'old' / 'hooks' / 'a.py'):
        path.write_text('"""舊。"""\n', encoding='utf-8')
    (stage / 'new' / 'hooks' / 'a.py').write_text('"""新。"""\n', encoding='utf-8')
    (stage / 'new' / 'hooks' / 'b.py').write_text('"""新檔。"""\n', encoding='utf-8')
    (host / 'harness' / '.unlock').touch()
    return tmp_path


def apply(box: Path, *extra: str, test: str = OK, final: str = OK) -> int:
    """跑套用腳本,回傳結束碼。"""
    return subprocess.run(
        [sys.executable, '-X', 'utf8', str(SCRIPTS / 'apply_staged.py'), '--stage',
         str(box / 'stage'), '--root', str(box / 'host'), '--test', test, '--final', final,
         *extra, 'hooks/a.py', 'hooks/b.py'], capture_output=True, timeout=60).returncode


def state(box: Path) -> tuple[str, bool, bool]:
    """(a.py 是新或舊, b.py 在不在, .unlock 在不在)。"""
    text = (box / 'host' / 'hooks' / 'a.py').read_text(encoding='utf-8')
    return ('新' if '新' in text else '舊', (box / 'host' / 'hooks' / 'b.py').exists(),
            (box / 'host' / 'harness' / '.unlock').exists())


def test_success_copies_and_removes_unlock(box: Path) -> None:
    """全部通過 -> 換成新版、有備份、.unlock 已刪。"""
    assert apply(box) == 0
    assert state(box) == ('新', True, False)
    backup = box / 'host' / 'backups' / 'staged-stage' / 'hooks' / 'a.py'
    assert '舊' in backup.read_text(encoding='utf-8')


def test_check_only_does_not_touch_host(box: Path) -> None:
    """--check -> 只檢查,主機與 .unlock 都不動。"""
    assert apply(box, '--check') == 0
    assert state(box) == ('舊', False, True)


def test_without_unlock_refuses_and_does_not_create_it(box: Path) -> None:
    """沒有 .unlock -> 拒絕,也不會自己建立。"""
    (box / 'host' / 'harness' / '.unlock').unlink()
    assert apply(box) == 3
    assert state(box) == ('舊', False, False)


def test_quality_failure_blocks_copy(box: Path) -> None:
    """沙盒新版有過長的行 -> 不複製(L358、L363、L364 的同一個坑)。"""
    (box / 'stage' / 'new' / 'hooks' / 'a.py').write_text(
        '"""新。"""\nX = "' + 'x' * 120 + '"\n', encoding='utf-8')
    assert apply(box) == 1
    assert state(box) == ('舊', False, False)


def test_host_changed_since_test_blocks_copy(box: Path) -> None:
    """主機的檔在測試後被改過 -> 不複製。"""
    (box / 'host' / 'hooks' / 'a.py').write_text('"""舊,別人改過。"""\n', encoding='utf-8')
    assert apply(box) == 1
    assert state(box)[:2] == ('舊', False)


def test_new_file_already_on_host_blocks_copy(box: Path) -> None:
    """要新增的檔主機已經有了 -> 不覆蓋。"""
    (box / 'host' / 'hooks' / 'b.py').write_text('"""別人的。"""\n', encoding='utf-8')
    assert apply(box) == 1
    assert '別人的' in (box / 'host' / 'hooks' / 'b.py').read_text(encoding='utf-8')


def test_existing_backup_is_never_restored_over_host(box: Path) -> None:
    """備份資料夾已存在 -> 停下,不可拿舊備份蓋掉主機。"""
    backup = box / 'host' / 'backups' / 'staged-stage' / 'hooks'
    backup.mkdir(parents=True)
    (backup / 'a.py').write_text('"""很久以前。"""\n', encoding='utf-8')
    assert apply(box) == 1
    assert (box / 'host' / 'hooks' / 'a.py').read_text(encoding='utf-8') == '"""舊。"""\n'
    assert '很久以前' in (backup / 'a.py').read_text(encoding='utf-8')


def test_backup_failure_never_deletes_host_files(box: Path,
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    """備份到第二個檔時磁碟出錯 -> 主機兩個原檔都要完好。"""
    host, stage = box / 'host', box / 'stage'
    for path in (host / 'hooks' / 'b.py', stage / 'old' / 'hooks' / 'b.py'):
        path.write_text('"""原本的 b。"""\n', encoding='utf-8')
    real = shutil.copy2

    def broken(src: Path, dst: Path) -> object:
        if Path(src) == host / 'hooks' / 'b.py':
            raise OSError('磁碟錯誤')
        return real(src, dst)

    monkeypatch.setattr(apply_staged.shutil, 'copy2', broken)
    files = ['hooks/a.py', 'hooks/b.py']
    assert apply_staged.install(stage, host, files, [OK], OK) == 2
    assert '舊' in (host / 'hooks' / 'a.py').read_text(encoding='utf-8')
    assert '原本的 b' in (host / 'hooks' / 'b.py').read_text(encoding='utf-8')


def test_read_only_target_is_untouched_and_retryable(box: Path) -> None:
    """主機檔唯讀 -> 主機不變;備份也要清掉,解除唯讀後能重試。"""
    target = box / 'host' / 'hooks' / 'a.py'
    target.chmod(0o444)
    assert apply(box, final=BAD) == 2
    assert state(box) == ('舊', False, False)
    assert not (box / 'host' / 'backups' / 'staged-stage').exists()
    target.chmod(0o644)
    (box / 'host' / 'harness' / '.unlock').touch()
    assert apply(box) == 0


def test_undeletable_backup_still_reports_restored(box: Path, capsys: pytest.CaptureFixture,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    """還原成功但備份刪不掉 -> 主機是舊版、回傳 2,並提示手動刪除。"""
    def locked(path: Path) -> None:
        raise PermissionError('使用中')

    monkeypatch.setattr(apply_staged.shutil, 'rmtree', locked)
    files = ['hooks/a.py', 'hooks/b.py']
    assert apply_staged.install(box / 'stage', box / 'host', files, [BAD], OK) == 2
    assert state(box) == ('舊', False, False)
    assert '手動刪除' in capsys.readouterr().out


def test_can_retry_after_restore(box: Path) -> None:
    """失敗還原後,重新取得 .unlock 就能再套用一次。"""
    assert apply(box, final=BAD) == 2
    (box / 'host' / 'harness' / '.unlock').touch()
    assert apply(box) == 0
    assert state(box) == ('新', True, False)


def test_error_in_the_middle_restores(box: Path) -> None:
    """複製第二個檔時出錯(目標的上層是檔案)-> 第一個檔也還原,.unlock 刪掉。"""
    (box / 'host' / 'blocked').write_text('', encoding='utf-8')
    (box / 'stage' / 'new' / 'blocked').mkdir()
    (box / 'stage' / 'new' / 'blocked' / 'c.txt').write_text('x', encoding='utf-8')
    command = [sys.executable, '-X', 'utf8', str(SCRIPTS / 'apply_staged.py'), '--stage',
               str(box / 'stage'), '--root', str(box / 'host'), '--test', OK, '--final', OK,
               'hooks/a.py', 'blocked/c.txt']
    assert subprocess.run(command, capture_output=True, timeout=60).returncode == 2
    assert state(box) == ('舊', False, False)


@pytest.mark.parametrize('failing', ['test', 'final'])
def test_failure_after_copy_restores(box: Path, failing: str) -> None:
    """套用後測試或完整檢查沒過 -> 還原,新增的檔刪掉,.unlock 也刪掉。"""
    assert apply(box, **{failing: BAD}) == 2
    assert state(box) == ('舊', False, False)


def test_path_outside_root_is_rejected(box: Path) -> None:
    """路徑跑出 .claude 之外 -> 不複製。"""
    assert apply(box, '../outside.py') == 1
    assert state(box)[:2] == ('舊', False)
