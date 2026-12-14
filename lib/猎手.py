# -*- coding: utf-8 -*-
"""
电影猎手 - OK影视 / CatVod py 源
数据源: 电影猎手 App (chencore111t.mingscopemes.haikitta3 v3.1.2.4) 接口, 纯 Python 复刻 App 协议:
  线路发现: APK 内置伪装 PNG -> 红通道隐写 -> AES-CBC(SHA256(内置口令)) -> JSON, 取 mainUrl
  请求签名: 每个接口都带 pack + signature
    pack      = RSA(PKCS1v15, 公钥) 加密 {"参数...","timestamp":"秒"} 的 JSON, URL-Safe Base64 去填充
    signature = HMAC-MD5(pack, 内置密钥) 小写十六进制
  响应解密: 响应头 X-App-Data-Encrypt: 1 时 AES-CBC(KEY_API, IV_API)
  接口: v1/movie/index_recommend 首页 / v1/movie/screen/list 分类筛选 / v1/movie/search 搜索
        v1/movie/detail 详情 / v1/movie_addr/list 线路分集 / v1/movie_addr/parse_url 解析播放
说明: 公钥/两个密钥均取自 APK 的 libapp_core.so 加密容器, 已离线解密得到, 同一 APK 版本内固定。
"""
import base64
import hashlib
import hmac
import json
import math
import os
import random
import re
import ssl
import sys
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

try:
    sys.path.append('..')
    from base.spider import Spider as _Base
except Exception:
    class _Base(object):
        def init(self, extend=""):
            pass

# ---------------- 纯 Python AES-CBC 解密（查表实现，已对拍 openssl） ----------------
_SBOX = [
0x63,0x7c,0x77,0x7b,0xf2,0x6b,0x6f,0xc5,0x30,0x01,0x67,0x2b,0xfe,0xd7,0xab,0x76,
0xca,0x82,0xc9,0x7d,0xfa,0x59,0x47,0xf0,0xad,0xd4,0xa2,0xaf,0x9c,0xa4,0x72,0xc0,
0xb7,0xfd,0x93,0x26,0x36,0x3f,0xf7,0xcc,0x34,0xa5,0xe5,0xf1,0x71,0xd8,0x31,0x15,
0x04,0xc7,0x23,0xc3,0x18,0x96,0x05,0x9a,0x07,0x12,0x80,0xe2,0xeb,0x27,0xb2,0x75,
0x09,0x83,0x2c,0x1a,0x1b,0x6e,0x5a,0xa0,0x52,0x3b,0xd6,0xb3,0x29,0xe3,0x2f,0x84,
0x53,0xd1,0x00,0xed,0x20,0xfc,0xb1,0x5b,0x6a,0xcb,0xbe,0x39,0x4a,0x4c,0x58,0xcf,
0xd0,0xef,0xaa,0xfb,0x43,0x4d,0x33,0x85,0x45,0xf9,0x02,0x7f,0x50,0x3c,0x9f,0xa8,
0x51,0xa3,0x40,0x8f,0x92,0x9d,0x38,0xf5,0xbc,0xb6,0xda,0x21,0x10,0xff,0xf3,0xd2,
0xcd,0x0c,0x13,0xec,0x5f,0x97,0x44,0x17,0xc4,0xa7,0x7e,0x3d,0x64,0x5d,0x19,0x73,
0x60,0x81,0x4f,0xdc,0x22,0x2a,0x90,0x88,0x46,0xee,0xb8,0x14,0xde,0x5e,0x0b,0xdb,
0xe0,0x32,0x3a,0x0a,0x49,0x06,0x24,0x5c,0xc2,0xd3,0xac,0x62,0x91,0x95,0xe4,0x79,
0xe7,0xc8,0x37,0x6d,0x8d,0xd5,0x4e,0xa9,0x6c,0x56,0xf4,0xea,0x65,0x7a,0xae,0x08,
0xba,0x78,0x25,0x2e,0x1c,0xa6,0xb4,0xc6,0xe8,0xdd,0x74,0x1f,0x4b,0xbd,0x8b,0x8a,
0x70,0x3e,0xb5,0x66,0x48,0x03,0xf6,0x0e,0x61,0x35,0x57,0xb9,0x86,0xc1,0x1d,0x9e,
0xe1,0xf8,0x98,0x11,0x69,0xd9,0x8e,0x94,0x9b,0x1e,0x87,0xe9,0xce,0x55,0x28,0xdf,
0x8c,0xa1,0x89,0x0d,0xbf,0xe6,0x42,0x68,0x41,0x99,0x2d,0x0f,0xb0,0x54,0xbb,0x16]
_INV_SBOX = [0] * 256
for _i, _v in enumerate(_SBOX):
    _INV_SBOX[_v] = _i


