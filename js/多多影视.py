# -*- coding: utf-8 -*-
"""
多多影视 · TVBox Python 源
站点：https://dduotv.com
数据走站点前端同源 JSON API；播放线路码用纯 Python 复现 protobuf 请求与 SHA256 签名解码。
标准库实现：缓存 / 熔断 / 重试 / 多域名热切换 / 全接口空结构兜底。
"""

import gzip
import hashlib
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

try:
    import http.cookiejar
except ImportError:
    http = type('X', (), {})()
    http.cookiejar = type('X', (), {'CookieJar': lambda: None})()

try:
    from base.spider import Spider as _BaseSpider
except ImportError:
    _BaseSpider = object

# 多域名热切换：首个可达即锁定；超时域名留作兜底。
HOSTS = [
    'https://dduotv.com',
    'https://duoduosdf12223234334.top',
    'https://xds2435u23422342342u.top',
    'https://323433ssdfd.top',
    'https://dduotv01.top',
]
HOST = HOSTS[0]
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36'
TIMEOUT = 12

# 前端固定请求头与签名常量（从站点 bundle 提取）。
W = 'ddtvf65f3a83d6d9ad6f'
XC = '8f3d2a1c7b6e5d4c9a0b1f2e3d4c5b6a'
F = 'WF-2c064bc5b3400788f31b848849bc3a60f835423ba2dfe69d7ea93974c216e4f2'
SK = 'WEB-50a8e9c84a1dc05669a692ded99a2dac46527229e607a7be15db88dbc59059d1'
ID = 'com.web.player'

CATEGORIES = [
    ('1', '电影'), ('2', '剧集'), ('3', '动漫'), ('4', '综艺'),
]
CAT_NAME = dict(CATEGORIES)

FILTER_GROUPS = [
    ('sort', '排序', [{'n': '热度', 'v': 'hits'}, {'n': '最新', 'v': 'time'}]),
    ('class', '类型', [
        {'n': '全部', 'v': ''}, {'n': '喜剧', 'v': '喜剧'}, {'n': '动作', 'v': '动作'},
        {'n': '爱情', 'v': '爱情'}, {'n': '科幻', 'v': '科幻'}, {'n': '悬疑', 'v': '悬疑'},
        {'n': '恐怖', 'v': '恐怖'}, {'n': '动画', 'v': '动画'}, {'n': '奇幻', 'v': '奇幻'},
        {'n': '剧情', 'v': '剧情'}, {'n': '国产剧', 'v': '国产剧'}, {'n': '综艺', 'v': '综艺'},
    ]),
    ('area', '地区', [
        {'n': '全部', 'v': ''}, {'n': '中国大陆', 'v': '中国大陆'}, {'n': '内地', 'v': '内地'},
        {'n': '中国香港', 'v': '中国香港'}, {'n': '中国台湾', 'v': '中国台湾'},
        {'n': '美国', 'v': '美国'}, {'n': '日本', 'v': '日本'}, {'n': '韩国', 'v': '韩国'},
        {'n': '泰国', 'v': '泰国'}, {'n': '英国', 'v': '英国'},
    ]),
    ('year', '年份', [
        {'n': '全部', 'v': ''}, {'n': '2026', 'v': '2026'}, {'n': '2025', 'v': '2025'},
        {'n': '2024', 'v': '2024'}, {'n': '2023', 'v': '2023'}, {'n': '2022', 'v': '2022'},
        {'n': '2021', 'v': '2021'}, {'n': '2020', 'v': '2020'}, {'n': '2019', 'v': '2019'},
    ]),
]

API_HOME = '/api.php/web/index/home'
API_FILTER = '/api.php/web/filter/vod'
API_SEARCH = '/api.php/web/search/index'
API_DETAIL = '/api.php/web/vod/get_detail'
API_DECODE = '/api.php/web/decode/url'

try:
    from urllib.parse import quote
except ImportError:
    from urllib import quote


def _vint(n):
    out = b''
    while True:
        b = n & 0x7f
        n >>= 7
        if n:
            out += bytes([b | 0x80])
        else:
            out += bytes([b])
            break
    return out


