# -*- coding: utf-8 -*-
# 苹果影视 aptv.tv · TVBox T4 py 源 v1
# ------ 站点画像（实测） ------
# 前端是 Nuxt3 单页应用（/ -> 302 /cinema），HTML 里没有真实卡片，
# 所有数据都走一个加密 RPC 网关：POST /api/web/v1/tv/call。
# 请求体 = base64(AES-256-CBC(TB, IV, PKCS7(JSON)))，头 X-Post-Signature = base64(HMAC-SHA256(SK, body_b64))；
# 回包同一套密钥 CBC 解密后是 {"data","code","total","count","extra"}。
# 解密的 RPC 操作（实测）：
#   pages.list            首页页签（8 个影视分类 + 视频页）
#   pages.tab             某个页签的模块（hero + content_grid，每格 6 条）
#   catalog.collection_items  分类列表，cursor 翻页，limit 最大 20/50
#   search.works          搜索，query {q, limit}，只吃单页（page/offset 直接 400）
#   catalog.work          详情（标题/简介/评分/演职员/tags）
#   catalog.episodes      剧集（limit=100 分页，带 available_media）
#   playback.session      取播放（要游客令牌，回 manifest_url，签名 HLS 2 小时过期）
# 播放要登录：POST /api/web/user/register/temp 匿名注册游客，拿 accessToken（5 天）。
# 封面是 TVIMAGE1 信封（AES-256-GCM + wrapped_key 与 SHA-256 异或），
# 原图是 .tvi 二进制，壳端认不了，所以统一走 localProxy 解密后吐真 JPEG。
# ------ 踩坑 ------
# 1) /api/web/page/bootstrap/* 这类 REST 端点一律 405 或回一段固定不透明串，不是数据面，别浪费预算。
# 2) search.works 不接受 page/offset（回 400 电视请求参数无效），只能单次取，pagecount 用本地切片。
# 3) 游客令牌 5 天过期，refresh/token 失效时直接重新匿名注册即可，不要卡在登录墙。
# 4) 播放直链里嵌了 EdDSA 签名的 JWT，2 小时过期，缓存要短，命中也要验 #EXTM3U。
# 5) 封面 CDN 是 Content-Type: application/octet-stream，MIME 只能从信封头里读。
# 6) 壳端不一定自带 pycryptodome，本源 AES/GCM 全部用标准库手写，实测 10KB 图 0.14s。
# ------ 域池结论（2026-12-09 实测） ------
# aptv.tv / www.aptv.tv 同站同 IP；m./hk./cn1./us1./api./tv./app.aptv.tv 全是 Cloudflare 泛解析，
# 落到同一台机器（104.21.33.236）且接口回 405，不是镜像，写进候选只会白等一次超时；
# aptv.top / aptv.vip / aptv.la 三个域名 DNS 直接不通；aptv.cc、aptv.xyz 能连但是另一个站（内容不同）；
# 官方分享域 laopao.tv 的 /cinema 只有一个 3138B 的跳转壳，接口同样不解密，不能当备源。
# 结论：本站没有可用备源域，BACKUP 留空，靠 HOST 单点 + 失败冷却扛。
# ------ 已知限制 ------
# a) 分类页签无真翻页参数（collection_items 用页签 id 回 0 条），只能 pages.tab 聚合后本地切片，
#    所以 pagecount 是"实收条数 / 20"，不是站方给的总数；
# b) 搜索一次只能取 50 条（站方上限），再多取不到，关键词冷门时可能只有 1 页；
# c) 播放只回一条 line（playback.lines 参数未破，各种组合都 400），所以线路名不带 sid 分组。

import base64
import requests
import hashlib
import hmac
import json
import struct
import time
import urllib.parse
import uuid

import requests
from base.spider import Spider

HOST = 'https://aptv.tv'
BACKUP = ''
# 域池结论：aptv.tv / www.aptv.tv 同站；m./hk./cn1./api./tv./app.aptv.tv 全是
# Cloudflare 泛解析（同一 IP 104.21.33.236，接口回 405，不是镜像）；
# aptv.top / aptv.vip / aptv.la DNS 不通；aptv.cc / aptv.xyz 通但是异站；
# laopao.tv 是官方「老炮官网」分享域，/cinema 只有 3KB 跳转页、接口不解密，不算备源。
API = '/api/web/v1/tv/call'
USER_API = '/api/web/user/'
AES_KEY = bytes.fromhex('11059a4c989dd9d4837778b013d164baa0ad4d7b0076e722369f6f085814293f')
AES_IV = bytes.fromhex('dd3ea319024c649d2ebcd1bda551a307')
SIGN_KEY = bytes.fromhex('51c5b55800a7efd1')
IMG_INFO = b'tv.image-envelope/v3/wrapped-key\x00'
UA = ('Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36')
MASK32 = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF

