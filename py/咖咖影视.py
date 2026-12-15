# -*- coding: utf-8 -*-
"""咖咖影视 · TVBox / FongMi py 源

协议（来自云享4K 小程序 kk.js）：
  POST {host}/api/vod/{method}，JSON 请求体
  响应 {"code":0,"data":"<base64(AES-128-CBC 密文)>"}，key = iv = b'd3799pudaccmtyyo'
接口：init / rankList / searchList / vodDetail / vodParse
"""
import base64
import json
import re
import ssl
import threading
import time
import urllib.request

try:
    from base.spider import Spider as BaseSpider
except Exception:
    class BaseSpider(object):
        pass


HOSTS = [
    "http://mtyy.wwaqy.com",
    "http://mtyy2.wwaqy.com",
    "http://mtyy.lizhun.xn--6qq986b3xl",
    "http://154.222.25.72:8536",
]
KEY = b"d3799pudaccmtyyo"
UA = ("Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36")
MEDIA_RE = re.compile(r"\.(?:m3u8|mp4|flv|mkv|mov|mpd|ts)(?:\?.*)?$", re.I)

_SSL = ssl.create_default_context()
_SSL.check_hostname = False
_SSL.verify_mode = ssl.CERT_NONE


# ---------------------------------------------------------------- AES-128-CBC
def _gmul(a, b):
    p = 0
    for _ in range(8):
        if b & 1:
            p ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1B
        b >>= 1
    return p


def _build_sbox():
    inv = [0] * 256
    for i in range(1, 256):
        r, base, e = 1, i, 254
        while e:
            if e & 1:
                r = _gmul(r, base)
            base = _gmul(base, base)
            e >>= 1
        inv[i] = r

    def rotl(x, n):
        return ((x << n) | (x >> (8 - n))) & 0xFF

    return [inv[i] ^ rotl(inv[i], 1) ^ rotl(inv[i], 2) ^
            rotl(inv[i], 3) ^ rotl(inv[i], 4) ^ 0x63 for i in range(256)]


SBOX = _build_sbox()
INV_SBOX = [0] * 256
for _i in range(256):
    INV_SBOX[SBOX[_i]] = _i
RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36, 0x6C, 0xD8, 0xAB, 0x4D]