def _pb(url, vf, ts):
    """手工构造解码请求的 protobuf（签名常量来自站点前端）。"""
    sig = hashlib.sha256(
        ('finger=%s&id=%s&nonce=%s&sk=%s&time=%s&v=1' %
         (F, ID, '0' * 32, SK, ts)).encode()).hexdigest().upper()
    b = b'\x0a' + _vint(len(url)) + url.encode()
    b += b'\x12' + _vint(len(vf)) + vf.encode()
    b += b'\x18' + _vint(ts)
    b += b'\x22' + _vint(32) + b'0' * 32
    b += b'\x2a' + _vint(64) + sig.encode()
    b += b'\x32' + _vint(14) + b'com.web.player'
    b += b'\x38\x01'
    return b


def _parse_pb(b):
    i, fields = 0, {}
    while i < len(b):
        tag = b[i]
        i += 1
        f = tag >> 3
        w = tag & 7
        if w == 0:
            v = 0
            s = 0
            while True:
                x = b[i]
                i += 1
                v |= (x & 0x7f) << s
                if not x & 0x80:
                    break
                s += 7
            fields[f] = v
        elif w == 2:
            ln = 0
            s2 = 0
            while True:
                x = b[i]
                i += 1
                ln |= (x & 0x7f) << s2
                if not x & 0x80:
                    break
                s2 += 7
            fields[f] = b[i:i + ln].decode('utf-8', errors='replace')
            i += ln
        elif w == 5:
            i += 4
    return fields


def _number(value, default=1):
    try:
        return max(1, int(value))
    except (ValueError, TypeError):
        return default


def _http_url(value):
    try:
        parts = urllib.parse.urlsplit(str(value))
        return parts.scheme.lower() in ('http', 'https') and bool(parts.netloc)
    except ValueError:
        return False


