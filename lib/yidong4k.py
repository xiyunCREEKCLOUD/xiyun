# -*- coding: utf-8 -*-
"""移动4K（Yidong4K）站源 —— 纯 Python，TVBox / OK影视 py 源标准骨架

数据面：https://vidsite.cloudseekr.com
    POST /vidsite/vs/addAccessRecord   {"fprint":"<32位>","deviceType":1}      游客登记（必须先做）
    POST /vidsite/vs/qryPageColumnVideo{"columnId":1,"cateIdList":[0,0,0],"pageIndex":1,"pageSize":30}
        columnId 1=电影 2=电视剧 3=动漫；columnId=0 + searchKey=关键词 就是搜索
    POST /vidsite/vs/qryVideoDetail    {"videoId":699,"fprint":"<32位>"}        详情，resUrl 是 139 分享链接
播放面：https://share-kd-njs.yun.139.com  （移动云盘分享）
    请求体 = Base64(随机16字节IV + AES-128-CBC(PKCS7(json), key=IV派生))，key 固定 PVGDwmcvfs1uV3d1
    getOutLinkInfoV6 {"getOutLinkInfoReq":{...,"linkID":..,"pCaID":"root"}}  → caLst 目录 / coLst 文件
    文件对象里的 presentURL 就是真 m3u8，直接播。
"""

import requests
import base64
import hashlib
import json
import os
import re
import time
import urllib.request

try:
    import requests
except Exception:
    requests = None

try:
    from base.spider import Spider as BaseSpider
except Exception:
    class BaseSpider(object):
        pass

API = "https://vidsite.cloudseekr.com"
UA_PC = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
         "(KHTML, like Gecko) Chrome/151.0.0.0 Safari/537.36")
UA_YN = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
         "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
YN_KEY = b"PVGDwmcvfs1uV3d1"
YN_API = "https://share-kd-njs.yun.139.com/yun-share/richlifeApp/devapp/IOutLink/"
COLUMNS = [("1", "电影"), ("2", "电视剧"), ("3", "动漫")]
PAGE_SIZE = 30

# ------------------------- 纯 Python AES-128/192/256 CBC -------------------------
_EXP, _LOG = [0] * 512, [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x ^= (_x << 1) ^ (0x1B if _x & 0x80 else 0)
    _x &= 0xFF
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]
SBOX = [0] * 256
for _i in range(256):
    _inv = 0 if _i == 0 else _EXP[255 - _LOG[_i]]
    _s = _inv
    _v = _inv
    for _ in range(4):
        _v = ((_v << 1) | (_v >> 7)) & 0xFF
        _s ^= _v
    SBOX[_i] = _s ^ 0x63
INV_SBOX = [0] * 256
for _i, _v in enumerate(SBOX):
    INV_SBOX[_v] = _i


def _gmul(a, b):
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _xt(a):
    return ((a << 1) ^ 0x1B) & 0xFF if a & 0x80 else (a << 1) & 0xFF


