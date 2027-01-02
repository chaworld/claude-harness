"""評測共用:設定、串流呼叫、強度注入、tokenizer、JSONL 落檔、續跑、併發。

工作目錄 W = 環境變數 EVAL_DIR,否則為本檔所在資料夾(腳本、config.json、data/、結果都放在 W)。
設定檔 = 環境變數 EVAL_CONFIG,否則 W/config.json(範本見 config.example.json)。
"""
import copy, json, os, re, threading, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor

W = os.environ.get("EVAL_DIR") or os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.environ.get("EVAL_CONFIG") or os.path.join(W, "config.json"), encoding="utf-8"))
BASE = CFG["base_url"].rstrip("/")                      # 例:http://localhost:8000/v1
ROOT = BASE[:-3] if BASE.endswith("/v1") else BASE      # /tokenize、/metrics 所在
MODEL = CFG["model"]
TIMEOUT = CFG.get("timeout_s", 1800)
_lock = threading.Lock()


def path(*p):
    return os.path.join(W, *p)


def headers():
    h = {"Content-Type": "application/json"}
    env = CFG.get("api_key_env")
    if env and os.environ.get(env):
        h["Authorization"] = "Bearer " + os.environ[env]
    return h


def post_json(url, body, timeout=60):
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers())
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def get_text(url, timeout=10):
    req = urllib.request.Request(url, headers=headers())
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8")


def max_model_len():
    if CFG.get("max_model_len"):
        return int(CFG["max_model_len"])
    try:
        for m in json.loads(get_text(BASE + "/models"))["data"]:
            if m["id"] == MODEL and m.get("max_model_len"):
                return int(m["max_model_len"])
    except Exception:
        pass
    return 32768


# ---------- tokenizer ----------
class Tok:
    """tokenizer 設定:
    - 檔案路徑(tokenizer.json)或 HF repo id → tokenizers 套件,精確
    - "server" → vLLM /tokenize、/detokenize,精確但每次走 HTTP
    - null / "approx" → 粗估(CJK 一字一 token、其餘 4 字元一 token),只適合沒有 tokenizer 時
    """
    _CJK = re.compile(r"[　-鿿豈-﫿]|[^　-鿿豈-﫿]{1,4}", re.S)

    def __init__(self, spec):
        self.mode, self.t = "approx", None
        if spec == "server":
            self.mode = "server"
        elif spec and spec != "approx":
            from tokenizers import Tokenizer
            self.t = Tokenizer.from_file(spec) if os.path.exists(spec) else Tokenizer.from_pretrained(spec)
            self.mode = "hf"

    def encode(self, text):
        if not text:
            return []
        if self.mode == "hf":
            return self.t.encode(text, add_special_tokens=False).ids
        if self.mode == "server":
            return post_json(ROOT + "/tokenize", {"model": MODEL, "prompt": text, "add_special_tokens": False},
                             timeout=600)["tokens"]
        return self._CJK.findall(text)

    def decode(self, ids):
        if self.mode == "hf":
            return self.t.decode(list(ids))
        if self.mode == "server":
            return post_json(ROOT + "/detokenize", {"model": MODEL, "tokens": list(ids)}, timeout=600)["prompt"]
        return "".join(ids)


_tok = None


def tok():
    global _tok
    if _tok is None:
        _tok = Tok(CFG.get("tokenizer"))
    return _tok


def ntok(text):
    return len(tok().encode(text)) if text else 0


# ---------- 推理強度 ----------
ST = CFG.get("strength") or {}
LEVELS = ST.get("levels") or []
ROLES = {"hard": "high", "default": "medium", "retrieval": "low", "rotate": ["low", "medium", "high"]}
ROLES.update(CFG.get("roles") or {})


def role(name):
    """邏輯角色 → 實際強度。模型沒有強度設定(levels 空)或角色值不在 levels → None(不注入)。"""
    v = ROLES.get(name)
    if isinstance(v, list):
        return [x for x in v if x in LEVELS] or [None]
    return v if v in LEVELS else None


def _subst(obj, level):
    vals = ST.get("level_values") or {}
    if isinstance(obj, dict):
        return {k: _subst(v, level) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_subst(v, level) for v in obj]
    if obj == "{level}":
        return vals.get(level, level)
    if isinstance(obj, str):
        return obj.replace("{level}", str(vals.get(level, level)))
    return obj