def _ext_dict(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            result = json.loads(value)
            if isinstance(result, dict):
                return result
        except (ValueError, TypeError):
            return dict(urllib.parse.parse_qsl(value, keep_blank_values=True))
    return {}


class Spider(_BaseSpider):

    VERSION = '多多影视 v2.0'

    def __init__(self):
        if _BaseSpider is not object:
            try:
                _BaseSpider.__init__(self)
            except Exception:
                pass
        self.host = HOST
        self.img_proxy = ''
        self.inited = False
        self.last_error = ''
        self._cache = {}
        self._lock = threading.RLock()
        self._blocked = {}
        # TVBox / 模拟器 Python 的 CA 证书库常不全，https 会因证书校验失败全挂。
        # 显式禁用校验（基准行为），否则首页/详情/播放一律为空。
        _handlers = [
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
        ]
        try:
            import ssl
            _ctx = ssl.create_default_context()
            _ctx.check_hostname = False
            _ctx.verify_mode = ssl.CERT_NONE
            try:
                _handlers.append(urllib.request.HTTPSHandler(context=_ctx))
            except Exception:
                pass
        except Exception:
            pass
        self._opener = urllib.request.build_opener(*_handlers)

    def getName(self):
        return '多多影视┃[py]'

    def init(self, extend=''):
        if self.inited:
            return
        config = _ext_dict(extend)
        address = str(config.get('host') or '')
        if not address and isinstance(extend, str) and _http_url(extend):
            address = extend
        if _http_url(address):
            parts = urllib.parse.urlsplit(address)
            address = urllib.parse.urlunsplit((parts.scheme, parts.netloc, '', '', ''))
            if address not in HOSTS:
                HOSTS.insert(0, address)
            self.host = address
        self.img_proxy = str(config.get('img_proxy') or '')
        self.inited = True

    def _abs(self, value):
        return urllib.parse.urljoin(self.host + '/', str(value or '').strip())

    def _note(self, error):
        self.last_error = str(error)
        try:
            self.log('[多多影视] ' + self.last_error)
        except Exception:
            pass

    def _headers(self, protobuf=False):
        h = {
            'User-Agent': UA,
            'Referer': self.host + '/',
            'Accept': 'application/x-protobuf' if protobuf else 'application/json',
            'X-Client': XC,
            'web-sign': W,
        }
        if protobuf:
            h['Content-Type'] = 'application/x-protobuf'
        return h

    def _fetch(self, url, data=None, protobuf=False, ttl=0):
        """带缓存 / 熔断 / 多域名热切换的请求，返回 bytes；失败抛异常。"""
        parts = urllib.parse.urlsplit(url)
        scope = (parts.netloc, parts.path.strip('/').split('/')[0])
        now = time.monotonic()
        with self._lock:
            cached = self._cache.get(url)
            if ttl and cached and now - cached[0] < ttl and data is None:
                return cached[1]
            if now - self._blocked.get(scope, -1000) < 120:
                raise IOError('该接口暂不可访问，稍后重试')

        last = None
        hosts = [self.host] + [h for h in HOSTS if h != self.host]
        for host in hosts:
            target = url
            if HOST in url and host != HOST:
                target = url.replace(HOST, host, 1)
            elif self.host in url and host != self.host:
                target = url.replace(self.host, host, 1)
            try:
                req = urllib.request.Request(target, data=data, headers=self._headers(protobuf))
                with self._opener.open(req, timeout=TIMEOUT) as response:
                    raw = response.read(8 * 1024 * 1024)
                    encoding = (response.headers.get('Content-Encoding') or '').lower()
                    if encoding == 'gzip':
                        raw = gzip.decompress(raw)
                    elif encoding == 'deflate':
                        raw = zlib.decompress(raw)
                if host != self.host:
                    self.host = host
                with self._lock:
                    if len(self._cache) >= 80:
                        oldest = min(self._cache, key=lambda key: self._cache[key][0])
                        self._cache.pop(oldest, None)
                    if data is None and ttl:
                        self._cache[url] = (now, raw)
                return raw
            except urllib.error.HTTPError as error:
                last = error
                if error.code in (403, 429):
                    with self._lock:
                        self._blocked[scope] = now
            except Exception as error:
                last = error
        raise last if last else IOError('请求失败')

    def _api(self, path, ttl=120):
        """GET 一个 JSON API；失败返回 {}。"""
        for attempt in range(2):
            try:
                raw = self._fetch(self._abs(path), ttl=ttl)
                result = json.loads(raw.decode('utf-8', errors='replace'))
                if isinstance(result, dict):
                    return result
            except Exception as error:
                self._note(error)
                if attempt == 0:
                    time.sleep(0.3)
        return {}

    def _picture(self, value):
        url = str(value or '').strip()
        if not url or url.startswith('data:'):
            return ''
        if url.startswith('http://'):
            url = 'https://' + url[7:]
        return self.img_proxy + quote(url, safe='') if self.img_proxy else url

    def _card(self, item):
        if not isinstance(item, dict):
            return None
        vid = item.get('vod_id')
        name = str(item.get('vod_name') or '').strip()
        if not vid or not name:
            return None
        remarks = item.get('vod_remarks') or ''
        if isinstance(remarks, list):
            remarks = remarks[0] if remarks else ''
        area = item.get('vod_area')
        if isinstance(area, list):
            area = '/'.join(str(x) for x in area)
        actor = item.get('vod_actor')
        if isinstance(actor, list):
            actor = ','.join(str(x) for x in actor)
        return {
            'vod_id': str(vid),
            'vod_name': name,
            'vod_pic': self._picture(item.get('vod_pic')),
            'vod_remarks': str(remarks or ''),
            'type_name': str(item.get('type_name') or item.get('vod_class') or ''),
            'vod_year': str(item.get('vod_year') or ''),
            'vod_area': str(area or ''),
            'vod_actor': str(actor or ''),
        }

    def _cards(self, rows, limit=None):
        items, seen = [], set()
        for row in rows or []:
            card = self._card(row)
            if not card or card['vod_id'] in seen:
                continue
            seen.add(card['vod_id'])
            items.append(card)
            if limit and len(items) >= limit:
                break
        return items

    def _filters(self):
        return [{'key': key, 'name': name, 'value': [dict(v) for v in values]}
                for key, name, values in FILTER_GROUPS]

    def homeContent(self, filter):
        self.init('')
        try:
            data = self._api(API_HOME, ttl=180).get('data') or {}
            classes = [{'type_id': tid, 'type_name': name} for tid, name in CATEGORIES]
            for cat in data.get('categories') or []:
                tid = str(cat.get('type_id') or '')
                name = str(cat.get('type_name') or '')
                if tid.isdigit() and name and tid not in {c['type_id'] for c in classes}:
                    classes.append({'type_id': tid, 'type_name': name})
            rows = list(data.get('recommend') or [])
            for cat in data.get('categories') or []:
                rows.extend(cat.get('videos') or [])
            cards = self._cards(rows, 60)
            # 状态卡片：确认新代码是否加载 + 当前域名 + 请求是否成功。
            status = 'OK' if cards else ('请求失败:' + self.last_error[:60] if self.last_error else '无数据')
            cards.insert(0, {
                'vod_id': '__status__',
                'vod_name': '【状态】%s · %s' % (self.host.replace('https://', ''), status),
                'vod_pic': '',
                'vod_remarks': '多多影视v2.1',
            })
            result = {'class': classes, 'list': cards}
            if filter:
                result['filters'] = {c['type_id']: self._filters() for c in classes}
            return result
        except Exception as error:
            self._note(error)
            return {'class': [{'type_id': t, 'type_name': n} for t, n in CATEGORIES],
                    'list': [{'vod_id': '__status__', 'vod_name': '【状态】异常:' + self.last_error[:60],
                              'vod_pic': '', 'vod_remarks': '多多影视v2.1'}]}

    def homeVideoContent(self):
        self.init('')
        try:
            data = self._api(API_HOME, ttl=180).get('data') or {}
            rows = list(data.get('recommend') or [])
            for cat in data.get('categories') or []:
                rows.extend(cat.get('videos') or [])
            return {'list': self._cards(rows, 60)}
        except Exception as error:
            self._note(error)
            return {'list': []}

    def categoryContent(self, tid, pg, filter, ext):
        self.init('')
        page = _number(pg)
        tid = str(tid)
        if tid.startswith('t_'):
            tid = tid[2:]
        try:
            params = {'page': page, 'sort': 'hits'}
            for key in ('class', 'area', 'year', 'sort'):
                val = _ext_dict(ext).get(key)
                if val not in (None, ''):
                    params[key] = str(val)
            name = CAT_NAME.get(tid, '')
            if name:
                params['type_name'] = name
            elif tid.isdigit():
                params['type_id'] = tid
            data = self._api(API_FILTER + '?' + urllib.parse.urlencode(params), ttl=120)
            rows = data.get('data') if isinstance(data.get('data'), list) else []
            pagecount = _number(data.get('pageCount'), 1)
            total = _number(data.get('total'), len(rows) * pagecount)
            return {
                'page': page,
                'pagecount': max(1, pagecount),
                'limit': _number(data.get('limit'), 24),
                'total': total,
                'list': self._cards(rows),
            }
        except Exception as error:
            self._note(error)
            return {'page': page, 'pagecount': 1, 'limit': 24, 'total': 0, 'list': []}

    def searchContent(self, key, quick, pg='1'):
        self.init('')
        page = _number(pg)
        keyword = str(key).strip()[:80]
        if not keyword:
            return {'list': [], 'page': page, 'pagecount': 1, 'limit': 20, 'total': 0}
        try:
            params = urllib.parse.urlencode({'wd': keyword, 'page': page, 'limit': 20})
            data = self._api(API_SEARCH + '?' + params, ttl=120)
            rows = data.get('data') if isinstance(data.get('data'), list) else []
            pagecount = _number(data.get('pageCount'), 1)
            total = _number(data.get('total'), len(rows) * pagecount)
            return {
                'list': self._cards(rows),
                'page': page,
                'pagecount': max(1, pagecount),
                'limit': _number(data.get('limit'), 20),
                'total': total,
            }
        except Exception as error:
            self._note(error)
            return {'list': [], 'page': page, 'pagecount': 1, 'limit': 20, 'total': 0}

    @staticmethod
    def _video_id(value):
        value = str(value)
        if value.isdigit():
            return value
        match = re.search(r'(?:vod_id=|/play/|/voddetail/|/detail/)(\d+)', value)
        return match.group(1) if match else ''

    def _detail(self, vid):
        data = self._api(API_DETAIL + '?' + urllib.parse.urlencode({'vod_id': vid}))
        rows = data.get('data') if isinstance(data.get('data'), list) else []
        if not rows:
            return None
        row = rows[0]
        name = str(row.get('vod_name') or '').strip()
        if not name:
            return None
        area = row.get('vod_area')
        if isinstance(area, list):
            area = '/'.join(str(x) for x in area)
        actor = row.get('vod_actor')
        director = row.get('vod_director')
        if isinstance(actor, list):
            actor = ','.join(str(x) for x in actor)
        if isinstance(director, list):
            director = ','.join(str(x) for x in director)
        result = {
            'vod_id': str(row.get('vod_id') or vid),
            'vod_name': name,
            'vod_pic': self._picture(row.get('vod_pic') or row.get('vod_pic_slide')),
            'type_name': str(row.get('vod_class') or row.get('type_name') or ''),
            'vod_year': str(row.get('vod_year') or ''),
            'vod_area': str(area or ''),
            'vod_lang': str(row.get('vod_lang') or ''),
            'vod_remarks': str(row.get('vod_remarks') or ''),
            'vod_actor': str(actor or ''),
            'vod_director': str(director or ''),
            'vod_content': str(row.get('vod_content') or '')[:2000],
        }
        froms = [x.strip() for x in str(row.get('vod_play_from') or '').split('$$$') if x.strip()]
        groups = [x.strip() for x in str(row.get('vod_play_url') or '').split('$$$') if x.strip()]
        shows, plays = [], []
        for index, group in enumerate(groups):
            flag = froms[index] if index < len(froms) else '线路{}'.format(index + 1)
            eps, seen = [], set()
            for ep in group.split('#'):
                parts = ep.split('$', 1)
                if len(parts) != 2:
                    continue
                ep_name, code = parts[0].strip(), parts[1].strip()
                if not code or code in seen:
                    continue
                seen.add(code)
                eps.append('{}${}'.format(ep_name or '播放', code))
            if eps:
                shows.append(flag)
                plays.append('#'.join(eps))
        result['vod_play_from'] = '$$$'.join(shows)
        result['vod_play_url'] = '$$$'.join(plays)
        return result

    def detailContent(self, array):
        self.init('')
        value = array[0] if isinstance(array, (list, tuple)) and array else array
        vid = self._video_id(value)
        try:
            detail = self._detail(vid) if vid else None
            return {'list': [detail] if detail else []}
        except Exception as error:
            self._note(error)
            return {'list': []}

    def _play(self, url, content_type=''):
        headers = {'User-Agent': UA, 'Referer': self.host + '/'}
        return {'parse': 0, 'jx': 0, 'url': url, 'header': headers, 'contentType': content_type}

    def playerContent(self, flag, id, vipFlags):
        self.init('')
        raw = str(id or '').strip()
        if '$' in raw and not raw.startswith('http'):
            raw = raw.split('$', 1)[1]
        if _http_url(raw):
            return self._play(raw)
        from_name = str(flag or '').strip()
        if not from_name and '-' in raw:
            from_name = raw.split('-', 1)[0]
        if from_name and not raw.startswith(from_name + '-') and '-' in raw:
            from_name = raw.split('-', 1)[0]
        if not from_name:
            return {'parse': 1, 'jx': 0, 'url': self.host + '/', 'header': {'User-Agent': UA}}
        try:
            ts = int(time.time() * 1000)
            body = _pb(raw, from_name, ts)
            for attempt in range(2):
                try:
                    resp = self._fetch(self._abs(API_DECODE), data=body, protobuf=True)
                    fields = _parse_pb(resp)
                    if fields.get(1) == 1 and fields.get(3) and _http_url(str(fields[3])):
                        direct = str(fields[3])
                        ct = ('application/vnd.apple.mpegurl' if '.m3u8' in direct
                              else 'video/mp4' if '.mp4' in direct else '')
                        return self._play(direct, ct)
                except Exception as error:
                    self._note('decode: ' + str(error))
                if attempt == 0:
                    time.sleep(0.3)
        except Exception as error:
            self._note(error)
        return {'parse': 1, 'jx': 0, 'url': self.host + '/', 'header': {'User-Agent': UA}}

    def isVideoFormat(self, url):
        u = str(url or '').lower()
        return u.endswith(('.m3u8', '.mp4', '.flv', '.mkv', '.ts')) or 'm3u8' in u

    def isTextFormat(self, url):
        return False

    def manualVideoCheck(self):
        return False

    def localProxy(self, param):
        return [404, 'text/plain', '', None]

    def destroy(self):
        return 'destroy'