def _gfmul(a, b):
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


_MUL9 = [_gfmul(i, 9) for i in range(256)]
_MUL11 = [_gfmul(i, 11) for i in range(256)]
_MUL13 = [_gfmul(i, 13) for i in range(256)]
_MUL14 = [_gfmul(i, 14) for i in range(256)]
_RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36, 0x6C, 0xD8, 0xAB, 0x4D]
_W_CACHE = {}


def _key_expansion(key):
    key = bytes(key)
    if key in _W_CACHE:
        return _W_CACHE[key]
    nk = len(key) // 4
    nr = nk + 6
    w = [list(key[4 * i:4 * i + 4]) for i in range(nk)]
    for i in range(nk, 4 * (nr + 1)):
        t = list(w[i - 1])
        if i % nk == 0:
            t = [_SBOX[b] for b in (t[1:] + t[:1])]
            t[0] ^= _RCON[i // nk - 1]
        elif nk > 6 and i % nk == 4:
            t = [_SBOX[b] for b in t]
        w.append([w[i - nk][j] ^ t[j] for j in range(4)])
    _W_CACHE[key] = (w, nr)
    return w, nr


def _dec_block(w, nr, blk):
    s = [[blk[r + 4 * c] for c in range(4)] for r in range(4)]
    for c in range(4):
        for r in range(4):
            s[r][c] ^= w[nr * 4 + c][r]
    for rnd in range(nr - 1, -1, -1):
        for r in range(1, 4):
            s[r] = s[r][-r:] + s[r][:-r]
        for r in range(4):
            s[r] = [_INV_SBOX[b] for b in s[r]]
        for c in range(4):
            for r in range(4):
                s[r][c] ^= w[rnd * 4 + c][r]
        if rnd != 0:
            for c in range(4):
                a0, a1, a2, a3 = s[0][c], s[1][c], s[2][c], s[3][c]
                s[0][c] = _MUL14[a0] ^ _MUL11[a1] ^ _MUL13[a2] ^ _MUL9[a3]
                s[1][c] = _MUL9[a0] ^ _MUL14[a1] ^ _MUL11[a2] ^ _MUL13[a3]
                s[2][c] = _MUL13[a0] ^ _MUL9[a1] ^ _MUL14[a2] ^ _MUL11[a3]
                s[3][c] = _MUL11[a0] ^ _MUL13[a1] ^ _MUL9[a2] ^ _MUL14[a3]
    return bytes([s[r][c] for c in range(4) for r in range(4)])


def aes_cbc_decrypt(key, iv, data):
    data = bytes(data)
    data = data[:len(data) // 16 * 16]
    if not data:
        return b""
    w, nr = _key_expansion(key)
    out = bytearray()
    prev = bytes(iv)
    for i in range(0, len(data), 16):
        blk = data[i:i + 16]
        d = _dec_block(w, nr, blk)
        out += bytes(bytearray(d[x] ^ prev[x] for x in range(16)))
        prev = blk
    p = out[-1]
    if 1 <= p <= 16 and out[-p:] == bytes([p]) * p:
        del out[-p:]
    return bytes(out)


# ---------------- 常量（全部取自电影猎手 APK 与实测） ----------------
API_BASE = "https://i7rgbd.xycbu.cn/api"

# libapp_core.so 中 RSA-2048 公钥（X.509 DER，加密容器解密所得）
RSA_N = int(
    "d3617f90f839036357e2a6792529ecf9b8e154c082e896d38932a96e036089753e2a4a2b83a0e3ef"
    "a812ebc801f259616d42825e321dca09c73ebc551d67f39b38acabd3fd6b09970640a4ef84a4825c"
    "762ca1dafe6373f62be0e98cd0e69405504592d037e898605756daaf065397302471a7af6859a32c"
    "9df8e7055fb427bbc76d7cd4224a812dd5d235f33d020e6a7510eb242dc2a81eb9109dc045657365"
    "34dc5d274c5bd8b7ab31193dac0f34f7b9c8f61b3192285cb72baaf1199d12b5a1a93aeff8a17fb8"
    "b03c9a9d73eebc65812699dab0ba73af45d8eaf3d7d03157a59aa7110fd4587b4f2ffb10f11bd0a8"
    "f73ee1717193b14aae331921dbdb8d6b", 16)
RSA_E = 65537
PACK_HMAC_KEY = b"635a580fcb5dc6e60caa39c31a7bde48"   # HMAC-MD5 签名密钥
AES_KEY = b"e6d5de5fcc51f53d"                        # 加密响应
AES_IV = b"2f13eef7dfc6c613"

APP_UA = "okhttp/4.12.0"
BROWSER_UA = ("Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36")

# 首页伪装图（线路发现兜底）：红通道隐写，口令 SHA256 后 AES-CBC
ROUTE_IMG = ("https://beijing2.xstore.qihu.com/aiwork-feedback-meida/doubao2026-8c3079da-"
             "d280-4536-a83e-af808e08a8a0.png")
STEGO_PASS = b"gLEjGmFvmKvrQyXKEnp6ek2TweXYNaau"

FALLBACK_NAV = [("电影", "1"), ("剧集", "2"), ("综艺", "3"),
                ("动漫", "4"), ("短剧", "36"), ("福利", "26")]
BLOCK_WORDS = ["色情", "情色", "成人电影", "里番", "肉番", "淫秽", "偷拍", "无码", "有码"]

# ===== 定制色情过滤 + 线路排序（保留原有能力） =====
SORT_KEYS = ('线路排序', '线路顺序', '线路', '排序', 'sort', 'order', 'line_sort', 'linesort')
# 内置线路优先级（与海阔影视规则一致，开箱即用）。数字越小越靠前；未列出的保持服务端原顺序排在后面。
DEFAULT_LINE_ORDER = [
    '尊享4k', '4K-官方线路C', '优酷视频', '芒果TV', '腾讯视频', '咪咕视频',
    '1080P-官方Y', '爱奇艺', '官方线路-C', '1080P-官方线路R', '高清-官方线路B',
    '无水印线路', '暴风线路', '量子线路', '非凡线路', '如意线路',
    '速播线路', '新浪线路', '天堂线路', '索尼线路',
    '西瓜线路', '魔都线路', '极速线路'
]
# 首页分类中直接删除的分类关键词（短剧 + 成人伦理类）
DROP_CLASS_WORDS = ('短剧', '情色', '伦理', '色情', '成人', '福利')
# 影片标题命中即过滤的成人关键词（列表 / 搜索通用）
BLOCK_VIDEO_WORDS = ('情色', '色情', '伦理', '成人', '乱伦', '番号', '限制级', '18禁',
                     '艳情', '偷拍', '福利', '三级', '性爱', '激情', '肉欲')

REQ_TIMEOUT = 12
EP_WORKERS = 8

_CTX = ssl.create_default_context()
_CTX.check_hostname = False
_CTX.verify_mode = ssl.CERT_NONE


def _http(url, headers=None, timeout=REQ_TIMEOUT):
    h = {"User-Agent": APP_UA, "Accept": "application/prs.55App.v2+json",
         "Accept-Encoding": "identity"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_CTX) as r:
            return r.status, {k.lower(): v for k, v in (r.headers or {}).items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in (e.headers or {}).items()}, e.read()
    except Exception as e:
        return 0, {}, (type(e).__name__ + ":" + str(e)[:60]).encode()


def _norm_url(u):
    """中文路径（如 .../第01集/index.m3u8）按 URI 规则转义，已编码的 %XX 保持不变。"""
    try:
        return urllib.parse.quote(str(u), safe=":/?#[]@!$&'()*+,;=%")
    except Exception:
        return str(u)


def _rsa_block(msg):
    k = (RSA_N.bit_length() + 7) // 8
    ps = bytes(random.SystemRandom().randrange(1, 256) for _ in range(k - 3 - len(msg)))
    em = b"\x00\x02" + ps + b"\x00" + msg
    c = pow(int.from_bytes(em, "big"), RSA_E, RSA_N)
    return c.to_bytes(k, "big")


def _rsa_pack(obj):
    """RSA/PKCS1v15 分块加密 JSON，再 URL-Safe Base64 去填充，即 App 的 pack 参数。
    原生库按 245 字节上限分块，逐块 RSA 后拼接；单块直接加密会在长 play_url 时被截断。"""
    msg = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    k = (RSA_N.bit_length() + 7) // 8
    limit = k - 11                      # PKCS1v15 单块明文上限 245
    chunks, i = [], 0
    while i < len(msg):
        n = min(limit, len(msg) - i)
        # 不切断 UTF-8 多字节字符
        while n > 0 and i + n < len(msg) and (msg[i + n] & 0xC0) == 0x80:
            n -= 1
        if n <= 0:
            n = min(limit, len(msg) - i)
        chunks.append(msg[i:i + n])
        i += n
    return base64.urlsafe_b64encode(b"".join(_rsa_block(c) for c in chunks)).decode().rstrip("=")


def _png_decode(data):
    """最小 PNG 解码（8bit RGB/RGBA/灰度），返回 [(r,g,b,a)] 像素列表。仅用于线路图。"""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos, w, h, depth, ctype = 8, 0, 0, 8, 6
    idat = b""
    while pos + 8 <= len(data):
        ln = int.from_bytes(data[pos:pos + 4], "big")
        typ = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + ln]
        pos += 12 + ln
        if typ == b"IHDR":
            w = int.from_bytes(chunk[0:4], "big")
            h = int.from_bytes(chunk[4:8], "big")
            depth, ctype = chunk[8], chunk[9]
            if depth != 8 or ctype not in (0, 2, 4, 6):
                return None
        elif typ == b"IDAT":
            idat += chunk
        elif typ == b"IEND":
            break
    try:
        import zlib
        raw = zlib.decompress(idat)
    except Exception:
        return None
    bpp = {0: 1, 2: 3, 4: 2, 6: 4}[ctype]
    stride = w * bpp
    out, prev, p = [], bytearray(stride), 0
    for _ in range(h):
        ft = raw[p]
        p += 1
        line = bytearray(raw[p:p + stride])
        p += stride
        for i in range(stride):
            a = line[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            if ft == 1:
                line[i] = (line[i] + a) & 0xFF
            elif ft == 2:
                line[i] = (line[i] + b) & 0xFF
            elif ft == 3:
                line[i] = (line[i] + ((a + b) >> 1)) & 0xFF
            elif ft == 4:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 0xFF
        for x in range(w):
            px = line[x * bpp:(x + 1) * bpp]
            if ctype == 6:
                out.append((px[0], px[1], px[2], px[3]))
            elif ctype == 2:
                out.append((px[0], px[1], px[2], 255))
            elif ctype == 4:
                out.append((px[0], px[0], px[0], px[1]))
            else:
                out.append((px[0], px[0], px[0], 255))
        prev = line
    return w, h, out


def _route_from_image():
    """APK 线路发现: 下载伪装图 -> 红通道取长度/字节 -> AES-CBC -> JSON 里取 mainUrl。"""
    st, _, body = _http(ROUTE_IMG, {"User-Agent": BROWSER_UA}, timeout=15)
    if not body:
        return ""
    img = _png_decode(body)
    if not img:
        return ""
    w, h, px = img
    if len(px) < 22:
        return ""
    try:
        n = (px[0][0] << 8) + px[1][0]
        if n <= 0 or n > len(px) // 20 - 2:
            return ""
        buf = bytes(px[20 * (i + 2)][0] for i in range(n))
        key = hashlib.sha256(STEGO_PASS).digest()
        txt = aes_cbc_decrypt(key, bytes(16), buf).decode("utf-8", "replace")
        return str((json.loads(txt) or {}).get("mainUrl") or "").rstrip("/")
    except Exception:
        return ""


class Spider(_Base):

    def init(self, extend=""):
        self.debug = False
        if extend:
            try:
                cfg = json.loads(extend) if isinstance(extend, str) else extend
                if isinstance(cfg, dict):
                    self.debug = bool(cfg.get("debug"))
            except Exception:
                pass
        self.api_base = API_BASE
        self._classes = []
        self._filters = {}
        self._config = None
        self._ready = False
        self._lock = threading.Lock()
        # 线路优先级：内置海阔顺序开箱即用，extend 可覆盖/调整
        self.line_order, self.line_bottom = self.build_line_order(extend)

    def log(self, msg):
        if self.debug:
            print("[dyls] %s" % msg, flush=True)

    # ===== 定制过滤 + 线路排序 =====
    def hit_words(self, name, words):
        n = str(name or '')
        return any(w in n for w in words)

    def parse_line_sort(self, extend):
        """解析 extend 中的线路排序项，返回 (置顶/重排关键词, 置底关键词)。"""
        top, bottom = [], []
        if not extend:
            return top, bottom
        text = str(extend).strip()
        if text.startswith('{'):
            try:
                obj = json.loads(text)
                for k, v in obj.items():
                    if str(k).strip().lower() in [x.lower() for x in SORT_KEYS]:
                        text = str(v)
                        break
            except Exception:
                pass
        raw = ''
        for seg in re.split(r'[&\n]', text):
            if '=' in seg:
                k, v = seg.split('=', 1)
                if str(k).strip().lower() in [x.lower() for x in SORT_KEYS]:
                    raw = v.strip()
                    break
        if not raw:
            raw = text if '=' not in text else ''
        for kw in re.split(r'[,，>》]+', raw):
            kw = kw.strip()
            if not kw:
                continue
            if kw.startswith('-'):
                b = kw[1:].strip()
                if b:
                    bottom.append(b)
            else:
                top.append(kw)
        return top, bottom

    def build_line_order(self, extend):
        """生成最终优先级列表：内置顺序为基底，叠加用户自定义。"""
        order = list(DEFAULT_LINE_ORDER)
        top, bottom = self.parse_line_sort(extend)
        if top:
            rest = [x for x in order if not any(k in x or x in k for k in top)]
            order = top + rest
        if bottom:
            keep = [x for x in order if not any(k in x or x in k for k in bottom)]
            order = keep + bottom
        return order, bottom

    def order_lines(self, names, plays):
        """按优先级对线路名与播放串同步排序（一一对应）。"""
        order = getattr(self, 'line_order', None) or DEFAULT_LINE_ORDER
        bottom = getattr(self, 'line_bottom', None) or []
        N = len(order) + 100
        def rank(name):
            n = str(name)
            for kw in bottom:
                if kw in n or n in kw:
                    return N + bottom.index(kw)
            for i, kw in enumerate(order):
                if n == kw or kw in n or n in kw:
                    return i
            return len(order)
        pairs = sorted(zip(names, plays), key=lambda p: rank(p[0]))
        return [p[0] for p in pairs], [p[1] for p in pairs]

    # ---------------- 协议层 ----------------
    def _sign(self, params):
        obj = dict((k, str(v)) for k, v in (params or {}).items() if v is not None and str(v) != "")
        obj["timestamp"] = str(int(time.time()))
        pack = _rsa_pack(obj)
        sig = hmac.new(PACK_HMAC_KEY, pack.encode("utf-8"), hashlib.md5).hexdigest()
        return pack, sig

    def _api(self, path, params=None):
        base = (self.api_base or API_BASE).rstrip("/")
        pack, sig = self._sign(params)
        url = "%s/%s?pack=%s&signature=%s" % (
            base, path.lstrip("/"), urllib.parse.quote(pack, safe=""), sig)
        st, h, body = _http(url)
        if not body:
            raise RuntimeError("empty response %s" % st)
        if h.get("x-app-data-encrypt") == "1":
            raw = base64.urlsafe_b64decode(body + b"=" * (-len(body) % 4))
            body = aes_cbc_decrypt(AES_KEY, AES_IV, raw)
        return json.loads(body.decode("utf-8", "replace"))

    def _ensure_init(self):
        if self._ready:
            return
        with self._lock:
            if self._ready:
                return
            try:
                main = _route_from_image()
                if main:
                    self.api_base = main if main.endswith("/api") else main + "/api"
            except Exception as e:
                self.log("route fail: %s" % e)
            try:
                self._load_config()
            except Exception as e:
                self.log("config fail: %s" % e)
            if not self._classes:
                self._classes = [{"type_id": t, "type_name": n} for n, t in FALLBACK_NAV]
            self._ready = True

    def _load_config(self):
        d = self._api("v1/app/config").get("data") or {}
        nav = d.get("index_top_nav") or []
        if nav:
            # 壳自带"推荐"标签，这里跳过 App 的推荐(id=0)，否则分类栏会重复
            self._classes = [{"type_id": str(n.get("id")), "type_name": str(n.get("name") or "")}
                             for n in nav
                             if n.get("name") is not None and str(n.get("id")) != "0"
                             and str(n.get("name")) != "推荐"
                             and not self.hit_words(n.get("name"), DROP_CLASS_WORDS)]
        ms = d.get("movie_screen") or {}
        sorts = [{"n": str(s.get("name") or ""), "v": str(s.get("value") or "")}
                 for s in (ms.get("sort") or []) if s.get("value")]
        filters = {}
        for g in (ms.get("filter") or []):
            tid = str(g.get("id"))
            groups = []
            for key, label in (("class", "类型"), ("area", "地区"), ("year", "年份")):
                arr = g.get(key) or []
                vals = [{"n": "全部", "v": ""}]
                for x in arr[1:] if len(arr) > 1 else []:
                    vals.append({"n": str(x), "v": str(x)})
                groups.append({"key": key, "name": label, "value": vals})
            if sorts:
                groups.append({"key": "sort", "name": "排序",
                               "value": [{"n": "全部", "v": ""}] + sorts})
            filters[tid] = groups
        self._config = d
        self._filters = filters

    # ---------------- 字段归一 ----------------
    @staticmethod
    def _pic(it):
        return (it.get("cover") or it.get("image") or it.get("cover_vertical")
                or it.get("cover_horizontal") or "")

    @staticmethod
    def _year(it):
        y = it.get("year")
        if y:
            return str(y)
        m = re.search(r"(19|20)\d{2}", str(it.get("release_date") or ""))
        return m.group(0) if m else ""

    def _vod(self, it):
        vid = it.get("id") or it.get("click") or ""
        name = it.get("name") or it.get("title") or ""
        if not vid or not name or str(vid).startswith("http"):
            return None
        if any(w in str(name) for w in BLOCK_WORDS) or self.hit_words(name, BLOCK_VIDEO_WORDS):
            return None
        return {"vod_id": str(vid), "vod_name": str(name), "vod_pic": self._pic(it),
                "vod_remarks": str(it.get("dynamic") or it.get("sub_title") or it.get("label") or ""),
                "vod_year": self._year(it),
                "type_name": str(it.get("type_name") or it.get("type") or "")}

    # ---------------- CatVod 接口 ----------------
    def getName(self):
        return "电影猎手"

    def homeContent(self, filter=None, **kw):
        self._ensure_init()
        result = {"class": self._classes, "filters": self._filters}
        try:
            blocks = self._api("v1/movie/index_recommend").get("data") or []
            out, seen = [], set()
            for b in blocks:
                for it in (b.get("list") or []):
                    if not isinstance(it, dict):
                        continue
                    v = self._vod(it)
                    if v and v["vod_id"] not in seen:
                        seen.add(v["vod_id"])
                        out.append(v)
            result["list"] = out
        except Exception as e:
            self.log("home fail: %s" % e)
            result["list"] = []
        return result

    def homeVideoContent(self, **kw):
        return {"list": self.homeContent(False).get("list") or []}

    def categoryContent(self, tid=None, pg="1", filter=None, extend=None, **kw):
        self._ensure_init()
        tid = str(tid if tid is not None else "")
        ext = extend if isinstance(extend, dict) else (filter if isinstance(filter, dict) else {})
        if not ext and isinstance(extend, str) and extend.strip().startswith("{"):
            try:
                ext = json.loads(extend)
            except Exception:
                ext = {}
        try:
            page = max(1, int(pg or 1))
        except Exception:
            page = 1
        if tid in ("", "0", "推荐", "recommend"):
            lst = self.homeContent(False).get("list") or []
            return {"list": lst, "page": 1, "pagecount": 1, "limit": len(lst), "total": len(lst)}
        params = {"type_id": tid, "page": str(page)}
        for k in ("class", "area", "year", "sort"):
            v = ext.get(k)
            if isinstance(v, (list, tuple)):
                v = v[0] if v else ""
            if v:
                params[k] = str(v)
        try:
            d = self._api("v1/movie/screen/list", params).get("data") or {}
            items = d.get("list") or []
            total = int(d.get("total") or 0)
            size = int(d.get("pageSize") or 10) or 10
            limit = max(1, int(math.ceil(total / float(size)))) if total else page
            return {"list": [x for x in (self._vod(it) for it in items) if x],
                    "page": page, "pagecount": max(page, limit),
                    "limit": size, "total": total}
        except Exception as e:
            self.log("category fail %s: %s" % (tid, e))
            return {"list": [], "page": page, "pagecount": page, "limit": 10, "total": 0}

    def searchContent(self, key=None, quick=False, pg="1", **kw):
        self._ensure_init()
        try:
            page = max(1, int(pg or 1))
        except Exception:
            page = 1
        try:
            d = self._api("v1/movie/search", {"keyword": key or "", "page": str(page)}).get("data") or {}
            items = d.get("list") or []
            total = int(d.get("total") or 0)
            size = int(d.get("pageSize") or 10) or 10
            lst = [x for x in (self._vod(it) for it in items) if x]
            if quick:
                return {"list": lst}
            limit = max(1, int(math.ceil(total / float(size)))) if total else page
            return {"list": lst, "page": page, "pagecount": max(page, limit),
                    "limit": size, "total": total}
        except Exception as e:
            self.log("search fail: %s" % e)
            return {"list": []}

    def _episodes(self, vod_id, code):
        try:
            d = self._api("v1/movie_addr/list", {"from_code": code, "movie_id": vod_id}).get("data")
            if isinstance(d, list):
                return d
            if isinstance(d, dict):
                return d.get("list") or []
        except Exception as e:
            self.log("addr list %s fail: %s" % (code, e))
        return []

    def detailContent(self, ids=None, **kw):
        self._ensure_init()
        vod_id = self._first_id(ids)
        if not vod_id:
            return {"list": []}
        try:
            d = self._api("v1/movie/detail", {"id": vod_id}).get("data") or {}
        except Exception as e:
            self.log("detail fail: %s" % e)
            return {"list": [{"vod_id": vod_id}]}
        lines = d.get("play_from") or []
        # 只给第一条线路分集，其余并发补齐
        todo = [i for i, s in enumerate(lines) if not (s.get("list") or [])]
        eps_map = {}
        if todo:
            def fetch(i):
                try:
                    return i, self._episodes(vod_id, lines[i].get("code") or "")
                except Exception:
                    return i, []
            try:
                with ThreadPoolExecutor(max_workers=EP_WORKERS) as ex:
                    for i, eps in ex.map(fetch, todo):
                        eps_map[i] = eps
            except Exception:
                for i in todo:
                    eps_map[i] = self._episodes(vod_id, lines[i].get("code") or "")
        play_from, play_url, used = [], [], set()
        for idx, s in enumerate(lines):
            eps = (s.get("list") or []) or eps_map.get(idx) or []
            if not eps:
                continue
            code = str(s.get("code") or "")
            name = str(s.get("name") or code or "线路").replace("$", "").replace("#", "")
            base, n = name, 2
            while name in used:
                name = "%s-%d" % (base, n)
                n += 1
            used.add(name)
            items = []
            for ei, ep in enumerate(eps):
                ep_name = str(ep.get("episode_name") or ep.get("name") or ("第%d集" % (ei + 1)))
                ep_name = ep_name.replace("$", "").replace("#", "")
                items.append("%s$%s@@@%s@@@%s@@@%s" % (
                    ep_name, vod_id, code, ep.get("episode_id") or "",
                    ep.get("play_url") or ""))
            play_from.append(name)
            play_url.append("#".join(items))

        # 按内置/自定义优先级对线路排序（名称与播放串同步）
        if play_from:
            play_from, play_url = self.order_lines(play_from, play_url)

        members = d.get("members") or []
        actors = [str(x.get("name") or "") for x in members
                  if isinstance(x, dict) and str(x.get("type")) == "1" and x.get("name")]
        directors = [str(x.get("name") or "") for x in members
                     if isinstance(x, dict) and str(x.get("type")) in ("2", "3") and x.get("name")]
        vod = {
            "vod_id": str(vod_id),
            "vod_name": re.sub(r"<[^>]+>", "", str(d.get("name") or "")).strip(),
            "vod_pic": self._pic(d),
            "vod_remarks": str(d.get("dynamic") or ""),
            "type_name": str(d.get("type_name") or ""),
            "vod_year": self._year(d),
            "vod_area": str(d.get("area") or ""),
            "vod_actor": ",".join(actors[:12]),
            "vod_director": ",".join(directors[:6]),
            "vod_content": str(d.get("content") or ""),
            "vod_play_from": "$$$".join(play_from),
            "vod_play_url": "$$$".join(play_url),
        }
        if d.get("score"):
            vod["vod_score"] = str(d.get("score"))
        return {"list": [vod] if vod["vod_name"] else {"list": []}}

    def playerContent(self, flag=None, id=None, vipFlags=None, **kw):
        self._ensure_init()
        token = id if isinstance(id, str) else self._first_id(id)
        token = str(token or "")
        if token.startswith("http"):
            return {"parse": 0, "url": _norm_url(token), "header": {"User-Agent": BROWSER_UA}}
        parts = token.split("@@@")
        if len(parts) < 3:
            return {"parse": 1, "url": token}
        vod_id, code, ep_id = parts[0], parts[1], parts[2]
        fallback = parts[3] if len(parts) > 3 else ""

        ep = None
        for e in self._episodes(vod_id, code):
            if str(e.get("episode_id")) == str(ep_id):
                ep = e
                break
        url = str((ep or {}).get("play_url") or "") or fallback
        ready = bool((ep or {}).get("ready_to_play"))
        if url.startswith("http"):
            return {"parse": 0, "url": _norm_url(url),
                    "header": self._play_header(ep, url)}
        if url:
            try:
                d = self._api("v1/movie_addr/parse_url", {
                    "from_code": code, "play_url": url,
                    "episode_id": ep_id, "type": "play"}).get("data") or {}
                pu = str(d.get("play_url") or d.get("download_url") or "")
                if pu:
                    return {"parse": 0 if ready or pu.startswith("http") else 1,
                            "url": _norm_url(pu), "header": self._play_header(ep, pu)}
            except Exception as e:
                self.log("parse_url fail: %s" % e)
        return {"parse": 1, "url": token}

    def _play_header(self, ep, url):
        ua = str((ep or {}).get("user_agent") or "") or BROWSER_UA
        h = {"User-Agent": ua}
        hdrs = (ep or {}).get("headers") or []
        if isinstance(hdrs, dict):
            h.update({str(k): str(v) for k, v in hdrs.items() if v})
        elif isinstance(hdrs, list):
            for x in hdrs:
                if isinstance(x, dict) and x.get("key") and x.get("val"):
                    h[str(x["key"])] = str(x["val"])
        return h

    @staticmethod
    def _first_id(ids):
        if isinstance(ids, (list, tuple)):
            return str(ids[0]) if ids else ""
        if isinstance(ids, dict):
            for k in ("url", "vid", "id"):
                if ids.get(k):
                    return str(ids[k])
            return ""
        return str(ids or "")

    def isVideoFormat(self, url="", **kw):
        return False

    def manualVideoCheck(self, **kw):
        return False

    def liveContent(self, live_url="", **kw):
        return ""

    def localProxy(self, param=None, **kw):
        return [200, "video/MP2T", {}, ""]

    def destroy(self, **kw):
        pass


# ---------------- 模块级出口（兼容按函数调用的壳） ----------------
_SP = Spider()
_SP.init("")


def getName():
    return _SP.getName()


def init(extend=""):
    _SP.init(extend)


def homeContent(filter=None, **kw):
    return _SP.homeContent(filter, **kw)


def homeVideoContent(**kw):
    return _SP.homeVideoContent(**kw)


def categoryContent(tid=None, pg="1", filter=None, extend=None, **kw):
    return _SP.categoryContent(tid, pg, filter, extend, **kw)


def detailContent(ids=None, **kw):
    return _SP.detailContent(ids, **kw)


def searchContent(key=None, quick=False, pg="1", **kw):
    return _SP.searchContent(key, quick, pg, **kw)


def playerContent(flag=None, id=None, vipFlags=None, **kw):
    return _SP.playerContent(flag, id, vipFlags, **kw)


def isVideoFormat(url="", **kw):
    return False


def manualVideoCheck(**kw):
    return False
