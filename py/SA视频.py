# -*- coding: utf-8 -*-
"""
SA视频 (safilm69.com) TVBox Python 采集插件

导航、子分类、筛选、线路名称全部实时取自站点 /system/info 与 /movie/filter，
与网站保持一致：
  导航: 主页 / 电影 / 电视剧 / 综艺 / 动漫 / 纪录片 / 短剧 / 音乐（官网其余导航顺序一致，排除个人中心、帮助中心）
  线路: 线路1 / 线路2 / 线路3 (以 play_links[].name 为准，动态增减)

加密链路: HMAC-SHA256(UUIDv4_hex, SECRET) -> AES-256-CBC(gzip(JSON)) -> Base64(IV+CT)
响应: Base64 -> AES-256-CBC 解密 -> gzip 解压 -> JSON
纯标准库实现，零第三方依赖（有 cryptography / pycryptodome 时自动加速）。
"""
import sys, os, re, io, json, gzip, base64, time, uuid, math, struct, hashlib, tempfile
import threading, collections, urllib.request, urllib.error, ssl

sys.path.append('..')
try:
    from base.spider import Spider as _BaseSpider
except Exception:
    class _BaseSpider(object):
        pass

HOST = 'https://safilm69.com'
SECRET = 'x3t8rvtaescfe38s'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
API_BASE = '/api'
APP_VERSION = '1.0.0'
CACHE_TTL = 600

# ---------- 纯 Python AES (FIPS-197) ----------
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
    0x8c,0xa1,0x89,0x0d,0xbf,0xe6,0x42,0x68,0x41,0x99,0x2d,0x0f,0xb0,0x54,0xbb,0x16,
]
_INV_SBOX = [0] * 256
for _i, _v in enumerate(_SBOX):
    _INV_SBOX[_v] = _i
_RCON = [0x01,0x02,0x04,0x08,0x10,0x20,0x40,0x80,0x1b,0x36,0x6c,0xd8,0xab,0x4d]

def _xtime(a):
    return ((a << 1) ^ 0x1b) & 0xff if a & 0x80 else (a << 1) & 0xff

def _mul(a, b):
    r = 0
    while b:
        if b & 1:
            r ^= a
        a = _xtime(a)
        b >>= 1
    return r

