"""繁中(台灣)檢查:簡體字偵測 + 陸用語計數。summarize.py e4 與 check_zh.py 共用。

簡體字:OpenCC STCharacters 首選繁體字(套 TWVariants 台灣字形後)不是自己 → 視為簡體;台灣通用字白名單 TW_OK 除外。
陸用語:s2t 轉換後,先遮蔽 TW_SAFE(台灣通用但含詞表子字串的詞),再由長到短比對 TERMS。
這些表在實際評測中經 3 輪 verifier 逐字驗收;要調整就改這裡,並用 check_zh.py 實測。
"""
import os
from collections import Counter

import opencc

TERMS = ["數據庫", "視頻會議", "筆記本電腦", "操作系統", "雲計算", "人工智能", "互聯網", "文件夾", "剪貼板", "字符串",
         "服務器", "打印機", "分辨率", "移動支付", "手機號", "軟件", "硬件", "信息", "視頻", "內存", "默認", "優化", "質量",
         "網絡", "鼠標", "打印", "界面", "硬盤", "激活", "博客", "短信", "鏈接", "菜單", "屏幕", "寬帶", "芯片",
         "代碼", "編程", "調試", "接口", "插件", "光標", "緩存", "運行", "算法", "變量", "對象", "數組", "模塊", "帖子",
         "信號", "激光", "粘貼", "在線", "賬號", "登錄", "U盤", "存儲", "高清", "網盤", "搜索", "卸載", "兼容", "調用",
         "線程", "進程", "端口", "質素", "攝像頭"]
# 「數據」不列:數據機、大數據、行動數據等在台灣通用(逐筆判定 11/11 為誤判)
BORDERLINE = {"優化"}  # 台灣也常見,另算排除它的寬鬆值
TW_SAFE = ["演算法", "數據機", "大數據", "行動數據", "博客來", "品質量化"]
TW_OK = set("台里后干只面范周注准游布占回表托了向克卷合采征凶出划吊借胡郁姜板沈症千曲朴局御念扎折栗核梁累舍蒙斗丑秋几仆咸谷松致志制才岩")
EXTRA_SIMP = set("着")

_s2t = opencc.OpenCC("s2t")
_dd = os.path.join(os.path.dirname(opencc.__file__), "dictionary")
_tw = {}
for _l in open(os.path.join(_dd, "TWVariants.txt"), encoding="utf-8"):
    _k, _, _v = _l.rstrip("\n").partition("\t")
    _tw[_k] = _v.split()[0]
SIMP = {}
for _l in open(os.path.join(_dd, "STCharacters.txt"), encoding="utf-8"):
    _k, _, _v = _l.rstrip("\n").partition("\t")
    _c = _v.split()
    if len(_k) == 1 and _c and _tw.get(_c[0], _c[0]) != _k and _k not in TW_OK:
        SIMP[_k] = _c
for _k in EXTRA_SIMP:
    SIMP.setdefault(_k, ["著"])


def scan(text):
    """回傳 (簡體字 Counter, 陸用語 Counter, 漢字數)。"""
    text = text or ""
    chars = Counter(c for c in text if c in SIMP)
    t = _s2t.convert(text)
    for w in TW_SAFE:
        t = t.replace(w, "■" * len(w))
    hits = Counter()
    for term in sorted(TERMS, key=len, reverse=True):
        n = t.count(term)
        if n:
            hits[term] += n
            t = t.replace(term, "□" * len(term))
    han = sum(1 for c in text if "一" <= c <= "鿿")
    return chars, hits, han
