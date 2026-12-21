"""測試套件初始化：把專案根目錄加進 sys.path，讓各測試模組可以 ``import agentlog``。"""
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))