def _expand_key(key):
    nk = len(key) // 4
    nr = nk + 6
    w = [list(key[4 * i:4 * i + 4]) for i in range(nk)]
    for i in range(nk, 4 * (nr + 1)):
        tmp = w[i - 1][:]
        if i % nk == 0:
            tmp = [_SBOX[tmp[1]] ^ _RCON[i // nk - 1], _SBOX[tmp[2]], _SBOX[tmp[3]], _SBOX[tmp[0]]]
        elif nk > 6 and i % nk == 4:
            tmp = [_SBOX[x] for x in tmp]
        w.append([w[i - nk][j] ^ tmp[j] for j in range(4)])
    return [b''.join(bytes(w[4 * r + c]) for c in range(4)) for r in range(nr + 1)]

def _aes_encrypt_block(block, rks):
    s = [block[i] ^ rks[0][i] for i in range(16)]
    nr = len(rks) - 1
    for rnd in range(1, nr + 1):
        s = [_SBOX[x] for x in s]
        s = [s[0],s[5],s[10],s[15], s[4],s[9],s[14],s[3], s[8],s[13],s[2],s[7], s[12],s[1],s[6],s[11]]
        if rnd < nr:
            for c in range(0, 16, 4):
                a0,a1,a2,a3 = s[c],s[c+1],s[c+2],s[c+3]
                s[c]   = _xtime(a0) ^ (_xtime(a1) ^ a1) ^ a2 ^ a3
                s[c+1] = a0 ^ _xtime(a1) ^ (_xtime(a2) ^ a2) ^ a3
                s[c+2] = a0 ^ a1 ^ _xtime(a2) ^ (_xtime(a3) ^ a3)
                s[c+3] = (_xtime(a0) ^ a0) ^ a1 ^ a2 ^ _xtime(a3)
        rk = rks[rnd]
        s = [s[i] ^ rk[i] for i in range(16)]
    return bytes(s)

def _aes_decrypt_block(block, rks):
    nr = len(rks) - 1
    s = [block[i] ^ rks[nr][i] for i in range(16)]
    for rnd in range(nr - 1, -1, -1):
        s = [s[0],s[13],s[10],s[7], s[4],s[1],s[14],s[11], s[8],s[5],s[2],s[15], s[12],s[9],s[6],s[3]]
        s = [_INV_SBOX[x] for x in s]
        rk = rks[rnd]
        s = [s[i] ^ rk[i] for i in range(16)]
        if rnd > 0:
            for c in range(0, 16, 4):
                a0,a1,a2,a3 = s[c],s[c+1],s[c+2],s[c+3]
                s[c]   = _mul(a0,14) ^ _mul(a1,11) ^ _mul(a2,13) ^ _mul(a3,9)
                s[c+1] = _mul(a0,9)  ^ _mul(a1,14) ^ _mul(a2,11) ^ _mul(a3,13)
                s[c+2] = _mul(a0,13) ^ _mul(a1,9)  ^ _mul(a2,14) ^ _mul(a3,11)
                s[c+3] = _mul(a0,11) ^ _mul(a1,13) ^ _mul(a2,9)  ^ _mul(a3,14)
    return bytes(s)

try:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    def _cbc_encrypt(key, iv, data):
        c = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
        return c.update(data) + c.finalize()
    def _cbc_decrypt(key, iv, data):
        c = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
        return c.update(data) + c.finalize()
except Exception:
    try:
        from Crypto.Cipher import AES as _PyAES
        def _cbc_encrypt(key, iv, data):
            return _PyAES.new(key, _PyAES.MODE_CBC, iv).encrypt(data)
        def _cbc_decrypt(key, iv, data):
            return _PyAES.new(key, _PyAES.MODE_CBC, iv).decrypt(data)
    except Exception:
        def _cbc_encrypt(key, iv, data):
            rks = _expand_key(key)
            out = bytearray()
            prev = iv
            for i in range(0, len(data), 16):
                blk = bytes(data[i + j] ^ prev[j] for j in range(16))
                cur = _aes_encrypt_block(blk, rks)
                out += cur
                prev = cur
            return bytes(out)
        def _cbc_decrypt(key, iv, data):
            rks = _expand_key(key)
            out = bytearray()
            prev = iv
            for i in range(0, len(data), 16):
                cur = data[i:i + 16]
                plain = _aes_decrypt_block(cur, rks)
                out += bytes(plain[j] ^ prev[j] for j in range(16))
                prev = cur
            return bytes(out)

# ---------- SHA256 (SHA-256 变体: H0=前8素数sqrt小数, K=前64素数cbrt小数) ----------
def _is_prime(n):
    if n < 2:
        return False
    for d in range(2, int(math.isqrt(n)) + 1):
        if n % d == 0:
            return False
    return True

def _frac_u32(v):
    return int((v - int(v)) * 0x100000000) & 0xffffffff

_PRIMES = []
_p = 2
while len(_PRIMES) < 64:
    if _is_prime(_p):
        _PRIMES.append(_p)
    _p += 1
_JUD_H0 = [_frac_u32(math.sqrt(p)) for p in _PRIMES[:8]]
_JUD_K = [_frac_u32(p ** (1.0 / 3.0)) for p in _PRIMES[:64]]

def _rotr(x, n):
    return ((x >> n) | (x << (32 - n))) & 0xffffffff

def _jud902(msg):
    h = list(_JUD_H0)
    bit_len = len(msg) * 8
    buf = bytearray(msg)
    buf.append(0x80)
    while len(buf) % 64 != 56:
        buf.append(0)
    buf += struct.pack('>Q', bit_len)
    w = [0] * 64
    for off in range(0, len(buf), 64):
        for i in range(16):
            w[i] = struct.unpack_from('>I', buf, off + i * 4)[0]
        for i in range(16, 64):
            s0 = _rotr(w[i-15], 7) ^ _rotr(w[i-15], 18) ^ (w[i-15] >> 3)
            s1 = _rotr(w[i-2], 17) ^ _rotr(w[i-2], 19) ^ (w[i-2] >> 10)
            w[i] = (w[i-16] + s0 + w[i-7] + s1) & 0xffffffff
        a,b,c,d,e,f,g,hh = h
        for i in range(64):
            s1 = _rotr(e, 6) ^ _rotr(e, 11) ^ _rotr(e, 25)
            ch = (e & f) ^ ((~e & 0xffffffff) & g)
            t1 = (hh + s1 + ch + _JUD_K[i] + w[i]) & 0xffffffff
            s0 = _rotr(a, 2) ^ _rotr(a, 13) ^ _rotr(a, 22)
            maj = (a & b) ^ (a & c) ^ (b & c)
            t2 = (s0 + maj) & 0xffffffff
            hh,g,f,e,d,c,b,a = g,f,e,(d + t1) & 0xffffffff,c,b,a,(t1 + t2) & 0xffffffff
        for i, v in enumerate([a,b,c,d,e,f,g,hh]):
            h[i] = (h[i] + v) & 0xffffffff
    return b''.join(struct.pack('>I', x) for x in h)

def _hmac_jud902(msg, key):
    if len(key) > 64:
        key = _jud902(key)
    key = key + b'\x00' * (64 - len(key))
    ipad = bytes(x ^ 0x36 for x in key)
    opad = bytes(x ^ 0x5c for x in key)
    return _jud902(opad + _jud902(ipad + msg))

def _clean_html(s):
    return re.sub(r'<[^>]+>', '', str(s or ''))

# ---------- .bnc 封面/海报解密 -> data URI（官网原样解密 + 稳定性优化） ----------
# 站点 img / banner.content 是 AES-ECB(Pkcs7) 加密的 .bnc，密钥取 /system/info 的 img_key。
# 与官网前端 br.decryptBase64 完全一致的解密链路；针对 Chaquopy(Python3.8/32位) 做以下加固：
#   1) 已知 img_key 一次同步，解密时不重复取 key
#   2) Java Cipher 优先（原生 AES，比纯 Python 快约 8 倍），失败回落 cryptography / pycryptodome / 查表 AES
#   3) requests 优先下载，urllib 兜底；同图合并 + 并发限流 + 失败重试
#   4) 内存缓存 200 张 + 24MB 上限 + 磁盘缓存；严格 PKCS7 填充与图片魔数校验
#   5) Android 端用 BitmapFactory 原生重编码为屏幕适配的真彩色 JPEG（q=92），
#      避免 2094x751 原图 PNG 直接内联 6.5MB JSON 撑爆 32 位进程堆导致闪退；非 Android 原图直出
_IMG_KEY = {'key': b'525202f9149e061d'}
_IMG_LOCK = threading.Lock()
_IMG_CACHE = collections.OrderedDict()
_IMG_INFLIGHT = {}
_IMG_CACHE_MAX = 200
_IMG_CACHE_BYTES = 24 * 1024 * 1024
_IMG_CACHE_SIZE = [0]
_IMG_SEM = threading.BoundedSemaphore(6)
_IMG_UA = UA
_IMG_REFERER = HOST + '/'
_IMG_SSL_CTX = ssl.create_default_context()
_IMG_SSL_CTX.check_hostname = False
_IMG_SSL_CTX.verify_mode = ssl.CERT_NONE
_IMG_SESSION = [None]
_IMG_JAVA = [None]
try:
    _IMG_DIR = os.path.join(tempfile.gettempdir(), 'sa_img_cache_v3')
    if not os.path.isdir(_IMG_DIR):
        os.makedirs(_IMG_DIR)
except Exception:
    _IMG_DIR = ''

def _img_disk_path(url):
    if not _IMG_DIR:
        return ''
    return os.path.join(_IMG_DIR, hashlib.md5(url.encode('utf-8')).hexdigest() + '.img')

def _img_mime(data):
    if data[:3] == b'\xff\xd8\xff':
        return 'image/jpeg'
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        return 'image/png'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp'
    if data[:6] in (b'GIF87a', b'GIF89a'):
        return 'image/gif'
    return 'application/octet-stream'

def _img_java():
    """懒加载 Chaquopy 的 Java AES/Bitmap 类，避免模块导入期异常。"""
    if _IMG_JAVA[0] is not None:
        return _IMG_JAVA[0]
    res = {}
    try:
        from java import jclass
        res['Cipher'] = jclass('javax.crypto.Cipher')
        res['KeySpec'] = jclass('javax.crypto.spec.SecretKeySpec')
        res['BitmapFactory'] = jclass('android.graphics.BitmapFactory')
        res['ByteArrayOutputStream'] = jclass('java.io.ByteArrayOutputStream')
        res['CompressFormat'] = jclass('android.graphics.Bitmap$CompressFormat')
        res['jclass'] = True
    except Exception:
        try:
            from javax.crypto import Cipher as _C
            from javax.crypto.spec import SecretKeySpec as _K
            res['Cipher'], res['KeySpec'] = _C, _K
            res['jclass'] = False
        except Exception:
            res = {}
    _IMG_JAVA[0] = res
    return res

def _img_ecb_decrypt(blob, key):
    """AES-ECB + 严格 Pkcs7 校验，等价于 CryptoJS AES.decrypt(b64, Utf8.parse(img_key), ECB)。"""
    if len(blob) < 16 or len(blob) % 16 or len(key) not in (16, 24, 32):
        return b''
    out = None
    jc = _img_java()
    if jc.get('Cipher') is not None:
        try:
            c = jc['Cipher'].getInstance('AES/ECB/NoPadding')
            c.init(jc['Cipher'].DECRYPT_MODE, jc['KeySpec'](key, 'AES'))
            out = bytes(c.doFinal(blob))
        except Exception:
            out = None
    if out is None:
        try:
            import cryptography.hazmat.primitives.ciphers as _cp
            out = _cp.Cipher(_cp.algorithms.AES(key), _cp.modes.ECB()).decryptor().update(blob)
        except Exception:
            try:
                from Crypto.Cipher import AES as _PyAES
                out = _PyAES.new(key, _PyAES.MODE_ECB).decrypt(blob)
            except Exception:
                rks = _expand_key(key)
                out = b''.join(bytes(_aes_decrypt_block(blob[i:i + 16], rks))
                               for i in range(0, len(blob), 16))
    pad = out[-1]
    if not (1 <= pad <= 16 and out[-pad:] == bytes([pad]) * pad):
        return b''
    return out[:-pad]

def _img_view(data):
    """Android 原生解码 PNG 并重编码为 960 宽真彩色 JPEG(q=92)，消除 6.5MB 内联 OOM。"""
    if data[:8] != b'\x89PNG\r\n\x1a\n' or len(data) < 150000:
        return data
    jc = _img_java()
    bf = jc.get('BitmapFactory')
    if bf is None:
        return data
    try:
        opts = bf.Options()
        opts.inJustDecodeBounds = True
        bf.decodeByteArray(data, 0, len(data), opts)
        w, h = opts.outWidth, opts.outHeight
        if w <= 0 or h <= 0:
            return data
        opts.inJustDecodeBounds = False
        if w > 1024:
            opts.inSampleSize = max(1, int(w // 1024))
        bmp = bf.decodeByteArray(data, 0, len(data), opts)
        if bmp is None:
            return data
        out = jc['ByteArrayOutputStream']()
        ok = bmp.compress(jc['CompressFormat'].JPEG, 92, out)
        res = bytes(out.toByteArray()) if ok else b''
        try:
            bmp.recycle()
        except Exception:
            pass
        return res if res[:3] == b'\xff\xd8\xff' and len(res) < len(data) else data
    except Exception:
        return data

def _img_download(url):
    """requests 优先（连接复用更稳），urllib 兜底。"""
    hdr = {'User-Agent': _IMG_UA, 'Referer': _IMG_REFERER,
           'Accept': 'image/avif,image/webp,image/*,*/*;q=0.8'}
    try:
        import requests
        try:
            import urllib3
            urllib3.disable_warnings()
        except Exception:
            pass
        if _IMG_SESSION[0] is None:
            _IMG_SESSION[0] = requests.Session()
        r = _IMG_SESSION[0].get(url, headers=hdr, timeout=4, verify=False)
        if r.status_code == 200 and r.content:
            return r.content
    except Exception:
        pass
    try:
        req = urllib.request.Request(url, headers=hdr)
        with urllib.request.urlopen(req, timeout=4, context=_IMG_SSL_CTX) as resp:
            return resp.read()
    except Exception:
        return b''

def _img_put_cache(url, item):
    with _IMG_LOCK:
        if url in _IMG_CACHE:
            _IMG_CACHE_SIZE[0] -= len(_IMG_CACHE[url][1])
        _IMG_CACHE[url] = item
        _IMG_CACHE.move_to_end(url)
        _IMG_CACHE_SIZE[0] += len(item[1])
        while len(_IMG_CACHE) > _IMG_CACHE_MAX or _IMG_CACHE_SIZE[0] > _IMG_CACHE_BYTES:
            _, old = _IMG_CACHE.popitem(last=False)
            _IMG_CACHE_SIZE[0] -= len(old[1])

def _img_fetch_decrypt(url):
    """缓存 -> 同图合并 -> 限流下载 -> 解密校验 -> 双缓存。"""
    with _IMG_LOCK:
        cached = _IMG_CACHE.get(url)
        if cached:
            _IMG_CACHE.move_to_end(url)
            return cached
        ev = _IMG_INFLIGHT.get(url)
    if ev is not None:
        ev.wait(8)
        with _IMG_LOCK:
            cached = _IMG_CACHE.get(url)
        if cached:
            return cached
        return ('', b'')
    with _IMG_LOCK:
        ev = threading.Event()
        _IMG_INFLIGHT[url] = ev
    try:
        dp = _img_disk_path(url)
        if dp and os.path.isfile(dp):
            try:
                with open(dp, 'rb') as f:
                    mime, data = f.read().split(b'\n', 1)
                if mime.startswith(b'image/') and _img_mime(data).startswith('image/'):
                    item = (mime.decode('ascii'), data)
                    _img_put_cache(url, item)
                    return item
            except Exception:
                pass
        with _IMG_SEM:
            for _ in range(2):
                blob = _img_download(url)
                if not blob:
                    continue
                plain = _img_ecb_decrypt(blob, _IMG_KEY['key']) if '.bnc' in url.lower() else blob
                mime = _img_mime(plain)
                if not mime.startswith('image/'):
                    continue
                plain = _img_view(plain)
                item = (_img_mime(plain), plain)
                _img_put_cache(url, item)
                if dp:
                    try:
                        with open(dp, 'wb') as f:
                            f.write(item[0].encode('ascii') + b'\n' + item[1])
                    except Exception:
                        pass
                return item
        return ('', b'')
    finally:
        with _IMG_LOCK:
            _IMG_INFLIGHT.pop(url, None)
            ev.set()

def _probe_img_port(ports=(8192, 8080, 8888)):
    """可选本地图片代理端口探测（默认 data URI 模式不启用）。"""
    import socket
    for port in ports:
        try:
            s = socket.socket()
            s.settimeout(0.2)
            s.connect(('127.0.0.1', port))
            s.close()
            return port
        except Exception:
            pass
    return 0

class Spider(_BaseSpider):
    def __init__(self):
        self.host = HOST
        self.secret = SECRET
        self.dev = uuid.uuid4().hex
        self.ctx = ssl.create_default_context()
        self.ctx.check_hostname = False
        self.ctx.verify_mode = ssl.CERT_NONE
        self._cache = {}
        self.img_key = _IMG_KEY['key']

    def init(self, extend=''):
        global _IMG_REFERER
        cfg = {}
        if isinstance(extend, dict):
            cfg = extend
        elif extend:
            for part in str(extend).split('&'):
                if '=' in part:
                    k, v = part.split('=', 1)
                    cfg[k.strip()] = v.strip()
        self.host = (cfg.get('host') or cfg.get('HOST') or HOST).rstrip('/')
        self.secret = cfg.get('secret') or SECRET
        self.dev = uuid.uuid4().hex
        self._cache = {}
        self.img_key = (cfg.get('img_key') or '').encode('utf-8') or _IMG_KEY['key']
        _IMG_KEY['key'] = self.img_key
        _IMG_REFERER = self.host + '/'
        try:
            k = str(self._sys().get('img_key') or '')
            if k:
                _IMG_KEY['key'] = k.encode('utf-8')
                self.img_key = _IMG_KEY['key']
        except Exception:
            pass

    def _pic(self, url):
        """已知 img_key 直接解密 .bnc 为 data:image/*;base64,...；普通图片原样返回。"""
        url = str(url or '')
        if not url or '.bnc' not in url.lower():
            return url
        mime, data = _img_fetch_decrypt(url)
        if not data or not mime.startswith('image/'):
            return url
        return 'data:%s;base64,%s' % (mime, base64.b64encode(data).decode('ascii'))

    def _warm_pics(self, urls):
        """同图合并 + 并发限流预取一页图片，避免串行解密与内存峰值过高。"""
        todo = list(dict.fromkeys(u for u in (str(x or '') for x in urls)
                                  if '.bnc' in u.lower()))
        if not todo:
            return
        try:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=6) as ex:
                list(ex.map(_img_fetch_decrypt, todo))
        except Exception:
            for u in todo:
                _img_fetch_decrypt(u)

    def _with_pics(self, vods):
        self._warm_pics([v.get('vod_pic') for v in vods])
        for v in vods:
            v['vod_pic'] = self._pic(v.get('vod_pic'))
        return vods

    def _cached(self, key, fn):
        now = time.time()
        hit = self._cache.get(key)
        if hit and now - hit[0] < CACHE_TTL:
            return hit[1]
        val = fn()
        self._cache[key] = (now, val)
        return val

    def _encrypt(self, obj, rid):
        key = _hmac_jud902(bytes.fromhex(rid), self.secret.encode('utf-8'))
        iv = os.urandom(16)
        body = json.dumps(obj, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
        plain = gzip.compress(body)
        pad = 16 - len(plain) % 16
        plain += bytes([pad]) * pad
        return key, base64.b64encode(iv + _cbc_encrypt(key, iv, plain)).decode('ascii')

    def _decrypt(self, raw, key):
        blob = base64.b64decode(raw.strip())
        iv, ct = blob[:16], blob[16:]
        out = _cbc_decrypt(key, iv, ct)
        out = out[:-out[-1]]
        return json.loads(gzip.decompress(out).decode('utf-8'))

    def _api(self, path, data=None, retry=2):
        for attempt in range(retry + 1):
            try:
                rid = uuid.uuid4().hex
                key, payload = self._encrypt({
                    'data': data or {},
                    'token': '',
                    'deviceId': self.dev,
                }, rid)
                headers = {
                    'Content-Type': 'text/plain',
                    'time': str(int(time.time() * 1000))[:11],
                    'version': APP_VERSION,
                    'deviceType': 'web',
                    'requestId': rid,
                    'language': 'zh-cn',
                    'User-Agent': UA,
                    'Origin': self.host,
                    'Referer': self.host + '/',
                    'Cookie': 'dd=' + self.dev,
                }
                req = urllib.request.Request(self.host + API_BASE + path,
                                             data=payload.encode('ascii'),
                                             headers=headers, method='POST')
                with urllib.request.urlopen(req, timeout=12, context=self.ctx) as resp:
                    raw = resp.read().decode('utf-8')
                return self._decrypt(raw, key)
            except Exception as e:
                if attempt >= retry:
                    return {}
                time.sleep(0.25 * (attempt + 1))
        return {}

    def _sys(self):
        return self._cached('sys', lambda: self._api('/system/info', {
            'channel_code': None, 'share_code': None
        }).get('data') or {})

    def _filter(self):
        return self._cached('filter', lambda: self._api('/movie/filter', {}).get('data') or {})

    def _menus(self):
        """导航按官网顺序与名称下发，仅排除「个人中心」「帮助中心」两项。"""
        out = []
        for m in (self._sys().get('menus') or []):
            code = str(m.get('code') or m.get('id') or '')
            name = str(m.get('name') or '')
            if code in ('mine', 'help') or name in ('个人中心', '帮助中心'):
                continue
            out.append(m)
        return out

    def _build_filters(self):
        """导航子分类 + 站点筛选，全部按站点原样生成。"""
        flt = {}
        for m in self._menus():
            items = m.get('items') or []
            if not items:
                continue
            vals = [{'n': '全部', 'v': ''}]
            for it in items:
                f = it.get('filter') or {}
                tag = str(f.get('tag_id') or '')
                if tag:
                    vals.append({'n': it.get('name') or '', 'v': tag})
            code = str(m.get('code') or m.get('id') or '')
            if code and len(vals) > 1:
                flt[code] = {'title': '分类', 'values': vals}
        spec = self._filter()
        titles = {'area': '地区', 'language': '语言', 'year': '年份',
                  'update_status': '状态', 'order': '排序'}
        for node in spec.values():
            if not isinstance(node, dict):
                continue
            key = str(node.get('field') or '')
            if key in ('', 'cat_id', 'tag_id'):
                continue
            vals = [{'n': i.get('name'), 'v': str(i.get('value') or '')}
                    for i in (node.get('items') or []) if i.get('name')]
            if vals:
                flt[key] = {'title': titles.get(key, key), 'values': vals}
        return flt

    def _vod(self, it):
        if not it or it.get('type') != 'video':
            return None
        name = _clean_html(it.get('name'))
        if not name:
            return None
        return {
            'vod_id': str(it.get('id') or ''),
            'vod_name': name,
            'vod_pic': self._pic(it.get('img')),
            'vod_remarks': str(it.get('duration') or it.get('score') or ''),
            'vod_year': str(it.get('issue_year') or ''),
            'vod_area': str(it.get('area') or ''),
            'vod_actor': str(it.get('actor') or ''),
            'vod_director': str(it.get('director') or ''),
            'vod_content': str(it.get('description') or ''),
            'vod_score': str(it.get('score') or ''),
            'vod_tag': str(it.get('category') or ''),
        }

    def _list(self, items):
        out = []
        seen = set()
        for it in items or []:
            v = self._vod(it)
            if v and v['vod_id'] and v['vod_id'] not in seen:
                seen.add(v['vod_id'])
                out.append(v)
        return self._with_pics(out)

    def homeContent(self, filter=False):
        classes = []
        for m in self._menus():
            code = str(m.get('code') or m.get('id') or '')
            name = m.get('name') or ''
            if code and name:
                classes.append({'type_id': code, 'type_name': name})
        result = {'class': classes, 'list': []}
        if filter:
            flt = self._build_filters()
            result['filter'] = flt
            result['filters'] = flt
        try:
            result['list'] = self.homeVideoContent().get('list') or []
        except Exception:
            pass
        return result

    def _banner_vods(self, data, limit=8):
        """官网首页轮播海报：仅取指向影片详情的 banner，自动跳过广告位。"""
        out = []
        for b in (data.get('banners') or []):
            if not isinstance(b, dict):
                continue
            link = str(b.get('link') or '')
            m = re.search(r'/movie/detail/[^\s]*-([0-9a-fA-F]{16})\s*$', link)
            pic = str(b.get('content') or '')
            if not (m and pic):
                continue
            name = _clean_html(b.get('name'))
            if not name:
                continue
            out.append({
                'vod_id': m.group(1),
                'vod_name': name,
                'vod_pic': pic,
                'vod_remarks': str(b.get('label_text') or ''),
                'vod_content': str(b.get('description') or ''),
            })
            if len(out) >= limit:
                break
        return out

    def homeVideoContent(self):
        d = self._api('/movie/home', {}).get('data') or {}
        items = []
        for block in (d.get('home_recommends') or []) + (d.get('middle_home_recommends') or []):
            items += (block.get('items') or [])
        for b in (d.get('banners') or []):
            if isinstance(b, dict) and b.get('type') == 'video':
                items.append(b)
        result, seen = [], set()
        for v in self._banner_vods(d, 8) + self._list(items):
            if v['vod_id'] and v['vod_id'] not in seen:
                seen.add(v['vod_id'])
                result.append(v)
        return {'list': self._with_pics(result[:40])}

    def categoryContent(self, tid, pg=1, filter=False, extend=None):
        tid = str(tid or 'home')
        pg = int(pg or 1)
        ext = extend if isinstance(extend, dict) else {}
        params = {
            'page': pg,
            'page_size': 24,
            'order_direction': 'desc',
        }
        if tid.startswith('cat_id_'):
            params['cat_id'] = tid.split('_', 2)[2]
        elif tid.isdigit():
            params['cat_id'] = tid
        for k, v in ext.items():
            if v not in (None, '') and k not in ('page', 'pagecount'):
                params[k] = v
        if tid in ('home', 'mine', 'help'):
            if tid == 'home':
                return {'list': self.homeVideoContent().get('list') or [],
                        'page': pg, 'pagecount': 1, 'limit': 24, 'total': 0}
            return {'list': [], 'page': pg, 'pagecount': 1, 'limit': 24, 'total': 0}
        d = self._api('/search/movie', params).get('data') or {}
        return {
            'list': self._list(d.get('data') or []),
            'page': pg,
            'pagecount': int(d.get('last_page') or 1),
            'limit': int(d.get('page_size') or 24),
            'total': int(d.get('total') or 0),
        }

    def searchContent(self, key, quick=False, pg='1'):
        params = {
            'keywords': str(key or ''),
            'page': int(pg or 1),
            'page_size': 24,
            'order_direction': 'desc',
        }
        d = self._api('/search/movie', params).get('data') or {}
        return {'list': self._list(d.get('data') or [])}

    def detailContent(self, ids):
        vid = str(ids[0] if isinstance(ids, (list, tuple)) else ids or '')
        vid = vid.split('|')[0] if '|' in vid else vid
        resp = self._api('/movie/detail', {'id': vid})
        d = (resp.get('data') or {}).get('data') or resp.get('data') or {}
        if not isinstance(d, dict) or not d.get('id'):
            return {'list': []}
        links = d.get('play_links') or []
        groups = d.get('links') or []
        eps = []
        for g in groups:
            for e in (g.get('items') or []):
                lid = str(e.get('id') or '')
                nm = str(e.get('name') or '第1集')
                if lid and lid not in [x[1] for x in eps]:
                    eps.append((nm, lid))
        if not eps and links:
            eps = [('正片', str(links[0].get('lid') or ''))]
        if not links:
            links = [{'code': 'line1', 'name': '线路1'}]
        from_names = []
        play_urls = []
        for ln in links:
            nm = str(ln.get('name') or '线路1')
            code = str(ln.get('code') or 'line1')
            from_names.append(nm)
            play_urls.append('#'.join('%s$%s|%s|%s' % (ep_name, vid, lid, code)
                                      for ep_name, lid in eps))
        vod = {
            'vod_id': str(d.get('id') or vid),
            'vod_name': _clean_html(d.get('name')),
            'vod_pic': self._pic(d.get('img')),
            'vod_year': str(d.get('issue_year') or ''),
            'vod_area': str((d.get('tags') or [{}])[0].get('name') or ''),
            'vod_remarks': str(d.get('links_tips') or d.get('duration') or ''),
            'vod_actor': str(d.get('actors') or ''),
            'vod_director': str(d.get('director') or ''),
            'vod_content': str(d.get('description') or ''),
            'vod_play_from': '$$$'.join(from_names),
            'vod_play_url': '$$$'.join(play_urls),
        }
        return {'list': self._with_pics([vod])}

    def playerContent(self, flag, id, vipFlags=None):
        raw = str(id or '')
        parts = raw.split('|')
        if len(parts) >= 3:
            vid, lid, code = parts[0], parts[1], parts[2]
        elif len(parts) == 2:
            vid, lid, code = parts[0], parts[1], flag or 'line1'
        else:
            return {'parse': 0, 'url': '', 'header': {}}
        resp = self._api('/movie/detail', {'id': vid, 'lid': lid})
        d = (resp.get('data') or {}).get('data') or resp.get('data') or {}
        links = (d.get('play_links') or []) if isinstance(d, dict) else []
        hit = None
        for ln in links:
            if str(ln.get('code')) == code or str(ln.get('name')) == code:
                hit = ln
                break
        if hit is None and links:
            hit = links[0]
        url = str((hit or {}).get('m3u8_url') or '')
        if url.startswith('/'):
            url = self.host + url
        elif url and not url.startswith('http'):
            url = self.host + '/' + url
        return {
            'parse': 0,
            'url': url,
            'header': {'User-Agent': UA, 'Referer': self.host + '/', 'Origin': self.host},
        }

    def localProxy(self, param):
        return None

    def isVideoFormat(self, url):
        return '.m3u8' in str(url or '') or '.mp4' in str(url or '')

    def manualVideoCheck(self):
        return False

    def destroy(self):
        pass
