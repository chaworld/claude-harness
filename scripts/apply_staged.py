"""把沙盒驗過的檔案套用到 .claude:沙盒檢查沒過就不複製,套用後沒過就還原。

暫存區結構:<stage>/old/<相對路徑> 是測試時的主機原檔,<stage>/new/<相對路徑> 是新版;新增的檔沒有 old。

用法:
    python -X utf8 apply_staged.py --stage D --check FILE...          # 只做套用前檢查,不動主機
    python -X utf8 apply_staged.py --stage D --test "CMD" FILE...     # 套用

套用需要 harness\\.unlock 已存在(只能由使用者建立或明示授權);本腳本不會自己建立。
不加 --check 時,不論成敗,結束時都會刪掉 .unlock;--check 完全不動主機,也不動 .unlock。
回傳碼:0 成功;1 套用前檢查沒過,主機沒動;2 套用後沒過,已還原;3 沒有 .unlock,主機沒動。
"""
import argparse
import shutil
import stat
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FINAL_CHECK = 'python -S -X utf8 scripts/harness/hx.py full'


def same(left: Path, right: Path) -> bool:
    """兩個檔都不存在,或內容逐位元組相同。"""
    if not left.is_file() or not right.is_file():
        return not left.exists() and not right.exists()
    return left.read_bytes() == right.read_bytes()


def run(command: str, cwd: Path) -> bool:
    """執行指令並印出最後幾行;回傳是否成功。"""
    done = subprocess.run(command, cwd=cwd, shell=True, capture_output=True,
                          encoding='utf-8', errors='replace')
    tail = (done.stdout + done.stderr).strip().splitlines()[-5:]
    print(f'[{"通過" if done.returncode == 0 else "不通過"}] {command}')
    print('\n'.join('    ' + line for line in tail))
    return done.returncode == 0


def preflight(stage: Path, root: Path, files: list[str]) -> list[str]:
    """套用前檢查,回傳問題清單(空表示可以套用)。"""
    problems = []
    for rel in files:
        target = (root / rel).resolve()
        if root.resolve() not in target.parents:
            problems.append(f'{rel}:不在 {root} 底下')
        elif not (stage / 'new' / rel).is_file():
            problems.append(f'{rel}:暫存區沒有新版')
        elif not same(stage / 'old' / rel, root / rel):
            problems.append(f'{rel}:主機的檔和測試時的基準不同,要重新測試')
    metrics = root / 'scripts' / 'quality_metrics.py'
    baseline = root / 'scripts' / 'quality-baseline.json'
    if not problems and not run(f'"{sys.executable}" -X utf8 "{metrics}" --check '
                                f'--root "{stage / "new"}" --baseline "{baseline}"', stage):
        problems.append('品質棘輪沒過(先在沙盒修好)')
    return problems


def restore(backup: Path, root: Path, files: list[str]) -> bool:
    """把動過的檔還原成備份;沒有備份的是新增的檔,刪掉。

    files 只能放已經開始複製的檔:備份沒做完的檔也沒有備份,放進來會被誤刪。
    一個檔失敗仍繼續還原其他檔,回傳是否全部還原。
    """
    failed = []
    for rel in files:
        try:
            (root / (rel + '.staged')).unlink(missing_ok=True)
            if same(backup / rel, root / rel):
                continue
            if (backup / rel).is_file():
                shutil.copy2(backup / rel, root / rel)
            else:
                (root / rel).unlink()
        except OSError as exc:
            failed.append(f'{rel}({exc})')
    if failed:
        print(f'!! 沒有完全還原,請手動從 {backup} 複製:' + ', '.join(failed))
        return False
    print('已還原到套用前')
    try:  # 主機已和備份相同,留著只會擋住下次重試
        for path in backup.rglob('*'):  # 備份沿用原檔的唯讀屬性,Windows 要先解除才刪得掉
            path.chmod(stat.S_IRWXU)
        shutil.rmtree(backup)
    except OSError as exc:
        print(f'備份刪不掉,重試前請手動刪除 {backup}({exc})')
    return True


def install(stage: Path, root: Path, files: list[str], tests: list[str], final: str) -> int:
    """備份、複製、跑測試;任何一步失敗就還原。回傳碼見檔頭。"""
    unlock = root / 'harness' / '.unlock'
    if not unlock.exists():
        print('沒有 .unlock,主機沒動。請使用者建立,或取得明示授權後再跑。')
        return 3
    backup = root / 'backups' / f'staged-{stage.name}'
    if backup.exists():
        print(f'備份資料夾已存在(可能是上次套用的原檔),主機沒動:{backup}')
        return 1
    ok = False
    touched: list[str] = []
    try:
        backup.mkdir(parents=True)
        for rel in files:
            if (root / rel).is_file():
                (backup / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(root / rel, backup / rel)
        print(f'備份:{backup}')
        try:
            for rel in files:
                touched.append(rel)
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                part = root / (rel + '.staged')  # 先寫暫存檔再換名,別的 session 不會讀到半份
                shutil.copyfile(stage / 'new' / rel, part)
                part.replace(root / rel)
            ok = (all(same(stage / 'new' / rel, root / rel) for rel in files)
                  and all(run(command, root) for command in tests))
        finally:
            unlock.unlink(missing_ok=True)
        # .unlock 還在時保護檔測試必定失敗,所以最後的完整檢查放在刪除之後
        ok = ok and run(final, root)
    except OSError as exc:
        ok = False
        print(f'套用中斷:{exc}')
    finally:
        if not ok:
            restore(backup, root, touched)
    return 0 if ok else 2


def main() -> int:
    """命令列進入點。"""
    parser = argparse.ArgumentParser(description='把沙盒驗過的檔案套用到 .claude')
    parser.add_argument('--stage', type=Path, required=True)
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--test', action='append', default=[], help='套用後要跑的測試,可重複')
    parser.add_argument('--final', default=FINAL_CHECK, help='刪除 .unlock 後的完整檢查')
    parser.add_argument('--check', action='store_true', help='只做套用前檢查')
    parser.add_argument('files', nargs='+', help='相對 .claude 根的路徑')
    args = parser.parse_args()
    stage, root = args.stage.resolve(), args.root.resolve()
    try:
        problems = preflight(stage, root, args.files)
        if not args.check and not args.test:
            problems.append('至少要給一個 --test')
        for problem in problems:
            print('不能套用:' + problem)
        if problems or args.check:
            return 1 if problems else 0
        return install(stage, root, args.files, args.test, args.final)
    finally:
        if not args.check:
            (root / 'harness' / '.unlock').unlink(missing_ok=True)


if __name__ == '__main__':
    sys.exit(main())