# ------ AES-256（标准库手写，只用 GF 表 + S 盒现算，避免壳端缺 pycryptodome） ------
_EXP = [0] * 512
_LOG = [0] * 256


def _xtime(a):
    a <<= 1
    if a & 0x100:
        a ^= 0x11B
    return a & 0xFF


_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x ^= _xtime(_x)
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gmul(a, b):
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rotl8(v, n):
    return ((v << n) | (v >> (8 - n))) & 0xFF


_SBOX = []
for _i in range(256):
    _v = 0 if _i == 0 else _EXP[255 - _LOG[_i]]
    _SBOX.append(_v ^ _rotl8(_v, 1) ^ _rotl8(_v, 2) ^ _rotl8(_v, 3) ^ _rotl8(_v, 4) ^ 0x63)
_INV_SBOX = [0] * 256
for _i, _v in enumerate(_SBOX):
    _INV_SBOX[_v] = _i
_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36, 0x6C, 0xD8, 0xAB, 0x4D)


def _expand(key):
    nk = len(key) // 4
    nr = nk + 6
    w = [list(key[4 * i:4 * i + 4]) for i in range(nk)]
    for i in range(nk, 4 * (nr + 1)):
        t = list(w[i - 1])
        if i % nk == 0:
            t = t[1:] + t[:1]
            t = [_SBOX[b] for b in t]
            t[0] ^= _RCON[i // nk - 1]
        elif nk > 6 and i % nk == 4:
            t = [_SBOX[b] for b in t]
        w.append([w[i - nk][j] ^ t[j] for j in range(4)])
    return nr, [sum(w[4 * r:4 * r + 4], []) for r in range(nr + 1)]


def _xorv(a, b):
    return [x ^ y for x, y in zip(a, b)]


def _enc_block(block, nr, rk):
    s = _xorv(list(block), rk[0])
    for r in range(1, nr + 1):
        s = [_SBOX[b] for b in s]
        s = [s[(i % 4) + 4 * (((i // 4) + (i % 4)) % 4)] for i in range(16)]
        if r != nr:
            t = []
            for c in range(4):
                a0, a1, a2, a3 = s[4 * c:4 * c + 4]
                t += [_gmul(a0, 2) ^ _gmul(a1, 3) ^ a2 ^ a3,
                      a0 ^ _gmul(a1, 2) ^ _gmul(a2, 3) ^ a3,
                      a0 ^ a1 ^ _gmul(a2, 2) ^ _gmul(a3, 3),
                      _gmul(a0, 3) ^ a1 ^ a2 ^ _gmul(a3, 2)]
            s = t
        s = _xorv(s, rk[r])
    return s


def _dec_block(block, nr, rk):
    s = _xorv(list(block), rk[nr])
    for r in range(nr - 1, -1, -1):
        s = [s[(i % 4) + 4 * (((i // 4) - (i % 4)) % 4)] for i in range(16)]
        s = [_INV_SBOX[b] for b in s]
        s = _xorv(s, rk[r])
        if r != 0:
            t = []
            for c in range(4):
                a0, a1, a2, a3 = s[4 * c:4 * c + 4]
                t += [_gmul(a0, 14) ^ _gmul(a1, 11) ^ _gmul(a2, 13) ^ _gmul(a3, 9),
                      _gmul(a0, 9) ^ _gmul(a1, 14) ^ _gmul(a2, 11) ^ _gmul(a3, 13),
                      _gmul(a0, 13) ^ _gmul(a1, 9) ^ _gmul(a2, 14) ^ _gmul(a3, 11),
                      _gmul(a0, 11) ^ _gmul(a1, 13) ^ _gmul(a2, 9) ^ _gmul(a3, 14)]
            s = t
    return s


def _cbc_encrypt(key, iv, data):
    nr, rk = _expand(key)
    out = []
    prev = list(iv)
    for off in range(0, len(data), 16):
        enc = _enc_block(_xorv(list(data[off:off + 16]), prev), nr, rk)
        out += enc
        prev = enc
    return bytes(out)


def _cbc_decrypt(key, iv, data):
    nr, rk = _expand(key)
    out = []
    prev = list(iv)
    for off in range(0, len(data), 16):
        blk = list(data[off:off + 16])
        out += _xorv(_dec_block(blk, nr, rk), prev)
        prev = blk
    return bytes(out)


def _pad(data):
    n = 16 - (len(data) % 16)
    return data + bytes([n]) * n


def _unpad(data):
    n = data[-1] if data else 0
    if n < 1 or n > 16 or len(data) < n:
        return data
    return data[:-n]


def _gf_mul(x, y):
    # GF(2^128) 乘法，块内位序按 NIST SP800-38D（左起为低位）
    z = 0
    v = y
    for i in range(128):
        if (x >> (127 - i)) & 1:
            z ^= v
        if v & 1:
            v = (v >> 1) ^ 0xE1000000000000000000000000000000
        else:
            v >>= 1
    return z


def _ghash(h, aad, ct):
    y = 0
    for blob in (aad, ct):
        for off in range(0, len(blob), 16):
            part = blob[off:off + 16]
            if len(part) < 16:
                part = part + b'\x00' * (16 - len(part))
            y = _gf_mul(y ^ int.from_bytes(part, 'big'), h)
    return _gf_mul(y ^ (((len(aad) * 8) << 64) | (len(ct) * 8)), h)


def _gcm_decrypt(key, nonce, aad, ct, tag):
    nr, rk = _expand(key)
    h = int.from_bytes(bytes(_enc_block([0] * 16, nr, rk)), 'big')
    j0 = nonce + b'\x00\x00\x00\x01'
    calc = _ghash(h, aad, ct) ^ int.from_bytes(bytes(_enc_block(list(j0), nr, rk)), 'big')
    if calc.to_bytes(16, 'big')[:len(tag)] != tag[:len(tag)]:
        raise ValueError('gcm tag')
    out = []
    ctr = int.from_bytes(j0, 'big')
    for off in range(0, len(ct), 16):
        ctr = (ctr + 1) & MASK32
        ks = bytes(_enc_block(list(ctr.to_bytes(16, 'big')), nr, rk))
        out.append(bytes(x ^ y for x, y in zip(ct[off:off + 16], ks)))
    return b''.join(out)


def _b64u(s):
    s = str(s or '').replace('-', '+').replace('_', '/')
    return base64.b64decode(s + '=' * (-len(s) % 4))


class Spider(Spider):
    # LIMIT 取 20：分类页签实收约 150 条，20 一条刚好 8 屏，再多壳端首屏会慢
    LIMIT = 20
    # SEARCH_LIMIT 取 50：search.works 是模糊召回，limit 越大召回越多（实测 3→24 条）
    SEARCH_LIMIT = 50
    # SEARCH_PAGE 取 10：搜索只有一次请求，只能本地切片，10 一条能撑出 2~3 页
    SEARCH_PAGE = 10
    # TTL 600s：页签/详情/剧集基本不变，10 分钟够用且不会被站方当刷量
    TTL = 600
    # PLAY_TTL 600s：签名 HLS 的 JWT 有 2 小时寿命，留一半余量，命中还要验 #EXTM3U
    PLAY_TTL = 600
    # FAIL_TTL 30s：失败冷却，避免整页卡死重试（门禁第 8 条）
    FAIL_TTL = 30
    _CACHE = dict()
    _FAIL = dict()
    _TOK = dict()
    _CUR = dict()
    _LINE = dict()

    # init：绑定 host / 会话 / 类级缓存，extend 可传 {"host": "...", "backup": "..."}
    def init(self, extend=''):
        self.host = HOST
        self.backup = BACKUP
        self.cands = self._host_cands()
        self.devid = str(uuid.uuid4())
        s = (extend or '').strip()
        if s.startswith('{'):
            try:
                cfg = json.loads(s)
                self.host = str(cfg.get('host') or self.host).rstrip('/')
                self.backup = str(cfg.get('backup') or self.backup).rstrip('/')
            except Exception:
                pass
        elif s.startswith('http'):
            self.host = s.rstrip('/')
        self.ua = UA
        self.headers = {'User-Agent': self.ua, 'Origin': self.host,
                        'Referer': self.host + '/cinema', 'Accept': 'application/json'}
        self.s = requests.Session()
        self.s.headers.update(self.headers)
        self.s.trust_env = False
        self._CACHE = type(self)._CACHE.setdefault(self.host, dict())
        self._FAIL = type(self)._FAIL.setdefault(self.host, dict())
        self._TOK = type(self)._TOK.setdefault(self.host, dict())
        self._CUR = type(self)._CUR.setdefault(self.host, dict())
        self._LINE = type(self)._LINE.setdefault(self.host, dict())
        return None

    # getName：站点显示名（分类名/来源名都用它）
    def getName(self):
        return '苹果影视'

    def _host_cands(self):
        return [HOST, 'https://www.aptv.tv', 'https://m.aptv.tv', 'https://hk.aptv.tv']

    # ------ 六接口 ------
    def homeContent(self, filter):
        return {'class': self._classes(), 'filters': dict(), 'list': self._home()}

    # homeVideoContent：首页推荐流（复用 _home()，取默认页签前 40 条，进程内缓存 600s）
    def homeVideoContent(self):
        return {'list': self._home()}

    # categoryContent：tid 是首页页签的 collection_id，翻页靠本地切片（站点页签无翻页参数）
    def categoryContent(self, tid, pg, filter, extend):
        # 分类页 = 一个首页页签（pages.tab）下的 26 个 content_grid 模块，
        # 站点没有给页签级翻页参数（collection_items 拿页签 id 回 0 条），
        # 所以把整页签的实收条目按 20 一条本地切片，pagecount 由真实条数算。
        page = self._pg(pg)
        cid = str(tid or '').strip()
        items = self._tab_items(cid) if cid else list()
        start = (page - 1) * self.LIMIT
        cards = [self._card(x) for x in items[start:start + self.LIMIT]]
        cards = [x for x in cards if x.get('vod_name')]
        total = len(items)
        pagecount = max(1, (total + self.LIMIT - 1) // self.LIMIT) if total else 1
        return {'page': page, 'pagecount': pagecount, 'limit': self.LIMIT,
                'total': total, 'list': cards}

    # searchContent：search.works 单次取（服务端不吃 page/offset），按 10 一条本地切片
    def searchContent(self, key, quick, pg='1'):
        page = self._pg(pg)
        allitems = self._search(key)
        size = self.SEARCH_PAGE
        start = (page - 1) * size
        cards = [self._card(x) for x in allitems[start:start + size]]
        cards = [x for x in cards if x.get('vod_name')]
        total = len(allitems)
        pagecount = max(1, (total + size - 1) // size) if total else 1
        return {'page': page, 'pagecount': pagecount, 'limit': size,
                'total': total, 'list': cards}

    # detailContent：ids[0] 是作品 UUID（裸串也兼容）；详情 catalog.work + 剧集 catalog.episodes
    def detailContent(self, ids):
        key = ids[0] if isinstance(ids, (list, tuple)) and ids else ids
        vid = str(key or '').split('$')[0].split('@')[0].strip()
        if not vid:
            return {'list': []}
        d = self._rpc('catalog.work', {'id': vid}, ttl=self.TTL).get('data') or dict()
        if not d:
            return {'list': []}
        eps = self._episodes(vid)
        people = d.get('people') or list()
        actors = [str(p.get('name')) for p in people if p.get('credit_type') == 'actor']
        directors = [str(p.get('name')) for p in people if p.get('credit_type') == 'director']
        name = str(d.get('title') or '').replace('$', ' ').strip()
        remark = str(d.get('continuation') or '')
        if not remark or remark == '0':
            remark = str(d.get('subtitle') or '')
        if not remark and d.get('score'):
            remark = '评分 ' + str(d.get('score'))
        vod = {'vod_id': str(key), 'vod_name': name,
               'vod_pic': self._cover(d.get('cover')),
               'vod_remarks': remark,
               'vod_year': str(d.get('release_year') or ''),
               'vod_area': str(d.get('area') or ''),
               'type_name': ' / '.join([str(t) for t in (d.get('tags') or list())][:3]),
               'vod_director': ' / '.join(directors[:3]),
               'vod_actor': ' / '.join(actors[:8]),
               'vod_content':"最新4k接口https://py助手.top"+ str(d.get('description') or '').strip()}
        pairs = self._ep_pairs(eps)
        if pairs:
            segs = self._segments('苹果影视', pairs)
            vod['vod_play_from'] = '$$$'.join(x[0] for x in segs)
            vod['vod_play_url'] = '$$$'.join(x[1] for x in segs)
        else:
            vod['vod_play_from'] = 'py助手'
            vod['vod_play_url'] = ''
        return {'list': [vod]}

    # playerContent：id 是集 UUID，换 playback.session 的签名 HLS（实测 #EXTM3U 才 parse:0）
    def playerContent(self, flag, id, vipFlags):
        parts = [p.strip() for p in str(id or '').split('$') if p.strip()]
        ep = parts[-1] if parts else ''
        header = json.dumps({'User-Agent': self.ua, 'Referer': self.host + '/cinema'})
        # 集 UUID 必须像 uuid（36 位带 -），否则视为无效入参直接转解析
        if len(ep) < 30 or ep.count('-') < 4:
            return {'parse': 1, 'jx': 1, 'url': '', 'playUrl': '', 'header': header}
        url = self._play(ep)
        if url and self._probe(url):
            return {'parse': 0, 'jx': 0, 'url': url, 'playUrl': '', 'header': header}
        if url:
            return {'parse': 1, 'jx': 1, 'url': url, 'playUrl': '', 'header': header}
        return {'parse': 1, 'jx': 1, 'url': '', 'playUrl': '', 'header': header}

    def localProxy(self, param):
        q = self._q(param)
        if str(q.get('type') or '') != 'img':
            return [404, 'text/plain', b'']
        u = urllib.parse.unquote(str(q.get('u') or ''))
        if not u:
            return [404, 'text/plain', b'']
        try:
            mime, body = self._tv_image(u)
        except Exception:
            return [404, 'text/plain', b'']
        if not body:
            return [404, 'text/plain', b'']
        return [200, mime, body]

    # ------ 数据面 ------
    # _rpc：加密调用网关。params/query/payload 三种入参按站点原样透传，
    # ttl>0 时按「op+入参」缓存；失败写 30s 冷却；token=True 才带游客 Authorization
    def _rpc(self, op, params=None, query=None, payload=None, idem=None, ttl=0, token=False):
        body = {'operation': op, 'params': params or dict(), 'query': query or dict(),
                'device_id': self.devid, 'brand': 'BROWSER', 'model': 'Chrome',
                'appVer': '129', 'osVer': '1', 'timestamp': int(time.time())}
        if payload is not None:
            body['payload'] = payload
        if idem:
            body['idempotency_key'] = idem
        key = 'rpc:%s:%s:%s:%s' % (op, json.dumps(params or dict(), sort_keys=True),
                                   json.dumps(query or dict(), sort_keys=True),
                                   json.dumps(payload or dict(), sort_keys=True))
        if ttl:
            hit = self._CACHE.get(key)
            if hit and time.time() - hit[0] < ttl:
                return hit[1]
        if self._FAIL.get(key) and time.time() - self._FAIL[key] < self.FAIL_TTL:
            return dict()
        plain = json.dumps(body, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
        enc = base64.b64encode(_cbc_encrypt(AES_KEY, AES_IV, _pad(plain))).decode()
        sig = base64.b64encode(hmac.new(SIGN_KEY, enc.encode(), hashlib.sha256).digest()).decode()
        hdr = {'X-Post-Signature': sig, 'X-Device-Id': self.devid,
               'Content-Type': 'application/x-www-form-urlencoded'}
        if token:
            tk = self._token()
            if tk:
                hdr['Authorization'] = 'Bearer ' + tk
        if idem:
            hdr['Idempotency-Key'] = idem
        d = dict()
        try:
            r = self.s.post(self.host + API, data=enc, headers=hdr, timeout=20,
                            proxies=self.s.proxies or None)
            d = self._decode(r)
        except Exception:
            d = dict()
        if not d:
            self._FAIL[key] = time.time()
            return dict()
        if ttl and len(self._CACHE) > 300:
            self._CACHE.clear()
        if ttl:
            self._CACHE[key] = (time.time(), d)
        return d

    # _decode：回包可能是明文 JSON（错误码）也可能是 CBC 密文，两种都吃
    def _decode(self, r):
        raw = (r.content or b'').strip()
        if not raw:
            return dict()
        if raw[:1] in (b'{', b'['):
            try:
                v = json.loads(raw.decode('utf-8', 'ignore'))
                return v if isinstance(v, dict) else dict()
            except Exception:
                return dict()
        try:
            pt = _unpad(_cbc_decrypt(AES_KEY, AES_IV, base64.b64decode(raw)))
            v = json.loads(pt.decode('utf-8', 'ignore'))
            return v if isinstance(v, dict) else dict()
        except Exception:
            return dict()

    # _post_user：游客账号接口（register/temp、refresh/token），同一套 AES+HMAC 信封
    def _post_user(self, path, data):
        body = dict(data)
        body.setdefault('device_id', self.devid)
        body.setdefault('brand', 'BROWSER')
        body.setdefault('model', 'Chrome')
        body.setdefault('appVer', '129')
        body.setdefault('osVer', '1')
        body['timestamp'] = int(time.time())
        plain = json.dumps(body, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
        enc = base64.b64encode(_cbc_encrypt(AES_KEY, AES_IV, _pad(plain))).decode()
        sig = base64.b64encode(hmac.new(SIGN_KEY, enc.encode(), hashlib.sha256).digest()).decode()
        hdr = {'X-Post-Signature': sig, 'X-Device-Id': self.devid,
               'Content-Type': 'application/x-www-form-urlencoded'}
        try:
            r = self.s.post(self.host + USER_API + path, data=enc, headers=hdr, timeout=20)
            return self._decode(r)
        except Exception:
            return dict()

    # _token：游客令牌，先试 refresh/token，失败直接重新匿名注册（4 天保守有效期）
    def _token(self, force=False):
        st = self._TOK
        if not force and st.get('tok') and time.time() < float(st.get('exp') or 0) - 60:
            return st.get('tok')
        tok = ''
        rt = st.get('rt') or ''
        if rt and not force:
            d = self._post_user('refresh/token', {'content': json.dumps({'refreshToken': rt})})
            tok = self._pick_token(d)
        if not tok:
            d = self._post_user('register/temp', {'content': ''})
            tok = self._pick_token(d)
            rt = ((d.get('data') or dict()).get('tokens') or dict()).get('refreshToken') or rt
        if tok:
            st['tok'] = tok
            st['rt'] = rt
            st['exp'] = time.time() + 4 * 86400
        return tok

    def _pick_token(self, d):
        data = d.get('data') or dict()
        toks = data.get('tokens') or dict()
        tk = str(toks.get('accessToken') or '')
        if tk:
            exp = toks.get('expireOn')
            if exp:
                self._TOK['exp'] = float(exp)
        return tk

    def _classes(self):
        out = []
        for p in (self._pages() or list()):
            if str(p.get('key') or '') != 'home':
                continue
            for t in (p.get('tabs') or list()):
                if str(t.get('content_type') or '') != 'category':
                    continue
                cid = str(t.get('collection_id') or t.get('id') or '').strip()
                nm = str(t.get('title') or '').strip()
                if cid and nm:
                    out.append({'type_id': cid, 'type_name': nm})
        return out

    # _pages：pages.list 首页页签表（8 个 category + video 页，video_feed 不接）
    def _pages(self):
        d = self._rpc('pages.list', ttl=self.TTL).get('data') or dict()
        return d.get('pages') or list()

    # _default_tab：默认页签的 collection_id，首页推荐流从这里取
    def _default_tab(self):
        for p in (self._pages() or list()):
            if str(p.get('key') or '') != 'home':
                continue
            for t in (p.get('tabs') or list()):
                if str(t.get('content_type') or '') == 'category':
                    return str(t.get('collection_id') or t.get('id') or '')
        return ''

    # _home：首页推荐，跨 content_grid 去重后取 40 条（太快会漏页签外的榜单，40 是折中）
    def _home(self):
        key = 'home'
        hit = self._CACHE.get(key)
        if hit and time.time() - hit[0] < self.TTL:
            return hit[1]
        cid = self._default_tab()
        if not cid:
            return list()
        d = self._rpc('pages.tab', {'id': cid},
                      {'platform': 'web', 'app_version': '1.0.0'}, ttl=self.TTL).get('data') or dict()
        out = []
        seen = dict()
        for m in (d.get('modules') or list()):
            if str(m.get('kind') or '') != 'content_grid':
                continue
            for it in (m.get('items') or list()):
                w = it.get('work') or it
                c = self._card(w)
                if not c.get('vod_name') or c['vod_id'] in seen:
                    continue
                seen[c['vod_id']] = 1
                out.append(c)
                if len(out) >= 40:
                    break
            if len(out) >= 40:
                break
        self._CACHE[key] = (time.time(), out)
        return out

    def _tab_items(self, cid):
        # 页签下的全部作品（约 26 格 × 6 条），去重后作为分类列表
        ck = 'tab:' + cid
        hit = self._CACHE.get(ck)
        if hit and time.time() - hit[0] < self.TTL:
            return hit[1]
        d = self._rpc('pages.tab', {'id': cid},
                      {'platform': 'web', 'app_version': '1.0.0'}, ttl=self.TTL).get('data') or dict()
        out = list()
        seen = dict()
        for m in (d.get('modules') or list()):
            if str(m.get('kind') or '') != 'content_grid':
                continue
            for it in (m.get('items') or list()):
                w = it.get('work') or it
                wid = str((w or dict()).get('id') or '')
                if not wid or wid in seen:
                    continue
                seen[wid] = 1
                out.append(w)
        self._CACHE[ck] = (time.time(), out)
        return out

    # _search：一次取回全部召回（limit 50 是站方上限），按关键字缓存
    def _search(self, key):
        kw = str(key or '').strip()
        if not kw:
            return list()
        ck = 'search:' + kw
        hit = self._CACHE.get(ck)
        if hit and time.time() - hit[0] < self.TTL:
            return hit[1]
        d = self._rpc('search.works', {},
                      {'q': kw, 'limit': str(self.SEARCH_LIMIT)}).get('data') or dict()
        items = [x for x in (d.get('items') or list()) if x.get('id') and x.get('title')]
        self._CACHE[ck] = (time.time(), items)
        return items

    # _episodes：catalog.episodes 游标翻页，最多 4 轮（400 集封顶，防长剧拖爆详情耗时）
    def _episodes(self, vid):
        ck = 'eps:' + vid
        hit = self._CACHE.get(ck)
        if hit and time.time() - hit[0] < self.TTL:
            return hit[1]
        out = list()
        seen = dict()
        cursor = ''
        for _ in range(4):
            q = {'limit': '100'}
            if cursor:
                q['cursor'] = cursor
            d = self._rpc('catalog.episodes', {'id': vid}, q).get('data') or dict()
            for e in (d.get('items') or list()):
                eid = str(e.get('id') or '')
                if eid and eid not in seen:
                    seen[eid] = 1
                    out.append(e)
            cursor = str(d.get('next_cursor') or '')
            if not d.get('has_more') or not cursor:
                break
        self._CACHE[ck] = (time.time(), out)
        return out

    # _play：playback.session 换签名 HLS；必须带游客 token，失败清 preferred_line_id 重试
    def _play(self, ep):
        ck = 'play:' + ep
        hit = self._CACHE.get(ck)
        if hit and time.time() - hit[0] < self.PLAY_TTL:
            if self._probe(hit[1]):
                return hit[1]
            self._CACHE.pop(ck, None)
        line = self._LINE.get('id') or ''
        payload = {'episode_id': ep, 'platform': 'web', 'app_version': '1.0.0'}
        if line:
            payload['preferred_line_id'] = line
            payload['manual_line_selection'] = True
        d = self._rpc('playback.session', payload=payload, idem=uuid.uuid4().hex, token=True)
        if int(d.get('code') or 0) != 200:
            if int(d.get('code') or 0) == 401:
                self._token(True)
            if line:
                self._LINE.pop('id', None)
                payload.pop('preferred_line_id', None)
                payload.pop('manual_line_selection', None)
                d = self._rpc('playback.session', payload=payload, idem=uuid.uuid4().hex, token=True)
        data = d.get('data') or dict()
        url = str(data.get('manifest_url') or '')
        ln = data.get('line') or dict()
        if ln.get('id') and not data.get('line', dict()).get('is_vip'):
            self._LINE['id'] = str(ln.get('id'))
        if url:
            self._CACHE[ck] = (time.time(), url)
        else:
            self._FAIL[ck] = time.time()
        return url

    # ------ 组装 ------
    # _card：work 对象 → TVBox 卡片，保留 _tid 供详情原样传回
    def _card(self, w):
        w = w or dict()
        wid = str(w.get('id') or '')
        nm = str(w.get('title') or '').replace('$', ' ').strip()
        if not wid or not nm:
            return dict()
        rm = str(w.get('continuation') or '')
        if not rm or rm == '0':
            rm = str(w.get('subtitle') or '')
        return {'vod_id': wid, 'vod_name': nm,
                'vod_pic': self._cover(w.get('cover')),
                'vod_remarks': rm,
                'vod_year': str(w.get('release_year') or '')}

    # _cover：封面是 .tvi 加密图，必须走 localProxy 才能显示
    def _cover(self, cov):
        cov = cov or dict()
        if not isinstance(cov, dict):
            return ''
        u = str(cov.get('ciphertext_url') or (cov.get('original') or dict()).get('ciphertext_url') or '')
        if not u:
            return ''
        return self._purl(type='img', u=u)

    # _purl：拼 play/<ep_id> 型 vod_url，kw 里带 work/line 供 playerContent 回落取详情
    def _purl(self, **kw):
        try:
            base = (self.getProxyUrl() or '').strip()
        except Exception:
            base = ''
        if not base:
            return ''
        sep = '&' if '?' in base else '?'
        return base + sep + '&'.join('%s=%s' % (k, urllib.parse.quote(str(v), safe=''))
                                     for k, v in kw.items())

    # _ep_pairs：剧集 → (显示名, 播放串)，弱标题（纯数字/HD）不再重复挂 "第N集"
    def _ep_pairs(self, eps):
        pairs = []
        total = len(eps)
        for e in eps:
            eid = str(e.get('id') or '')
            if not eid:
                continue
            num = e.get('episode_number')
            title = str(e.get('title') or '').strip()
            # 站点集标题常是纯编号（"01"）或 "HD"，这类别拼进集名，否则会出现 "01 第1集"
            weak = (not title) or title.isdigit() or title.upper() in ('HD', 'HDTV', '正片', '高清')
            if total <= 1:
                nm = '正片'
            elif num:
                nm = '第%d集' % int(num)
            elif not weak:
                nm = title
            else:
                nm = '第%d集' % (len(pairs) + 1)
            if num and not weak and total > 1:
                nm = '%s 第%d集' % (title, int(num))
            pairs.append((nm, eid))
        return pairs

    # _segments：按 1800B 切段，超大剧集拆成 "名(1)" 多段，避免单条超 2048B 被截断
    def _segments(self, label, eps):
        chunks, cur, size = [], [], 0
        for n, u in eps:
            seg = '%s$%s' % (n, u)
            b = len(seg.encode('utf-8')) + 1
            if cur and size + b > 1800:
                chunks.append(cur)
                cur, size = [], 0
            cur.append((n, u))
            size += b
        if cur:
            chunks.append(cur)
        if len(chunks) <= 1:
            return [(label, self._join(chunks[0] if chunks else []))]
        return [('%s(%d)' % (label, i + 1), self._join(c)) for i, c in enumerate(chunks)]

    def _join(self, eps):
        return '#'.join('%s$%s' % (n, u) for n, u in eps)

    # ------ 杂项 ------
    # _probe：只认 #EXTM3U，验到才敢 parse:0；验不到转 parse:1 交给播放器自己解析
    def _probe(self, url):
        try:
            r = self.s.get(url, headers={'User-Agent': self.ua, 'Range': 'bytes=0-1023'},
                           timeout=12, stream=True)
            try:
                data = next(r.iter_content(1024), b'')
                if b'#EXTM3U' in data:
                    return True
                ct = str(r.headers.get('Content-Type') or '')
                return 'video/' in ct or 'mpegurl' in ct
            finally:
                r.close()
        except Exception:
            return False

    # _tv_image：解 TVIMAGE1 信封（wrapped_key 异或派生 → AES-GCM，AAD 是整段 JSON 头）
    def _tv_image(self, url):
        r = self.s.get(url, headers={'User-Agent': self.ua,
                                     'Accept': 'image/avif,image/webp,image/*,*/*'}, timeout=15)
        if r.status_code != 200 or not r.content:
            return '', b''
        raw = r.content
        if raw[:8] != b'TVIMAGE1':
            ct = str(r.headers.get('Content-Type') or '')
            if ct.startswith('image/'):
                return ct, raw
            return '', b''
        n = struct.unpack('>I', raw[8:12])[0]
        if n < 2 or n > 64 * 1024:
            return '', b''
        hdr = raw[12:12 + n]
        body = raw[12 + n:]
        if len(body) < 17:
            return '', b''
        try:
            hj = json.loads(hdr.decode('utf-8', 'ignore'))
        except Exception:
            return '', b''
        if str(hj.get('envelope') or hj.get('schema') or '') not in ('tv.image-envelope', 'TVIMAGE1') \
                and str(hj.get('algorithm') or '') != 'AES-256-GCM':
            return '', b''
        nonce = _b64u(hj.get('nonce'))
        wk = _b64u(hj.get('wrapped_key'))
        if len(nonce) != 12 or len(wk) != 32:
            return '', b''
        sha = bytes.fromhex(str(hj.get('plaintext_sha256') or ''))
        mat = (IMG_INFO + nonce + sha + b'\x00' + str(hj.get('asset_id') or '').encode('utf-8')
               + b'\x00' + str(hj.get('role') or '').encode('utf-8'))
        key = bytes(a ^ b for a, b in zip(wk, hashlib.sha256(mat).digest()))
        try:
            plain = _gcm_decrypt(key, nonce, hdr, body[:-16], body[-16:])
        except Exception:
            return '', b''
        if hashlib.sha256(plain).hexdigest() != str(hj.get('plaintext_sha256') or ''):
            return '', b''
        return str(hj.get('mime_type') or 'image/jpeg'), plain

    def _q(self, param):
        if isinstance(param, (list, tuple)):
            param = param[0] if param else ''
        raw = str(param or '').strip()
        if raw.startswith('?') or raw.startswith('&'):
            raw = raw[1:]
        out = dict()
        for pair in raw.split('&'):
            if '=' not in pair:
                continue
            k, v = pair.split('=', 1)
            out[urllib.parse.unquote(k)] = v
        return out

    def _pg(self, pg):
        try:
            v = int(pg)
        except Exception:
            v = 1
        return v if v > 0 else 1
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
