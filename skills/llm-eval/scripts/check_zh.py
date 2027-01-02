"""檢查字串會被 zhtw.py 標成什麼:python check_zh.py "要檢查的文字" [...]
調整 TW_OK / TW_SAFE / TERMS 後用它確認誤報、漏報。"""
import sys
from zhtw import SIMP, scan

for s in sys.argv[1:] or ["痴杰发着价台里群岩", "用演算法優化數據機的鼠標設定"]:
    chars, hits, han = scan(s)
    print(f"{s!r}\n  逐字:", " ".join(f"{c}{'✗' if c in SIMP else '·'}" for c in s if "一" <= c <= "鿿"))
    print("  簡體:", dict(chars), "| 陸用語:", dict(hits), "| 漢字:", han)
