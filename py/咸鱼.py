"""咸鱼 TVBox 源（AppV7 协议，与蒙太奇/大师兄同族）

抓包实证（PCAPdroid 2026-11-18）：
  API  : http://qqq.qhome2027.pro/kanshijie.php/v7/logs
  PKG  : com.yotin.xiaowa.ksjb   build-time: 1789360446298   v4.0.9 / 4009
  UA   : Dart/3.13 (dart:io)

协议：
  请求 = urlsafe_b64(IV(16) || AES-256-CBC(json))  # 无 padding 去掉
         json = {"method","data","csrf"}
  key  = MD5(buildTime + b"^~!@#[-" + pkg)
  响应 = 明文 JSON  或  base64(表头 "0x..x..") + base64(IV(16)||CT)
         后者需按 '=' 分段 base64 拼流，再按 16 字节对齐扫 offset 找 IV，
         用末块 padding 校验，解出明文（服务端会随机截掉 JSON 开头，需修复）。
"""

import sys
import os
import re
import json
import time
import base64
import hashlib
import os as _os
import urllib.request
import urllib.parse
import urllib.error

try:
    from base.spider import Spider as _BaseSpider
except Exception:
    class _BaseSpider(object):
        pass

HOST = "http://qqq.qhome2027.pro"
API_PATH = "/kanshijie.php/v7/logs"
PKG = "com.yotin.xiaowa.ksjb"
BUILD_TIME = "1789360446298"
SEED = b"^~!@#[-"
APP_SIGN_MD5 = "0ecd79c656361af079381bc23f806cef"
APP_APK_PATH = "/data/app/../user/0/com.yotin.xiaowa.ksjb/yunhe/com.yotin.xiaowa.ksjb.apk"
APP_APK_LENGTH = 44551504
VERSION = "4.0.9"
VERSION_NUMBER = "4009"
PLATFORM_VERSION = "CP2A.260605.016"
UA = "Dart/3.13 (dart:io)"
PLAY_UA = "ExoPlayerLib/2.19.1"
TIMEOUT = 15
SLOW_TIMEOUT = 25

LIVE_TID = "26"
FILTER_KEYS = {"class": "类型", "area": "地区", "lang": "语言", "year": "年份"}
ORDER_OPTS = [{"n": "最新", "v": "最新"}, {"n": "最热", "v": "最热"}]
LIVE_API = "https://jp.qhome2027.pro/dd/zb.php?url="
LIVE_RSA_N = 0xaad9a18d37a91f769ca80d210cdc8aeff08138ca5444575f37a94ac6e9da9a7a2ea31a94db3b95e2fea4f5b97525823b55cdb37697d82828e922efee5223be575d30502db22587a4d4363c1ef6030f8f9d65393e95ba054a1ebe2fcb1015a1d01a89198aff3a6c4bee7999abb800109a9f713f4fa798e108f6611db7abe436e1
LIVE_RSA_D = 0x43aa56157c09fb701ab3641fc6dc421aad82405fc1e81f4292e4f5bcba39de1cae03e32f3974ebf42f2e5e33c975c592827529b2ba88ddbef636e417db6854a5d768d88aad21322e0c111dce7328c5e16ccf9d72e0f40af262812fd8e671ecba5a09f4dc3e20611bacbef51202e76196cc944489bb4b2ef3a9d3830391570cc1

DETAIL_TTL = 1800
HOME_TTL = 600
MASTER_TTL = 150        # 上游 m3u8 地址带一次性参数（msisdn/timestamp），过期重解析
FAIL_COOLDOWN = 120     # 同一 pid 解析失败后的冷却，防壳子连点重试把上游打毛
LIVE_PID_PREFIXES = ("mlive", "clive", "xlive")  # 同族前缀互备用

FALLBACK_PARSE_APIS = (
    "http://150.158.131.62:1314/dd/bba.php?url=",
)

def _aes_tables():
    sbox = [0] * 256
    inv = [0] * 256
    p = q = 1
    while True:
        p = p ^ ((p << 1) & 0xff) ^ (0x1b if p & 0x80 else 0)
        q ^= (q << 1) & 0xff
        q ^= (q << 2) & 0xff
        q ^= (q << 4) & 0xff
        if q & 0x80:
            q ^= 0x09
        x = (q ^ ((q << 1) | (q >> 7)) ^ ((q << 2) | (q >> 6)) ^
             ((q << 3) | (q >> 5)) ^ ((q << 4) | (q >> 4)))
        sbox[p] = (x ^ 0x63) & 0xff
        if p == 1:
            break
    sbox[0] = 0x63
    for i, v in enumerate(sbox):
        inv[v] = i
    return sbox, inv

_SBOX, _INV_SBOX = _aes_tables()
_RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1b, 0x36, 0x6c, 0xd8, 0xab, 0x4d]

def _xt(a):
    return ((a << 1) ^ 0x1b) & 0xff if a & 0x80 else (a << 1)

def _gmul(a, n):
    r = 0
    while n:
        if n & 1:
            r ^= a
        a = _xt(a)
        n >>= 1
    return r & 0xff

_GM2 = [_gmul(i, 2) for i in range(256)]
_GM3 = [_gmul(i, 3) for i in range(256)]
_GM9 = [_gmul(i, 9) for i in range(256)]
_GM11 = [_gmul(i, 11) for i in range(256)]
_GM13 = [_gmul(i, 13) for i in range(256)]
_GM14 = [_gmul(i, 14) for i in range(256)]