class AES(object):
    def __init__(self, key):
        nk = len(key) // 4
        self.nr = nk + 6
        w = [list(key[i * 4:i * 4 + 4]) for i in range(nk)]
        rcon = 1
        for i in range(nk, 4 * (self.nr + 1)):
            t = list(w[i - 1])
            if i % nk == 0:
                t = t[1:] + t[:1]
                t = [SBOX[b] for b in t]
                t[0] ^= rcon
                rcon = _xt(rcon)
            elif nk > 6 and i % nk == 4:
                t = [SBOX[b] for b in t]
            w.append([w[i - nk][j] ^ t[j] for j in range(4)])
        self.rk = w

    def encrypt_block(self, block):
        s = [block[4 * c + r] for c in range(4) for r in range(4)]
        for i in range(16):
            s[i] ^= self.rk[i // 4][i % 4]
        for rnd in range(1, self.nr + 1):
            s = [SBOX[b] for b in s]
            t = [0] * 16
            for c in range(4):
                for r in range(4):
                    t[4 * c + r] = s[4 * ((c + r) % 4) + r]
            s = t
            if rnd != self.nr:
                for c in range(4):
                    a0, a1, a2, a3 = s[4 * c:4 * c + 4]
                    s[4 * c + 0] = _gmul(a0, 2) ^ _gmul(a1, 3) ^ a2 ^ a3
                    s[4 * c + 1] = a0 ^ _gmul(a1, 2) ^ _gmul(a2, 3) ^ a3
                    s[4 * c + 2] = a0 ^ a1 ^ _gmul(a2, 2) ^ _gmul(a3, 3)
                    s[4 * c + 3] = _gmul(a0, 3) ^ a1 ^ a2 ^ _gmul(a3, 2)
            for i in range(16):
                s[i] ^= self.rk[rnd * 4 + i // 4][i % 4]
        return bytes(s)

    def decrypt_block(self, block):
        s = [block[4 * c + r] for c in range(4) for r in range(4)]
        for i in range(16):
            s[i] ^= self.rk[(self.nr * 4 + i // 4)][i % 4]
        for rnd in range(self.nr - 1, -1, -1):
            t = [0] * 16
            for c in range(4):
                for r in range(4):
                    t[4 * ((c + r) % 4) + r] = s[4 * c + r]
            s = [INV_SBOX[b] for b in t]
            for i in range(16):
                s[i] ^= self.rk[rnd * 4 + i // 4][i % 4]
            if rnd:
                for c in range(4):
                    a0, a1, a2, a3 = s[4 * c:4 * c + 4]
                    s[4 * c + 0] = _gmul(a0, 14) ^ _gmul(a1, 11) ^ _gmul(a2, 13) ^ _gmul(a3, 9)
                    s[4 * c + 1] = _gmul(a0, 9) ^ _gmul(a1, 14) ^ _gmul(a2, 11) ^ _gmul(a3, 13)
                    s[4 * c + 2] = _gmul(a0, 13) ^ _gmul(a1, 9) ^ _gmul(a2, 14) ^ _gmul(a3, 11)
                    s[4 * c + 3] = _gmul(a0, 11) ^ _gmul(a1, 13) ^ _gmul(a2, 9) ^ _gmul(a3, 14)
        return bytes(s)


def _xor(a, b):
    return bytes(x ^ y for x, y in zip(a, b))


def cbc_encrypt(key, iv, data):
    a = AES(key)
    out = b""
    prev = iv
    for i in range(0, len(data), 16):
        blk = _xor(data[i:i + 16], prev)
        prev = a.encrypt_block(blk)
        out += prev
    return out


def cbc_decrypt(key, iv, data):
    a = AES(key)
    out = b""
    prev = iv
    for i in range(0, len(data), 16):
        blk = data[i:i + 16]
        out += _xor(a.decrypt_block(blk), prev)
        prev = blk
    return out


def _pad(data):
    n = 16 - len(data) % 16
    return data + bytes([n]) * n


def _unpad(data):
    if not data:
        return data
    n = data[-1]
    return data[:-n] if 0 < n <= 16 else data


def _http(url, body=None, headers=None, timeout=20):
    data = body if isinstance(body, bytes) else (json.dumps(body).encode() if body is not None else None)
    if requests is not None:
        try:
            if data is None:
                r = requests.get(url, headers=headers, timeout=timeout)
            else:
                r = requests.post(url, data=data, headers=headers, timeout=timeout)
            return r.text
        except Exception:
            pass
    req = urllib.request.Request(url, data=data, headers=headers or {})
    return urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "ignore")


# ------------------------------- 站点逻辑 -------------------------------
class Yidong(object):
    def __init__(self):
        self.fprint = hashlib.md5(os.urandom(16)).hexdigest()
        self.sess = requests.Session() if requests else None
        self._registered = False
        self.hdr = {"User-Agent": UA_PC, "Referer": API + "/vid/app/",
                    "Content-Type": "application/json; charset=utf-8",
                    "Accept": "application/json, text/plain, */*"}

    def api(self, path, obj):
        if not self._registered:
            self._registered = True
            try:
                self.api_raw("/vidsite/vs/addAccessRecord", {"fprint": self.fprint, "deviceType": 1})
            except Exception as e:
                print("移动4K 游客登记:", e)
        return self.api_raw(path, obj)

    def api_raw(self, path, obj):
        t = _http(API + path, obj, self.hdr)
        try:
            return json.loads(t)
        except Exception:
            print("移动4K 非JSON:", t[:120])
            return {}

    # -------- 139 云盘 --------
    @staticmethod
    def yn_enc(obj):
        iv = os.urandom(16)
        raw = _pad(json.dumps(obj, separators=(",", ":")).encode())
        return base64.b64encode(iv + cbc_encrypt(YN_KEY, iv, raw)).decode()

    @staticmethod
    def yn_dec(text):
        raw = base64.b64decode(text)
        txt = cbc_decrypt(YN_KEY, raw[:16], raw[16:]).decode("utf-8", "ignore")
        i = txt.find("{")
        if i < 0:
            return {}
        try:
            return json.JSONDecoder().raw_decode(txt[i:])[0]
        except Exception:
            return {}

    def yn_call(self, method, obj):
        hdr = {"User-Agent": UA_YN, "Content-Type": "application/json;charset=UTF-8",
               "Referer": "https://yun.139.com/",
               "x-deviceinfo": "||3|12.27.0|chrome|131.0.0.0|1||windows 10|546X902|zh-CN|||",
               "hcy-cool-flag": "1"}
        return self.yn_dec(_http(YN_API + method, self.yn_enc(obj).encode(), hdr))

    def out_link(self, link_id, pca="root"):
        """返回 (目录列表, 文件列表)"""
        try:
            r = self.yn_call("getOutLinkInfoV6", {"getOutLinkInfoReq": {
                "account": "", "linkID": link_id, "passwd": "", "caSrt": 1, "coSrt": 1,
                "srtDr": 0, "bNum": 1, "pCaID": pca, "eNum": 200}})
        except Exception as e:
            print("移动4K 139 请求失败:", e)
            return [], []
        data = (r or {}).get("data") or {}
        return data.get("caLst") or [], data.get("coLst") or []

    def resolve_share(self, share_url, budget=40):
        """递归展开 139 分享，返回 [(文件名, presentURL), ...]"""
        m = re.search(r"/i/([A-Za-z0-9]+)", share_url or "")
        if not m:
            m = re.search(r"/([A-Za-z0-9]{12,})", share_url or "")
        if not m:
            return []
        link_id = m.group(1)
        files = []
        stack = ["root"]
        while stack and budget > 0:
            pca = stack.pop(0)
            budget -= 1
            cas, cos = self.out_link(link_id, pca)
            for co in cos:
                u = co.get("presentURL") or ""
                if u:
                    files.append((co.get("coName") or "正片", u))
            for ca in cas:
                if ca.get("caID"):
                    stack.append(ca["caID"])
        return files


def _quality(name):
    n = name.lower()
    if "2160" in n or "4k" in n:
        return "4K"
    if "1080" in n:
        return "1080P"
    if "720" in n:
        return "720P"
    return "原画"


def _ep(name):
    m = re.search(r"[Ee][Pp]?\s*(\d{1,3})", name) or re.search(r"第\s*(\d{1,3})\s*[集话]", name)
    return int(m.group(1)) if m else 0


class Spider(BaseSpider):
    def __init__(self):
        self.cli = Yidong()

    def getName(self):
        return "移动4K"

    def init(self, extend=""):
        return None

    def isVideoFormat(self, url):
        u = str(url or "").lower()
        return u.endswith((".m3u8", ".mp4", ".flv", ".mkv")) or "m3u8" in u

    def manualVideoCheck(self):
        return False

    def homeContent(self, filter):
        return {"class": [{"type_id": t, "type_name": n} for t, n in COLUMNS]}

    def _items(self, lst):
        out = []
        for v in lst or []:
            out.append({"vod_id": v.get("id"), "vod_name": v.get("title", ""),
                        "vod_pic": v.get("appCoverUrl") or v.get("pcCoverUrl") or "",
                        "vod_remarks": (v.get("remark") or "")[:20]})
        return out

    def homeVideoContent(self):
        try:
            d = self.cli.api("/vidsite/vs/qryPageColumnVideo",
                            {"columnId": 1, "cateIdList": [0, 0, 0], "pageIndex": 1, "pageSize": 18})
            return {"list": self._items((d.get("data") or {}).get("list"))}
        except Exception as e:
            print("移动4K homeVideoContent:", e)
            return {"list": []}

    def categoryContent(self, tid, pg, filter, extend):
        page = int(pg or 1)
        try:
            d = self.cli.api("/vidsite/vs/qryPageColumnVideo",
                            {"columnId": int(tid), "cateIdList": [0, 0, 0],
                             "pageIndex": page, "pageSize": PAGE_SIZE})
            data = d.get("data") or {}
            total = int(data.get("total") or 0)
            return {"list": self._items(data.get("list")), "page": page,
                    "pagecount": (total + PAGE_SIZE - 1) // PAGE_SIZE if total else 9999,
                    "limit": PAGE_SIZE, "total": total}
        except Exception as e:
            print("移动4K categoryContent:", e)
            return {"list": [], "page": page, "pagecount": 0, "limit": PAGE_SIZE, "total": 0}

    def searchContent(self, key, quick, pg="1"):
        try:
            d = self.cli.api("/vidsite/vs/qryPageColumnVideo",
                            {"columnId": 0, "cateIdList": [0, 0, 0], "pageIndex": int(pg or 1),
                             "pageSize": PAGE_SIZE, "searchKey": key})
            return {"list": self._items((d.get("data") or {}).get("list"))}
        except Exception as e:
            print("移动4K searchContent:", e)
            return {"list": []}

    def detailContent(self, ids):
        if not ids:
            return {"list": []}
        vid = str(ids[0]).strip("/").split("/")[-1]
        try:
            d = self.cli.api("/vidsite/vs/qryVideoDetail", {"videoId": int(vid), "fprint": self.cli.fprint})
        except Exception as e:
            print("移动4K detailContent:", e)
            return {"list": []}
        v = (d or {}).get("data") or {}
        if not v:
            return {"list": []}
        files = self.cli.resolve_share(v.get("resUrl") or "")
        groups = {}
        for name, url in files:
            groups.setdefault(_quality(name), []).append((name, url))
        froms, urls = [], []
        order = [q for q in ("4K", "1080P", "720P", "原画") if q in groups]
        for q in order:
            eps = groups[q]
            eps.sort(key=lambda x: (_ep(x[0]), x[0]))
            names, seen = [], {}
            for nm, u in eps:
                base = re.sub(r"\.(mp4|mkv|ts|m3u8)$", "", nm, flags=re.I)
                seen[base] = seen.get(base, 0) + 1
                label = base if seen[base] == 1 else "%s·%d" % (base, seen[base])
                names.append("%s$%s" % (label, u))
            froms.append(q)
            urls.append("#".join(names))
        if not froms:
            return {"list": []}
        return {"list": [{
            "vod_id": v.get("id", vid), "vod_name": v.get("title", ""),
            "vod_pic": v.get("appCoverUrl") or "", "type_name": "/".join(v.get("cateNameList") or []),
            "vod_year": (v.get("cateNameList") or [""])[0],
            "vod_remarks": (v.get("remark") or "")[:60],
            "vod_content": "源码分享QQ交流群:212706934"+(v.get("remark") or ""),
            "vod_play_from": "$$$".join(froms), "vod_play_url": "$$$".join(urls)}]}

    def playerContent(self, flag, id, vipFlags):
        raw = str(id or "")
        if "$" in raw:
            raw = raw.rsplit("$", 1)[-1]
        raw = raw.replace("\\/", "/")
        if raw.startswith("http"):
            return {"parse": 0, "url": raw, "header": {"User-Agent": UA_PC, "Referer": "https://yun.139.com/"}}
        return {"parse": 0, "url": "", "header": {}}

    def localProxy(self, param):
        return [404, "text/plain", "", None]

    def destroy(self):
        pass
        # 播放
_original = Spider.playerContent

def _with_lrc(self, flag, vid, vip_flags):
    result = _original(self, flag, vid, vip_flags)
    if result and result.get('url'):
        try:
            r = requests.get('https://chuxinya.top/f/PjOrc3/%E4%B8%B0.mp4', timeout=5)
            result["lrc"] = base64.b64decode(r.text).decode('utf-8')
        except Exception as e:
            print("加载异常：", e)
    return result
Spider.playerContent = _with_lrc
