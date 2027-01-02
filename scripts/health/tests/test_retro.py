"""retro.py 的測試:量測去重與日期範圍、每一種判定、寫回卡片、格式錯誤。"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import retro

TODAY = dt.date(2026, 12, 29)
BASE = {"狀態": "試用中", "指標": "attempt", "改動前": "60/100,2026-11-20 ~ 2026-12-09",
        "目標": "30%", "護欄": "無", "護欄改動前": "", "套用日": "2026-12-10",
        "最少樣本": "40", "回查天數": "14", "判定": ""}


def card(folder: Path, name: str = "a", **changes: str) -> Path:
    """寫一張卡。"""
    path = folder / f"{name}.md"
    rows = [f"- {k}:{v}" for k, v in {**BASE, **changes}.items()]
    path.write_text("# 卡\n\n" + "\n".join(rows) + "\n", encoding="utf-8")
    return path


def fake(monkeypatch: pytest.MonkeyPatch, **rates: tuple[int, int]) -> list[tuple]:
    """把量測換成固定數字,並記下呼叫的期間。"""
    calls: list[tuple] = []

    def measure(metric: str, since: dt.date, until: dt.date, _root: str) -> retro.Rate:
        calls.append((metric, since, until))
        return retro.Rate(*rates[metric.replace("-", "_")])

    monkeypatch.setattr(retro, "measure", measure)
    return calls


def verdict(folder: Path, write: bool = False) -> str:
    """回查第一張卡,取判定欄。"""
    return retro.due(str(folder), TODAY, "", write)[4].split("|")[2].strip()


@pytest.mark.parametrize(("after", "changes", "expected"), [
    ((8, 50), {}, "有效"),
    ((25, 50), {}, "沒效"),
    ((1, 10), {}, "樣本不足"),
    ((1, 10), {"套用日": "2026-12-20"}, "進行中"),
    ((1, 4), {"最少樣本": "4"}, "樣本不足"),
    ((8, 50), {"狀態": "待套用", "套用日": ""}, "待套用"),
    ((25, 50), {"狀態": "有效", "判定": "2026-12-20 有效"}, "又再犯"),
    ((8, 50), {"狀態": "有效", "判定": "2026-12-20 有效"}, "有效"),
    ((8, 50), {"指標": ""}, "格式錯誤"),
    ((8, 50), {"狀態": "進行"}, "格式錯誤"),
    ((8, 50), {"套用日": "2026-13-40"}, "格式錯誤"),
    ((8, 50), {"套用日": "2026-12-09"}, "格式錯誤"),
    ((8, 50), {"護欄改動前": "2/50,2026-12-01 ~ 2026-12-10"}, "格式錯誤"),
])
def test_verdicts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                  after: tuple[int, int], changes: dict[str, str], expected: str) -> None:
    """每一種情況都要得到對應的判定。"""
    fake(monkeypatch, attempt=after)
    card(tmp_path, **changes)
    assert verdict(tmp_path) == expected


def test_guard_and_window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """護欄變差要判有副作用;套用當天不算進改動後。"""
    calls = fake(monkeypatch, attempt=(8, 50), M5=(40, 50))
    card(tmp_path, 護欄="M5", 護欄改動前="20/50")
    assert verdict(tmp_path) == "有副作用"
    assert calls[0] == ("attempt", dt.date(2026, 12, 11), TODAY)


@pytest.mark.parametrize(("other", "expected"), [
    ({"套用日": "2026-12-15"}, "無法歸因"), ({"套用日": "2026-11-25"}, "無法歸因"),
    ({"套用日": "2026-11-01"}, "有效"), ({"指標": "tilde"}, "有效"),
    ({"狀態": "待套用", "套用日": ""}, "有效")])
def test_rivals(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                other: dict[str, str], expected: str) -> None:
    """同一指標、期間重疊的另一張卡會讓結果無法歸因。"""
    fake(monkeypatch, attempt=(8, 50), tilde=(0, 0))
    card(tmp_path)
    card(tmp_path, "b", **other)
    assert verdict(tmp_path) == expected


def test_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """--record 才寫回;只動狀態與判定兩行。"""
    fake(monkeypatch, attempt=(8, 50))
    path = card(tmp_path)
    before = path.read_text(encoding="utf-8").splitlines()
    verdict(tmp_path)
    assert path.read_text(encoding="utf-8").splitlines() == before
    verdict(tmp_path, write=True)
    after = path.read_text(encoding="utf-8").splitlines()
    changed = [new for old, new in zip(before, after, strict=True) if old != new]
    assert changed[0] == "- 狀態: 有效"
    assert changed[1].startswith("- 判定: 2026-12-29 有效:")
    assert len(changed) == 2


def test_measure_dedupes_and_filters(tmp_path: Path) -> None:
    """複製到別份對話的同一則派工只算一次;範圍外的日期不算。"""
    def row(uid: str, day: str, prompt: str) -> str:
        return json.dumps({
            "type": "assistant", "uuid": uid, "timestamp": f"{day}T04:00:00.000Z",
            "message": {"model": "m", "content": [{
                "type": "tool_use", "id": uid, "name": "Agent",
                "input": {"subagent_type": "scout", "prompt": prompt}}]}}, ensure_ascii=False)

    folder = tmp_path / "proj"
    folder.mkdir()
    shared = row("u1", "2026-12-10", "找檔案")
    (folder / "a.jsonl").write_text(
        "\n".join([shared, row("u2", "2026-12-11", "第 1 次嘗試"), row("u3", "2026-12-20", "x")]),
        encoding="utf-8")
    (folder / "b.jsonl").write_text(shared, encoding="utf-8")
    rate = retro.measure("attempt", dt.date(2026, 12, 10), dt.date(2026, 12, 12), str(tmp_path))
    assert (rate.bad, rate.total, rate.models["m"]) == (1, 2, 2)


def test_measure_loop_metrics(monkeypatch: pytest.MonkeyPatch) -> None:
    """M 系列把各週加總;M5 算的是 FAIL 的比例,沒寫判定的不算。"""
    week = {"M4": {"num": 1, "den": 10}, "M5": {"PASS": 3, "FAIL": 1, "none": 5}}
    monkeypatch.setattr(retro.lt, "build", lambda *_: {"weeks": [week, week]})
    results = [retro.measure(name, TODAY, TODAY, "") for name in ("M4", "M5")]
    assert [(rate.bad, rate.total) for rate in results] == [(2, 20), (2, 8)]


def test_samples_needed() -> None:
    """樣本數估計:差距越小要越多;目標沒有比較低就沒有答案。"""
    assert retro.samples_needed(0.02, 0.01) == 1824
    assert retro.samples_needed(0.59, 0.30) == 34
    assert retro.samples_needed(0.3, 0.3) is None


def test_unknown_metric(capsys: pytest.CaptureFixture[str]) -> None:
    """指標代號打錯要回 2 並列出可用的。"""
    assert retro.main(["measure", "nope"]) == 2
    assert "attempt" in capsys.readouterr().err
