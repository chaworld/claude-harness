"""改動卡回查:量一個指標的現況(measure),並判定到期的改動卡有沒有效(due)。

卡片放在 docs\\retro\\cards\\*.md,格式照 docs\\retro\\範本-改動卡.md。
用法:
  python -X utf8 retro.py measure <指標> [--since 日期] [--until 日期] [--target 百分比]
  python -X utf8 retro.py due [--record] [--report 健檢報告.md]
指標:transcript_rules.py 的規則代號(例如 attempt),或 loop_telemetry.py 的 M2、M3、M4、M5、M8、M9。
全部都是「不好的次數 / 檢查次數」,越低越好;M5 是 verifier 判 FAIL 的比例。
套用當天新舊混在一起,前後都不算。同一則紀錄被複製到別的對話時只算一次。
due 預設只印結果;--record 才把有結論的判定寫回卡片。結束碼:0 成功,2 參數或卡片格式錯誤。
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import glob
import math
import os
import re
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import loop_telemetry as lt
import transcript_rules as tr

CARDS: str = os.path.join(lt.CLAUDE_DIR, "docs", "retro", "cards")
LOOP_METRICS: frozenset[str] = frozenset({"M2", "M3", "M4", "M5", "M8", "M9"})
REPORT_RULES: frozenset[str] = frozenset({"report-lines", "report-tail", "verdict-line"})
WORKERS: int = 4
RECHECK_DAYS: int = 28
Z_ALPHA, Z_POWER, P_MAX = 1.6449, 0.8416, 0.05  # 單尾 5%、檢定力 80%
FIELD: re.Pattern[str] = re.compile(r"^- ([^:\uff1a\n]+)[:\uff1a][ \t]*(.*)$", re.M)
COUNT: re.Pattern[str] = re.compile(r"(\d+)\s*/\s*(\d+)")
DAY: re.Pattern[str] = re.compile(r"\d{4}-\d\d-\d\d")
FINAL: frozenset[str] = frozenset({"有效", "沒效", "有副作用", "又再犯"})


class CardError(ValueError):
    """改動卡缺欄位或格式不對。"""


@dataclass
class Rate:
    """一段期間的量測結果。"""

    bad: int = 0
    total: int = 0
    models: collections.Counter[str] = field(default_factory=collections.Counter)

    @property
    def value(self) -> float:
        """比例;沒有樣本時是 0。"""
        return self.bad / self.total if self.total else 0.0

    def __str__(self) -> str:
        """印成「分子/分母(百分比)」。"""
        return f"{self.bad}/{self.total}({self.value:.1%})" if self.total else "0/0"


class Recorder(tr.Tally):
    """只留要量的那條規則,連行號一起記。"""

    def __init__(self, rule: str) -> None:
        """準備空清單。"""
        super().__init__()
        self.rule = rule
        self.events: list[tuple[str, int, bool]] = []

    def add(self, rule: str, bad: bool, where: str) -> None:
        """記一次檢查。"""
        if rule == self.rule:
            path, line = where.rsplit(":", 1)
            self.events.append((path, int(line), bad))


def scan_group(rule: str, kind: str, paths: list[str], cutoff: float) -> list[tuple]:
    """掃一組檔案,回傳(紀錄代號, 日期, 模型, 是否違規)。

    Args:
        rule: 規則代號。
        kind: "main" 是主對話;"parallel" 是同一對話的全部子代理;其餘是子代理種類。
        paths: 要掃的紀錄檔。
        cutoff: 主對話只看這個時間之後的列。
    """
    rec = Recorder(rule)
    if kind == "main":
        tr.MainScan(paths[0], rec).run(cutoff)
    elif kind == "parallel":
        tr.check_parallel(paths, rec)
    else:
        text, line = tr.last_report(paths[0])
        tr.check_report(kind, text, f"{paths[0]}:{line}", rec)
    wanted: dict[str, dict[int, list[bool]]] = {}
    for path, line, bad in rec.events:
        wanted.setdefault(path, {}).setdefault(line, []).append(bad)
    out = []
    for path, lines in wanted.items():
        for number, obj in lt.iter_lines(path):
            stamp = lt.parse_ts(obj.get("timestamp")) if number in lines else None
            if stamp:
                model = str((obj.get("message") or {}).get("model") or "")
                for index, bad in enumerate(lines[number]):
                    key = f"{obj.get('uuid') or path + str(number)}#{index}"
                    out.append((key, stamp.astimezone().date(), model, bad))
    return out


def measure_rule(rule: str, since: dt.date, until: dt.date, root: str) -> Rate:
    """量一條 transcript_rules 規則在期間內的違規比例。"""
    cutoff = dt.datetime.combine(since, dt.time()).timestamp()
    jobs: list[tuple[str, list[str]]] = []
    if rule in REPORT_RULES:
        jobs = [(k, [p]) for k, p in tr.agent_files(root, cutoff) if k in tr.REPORT_LIMIT]
    elif rule == "parallel":
        families: dict[str, list[str]] = collections.defaultdict(list)
        for _, path in tr.agent_files(root, cutoff):
            families[os.path.dirname(path)].append(path)
        jobs = [("parallel", paths) for paths in families.values()]
    else:
        jobs = [("main", [p]) for p in glob.glob(os.path.join(root, "*", "*.jsonl"))
                if os.path.getmtime(p) >= cutoff]
    # 大檔先做,最後才不會只剩一個行程在跑
    jobs.sort(key=lambda job: -sum(os.path.getsize(p) for p in job[1]))
    seen: set[str] = set()
    rate = Rate()
    with ProcessPoolExecutor(WORKERS) as pool:
        futures = [pool.submit(scan_group, rule, kind, paths, cutoff) for kind, paths in jobs]
        for future in futures:
            for key, day, model, bad in future.result():
                if key not in seen and since <= day <= until:
                    seen.add(key)
                    rate.bad += bad
                    rate.total += 1
                    rate.models[model] += bool(model)
    return rate


def measure(metric: str, since: dt.date, until: dt.date, root: str) -> Rate:
    """量一個指標在 since 到 until(都含)的比例。

    Raises:
        CardError: 指標代號不存在。
    """
    if metric in tr.RULES:
        return measure_rule(metric, since, until, root)
    if metric not in LOOP_METRICS:
        raise CardError(f"沒有這個指標:{metric}(可用:{', '.join([*tr.RULES, *sorted(LOOP_METRICS)])})")
    rate = Rate()
    for week in lt.build(since, until, os.path.join(root, "*", "*.jsonl"))["weeks"]:
        row = week[metric]
        bad, total = ((row["FAIL"], row["PASS"] + row["FAIL"]) if metric == "M5"
                      else (row["num"], row["den"]))
        rate.bad += bad
        rate.total += total
    return rate


def samples_needed(before: float, target: float) -> int | None:
    """前後各要多少樣本才看得出這個差距(單尾 5% 顯著、80% 檢定力);目標沒有比較低時回 None。"""
    if target >= before:
        return None
    spread = before * (1 - before) + target * (1 - target)
    return math.ceil((Z_ALPHA + Z_POWER) ** 2 * spread / (before - target) ** 2)


def p_lower(low: Rate, high: Rate) -> float:
    """「low 的比例其實沒有比 high 低」的單尾 p 值(兩比例 z 檢定)。"""
    if not low.total or not high.total:
        return 1.0
    pooled = (low.bad + high.bad) / (low.total + high.total)
    error = math.sqrt(pooled * (1 - pooled) * (1 / low.total + 1 / high.total))
    return 0.5 * math.erfc((high.value - low.value) / error / math.sqrt(2)) if error else 1.0


@dataclass
class Card:
    """一張改動卡。"""

    path: str
    fields: dict[str, str]

    @property
    def name(self) -> str:
        """檔名(不含副檔名)。"""
        return os.path.splitext(os.path.basename(self.path))[0]

    def get(self, key: str) -> str:
        """讀必填欄位;沒填就報錯。"""
        value = self.fields.get(key, "").strip()
        if not value:
            raise CardError(f"{self.path} 缺欄位「{key}」")
        return value

    def number(self, key: str) -> float:
        """讀數字欄位。"""
        found = re.search(r"\d+(?:\.\d+)?", self.get(key))
        if not found:
            raise CardError(f"{self.path} 的「{key}」不是數字")
        return float(found.group())

    def days(self, key: str) -> list[dt.date]:
        """讀欄位裡的日期。"""
        try:
            days = [dt.date.fromisoformat(d) for d in DAY.findall(self.get(key))]
        except ValueError as error:
            raise CardError(f"{self.path} 的「{key}」日期不存在") from error
        if not days:
            raise CardError(f"{self.path} 的「{key}」沒有日期")
        return days

    def rate(self, key: str) -> Rate:
        """讀「分子/分母」欄位。"""
        found = COUNT.search(self.get(key))
        if not found:
            raise CardError(f"{self.path} 的「{key}」要寫成 分子/分母")
        return Rate(int(found.group(1)), int(found.group(2)))


def load_cards(folder: str) -> list[Card]:
    """讀資料夾裡的全部改動卡。"""
    cards = []
    for path in sorted(glob.glob(os.path.join(folder, "*.md"))):
        with open(path, encoding="utf-8-sig") as handle:
            cards.append(Card(path, dict(FIELD.findall(handle.read()))))
    return cards


def rivals(card: Card, cards: list[Card], until: dt.date) -> list[str]:
    """同一指標、套用日落在比較期間內的其他卡;有的話分不出是誰的效果。"""
    start = card.days("改動前")[0]
    return [other.name for other in cards
            if other is not card and other.fields.get("指標") == card.get("指標")
            and other.get("狀態") != "待套用" and start <= other.days("套用日")[0] <= until]


def judge(card: Card, cards: list[Card], today: dt.date, root: str) -> tuple[str, str]:
    """判定一張已套用的卡。

    Returns:
        (判定, 說明)。判定在 FINAL 裡才是結論;其他是「進行中」「樣本不足」「無法歸因」。
    """
    metric, target = card.get("指標"), card.number("目標") / 100
    before, minimum = card.rate("改動前"), int(card.number("最少樣本"))
    applied, wait = card.days("套用日")[0], int(card.number("回查天數"))
    for key in ("改動前", "護欄改動前"):
        ends = DAY.findall(card.fields.get(key, ""))
        if ends and card.days(key)[-1] >= applied:
            raise CardError(f"{card.path} 的「{key}」要在套用日之前結束,請用 --until 前一天重量")
    if card.get("狀態") == "有效":
        since = max(card.days("判定")[-1] + dt.timedelta(1), today - dt.timedelta(RECHECK_DAYS))
        now = measure(metric, since, today, root)
        if now.total >= minimum and now.value > target:
            return "又再犯", f"判有效之後又升到 {now}"
        return "有效", f"判有效之後 {now}"
    after = measure(metric, applied + dt.timedelta(1), today, root)
    note = f"改動前 {before} → 改動後 {after},目標 {target:.0%}"
    passed = (today - applied).days
    if after.total < minimum:
        if passed < wait:
            return "進行中", f"{note};樣本 {after.total}/{minimum},第 {passed}/{wait} 天"
        return "樣本不足", f"{note};樣本 {after.total}/{minimum},繼續累積或換一個常發生的指標"
    others = rivals(card, cards, today)
    if others:
        return "無法歸因", f"{note};同期還有 {'、'.join(others)} 影響同一個指標"
    guard = card.fields.get("護欄", "").strip()
    if guard and guard != "無":
        old, new = card.rate("護欄改動前"), measure(guard, applied + dt.timedelta(1), today, root)
        note += f";護欄 {guard} {old} → {new}"
        if p_lower(old, new) < P_MAX:
            return "有副作用", note
    if after.value > target:
        return "沒效", note
    if p_lower(after, before) >= P_MAX:
        return "樣本不足", f"{note};差距可能只是運氣"
    return "有效", note


def record(card: Card, verdict: str, note: str, today: dt.date) -> None:
    """把結論寫回卡片的「狀態」與「判定」。"""
    with open(card.path, encoding="utf-8-sig", newline="") as handle:
        text = handle.read()
    for key, value in (("狀態", verdict), ("判定", f"{today} {verdict}:{note}")):
        text, count = re.subn(rf"^(- {key}[:\uff1a])[^\r\n]*", lambda m, v=value: f"{m[1]} {v}",
                              text, count=1, flags=re.M)
        if not count:
            raise CardError(f"{card.path} 缺欄位「{key}」")
    with open(card.path, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)


def due(folder: str, today: dt.date, root: str, write: bool) -> list[str]:
    """回查全部卡片,回傳報告的行。一張卡格式錯誤不影響其他卡。"""
    out = ["## 改動卡回查", "", "| 改動卡 | 判定 | 說明 |", "|---|---|---|"]
    cards = load_cards(folder)
    for card in cards:
        try:
            state = card.get("狀態")
            if state == "待套用":
                verdict, note = state, "還沒套用,不計算"
            elif state in ("試用中", "有效"):
                verdict, note = judge(card, cards, today, root)
                if write and verdict in FINAL and verdict != state:
                    record(card, verdict, note, today)
            elif state in FINAL | {"撤掉"}:
                verdict, note = state, card.fields.get("判定", "")
            else:
                raise CardError(f"{card.path} 的狀態「{state}」不認得")
        except CardError as error:
            verdict, note = "格式錯誤", str(error)
        out.append(f"| {card.name} | {verdict} | {note.replace('|', '/')} |")
    return out if cards else [*out[:2], "沒有改動卡。"]


def main(argv: list[str] | None = None) -> int:
    """命令列進入點。"""
    parser = argparse.ArgumentParser(description="量指標與回查改動卡")
    parser.add_argument("--projects-dir", default=tr.PROJECTS)
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("measure")
    one.add_argument("metric")
    one.add_argument("--since", type=dt.date.fromisoformat)
    one.add_argument("--until", type=dt.date.fromisoformat, default=dt.date.today())
    one.add_argument("--target", type=float, help="目標百分比;會算出要多少樣本")
    check = sub.add_parser("due")
    check.add_argument("--cards", default=CARDS)
    check.add_argument("--record", action="store_true")
    check.add_argument("--report", help="把結果附加到這份報告")
    args = parser.parse_args(argv)
    if args.command == "due":
        lines = due(args.cards, dt.date.today(), args.projects_dir, args.record)
        print("\n".join(lines))
        if args.report:
            with open(args.report, "a", encoding="utf-8", newline="\n") as handle:
                handle.write("\n" + "\n".join(lines) + "\n")
        return 0 if not any("| 格式錯誤 |" in line for line in lines) else 2
    since = args.since or args.until - dt.timedelta(27)
    try:
        rate = measure(args.metric, since, args.until, args.projects_dir)
    except CardError as error:
        print(error, file=sys.stderr)
        return 2
    print(f"{args.metric}:{rate},{since} ~ {args.until}")
    if rate.models:
        print("模型:" + "、".join(f"{m} {n}" for m, n in rate.models.most_common(4)))
    if args.target is not None:
        need = samples_needed(rate.value, args.target / 100)
        print("目標沒有比現況低" if need is None else f"要看出降到 {args.target:g}%:前後各約 {need} 筆")
    return 0


if __name__ == "__main__":
    sys.exit(main())