def _key_expand(key):
    nk = len(key) // 4
    nr = nk + 6
    w = [list(key[i * 4:i * 4 + 4]) for i in range(nk)]
    for i in range(nk, 4 * (nr + 1)):
        t = list(w[i - 1])
        if i % nk == 0:
            t = t[1:] + t[:1]
            t = [_SBOX[b] for b in t]
            t[0] ^= _RCON[i // nk - 1]
        elif nk > 6 and i % nk == 4:
            t = [_SBOX[b] for b in t]
        w.append([a ^ b for a, b in zip(w[i - nk], t)])
    return [bytes(sum((w[r * 4 + c] for c in range(4)), []))
            for r in range(nr + 1)], nr

def _dec_block(blk, rk, nr):
    s = list(blk)
    s = [a ^ b for a, b in zip(s, rk[nr])]
    for rnd in range(nr - 1, -1, -1):
        o = list(s)
        for r in range(1, 4):
            for c in range(4):
                o[((c + r) % 4) * 4 + r] = s[c * 4 + r]
        s = o
        s = [_INV_SBOX[b] for b in s]
        s = [a ^ b for a, b in zip(s, rk[rnd])]
        if rnd:
            o = []
            for c in range(4):
                a, b, cc, d = s[c * 4:c * 4 + 4]
                o += [_GM14[a] ^ _GM11[b] ^ _GM13[cc] ^ _GM9[d],
                      _GM9[a] ^ _GM14[b] ^ _GM11[cc] ^ _GM13[d],
                      _GM13[a] ^ _GM9[b] ^ _GM14[cc] ^ _GM11[d],
                      _GM11[a] ^ _GM13[b] ^ _GM9[cc] ^ _GM14[d]]
            s = o
    return bytes(s)

class AES(object):
    def __init__(self, key):
        self.rk, self.nr = _key_expand(key)

    def decrypt_block(self, blk):
        return _dec_block(blk, self.rk, self.nr)

def _xo(a, b):
    return bytes(x ^ y for x, y in zip(a, b))

def aes_cbc_decrypt(aes, iv, data):
    out = []
    prev = iv
    for i in range(0, len(data) - len(data) % 16, 16):
        blk = data[i:i + 16]
        out.append(_xo(aes.decrypt_block(blk), prev))
        prev = blk
    return b"".join(out)

def aes_cbc_encrypt(aes, iv, data):
    key_exp = aes.rk
    return _aes_encrypt_raw(key_exp, aes.nr, iv, data)

def _aes_encrypt_raw(rk, nr, iv, data):
    def enc_block(blk):
        s = [a ^ b for a, b in zip(blk, rk[0])]
        for rnd in range(1, nr):
            s = [_SBOX[b] for b in s]
            o = list(s)
            for r in range(1, 4):
                for c in range(4):
                    o[((c - r) % 4) * 4 + r] = s[c * 4 + r]
            s = o
            o = []
            for c in range(4):
                a, b, cc, d = s[c * 4:c * 4 + 4]
                o += [_GM2[a] ^ _GM3[b] ^ cc ^ d,
                      a ^ _GM2[b] ^ _GM3[cc] ^ d,
                      a ^ b ^ _GM2[cc] ^ _GM3[d],
                      _GM3[a] ^ b ^ cc ^ _GM2[d]]
            s = o
            s = [a ^ b for a, b in zip(s, rk[rnd])]
        s = [_SBOX[b] for b in s]
        o = list(s)
        for r in range(1, 4):
            for c in range(4):
                o[((c - r) % 4) * 4 + r] = s[c * 4 + r]
        s = o
        return bytes(a ^ b for a, b in zip(s, rk[nr]))

    out = []
    prev = iv
    for i in range(0, len(data), 16):
        blk = bytes(a ^ b for a, b in zip(data[i:i + 16], prev))
        eb = enc_block(blk)
        out.append(eb)
        prev = eb
    return b"".join(out)

class AppV7Crypto(object):
    """key = MD5(buildTime + "^~!@#[-" + pkg)；密文 = IV(16) || CBC(明文)"""

    def __init__(self, pkg=PKG, build_time=BUILD_TIME):
        self.pkg = (pkg or PKG).encode("utf-8")
        self.build_time = str(build_time or BUILD_TIME).encode("utf-8")
        self.key = hashlib.md5(self.build_time + SEED + self.pkg).digest()
        self.aes = AES(self.key)

    def encrypt(self, method, data, ts=None):
        ts = ts or int(time.time() * 1000)
        plain = json.dumps({"method": method,
                            "data": data if data is not None else {},
                            "csrf": ts},
                           ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        pad = 16 - len(plain) % 16
        iv = _os.urandom(16)
        raw = iv + aes_cbc_encrypt(self.aes, iv, plain + bytes([pad]) * pad)
        return base64.urlsafe_b64encode(raw).decode("utf-8").rstrip("=")

    TAIL_RE = re.compile(r'(eGRkYXBwc2VjcmV0[A-Za-z0-9+/=]*)$')
    MARKERS = (b'{"code"', b'"data":', b'{"data"', b'{"vod_info"', b'"vod_info"',
               b'{"list"', b'{"url"', b'"url":', b'{"name"', b'{"id"', b'"code":')

    @staticmethod
    def _readable(b, ratio=0.95):
        if not b:
            return False
        good = sum(1 for x in b if 32 <= x < 127 or x in (9, 10, 13) or x > 127)
        return good >= len(b) * ratio

    def _body_bytes(self, text):
        s = self.TAIL_RE.sub('', (text or '').strip())
        buf = b''
        for p in re.split(r'=+', s):
            p = re.sub(r'[^A-Za-z0-9+/]', '', p)
            if len(p) < 4:
                continue
            try:
                buf += base64.b64decode(p + '=' * (-len(p) % 4))
            except Exception:
                continue
        return buf

    def _cands(self, st, maxoff=512):
        res = []
        n = len(st)
        for off in range(0, min(maxoff, n - 32)):
            if (n - off) % 16:
                continue
            iv = st[off:off + 16]
            ct = st[off + 16:]
            if not ct:
                continue
            pl = _xo(self.aes.decrypt_block(ct[-16:]), ct[-32:-16] if len(ct) >= 32 else bytes(16))
            pad = pl[-1]
            if not (1 <= pad <= 16 and all(x == pad for x in pl[16 - pad:])):
                continue
            if len(ct) >= 48 and not self._readable(
                    _xo(self.aes.decrypt_block(ct[-32:-16]), ct[-48:-32])):
                continue
            res.append((off, ct, pad, iv))
        return res

    def _plain_cands(self, text, limit=3):
        t = (text or '').strip()
        if not t:
            raise RuntimeError("空响应")
        if t[0] in '{[':
            return [t]
        data = self._body_bytes(t)
        if len(data) < 64:
            raise RuntimeError("响应太短")
        hl0 = 0
        while hl0 < len(data) and 32 <= data[hl0] < 127:
            hl0 += 1
        maxoff = max(512, hl0 + 64)
        out = []
        for off, ct, pad, iv in self._cands(data, maxoff=maxoff):
            try:
                pre = aes_cbc_decrypt(self.aes, iv, ct[:32])[:32]
            except Exception:
                continue
            if not pre or not self._readable(pre, 0.9):
                continue
            try:
                p = aes_cbc_decrypt(self.aes, iv, ct)[:-pad]
            except Exception:
                continue
            if not p:
                continue
            out.append(p.decode('utf-8', 'replace'))
            if len(out) >= limit:
                break
        if not out:
            raise RuntimeError("响应解密失败")
        return out

    def decrypt_plain(self, text):
        return self._plain_cands(text, limit=1)[0]

    _TOK_STRICT = re.compile(rb'"data"\s*:\s*"([A-Za-z0-9+/=]{32,})"')
    _TOK_LOOSE = re.compile(rb'([A-Za-z0-9+/]{48,}={0,2})')

    @staticmethod
    def _b64_align(s):
        for k in range(4):
            cand = s[k:]
            if len(cand) >= 40 and len(cand) % 4 == 0:
                return cand
        return ""

    def token_from_text(self, text):
        """从流式响应里取 token。

        服务端返回 = 表头(0x..x..) + base64(IV||CBC 密文)，且密文可能被截掉开头。
        CBC 用错 IV 只会污染首块，所以按 16 字节对齐扫偏移、丢掉首块，
        剩下的必须是干净 ASCII 才算对齐正确，再从中取 token。
        """
        t = (text or '').strip()
        if t.startswith(("{", "[")):
            m = re.search(r'"(?:data|url)"\s*:\s*"([^"]+)"', t)
            if m:
                return m.group(1)
        buf = self._body_bytes(t)
        n = len(buf)
        if n < 48:
            return ""
        best = ""
        for off in range(0, min(600, n - 32)):
            if (n - off) % 16:
                continue
            try:
                pl = aes_cbc_decrypt(self.aes, buf[off:off + 16], buf[off + 16:])
            except Exception:
                continue
            body = pl[16:]                      # 丢弃被错误 IV 污染的首块
            if not body:
                continue
            pad = body[-1]
            if 1 <= pad <= 16 and all(x == pad for x in body[-pad:]):
                body = body[:-pad]
            if not body or len(body) < 32:
                continue
            if not all(9 <= b < 127 or b in (10, 13) for b in body):
                continue
            txt2 = body.decode('ascii', 'replace')
            m = re.search(r'([A-Za-z0-9+/]{40,}={0,2})"?\}?\s*$', txt2)
            if m:
                cand = self._b64_align(m.group(1).rstrip('='))
                if not cand:
                    cand = m.group(1)
                if len(cand) > len(best):
                    best = cand
        return best

    @staticmethod
    def _repair_json(s):
        t = s.strip()
        if t[:1] in '{[':
            try:
                return json.loads(t)
            except Exception:
                pass
        cands = []
        i = t.find('"data":')
        if i >= 0:
            cands.append('{"code":1,"msg":"x","data":' + t[i + 7:])
            cands.append('{"code":1,"msg":' + t[:i] + '"data":' + t[i + 7:])
        j = t.find('{')
        if j >= 0:
            cands.append('{"code":1,"msg":"x","data":' + t[j:])
        for c in cands:
            try:
                return json.loads(c)
            except Exception:
                pass
        return None

    def decrypt(self, text, raw=False):
        cands = self._plain_cands(text)
        for s in cands:
            obj = self._repair_json(s)
            if obj is not None:
                return obj
        if raw and cands:
            return cands[0]
        raise RuntimeError("响应解密失败")

def _live_token_valid(token):
    """token 是两层 Base64。常见长度：
    mlive/clive/xlive: 60 字符 -> 44 字节 -> 32 字节
    3tv (如河南卫视):  88 字符 -> 64 字节 -> 48 字节
    上游偶发返回更长变体，按「两层 Base64、末层是 16 的倍数且 >= 24」放宽，
    否则 CCTV9/CCTV15 这类台会偶发拿不到 token（表现为这几个台时好时坏）。
    """
    if not token or not (40 <= len(token) <= 256):
        return False
    try:
        inner = base64.b64decode(token.encode("ascii"), validate=True)
    except Exception:
        return False
    if not inner or len(inner) < 24 or len(inner) % 4:
        return False
    try:
        raw = base64.b64decode(inner, validate=True)
    except Exception:
        return False
    return len(raw) >= 24 and len(raw) % 16 == 0

def _live_rsa_decrypt(text):
    compact = re.sub(r"\s+", "", text or "")
    raw = base64.b64decode(compact.encode("ascii"), validate=True)
    if not raw or len(raw) % 128:
        raise RuntimeError("直播密文长度错误")
    out = []
    for off in range(0, len(raw), 128):
        block = raw[off:off + 128]
        value = pow(int.from_bytes(block, "big"), LIVE_RSA_D, LIVE_RSA_N)
        em = value.to_bytes(128, "big")
        sep = em.find(b"\x00", 2)
        if em[:2] != b"\x00\x02" or sep < 10:
            raise RuntimeError("直播 RSA 填充校验失败")
        out.append(em[sep + 1:])
    return b"".join(out)

def _http(url, headers=None, data=None, timeout=TIMEOUT):
    h = {"User-Agent": UA}
    if headers:
        h.update(headers)
    req = urllib.request.Request(
        url, data=data, headers=h,
        method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")

class AppV7Api(object):
    def __init__(self, host=HOST, pkg=PKG, build_time=BUILD_TIME, timeout=TIMEOUT):
        self.host = (host or HOST).rstrip('/')
        self.pkg = pkg or PKG
        self.build_time = str(build_time or BUILD_TIME)
        self.timeout = timeout
        self.crypto = AppV7Crypto(self.pkg, self.build_time)
        self.headers = {
            "user-agent": UA,
            "version": VERSION,
            "version-number": VERSION_NUMBER,
            "pk-id": self.pkg,
            "build-time": self.build_time,
            "platform": "android",
            "platform-version": PLATFORM_VERSION,
            "content-type": "text/plain",
        }

    def _post(self, method, data, timeout=None):
        body = self.crypto.encrypt(method, data)
        return _http(self.host + API_PATH, headers=self.headers,
                     data=body.encode("utf-8"), timeout=timeout or self.timeout)

    def call(self, method, data, timeout=None, retry=True):
        last = None
        for attempt in range(2 if retry else 1):
            try:
                txt = self._post(method, data, timeout)
                return self.crypto.decrypt(txt)
            except Exception as e:
                last = e
                if attempt == 0:
                    time.sleep(0.4)
        raise last

    def nav(self):
        return self.call("nav", {"token": ""})

    def index_recommend(self):
        return self.call("index_recommend", {"token": ""})

    def video_list(self, tid, pg="1", extend=None):
        data = {"pg": int(pg or 1), "tid": int(tid) if str(tid).isdigit() else tid,
                "class": "", "area": "", "lang": "", "year": "",
                "order": "最新", "token": ""}
        for k in ("class", "area", "lang", "year", "order"):
            v = (extend or {}).get(k)
            if v:
                data[k] = str(v)
        return self.call("video_list", data)

    def video_detail(self, vod_id):
        return self.call("video_detail", {
            "id": int(vod_id) if str(vod_id).isdigit() else vod_id,
            "sign_md5": APP_SIGN_MD5,
            "apk_path": APP_APK_PATH,
            "apk_length": APP_APK_LENGTH,
            "token": ""}, timeout=SLOW_TIMEOUT)

    def search(self, key, pg="1"):
        return self.call("search", {"text": key, "pg": str(pg or "1")})

    def secret_token(self, url, player_code, tries=4, timeout=10):
        last = None
        best = ""
        for i in range(max(1, tries)):
            try:
                txt = self._post("secret_parse_api_url",
                                 {"url": url, "player_code": player_code or "", "token": ""},
                                 timeout=timeout)
                t = self.crypto.token_from_text(txt)
                if len(t) > len(best):
                    best = t
            except Exception as e:
                last = e
            if best and i >= 1:
                break
            time.sleep(0.2)
        if best:
            return best
        if last:
            raise last
        return ""

def _live_log(message):
    line = "%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), _s(message))
    try:
        print("[咸鱼直播] " + _s(message))
    except Exception:
        pass
    for path in ("/storage/emulated/0/Download/Android/trae/咸鱼直播日志.txt",
                 "/storage/emulated/0/Download/咸鱼直播日志.txt"):
        try:
            with open(path, "a", encoding="utf-8") as f:
                f.write(line)
            return
        except Exception:
            continue

def _s(v):
    if v is None:
        return ""
    if isinstance(v, bytes):
        try:
            return v.decode("utf-8")
        except Exception:
            return v.decode("utf-8", "replace")
    return str(v)

def _pick(obj, keys, default=""):
    for k in keys:
        if isinstance(obj, dict) and obj.get(k) not in (None, ""):
            return obj.get(k)
    return default

def _kv_list(raw):
    out = []
    for seg in _s(raw).split('#'):
        seg = seg.strip()
        if not seg:
            continue
        if '$' in seg:
            n, _, u = seg.partition('$')
            out.append((n.strip(), u.strip()))
        else:
            out.append(("", seg))
    return out

class Spider(_BaseSpider):
    def __init__(self):
        self.host = HOST
        self.pkg = PKG
        self.build_time = BUILD_TIME
        self.api = AppV7Api(self.host, self.pkg, self.build_time)
        self._cache = {}
        self._cache_order = []
        self._pinfo = {}
        self._codes = {}
        self._vod_lines = {}   # vod_id -> [(flag, [(集名, pid), ...]), ...]
        self._pid_ctx = {}     # 集地址 -> (vod_id, 第几集)
        self._live_result = None
        self._live_time = 0
        self._live_lists = {}      # 经代理重写的播放列表绝对地址 -> 层级
        self._live_src_keys = {}   # 短key -> 上游绝对地址（壳子会丢超长行，src 必须短）
        self._live_master = {}
        self._live_master_ts = {}  # pid -> master 解析时间（TTL 过期重解析）
        self._live_fail = {}       # pid -> 最近失败时间（冷却用）
        self._live_fail_msg = {}  # pid -> 失败原因

    def getName(self):
        return "咸鱼"

    def init(self, extend=""):
        txt = _s(extend).strip()
        if not txt:
            return
        cfg = {}
        try:
            if txt.startswith('{'):
                cfg = json.loads(txt)
        except Exception:
            cfg = {}
        if not cfg:
            for part in re.split(r"[;&,\s]+", txt):
                if "=" in part:
                    k, _, v = part.partition("=")
                    cfg[k.strip().lower()] = v.strip()
        host = _pick(cfg, ("host", "api"))
        if host:
            self.host = host.rstrip('/')
        self.pkg = _pick(cfg, ("pkg", "pk-id", "pkid"), self.pkg) or self.pkg
        self.build_time = _pick(cfg, ("buildTime", "build-time", "buildtime"), self.build_time)
        self.api = AppV7Api(self.host, self.pkg, self.build_time)

    def destroy(self):
        # 直播登记表不能清：壳在显示封面/详情后可能调 destroy，
        # 清掉后代理 src 失效，直播就播不了。
        self._cache.clear()

    def isVideoFormat(self, url):
        u = _s(url).lower()
        return any(e in u for e in ('.m3u8', '.mp4', '.flv', '.mkv', '.ts'))

    def manualVideoCheck(self):
        return False

    def liveContent(self, url=""):
        now = time.time()
        if self._live_result and now - self._live_time < HOME_TTL:
            return self._live_result

        try:
            obj = self.api.video_list(LIVE_TID, "1")
            items = obj.get("data") if isinstance(obj, dict) else []
            if not isinstance(items, list):
                items = []
        except Exception:
            items = []

        groups = []
        for item in items:
            if not isinstance(item, dict):
                continue
            vod_id = _s(item.get("vod_id"))
            if not vod_id:
                continue
            try:
                vod = self._detail_vod(vod_id)
            except Exception:
                continue
            if not vod:
                continue
            players = vod.get("vod_url_with_player") or []
            if isinstance(players, str):
                try:
                    players = json.loads(players)
                except Exception:
                    players = []
            channels = []
            seen = set()
            for player in players if isinstance(players, list) else []:
                if not isinstance(player, dict):
                    continue
                if _s(player.get("code")) not in ("", "www"):
                    continue
                for name, pid in _kv_list(player.get("url")):
                    # 直播 pid 前缀不止四种：5gtv/hnws(湖南)、5gtv/nmgws(内蒙古)、
                    # 5gtv/szws(深圳)、ylive/cctv16(奥体) 都真实存在，
                    # 写死前缀白名单会把整台频道从列表里丢掉（湖南卫视就是这么没的）
                    if not re.match(r"[a-z0-9]+/", pid):
                        continue
                    if pid in seen:
                        continue
                    seen.add(pid)
                    channels.append({
                        "name": name or pid,
                        "urls": [self._live_proxy_url(pid)]
                    })
            if channels:
                groups.append({
                    "group": _s(vod.get("vod_name")) or _s(item.get("vod_name")) or "咸鱼直播",
                    "channels": channels
                })

        if groups:
            self._live_result = {"lives": groups}
            self._live_time = now
        result = self._live_result or {"lives": []}
        count = sum(len(g.get("channels", [])) for g in result["lives"])
        proxy = ""
        if count:
            proxy = result["lives"][0]["channels"][0]["urls"][0].split("&pid=")[0]
        _live_log("列表加载：%d 组，%d 个频道，代理=%s" % (len(result["lives"]), count, proxy or "无"))
        return result

    def _live_proxy_url(self, pid, src=""):
        try:
            base = _s(self.getProxyUrl())
        except Exception:
            base = ""
        if not base.startswith("http"):
            base = "http://127.0.0.1:9978/proxy?do=py"
        sep = "" if base.endswith(("?", "&")) else ("&" if "?" in base else "?")
        query = {"type": "live", "pid": pid}
        if src:
            query["src"] = src
        return base + sep + urllib.parse.urlencode(query)

    def _live_token(self, pid):
        """取直播 token。

        服务端响应开头会被随机截掉，token 有时也不在 "data" 字段里，
        所以多候选、多字段、多次重试，取最长的合法 token。
        实测：CCTV9/CCTV15 偶发「未获取到完整直播 token」就是候选太少导致。
        """
        pid = urllib.parse.unquote(_s(pid)).strip()
        last = None
        best = ""
        for attempt in range(5):
            try:
                raw = self.api._post(
                    "secret_parse_api_url",
                    {"url": pid, "player_code": "www", "token": ""},
                    timeout=8)
                texts = self.api.crypto._plain_cands(raw, limit=16)
            except Exception as e:
                last = e
                time.sleep(0.25 * (attempt + 1))
                continue
            for text in texts:
                for token in re.findall(
                        r'"(?:data|url|src|play_url)"\s*:\s*"([A-Za-z0-9+/=]{40,256})"', text):
                    if _live_token_valid(token) and len(token) > len(best):
                        best = token
                for token in re.findall(r"[A-Za-z0-9+/]{40,256}={0,2}", text):
                    if _live_token_valid(token) and len(token) > len(best):
                        best = token
            if best:
                return best
            time.sleep(0.2)
        if best:
            return best
        detail = ": %s" % last if last else ""
        raise RuntimeError("未获取到完整直播 token" + detail)

    def _live_resolve_one(self, pid):
        """单 pid 解析：token -> zb.php -> RSA 解密 -> 上游 m3u8。"""
        token = self._live_token(pid)
        encrypted = _http(
            LIVE_API + urllib.parse.quote(token, safe=""),
            headers={"User-Agent": UA}, timeout=10)
        obj = json.loads(_live_rsa_decrypt(encrypted).decode("utf-8"))
        if not isinstance(obj, dict):
            raise RuntimeError("直播解密响应格式错误")
        # 上游用 code 表达失败（如重庆 mlive: {"code":"403","msg":"403"}），
        # 只看 url 字段会统一报成「直播地址为空」，看不出是上游挂了。
        code = _s(obj.get("code"))
        if code and code not in ("", "0", "1", "200", "success", "true"):
            raise RuntimeError("上游拒绝 code=%s %s" % (
                code, _s(obj.get("msg")) or "无msg"))
        media = ""
        for k in ("url", "src", "play_url", "video_url"):
            v = _s(obj.get(k)).strip()
            if v.startswith(("http://", "https://")):
                media = v
                break
        if media:
            return media
        raise RuntimeError(_s(obj.get("msg")) or "直播地址为空")

    def _live_resolve(self, pid):
        """pid -> 上游 m3u8。

        带 mlive/clive/xlive 同族前缀互备：重庆卫视上游 mlive/cqws 直接回
        403，但 clive/cqws 正常返回华歌云地址——只换前缀即可救回。
        另带失败冷却：同一 pid 刚失败过就不反复打上游（壳子会连点重试）。
        """
        pid = urllib.parse.unquote(_s(pid)).strip()
        now = time.time()
        fail = self._live_fail.get(pid)
        if fail and now - fail < FAIL_COOLDOWN:
            raise RuntimeError("上游暂不可用（%s），%ds 后重试" % (
                self._live_fail_msg.get(pid, "冷却中"),
                int(FAIL_COOLDOWN - (now - fail))))
        # 候选：原 pid + 同族其它前缀
        cands = [pid]
        for p in LIVE_PID_PREFIXES:
            if pid.startswith(p + "/"):
                cands += [q + pid[len(p):] for q in LIVE_PID_PREFIXES if q != p]
                break
        last = None
        for cand in cands:
            for attempt in range(2):
                try:
                    media = self._live_resolve_one(cand)
                    self._live_fail.pop(pid, None)
                    self._live_fail_msg.pop(pid, None)
                    if cand != pid:
                        _live_log("前缀互备生效：%s -> %s" % (pid, cand))
                    return media
                except Exception as e:
                    last = e
        self._live_fail[pid] = time.time()
        self._live_fail_msg[pid] = _s(last)[:80]
        raise last or RuntimeError("直播地址为空")

    def localProxy(self, param):
        media_headers = {"User-Agent": "", "Accept-Encoding": "identity"}

        def reply(status, content_type, content):
            if isinstance(content, bytes):
                content = content.decode("utf-8", "replace")
            return [status, content_type, content, {}]

        def is_media(url):
            path = urllib.parse.urlsplit(url).path.lower()
            return path.endswith((".ts", ".mp4", ".m4v", ".m4a", ".mpd", ".key"))

        if not isinstance(param, dict):
            return reply(404, "text/plain", "not found")

        def one(value):
            if isinstance(value, (list, tuple)):
                return value[0] if value else ""
            return value

        if _s(one(param.get("type"))) != "live":
            return reply(404, "text/plain", "not found")
        pid = _s(one(param.get("pid"))).strip()
        source = _s(one(param.get("src"))).strip()
        if source:
            source = self._live_src_keys.get(source, source)
        _live_log("收到代理请求：pid=%s，列表主机=%s" % (
            pid, urllib.parse.urlsplit(source).netloc if source else "频道入口"))
        if source and source not in self._live_lists:
            # 壳显示封面/详情时会重建蜘蛛实例或调 destroy，登记表被清空；
            # 未知 src 不再拒绝，丢弃 src 按 pid 重新解析即可恢复播放。
            _live_log("未登记列表地址，改按 pid 重新解析：pid=%s" % pid)
            source = ""
        if not source and not re.fullmatch(
                r"[a-z0-9]+/[A-Za-z0-9/_-]+", pid):
            return reply(400, "text/plain", "bad live channel")

        try:
            if not source:
                source = self._live_master.get(pid) or ""
                # 上游地址带一次性参数，过期就重新解析，避免二次进台用旧地址 403
                if not source or time.time() - self._live_master_ts.get(pid, 0) >= MASTER_TTL:
                    source = self._live_resolve(pid)
                self._live_master[pid] = source
                self._live_master_ts[pid] = time.time()
                self._live_lists[source] = "master"

            last = None
            data = b""
            final_url = source
            content_type = "application/octet-stream"
            for attempt in range(2):
                req = urllib.request.Request(source, headers=media_headers)
                try:
                    with urllib.request.urlopen(req, timeout=12) as resp:
                        data = resp.read(262144)
                        final_url = resp.url
                        content_type = _s(resp.headers.get("Content-Type")) or "application/octet-stream"
                    last = None
                    break
                except Exception as e:
                    last = e
                    time.sleep(0.5)
            if last is not None:
                raise last
            _live_log("远程响应：%d 字节，类型=%s，最终主机=%s" % (
                len(data), content_type, urllib.parse.urlsplit(final_url).netloc))

            if not data.lstrip().startswith(b"#EXTM3U"):
                _live_log("非播放列表响应：pid=%s，类型=%s，%d 字节" % (
                    pid, content_type, len(data)))
                return reply(200, content_type, data.decode("utf-8", "replace"))

            def wrap(value, kind):
                absolute = urllib.parse.urljoin(final_url, value.strip())
                if not absolute.startswith(("http://", "https://")):
                    raise RuntimeError("非法直播媒体地址")
                if kind == "media" or is_media(absolute):
                    return absolute
                if len(absolute) > 200:
                    key = hashlib.md5(absolute.encode("utf-8")).hexdigest()[:12]
                    self._live_lists[absolute] = kind
                    self._live_src_keys[key] = absolute
                    return self._live_proxy_url(pid, key)
                return absolute

            lines_out = []
            next_kind = "media"
            for line in data.decode("utf-8", "replace").splitlines():
                stripped = line.strip()
                if stripped and not stripped.startswith("#"):
                    line = wrap(stripped, next_kind)
                    next_kind = "media"
                else:
                    if 'URI="' in line:
                        def wrap_uri(match):
                            value = match.group(1)
                            path = urllib.parse.urlsplit(value).path.lower()
                            kind = "m3u8" if path.endswith((".m3u8", ".m3u")) else "media"
                            return 'URI="' + wrap(value, kind) + '"'
                        line = re.sub(r'URI="([^"]+)"', wrap_uri, line)
                    if stripped.upper().startswith("#EXT-X-STREAM-INF"):
                        next_kind = "m3u8"
                lines_out.append(line)
            if len(self._live_lists) > 768:
                for old in list(self._live_lists.keys())[:128]:
                    self._live_lists.pop(old, None)
                self._live_src_keys = {k: v for k, v in self._live_src_keys.items()
                                       if v in self._live_lists}
            _live_log("播放列表已重写：pid=%s，登记列表=%d，行数=%d" % (
                pid, len(self._live_lists), len(lines_out)))
            return reply(200, "application/vnd.apple.mpegurl", "\n".join(lines_out) + "\n")
        except Exception as e:
            _live_log("代理异常：pid=%s，%r" % (pid, e))
            return reply(502, "text/plain", "live proxy: " + _s(e))

    def _cache_get(self, key):
        now = time.time()
        ttl = HOME_TTL if key == "__home__" else DETAIL_TTL
        it = self._cache.get(key)
        if it and now - it[0] < ttl:
            return it[1]
        return None

    def _cache_put(self, key, val):
        self._cache[key] = (time.time(), val)
        if key not in self._cache_order:
            self._cache_order.append(key)
        while len(self._cache_order) > 40:
            self._cache.pop(self._cache_order.pop(0), None)

    def _vod_item(self, it):
        if not isinstance(it, dict):
            return None
        vid = _pick(it, ("vod_id", "id"))
        if vid in ("", None):
            return None
        return {
            "vod_id": str(vid),
            "vod_name": _pick(it, ("vod_name", "name")),
            "vod_pic": _pick(it, ("vod_pic", "vod_pic_thumb", "pic")),
            "vod_remarks": _pick(it, ("vod_remarks", "remarks")),
            "vod_year": _pick(it, ("vod_year", "year")),
            "vod_area": _pick(it, ("vod_area", "area")),
        }

    def _list_of(self, obj):
        if isinstance(obj, list):
            return obj
        if not isinstance(obj, dict):
            return []
        for k in ("data", "list", "videos", "vod_list"):
            v = obj.get(k)
            if isinstance(v, list):
                return v
            if isinstance(v, dict):
                for kk in ("data", "list", "videos"):
                    if isinstance(v.get(kk), list):
                        return v.get(kk)
        return []

    def homeContent(self, filter=False):
        classes = []
        filters = {}
        try:
            nav = self.api.nav()
            arr = nav.get("data") if isinstance(nav, dict) else nav
            if isinstance(arr, dict):
                arr = arr.get("data") or arr.get("list") or []
            for it in (arr or []):
                if not isinstance(it, dict):
                    continue
                name = _s(_pick(it, ("type_name", "name")))
                if not name:
                    continue
                tid = str(_pick(it, ("type_id", "id")))
                if tid in ("", "0"):
                    tid = str(len(classes) + 1)
                classes.append({"type_id": tid, "type_name": name})
                ext = it.get("type_extend")
                if isinstance(ext, str):
                    try:
                        ext = json.loads(ext)
                    except Exception:
                        ext = {}
                conds = []
                if isinstance(ext, dict):
                    for key, raw in ext.items():
                        if key not in FILTER_KEYS:
                            continue
                        if isinstance(raw, str):
                            vals = [x.strip() for x in re.split(r"[,，]", raw) if x.strip()]
                        elif isinstance(raw, list):
                            vals = [x for x in raw if x]
                        else:
                            vals = []
                        if vals:
                            conds.append({
                                "key": key,
                                "name": FILTER_KEYS[key],
                                "value": [{"n": "全部", "v": ""}] +
                                         [{"n": v, "v": v} for v in vals]})
                conds.append({"key": "order", "name": "排序", "value": ORDER_OPTS})
                filters[tid] = conds
        except Exception:
            pass
        if not classes:
            classes = [{"type_id": "1", "type_name": "电影"},
                       {"type_id": "2", "type_name": "剧集"},
                       {"type_id": "3", "type_name": "综艺"},
                       {"type_id": "4", "type_name": "动漫"},
                       {"type_id": "63", "type_name": "短剧"}]
        home = self.homeVideoContent()
        return {"class": classes, "filters": filters,
                "list": home.get("list") or []}

    def homeVideoContent(self):
        cached = self._cache_get("__home__")
        if cached:
            return {"list": cached}
        try:
            obj = self.api.index_recommend()
        except Exception:
            return {"list": []}
        lst = []
        data = obj.get("data") if isinstance(obj, dict) else obj
        if isinstance(data, dict):
            for it in (data.get("banners") or []):
                if not isinstance(it, dict):
                    continue
                pic = _s(it.get("content"))
                if not pic.startswith("http"):
                    continue
                lst.append({
                    "vod_id": _s(it.get("id")) or "banner",
                    "vod_name": _s(it.get("name")) or "推荐",
                    "vod_pic": pic,
                    "vod_remarks": "",
                })
            for sec in (data.get("videos") or []):
                if not isinstance(sec, dict):
                    continue
                for it in (sec.get("vlist") or []):
                    v = self._vod_item(it)
                    if v:
                        lst.append(v)
        arr = self._list_of(obj)
        for it in arr:
            v = self._vod_item(it)
            if v:
                lst.append(v)
        if lst:
            self._cache_put("__home__", lst)
        return {"list": lst}

    def categoryContent(self, tid, pg, filter=False, extend=None):
        if str(tid) == LIVE_TID:
            page = int(pg or 1)
            items = [] if page > 1 else [
                {"vod_id": "741232", "vod_name": "地方卫视",
                 "vod_pic": "http://gimg1.baidu.com/gimg/app=2001&n=0&g=0n&fmt=jpeg&src=jpg.fqie2027.pro/upload/vod/20240525-1/83c1a1042eaf1afe78983ec8b7ccc6ab.jpg",
                 "vod_remarks": "", "vod_year": "", "vod_area": ""},
                {"vod_id": "371118", "vod_name": "cctv",
                 "vod_pic": "http://pic.rmb.bdstatic.com/bjh/user/7e05d74af67b35bc5d74e89e98cb5889.jpeg",
                 "vod_remarks": "", "vod_year": "", "vod_area": ""},
            ]
            return {"list": items, "page": page, "pagecount": 1,
                    "limit": 2, "total": 2}
        try:
            obj = self.api.video_list(tid, pg or "1",
                                      extend if isinstance(extend, dict) else {})
            arr = obj.get("data") if isinstance(obj, dict) else obj
            if not isinstance(arr, list):
                arr = self._list_of(obj)
            lst = [self._vod_item(x) for x in (arr or [])]
            lst = [x for x in lst if x]
            return {"list": lst, "page": int(pg or 1),
                    "pagecount": 9999, "limit": len(lst) or 20,
                    "total": 9999 * (len(lst) or 20)}
        except Exception as e:
            return {"list": [], "page": int(pg or 1), "pagecount": 0,
                    "limit": 0, "total": 0, "msg": "分类失败: %s" % e}

    def searchContent(self, keyword, quick=False, pg=1):
        try:
            obj = self.api.search(keyword, pg)
            arr = obj.get("data") if isinstance(obj, dict) else obj
            if not isinstance(arr, list):
                arr = self._list_of(obj)
            lst = [self._vod_item(x) for x in (arr or [])]
            lst = [x for x in lst if x]
            return {"list": lst, "page": int(pg or 1), "pagecount": 9999,
                    "limit": len(lst) or 20, "total": 9999 * (len(lst) or 20)}
        except Exception as e:
            return {"list": [], "msg": "搜索失败: %s" % e}

    def _detail_vod(self, vod_id):
        obj = self.api.video_detail(vod_id)
        data = obj.get("data") if isinstance(obj, dict) else None
        if isinstance(data, dict) and isinstance(data.get("vod_info"), dict):
            return data["vod_info"]
        if isinstance(obj, dict) and isinstance(obj.get("vod_info"), dict):
            return obj["vod_info"]
        if isinstance(obj, dict) and _pick(obj, ("vod_id", "vod_name")):
            return obj
        return None

    def detailContent(self, ids):
        vod_id = ids[0] if isinstance(ids, (list, tuple)) and ids else ids
        vod_id = _s(vod_id).strip()
        if not vod_id:
            return {"list": []}
        cached = self._cache_get(vod_id)
        if cached:
            self._remember_lines(vod_id,
                                 (cached.get("vod_play_from") or "").split("$$$"),
                                 (cached.get("vod_play_url") or "").split("$$$"))
            return {"list": [cached]}
        try:
            v = self._detail_vod(vod_id)
        except Exception as e:
            return {"list": [], "msg": "详情失败: %s" % e}
        if not v:
            return {"list": [], "msg": "详情为空"}

        froms, urls, names = [], [], []
        wp = v.get("vod_url_with_player")
        if isinstance(wp, str):
            try:
                wp = json.loads(wp)
            except Exception:
                try:
                    import ast
                    wp = ast.literal_eval(wp)
                except Exception:
                    wp = None
        if isinstance(wp, list):
            for item in wp:
                if not isinstance(item, dict):
                    continue
                name = _s(item.get("name")) or _s(item.get("code"))
                code = _s(item.get("code"))
                raw = item.get("url")
                if isinstance(raw, list):
                    eps = [(_s(x.get("name")), _s(x.get("url")))
                           for x in raw if isinstance(x, dict)]
                    raw = "#".join(["%s$%s" % (n, u) if n else u for n, u in eps])
                eps = _kv_list(raw)
                if not eps:
                    continue
                if not name:
                    name = code or ("线路%d" % (len(names) + 1))
                if name in froms:
                    name = "%s-%d" % (name, len(names) + 1)
                froms.append(name)
                names.append((name, code))
                urls.append("#".join(["%s$%s" % (n, u) if n else u for n, u in eps]))
                self._pinfo[name] = {
                    "api": _s(item.get("parse_api")),
                    "secret": bool(item.get("parse_secret")),
                    "headers": _s(item.get("headers")),
                    "code": code,
                }
        if not froms:
            pf = _s(v.get("vod_play_from"))
            pu = _s(v.get("vod_play_url"))
            if pf and pu:
                pu_parts = pu.split('$$$')
                for i, name in enumerate(pf.split('$$$')):
                    eps = _kv_list(pu_parts[i] if i < len(pu_parts) else '')
                    if not eps:
                        continue
                    froms.append(name)
                    names.append((name, name))
                    self._pinfo.setdefault(name, {"api": "", "secret": False,
                                                  "headers": "", "code": name})
                    urls.append("#".join(["%s$%s" % (n, u) if n else u for n, u in eps]))

        for name, code in names:
            if code:
                self._codes[name] = code

        vod = {
            "vod_id": _s(_pick(v, ("vod_id",), vod_id)),
            "vod_name": _pick(v, ("vod_name",)),
            # 直播详情不给封面图: 封面一显示壳子就播不了(Wilson 实测)
            "vod_pic": _pick(v, ("vod_pic", "vod_pic_thumb")),
            "type_name": _pick(v, ("vod_class", "type_name")),
            "vod_year": _pick(v, ("vod_year",)),
            "vod_area": _pick(v, ("vod_area",)),
            "vod_remarks": _pick(v, ("vod_remarks",)),
            "vod_actor": _pick(v, ("vod_actor",)),
            "vod_director": _pick(v, ("vod_director",)),
            "vod_content": _pick(v, ("vod_content", "vod_blurb")),
            "vod_play_from": "$$$".join(froms),
            "vod_play_url": "$$$".join(urls),
        }
        if froms:
            self._remember_lines(vod_id, froms, urls)
            self._cache_put(vod_id, vod)
        return {"list": [vod]}

    @staticmethod
    def _fix_api(api):
        mm = re.match(r'^(https?://[^/?#]+)(\?.*)$', _s(api))
        if mm:
            return mm.group(1) + '/' + mm.group(2)
        return api

    def _remember_lines(self, vod_id, froms, urls):
        if not isinstance(froms, list) or not froms:
            return
        rows = []
        for i, flag in enumerate(froms):
            raw = urls[i] if isinstance(urls, list) and i < len(urls) else ""
            eps = _kv_list(raw)
            rows.append((flag, eps))
            for idx, (_nm, u) in enumerate(eps):
                if u:
                    self._pid_ctx[u] = (vod_id, idx)
        if rows:
            self._vod_lines[vod_id] = rows

    def _alt_line(self, pid, cur_flag, limit=2):
        ctx = self._pid_ctx.get(pid)
        if not ctx:
            return ""
        vod_id, idx = ctx
        rows = self._vod_lines.get(vod_id) or []
        tried = 0
        for flag, eps in rows:
            if flag == cur_flag or tried >= limit:
                continue
            if idx >= len(eps):
                continue
            ep_pid = eps[idx][1]
            if not ep_pid or ep_pid == pid:
                continue
            info = self._pinfo.get(flag) or {}
            if info.get("secret"):
                continue
            tried += 1
            papi2 = _s(info.get("api"))
            try:
                if self.isVideoFormat(ep_pid):
                    return ep_pid
                if papi2:
                    u = self._plain_parse(papi2, ep_pid)
                    if u:
                        return u
            except Exception:
                continue
        return ""

    def _plain_parse(self, api, pid, ua=""):
        api = self._fix_api(api)
        if not api.endswith("="):
            api = api + ("&" if "?" in api else "?") + "url="
        try:
            txt = _http(api + urllib.parse.quote(_s(pid), safe=""),
                        headers={"user-agent": ua or PLAY_UA}, timeout=8)
        except Exception:
            return ""
        try:
            o = json.loads(txt)
        except Exception:
            # 原解析器回 RSA 密文(base64 分块): 用 App 同一把钥匙解密,
            # 不再因为解不开就换第三方解析器/其它线路。
            try:
                o = json.loads(_live_rsa_decrypt(txt).decode('utf-8', 'ignore'))
            except Exception:
                m = re.search(r'https?://[^\s"\'<>]+', txt or '')
                return m.group(0) if m else ""
        if isinstance(o, dict):
            for k in ("url", "play_url", "src"):
                u = _s(o.get(k))
                if u.startswith("http"):
                    return u
        return ""

    def _secret(self, pid, code, tries=2, budget=5.0, parse_api="", ua=""):
        base = _s(parse_api)
        if not base:
            return ""
        deadline = time.time() + budget
        for i in range(tries):
            if time.time() > deadline:
                break
            try:
                token = self.api.secret_token(pid, code, tries=1, timeout=5)
            except Exception:
                token = ""
            if token:
                u = self._plain_parse(base, token, ua=ua)
                if u:
                    return u
            if i + 1 < tries:
                time.sleep(0.1)
        return ""

    def playerContent(self, flag, id, vipFlags=None):
        pid = _s(id).strip()
        if "$" in pid:
            pid = pid.rsplit("$", 1)[-1].strip()

        # 播放列表里的 pid 是 urlencode 过的（mlive%2Fdfws），
        # 不解码就匹配不上，直接走到底部空 url 分支 -> 点开黑屏。
        if re.fullmatch(r"[a-z0-9]+/[A-Za-z0-9/_-]+", pid):
            _live_log("playerContent 接入官方直播代理：pid=%s" % pid)
            return {
                "parse": 0,
                "playUrl": "",
                "url": self._live_proxy_url(pid),
                "header": json.dumps({"User-Agent": ""}),
            }

        header = json.dumps({"User-Agent": PLAY_UA})
        if not pid:
            return {"parse": 0, "playUrl": "", "url": "", "header": header}
        flag = _s(flag)
        info = self._pinfo.get(flag) or {}
        code = self._codes.get(flag) or flag
        papi = _s(info.get("api"))
        ua = ""
        mh = re.search(r"User-Agent\s*[:=]\s*(.+)", _s(info.get("headers")))
        if mh:
            ua = mh.group(1).strip()

        u = ""
        if papi:
            # 先走本线路自己的解析器(含 RSA 密文解密), 不行再走 secret token
            u = self._plain_parse(papi, pid, ua=ua)
            if not u and info.get("secret"):
                u = self._secret(pid, code, parse_api=papi, ua=ua)
        else:
            try:
                u = self._secret(pid, code)
            except Exception:
                u = ""
        if u:
            return {"parse": 0, "playUrl": "", "url": u, "header": header}

        if self.isVideoFormat(pid):
            return {"parse": 0, "playUrl": "", "url": pid, "header": header}

        if pid.startswith("http") and not self.isVideoFormat(pid):
            for fb in FALLBACK_PARSE_APIS:
                try:
                    u = self._plain_parse(fb, pid, ua=ua)
                except Exception:
                    u = ""
                if u:
                    return {"parse": 0, "playUrl": "", "url": u, "header": header}

        try:
            u = self._alt_line(pid, flag)
        except Exception:
            u = ""
        if u:
            return {"parse": 0, "playUrl": "", "url": u, "header": header}

        if pid.startswith("http"):
            return {"parse": 1, "playUrl": "", "url": pid, "header": header}
        return {"parse": 0, "playUrl": "", "url": "", "header": header}

_spider = None

def _get():
    global _spider
    if _spider is None:
        _spider = Spider()
        try:
            _spider.init()
        except Exception:
            pass
    return _spider

def getName():
    return _get().getName()

def init(extend=""):
    return _get().init(extend)

def homeContent(filter=False):
    return _get().homeContent(filter)

def homeVideoContent():
    return _get().homeVideoContent()

def categoryContent(tid, pg=1, filter=False, extend=None):
    return _get().categoryContent(tid, pg, filter, extend)

def detailContent(ids):
    return _get().detailContent(ids)

def searchContent(key, quick=False, pg=1):
    return _get().searchContent(key, quick, pg)

def playerContent(flag, id, vipFlags=None):
    return _get().playerContent(flag, id, vipFlags)

def isVideoFormat(url):
    return _get().isVideoFormat(url)

def liveContent(url=""):
    return _get().liveContent(url)

def manualVideoCheck():
    return False

def localProxy(param):
    return _get().localProxy(param)


def _selfcheck():
    """命令行自检：逐个频道走 token -> 解密 -> 拉列表，把不能播的台列出来。

    用法： python3 咸鱼.py --check-live [频道名关键字]
    """
    kw = sys.argv[2] if len(sys.argv) > 2 else ""
    sp = _get()
    res = sp.liveContent("")
    total = ok = 0
    bad = []
    for g in res.get("lives") or []:
        for ch in g.get("channels") or []:
            url = (ch.get("urls") or [""])[0]
            pid = url.split("&pid=")[-1] if "&pid=" in url else url
            name = "%s / %s" % (g.get("group"), ch.get("name"))
            if kw and kw not in name and kw not in pid:
                continue
            total += 1
            try:
                media = sp._live_resolve(pid)
                req = urllib.request.Request(media, headers={
                    "User-Agent": "", "Accept-Encoding": "identity"})
                with urllib.request.urlopen(req, timeout=12) as r:
                    head = r.read(512)
                if not head.lstrip().startswith(b"#EXTM3U"):
                    bad.append((name, pid, "拉到的不是播放列表"))
                    continue
                ok += 1
                print("OK   %-14s %-28s %s" % (
                    ch.get("name"), pid, media.split("?")[0]))
            except Exception as e:
                bad.append((name, pid, _s(e)))
                print("FAIL %-14s %-28s %s" % (
                    ch.get("name"), pid, _s(e)[:120]))
    print("\n共 %d 台，可播 %d 台，异常 %d 台" % (total, ok, len(bad)))
    for name, pid, why in bad:
        print("  - %s (%s): %s" % (name, pid, why))
    return bad


if __name__ == "__main__":
    if "--check-live" in sys.argv:
        _selfcheck()
    else:
        print("python3 咸鱼.py --check-live [关键字]   # 自检直播链路")