class _AES(object):
    def __init__(self, key):
        self.nk = len(key) // 4
        self.nr = self.nk + 6
        self.rk = self._expand(key)

    def _expand(self, key):
        w = [list(key[i:i + 4]) for i in range(0, len(key), 4)]
        for i in range(self.nk, 4 * (self.nr + 1)):
            t = list(w[i - 1])
            if i % self.nk == 0:
                t = [SBOX[b] for b in t[1:] + t[:1]]
                t[0] ^= RCON[i // self.nk - 1]
            elif self.nk > 6 and i % self.nk == 4:
                t = [SBOX[b] for b in t]
            w.append([w[i - self.nk][j] ^ t[j] for j in range(4)])
        return w

    def _add(self, s, rnd):
        for c in range(4):
            for r in range(4):
                s[r][c] ^= self.rk[rnd * 4 + c][r]

    def decrypt_block(self, block):
        s = [[block[r + 4 * c] for c in range(4)] for r in range(4)]
        self._add(s, self.nr)
        for rnd in range(self.nr - 1, 0, -1):
            for r in range(1, 4):
                s[r] = s[r][-r:] + s[r][:-r]
            for r in range(4):
                for c in range(4):
                    s[r][c] = INV_SBOX[s[r][c]]
            self._add(s, rnd)
            for c in range(4):
                a0, a1, a2, a3 = s[0][c], s[1][c], s[2][c], s[3][c]
                s[0][c] = _gmul(a0, 14) ^ _gmul(a1, 11) ^ _gmul(a2, 13) ^ _gmul(a3, 9)
                s[1][c] = _gmul(a0, 9) ^ _gmul(a1, 14) ^ _gmul(a2, 11) ^ _gmul(a3, 13)
                s[2][c] = _gmul(a0, 13) ^ _gmul(a1, 9) ^ _gmul(a2, 14) ^ _gmul(a3, 11)
                s[3][c] = _gmul(a0, 11) ^ _gmul(a1, 13) ^ _gmul(a2, 9) ^ _gmul(a3, 14)
        for r in range(1, 4):
            s[r] = s[r][-r:] + s[r][:-r]
        for r in range(4):
            for c in range(4):
                s[r][c] = INV_SBOX[s[r][c]]
        self._add(s, 0)
        return bytes(s[r][c] for c in range(4) for r in range(4))


_AES_INST = None


def _aes():
    global _AES_INST
    if _AES_INST is None:
        _AES_INST = _AES(KEY)
    return _AES_INST


def _aes_cbc_dec(data):
    a, iv = _aes(), list(KEY)
    out = bytearray()
    for i in range(0, len(data) - len(data) % 16, 16):
        block = data[i:i + 16]
        dec = a.decrypt_block(block)
        out += bytes(dec[j] ^ iv[j] for j in range(16))
        iv = list(block)
    n = out[-1] if out else 0
    return bytes(out[:-n]) if 0 < n <= 16 else bytes(out)


# ---------------------------------------------------------------- 小工具
def _b64e(raw):
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(s):
    s = str(s or "")
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _s(v, default=""):
    return default if v is None else str(v)


def _clean(v):
    return re.sub(r"<[^>]+>", "", _s(v)).strip()


def _num(x):
    return int(x) if str(x).lstrip("-").isdigit() else x


def _rank(name):
    """线路排序：4K 高清 → 蓝光 → 官方 → 备用 → 其它。"""
    if name.startswith("高清"):
        return 0
    if "蓝光" in name:
        return 1
    if "官方" in name:
        return 2
    if "备用" in name:
        return 3
    return 4


def _label(name):
    if name.startswith("高清"):
        return name.replace("高清", "高清4K", 1)
    return name


class Spider(BaseSpider):
    _CACHE = {}

    def __init__(self):
        self.hosts = list(HOSTS)
        self.timeout = 8

    def getName(self):
        return "咖咖影视"

    def init(self, extend=""):
        cfg = {}
        if isinstance(extend, dict):
            cfg = extend
        else:
            text = str(extend or "").strip()
            if text.startswith("{"):
                try:
                    cfg = json.loads(text)
                except Exception:
                    cfg = {}
        h = str(cfg.get("host") or cfg.get("api") or "").rstrip("/")
        if h:
            self.hosts = [h] + [x for x in HOSTS if x != h]
        try:
            self.timeout = max(4, min(30, int(cfg.get("timeout") or 8)))
        except Exception:
            self.timeout = 8
        return self

    def isVideoFormat(self, url):
        return bool(MEDIA_RE.search(_s(url)))

    def manualVideoCheck(self):
        return False

    def destroy(self):
        pass

    # ---------------------------------------------------------------- 网络
    def _post(self, url, body, timeout):
        req = urllib.request.Request(
            url, data=body, method="POST",
            headers={"User-Agent": UA, "Content-Type": "application/json; charset=utf-8",
                     "Accept": "application/json, text/plain, */*"})
        with urllib.request.urlopen(req, timeout=timeout, context=_SSL) as r:
            return r.read()

    def _api(self, method, payload=None, timeout=None):
        body = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
        to = timeout or self.timeout
        for host in self.hosts:
            try:
                raw = self._post(host + "/api/vod/" + method, body, to)
            except Exception:
                continue
            if not raw:
                continue
            try:
                obj = json.loads(raw.decode("utf-8", "ignore"))
            except Exception:
                continue
            if int(obj.get("code", -1)) != 0:
                return None
            try:
                plain = _aes_cbc_dec(base64.b64decode(obj.get("data") or ""))
                text = plain.decode("utf-8", "ignore")
                cut = text.rfind("}")
                return json.loads(text[:cut + 1] if cut > 0 else text)
            except Exception:
                continue
        return None

    # ---------------------------------------------------------------- 列表
    @staticmethod
    def _card(v):
        if not isinstance(v, dict):
            return None
        vid, name = _s(v.get("vod_id")), _clean(v.get("vod_name"))
        if not vid or not name:
            return None
        item = {"vod_id": vid, "vod_name": name,
                "vod_pic": _s(v.get("vod_pic"))}
        remark = _clean(v.get("vod_remarks") or v.get("vod_year"))
        if remark:
            item["vod_remarks"] = remark
        return item

    def _cards(self, rows):
        out, seen = [], set()
        for v in rows or []:
            c = self._card(v)
            if c and c["vod_id"] not in seen:
                seen.add(c["vod_id"])
                out.append(c)
        return out

    def _type_list(self):
        cached = self._CACHE.get("types")
        if cached and time.time() - cached[1] < 3600:
            return cached[0]
        types = []
        for t in (self._api("init", {}) or {}).get("type_list") or []:
            tid, nm = _s(t.get("type_id")), _clean(t.get("type_name"))
            if nm and tid.isdigit():
                types.append({"type_id": tid, "type_name": nm})
        if not types:
            types = [{"type_id": "0", "type_name": "全部"},
                     {"type_id": "20", "type_name": "电影"},
                     {"type_id": "21", "type_name": "电视剧"},
                     {"type_id": "22", "type_name": "动漫"},
                     {"type_id": "24", "type_name": "综艺"}]
        self._CACHE["types"] = (types, time.time())
        return types

    def homeContent(self, filter):
        return {"class": self._type_list(), "filters": {}}

    def homeVideoContent(self):
        d = self._api("rankList", {"type_id": 0, "page": 1})
        return {"list": self._cards((d or {}).get("rank_list") or [])}

    def categoryContent(self, tid, pg, filter, extend):
        page = max(1, int(pg) if str(pg).isdigit() else 1)
        t = str(tid) if str(tid).isdigit() else "0"
        d = self._api("rankList", {"type_id": int(t), "page": page})
        rows = self._cards((d or {}).get("rank_list") or [])
        nxt = page + 1 if len(rows) >= 20 else page
        return {"list": rows, "page": page, "pagecount": nxt,
                "limit": 20, "total": nxt * 20 if rows else 0}

    def searchContent(self, key, quick, pg="1"):
        page = int(pg) if str(pg).isdigit() else 1
        d = self._api("searchList", {"keywords": _s(key), "page": page})
        items = self._cards((d or {}).get("search_list") or [])
        return {"list": items, "page": page,
                "pagecount": page + 1 if len(items) >= 20 else page}

    # ---------------------------------------------------------------- 播放
    def _playable(self, url, timeout=3):
        if not url or not str(url).startswith("http"):
            return False
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": UA, "Accept": "*/*", "Range": "bytes=0-1023"})
            with urllib.request.urlopen(req, timeout=timeout, context=_SSL) as r:
                if r.status not in (200, 206):
                    return False
                body = r.read(1024)
                ct = _s(r.headers.get("Content-Type")).lower()
        except Exception:
            return False
        head = body.lstrip()
        if head.startswith(b"#EXTM3U") or head.startswith(b"#EXT-X-"):
            return True
        if "video/" in ct or "mpegurl" in ct or "octet-stream" in ct:
            return True
        return b"ftyp" in body[:32]

    def _ep_url(self, vod_id, sid, idx):
        key = "ep:%s:%s:%s" % (vod_id, sid, idx)
        hit = self._CACHE.get(key)
        if hit and time.time() - hit[1] < 120:
            return hit[0]
        d = self._api("vodParse", {"vod_id": _num(vod_id), "player_source_id": _num(sid),
                                   "url": "", "episode_index": _num(idx)})
        url = _s((d or {}).get("play_url"))
        if not url.startswith("http"):
            return ""
        self._CACHE[key] = (url, time.time())
        return url

    def _warm(self, vod_id, items):
        """后台把未判定完成的源首集直链解出来，用户点播时直接命中缓存。"""
        for sid, idx in items:
            try:
                self._ep_url(vod_id, sid, idx)
            except Exception:
                pass

    def detailContent(self, ids):
        vid = _s(ids[0] if isinstance(ids, (list, tuple)) else ids).strip()
        if not vid:
            return {"list": []}
        cached = self._CACHE.get("detail:" + vid)
        if cached and time.time() - cached[0] < 1800:
            return cached[1]

        d = self._api("vodDetail", {"vod_id": _num(vid)})
        info = (d or {}).get("vod") or {}
        if not info:
            return {"list": []}
        srcs = [s for s in (d.get("player_source_list") or []) if isinstance(s, dict)]
        try:
            srcs.sort(key=lambda x: int(x.get("sort") or 0))
        except Exception:
            pass
        grp = {}
        for g in d.get("vod_play_url_list") or []:
            code = _s(g.get("player_code"))
            if code:
                grp[code] = g.get("urls") or []

        cands = []
        for s in srcs:
            sid, code = _s(s.get("id")), _s(s.get("player_code"))
            urls = grp.get(code) or []
            if not sid or not urls:
                continue
            name = _clean(s.get("player_name")) or ("线路" + sid)
            cands.append({"sid": sid, "name": name, "label": _label(name),
                          "rank": _rank(name), "urls": urls, "ok": None})
        if not cands:
            return {"list": []}

        # 首集探测：只为剔除确定死链，2.5 秒内没结论的先保留（服务端解析本身就有 5~7 秒的源）
        def probe(c):
            try:
                u = self._ep_url(vid, c["sid"], 0)
                if not u:
                    return False
                if self._playable(u):
                    return True
                self._CACHE.pop("ep:%s:%s:0" % (vid, c["sid"]), None)
                return False
            except Exception:
                return None

        try:
            from concurrent.futures import ThreadPoolExecutor, wait
            ex = ThreadPoolExecutor(max_workers=min(len(cands), 10))
            futs = {ex.submit(probe, c): c for c in cands}
            done, _ = wait(futs, timeout=2.5)
            for fu in done:
                try:
                    futs[fu]["ok"] = fu.result()
                except Exception:
                    futs[fu]["ok"] = None
            # 不用 with：慢源解析要 5~7 秒，等在跑的任务会把详情页一起拖住
            ex.shutdown(wait=False)
        except Exception:
            pass
        live = [c for c in cands if c["ok"] is not False] or cands

        froms, plays, used = [], [], set()
        for c in sorted(live, key=lambda x: (x["rank"], cands.index(x))):
            line, n = c["label"], 2
            while line in used:
                line = c["label"] + str(n)
                n += 1
            used.add(line)
            parts = []
            for j, ep in enumerate(c["urls"]):
                idx = _num(ep.get("episode_index", j))
                idx = idx if isinstance(idx, int) else j
                name = _clean(ep.get("name")) or ("第%d集" % (idx + 1))
                tok = _b64e(json.dumps({"i": _num(vid), "s": _num(c["sid"]), "e": idx},
                                       separators=(",", ":")).encode("utf-8"))
                parts.append(name.replace("$", "").replace("#", "") + "$" + tok)
            if parts:
                froms.append(line)
                plays.append("#".join(parts))

        if not froms:
            return {"list": []}

        vod = {
            "vod_id": vid,
            "vod_name": _clean(info.get("vod_name")),
            "vod_pic": _s(info.get("vod_pic") or info.get("vod_pic_slide")),
            "vod_remarks": _clean(info.get("vod_remarks")),
            "vod_year": _s(info.get("vod_year")),
            "vod_area": _clean(info.get("vod_area")),
            "vod_lang": _clean(info.get("vod_lang")),
            "vod_class": _clean(info.get("vod_class")),
            "vod_actor": _clean(info.get("vod_actor")),
            "vod_director": _clean(info.get("vod_director")),
            "vod_score": _s(info.get("vod_score")),
            "vod_content": _clean(info.get("vod_content") or info.get("vod_blurb")),
            "vod_play_from": "$$$".join(froms),
            "vod_play_url": "$$$".join(plays),
        }
        result = {"list": [vod]}
        self._CACHE["detail:" + vid] = (time.time(), result)

        pending = [(c["sid"], 0) for c in live if c["ok"] is None]
        if pending:
            threading.Thread(target=self._warm, args=(vid, pending), daemon=True).start()
        return result

    def playerContent(self, flag, pid, vipFlags):
        token = _s(pid).strip()
        if MEDIA_RE.search(token):
            return {"parse": 0, "url": token, "header": {"User-Agent": UA}}
        try:
            p = json.loads(_b64d(token).decode("utf-8", "ignore"))
            url = self._ep_url(p.get("i"), p.get("s"), p.get("e") or 0)
        except Exception:
            url = ""
        if url and url.startswith("http"):
            return {"parse": 0, "url": url, "header": {"User-Agent": UA}}
        return {"parse": 1, "url": "", "header": {"User-Agent": UA}}