def _merge(dst, src):
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _merge(dst[k], v)
        else:
            dst[k] = v


def apply_strength(msgs, body, level):
    if not level:
        return msgs
    msgs = list(msgs)
    tpl = ST.get("system_prefix")
    if tpl:
        line = _subst(tpl, level)
        if msgs and msgs[0]["role"] == "system":
            msgs[0] = {"role": "system", "content": line + "\n" + msgs[0]["content"]}
        else:
            msgs.insert(0, {"role": "system", "content": line})
    if ST.get("body"):
        _merge(body, _subst(copy.deepcopy(ST["body"]), level))
    return msgs


# ---------- 呼叫 ----------
def _split_think(c, r):
    """伺服器沒開 reasoning parser 時,思考內容會以 <think>…</think> 混在 content。"""
    if CFG.get("think_tags") and "</think>" in c:
        head, _, tail = c.partition("</think>")
        return tail.lstrip(), (r + head.replace("<think>", "")).strip()
    return c, r


def chat(messages, strength=None, max_tokens=8192, tools=None, timeout=None):
    """送一次串流請求,回傳 content/reasoning/tool_calls/finish_reason/usage/延遲/token 數。錯誤記錄不重送。"""
    body = {"model": MODEL, "stream": True, "stream_options": {"include_usage": True}, "max_tokens": max_tokens}
    _merge(body, copy.deepcopy(CFG.get("extra_body") or {}))
    body["messages"] = apply_strength(messages, body, strength)
    if tools:
        body["tools"] = tools
    req = urllib.request.Request(BASE + "/chat/completions", data=json.dumps(body).encode("utf-8"), headers=headers())
    t0 = time.time(); ttft = None
    content, reasoning, calls = [], [], {}
    finish = usage = err = http = None
    try:
        with urllib.request.urlopen(req, timeout=timeout or TIMEOUT) as resp:
            http = resp.status
            for raw in resp:
                line = raw.decode("utf-8").strip()
                if not line.startswith("data:") or line == "data: [DONE]":
                    continue
                d = json.loads(line[5:])
                if d.get("usage"):
                    usage = d["usage"]
                for ch in d.get("choices", []):
                    delta = ch.get("delta", {})
                    pr = delta.get("reasoning") or delta.get("reasoning_content") or ""
                    pc = delta.get("content") or ""
                    tcs = delta.get("tool_calls") or []
                    if (pr or pc or tcs) and ttft is None:
                        ttft = time.time() - t0
                    reasoning.append(pr); content.append(pc)
                    for tc in tcs:
                        c = calls.setdefault(tc.get("index", 0), {"id": None, "name": "", "arguments": ""})
                        c["id"] = tc.get("id") or c["id"]
                        fn = tc.get("function") or {}
                        c["name"] += fn.get("name") or ""
                        c["arguments"] += fn.get("arguments") or ""
                    if ch.get("finish_reason"):
                        finish = ch["finish_reason"]
    except urllib.error.HTTPError as e:
        http = e.code; err = f"HTTP {e.code}: {e.read()[:300]!r}"
    except Exception as e:
        err = repr(e)[:300]
    c, r = _split_think("".join(content), "".join(reasoning))
    # API 回的 reasoning_tokens 常是 0 或缺,一律用 tokenizer 對文字重算
    try:
        rt, ct = ntok(r), ntok(c)
    except Exception:
        rt = ct = None
    return {"content": c, "reasoning": r, "tool_calls": [calls[k] for k in sorted(calls)],
            "finish_reason": finish, "usage": usage, "error": err, "http": http,
            "ttft_s": round(ttft, 3) if ttft else None, "e2e_s": round(time.time() - t0, 2),
            "reasoning_tokens": rt, "content_tokens": ct, "strength": strength, "tok_mode": tok().mode}


# ---------- 落檔、續跑、併發 ----------
def load_done(p, key):
    done = set()
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            for line in f:
                done.add(key(json.loads(line)))
    return done


def append(p, rec):
    rec.setdefault("ts", time.strftime("%Y-%m-%dT%H:%M:%S"))
    with _lock:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def pool(fn, jobs, concurrency):
    with ThreadPoolExecutor(max(1, concurrency)) as ex:
        list(ex.map(fn, jobs))


def log(*a):
    print(f"[{time.strftime('%H:%M:%S')}]", *a, flush=True)


def concurrency(default=4):
    return int(CFG.get("concurrency") or default)
