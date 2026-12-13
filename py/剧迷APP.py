# -*- coding: utf-8 -*-
import base64
import json
import os
import random
import re
import time
import urllib.parse
import hashlib

try:
    import requests
except Exception:
    requests = None

from Crypto.Cipher import AES, ARC4
from Crypto.Util.Padding import unpad

try:
    from base.spider import Spider as BaseSpider
except Exception:
    class BaseSpider(object):
        pass


def _b64d(x):
    if isinstance(x, str):
        x = x.encode()
    return base64.b64decode(x + b'=' * (-len(x) % 4))


def _b64e(x):
    if isinstance(x, str):
        x = x.encode()
    return base64.b64encode(x).decode()


def _md5(s):
    return hashlib.md5(str(s).encode()).hexdigest()


def _rc4_hex(data, key):
    return ARC4.new(str(key).encode()).encrypt(str(data).encode()).hex()


def _rc4_utf8(hex_data, key):
    return ARC4.new(str(key).encode()).encrypt(bytes.fromhex(hex_data)).decode('utf-8', 'ignore')


def _double_b64(s, skip=16):
    return _b64d(_b64d(str(s)[skip:])).decode('utf-8', 'ignore')


def _aes_cbc_decrypt(txt, key, iv):
    return unpad(AES.new(key.encode()[:32], AES.MODE_CBC, iv.encode()[:16])
                 .decrypt(base64.b64decode(txt)), 16).decode('utf-8', 'ignore')


def _https(u):
    u = str(u or '')
    return 'https://' + u[7:] if u.startswith('http://') else u


class Spider(BaseSpider):
    CONFIG = {
        "appName": "剧迷APP",
        "CosUrl": "http://2025-1329689796.cos.ap-guangzhou.myqcloud.com/kanke/app1.json",
        "username": "",
        "password": "",
        "markcode": "",
        "line4k_last": False,
    }

    STATE_FILE = ''
    _STATE = {
        'cos_url': '', 'auth': '', 'pg_url': '', 'yry_url': '', 'base_path': '',
        'client': '', 'pg_key': '', 'yry_key': '', 'day': '',
        'user': '', 'pwd': '', 'markcode': '', 'token': '',
    }

    def __init__(self):
        self.cfg = dict(self.CONFIG)
        self.session = requests.Session() if requests else None
        self.cos_url = self.CONFIG['CosUrl']
        self.auth = ''
        self.pg_url = ''
        self.yry_url = ''
        self.base_path = ''
        self.client = ''
        self.pg_key = ''
        self.yry_key = ''
        self.user = ''
        self.pwd = ''
        self.markcode = ''
        self.token = ''
        self.login_mode = 4
        self.client_mode = 1
        self.line4k_last = False
        self.header = {}
        self.ready = False

    def getName(self):
        return self.cfg.get("appName", "剧迷APP")

    def init(self, extend=""):
        self.cfg = dict(self.CONFIG)
        if isinstance(extend, str) and '$' in extend:
            path, key = extend.split('$', 1)
            ext = self._load_config(path.strip(), key.strip())
            if isinstance(ext, dict):
                self.cfg.update(ext)
        elif isinstance(extend, dict):
            self.cfg.update(extend)
        elif isinstance(extend, str) and extend.strip():
            try:
                parsed = json.loads(extend)
                if isinstance(parsed, dict):
                    self.cfg.update(parsed)
            except Exception:
                self.cfg['CosUrl'] = extend.strip()

        self.cos_url = str(self.cfg.get("CosUrl") or self.CONFIG['CosUrl']).rstrip('/')
        self.line4k_last = bool(self.cfg.get("line4k_last", False))
        self.user = str(self.cfg.get("username") or '')
        self.pwd = str(self.cfg.get("password") or '')
        self.markcode = str(self.cfg.get("markcode") or '')
        if self.session is None and requests:
            self.session = requests.Session()
        self._restore_state()
        self._build_header()
        try:
            self.ready = self._bootstrap()
        except Exception as e:
            print('[剧迷] 初始化失败: %s' % e)
            self.ready = False

    def _load_config(self, config_path, config_key=None):
        try:
            fetcher = self.fetch if hasattr(self, 'fetch') else (lambda url, **kw: requests.get(url, timeout=12))
            content = fetcher(config_path, headers={}).text
            try:
                config = json.loads(content)
            except Exception:
                content = re.sub(r'(export\s+default\s+|module\.exports\s*=)|//.*?$|/\*.*?\*/', '', content,
                                 flags=re.MULTILINE | re.DOTALL)
                config = json.loads(re.search(r'(\{[\s\S]*\})', content).group(1))
            return config.get(config_key) if config_key else config
        except Exception:
            return None

    def isVideoFormat(self, url):
        return bool(re.search(r"(?i)\.(?:mp4|m3u8|flv|mkv|avi|ts|mov|mpd|m4a|wmv)(?:\?.*)?$", str(url)))

    def manualVideoCheck(self):
        return False

    @classmethod
    def _state_path(cls):
        if cls.STATE_FILE:
            return cls.STATE_FILE
        import tempfile
        path = ''
        try:
            base = tempfile.gettempdir() or ''
            if base and os.path.isdir(base):
                path = os.path.join(base, 'jumi_auth_state.json')
        except Exception:
            pass
        cls.STATE_FILE = path
        return path

    def _restore_state(self):
        st = self._STATE
        if st.get('cos_url') != self.cos_url:
            st.update({'cos_url': self.cos_url, 'auth': '', 'pg_url': '', 'yry_url': '',
                       'base_path': '', 'client': '', 'pg_key': '', 'yry_key': '',
                       'day': '', 'token': ''})
        path = self._state_path()
        if path:
            try:
                data = json.load(open(path, 'r', encoding='utf-8')) or {}
                if data.get('cos_url') == self.cos_url:
                    for k in self._STATE:
                        if k in data:
                            st[k] = data[k]
            except Exception:
                pass
        day = time.strftime('%Y-%m-%d')
        if st.get('day') != day:
            for k in ('pg_url', 'yry_url', 'base_path', 'client', 'pg_key', 'yry_key', 'auth', 'token', 'day'):
                st[k] = ''
        st['day'] = day
        self.auth = st.get('auth') or ''
        self.pg_url = st.get('pg_url') or ''
        self.yry_url = st.get('yry_url') or ''
        self.base_path = st.get('base_path') or ''
        self.client = st.get('client') or ''
        self.pg_key = st.get('pg_key') or ''
        self.yry_key = st.get('yry_key') or ''
        self.token = st.get('token') or ''
        if not self.user:
            self.user = st.get('user') or ''
            self.pwd = st.get('pwd') or ''
            self.markcode = st.get('markcode') or ''
        self._build_header()

    def _save_state(self):
        st = self._STATE
        st.update({'cos_url': self.cos_url, 'auth': self.auth, 'pg_url': self.pg_url,
                   'yry_url': self.yry_url, 'base_path': self.base_path, 'client': self.client,
                   'pg_key': self.pg_key, 'yry_key': self.yry_key, 'day': st.get('day') or time.strftime('%Y-%m-%d'),
                   'user': self.user, 'pwd': self.pwd, 'markcode': self.markcode,
                   'token': self.token})
        path = self._state_path()
        if path:
            try:
                json.dump(st, open(path, 'w', encoding='utf-8'), ensure_ascii=False)
            except Exception:
                pass

    def _build_header(self):
        h = {'User-Agent': 'Dalvik/2.1.0', 'Connection': 'Keep-Alive'}
        if self.auth:
            h['Authorization'] = self.auth
        self.header = h

    def _request(self, url, method='get', data=None, headers=None, timeout=10):
        h = dict(self.header)
        if headers:
            h.update(headers)
        if method == 'post':
            return self.session.post(url, headers=h, data=data, timeout=(5, timeout))
        return self.session.get(url, headers=h, timeout=(5, timeout))

    def _bootstrap(self):
        if self.pg_url and self.pg_key and self.yry_key:
            return True
        r = self._request(self.cos_url, timeout=10)
        notice = json.loads(r.text)['msg']['notice']
        master = _double_b64(notice['content'])
        self.auth = _double_b64(notice.get('type') or '')
        self._build_header()
        e = _md5('No00000')
        n = _md5('No00000SmtEk1')
        payload = {'t': str(int(time.time())), 'key': _rc4_hex(e, n)}
        r = self._request(master + '?app=10000', method='post', data=payload, timeout=10)
        S = json.loads(r.text)['data']
        k = _rc4_utf8(S['Maink'], n)
        self.pg_key = _rc4_utf8(S['pg'], k)
        self.yry_key = _rc4_utf8(S['yry'], k)
        U = _rc4_utf8(S['MT'], k)
        O = _b64e(U + S['pgUrl'][:14])
        x = _b64e(U + S['yryUrl'][:2])
        while len(x) < 16:
            x += ' '
        self.pg_url = _aes_cbc_decrypt(_b64d(S['pgUrl'][32:]).decode(), O, x)
        self.yry_url = _aes_cbc_decrypt(_b64d(S['yryUrl'][16:]).decode(), O, x)
        self.base_path = _rc4_utf8(S['HOST'], self.pg_key)
        self.client = _rc4_utf8(S['newClient'], self.pg_key)
        try:
            self.login_mode = int(S.get('Login') or 4) or 4
        except Exception:
            self.login_mode = 4
        self._save_state()
        return bool(self.pg_url)

    def ensure_ready(self):
        if not self.ready and not self._bootstrap():
            return False
        return True

    def _sign(self):
        t = str(int(time.time()))
        return 'key=' + _rc4_hex(t, t) + '&tt=' + t

    def _decrypt(self, text):
        try:
            return json.loads(_rc4_utf8(text, self.pg_key))
        except Exception:
            try:
                return json.loads(text)
            except Exception:
                return {}

    def _api(self, path):
        r = self._request('%s/api.php/%s/%s?%s' % (self.pg_url, self.base_path, path, self._sign()), timeout=10)
        return self._decrypt(r.text)

    @staticmethod
    def _extract_ids(raw):
        m = re.search(r'ids=([\d,]+)', str(raw))
        if m:
            return [x for x in m.group(1).split(',') if x.isdigit()]
        s = str(raw).split('?')[-1].split('/')[0].strip()
        return [s] if s.isdigit() else []

    def _parse_items(self, data):
        groups, order = {}, []
        for a in (data or []):
            if not isinstance(a, dict):
                continue
            name = str(a.get('tjinfo') or a.get('title') or '').strip()
            raw = str(a.get('tjurl') or a.get('nextlink') or '').strip()
            if not raw and a.get('id'):
                raw = '?ac=detail&ids=%s' % a['id']
            ids = self._extract_ids(raw)
            if not name or not ids:
                continue
            if name in groups:
                for i in ids:
                    if i not in groups[name]['ids']:
                        groups[name]['ids'].append(i)
            else:
                groups[name] = {'item': a, 'ids': list(ids)}
                order.append(name)
        items = []
        for name in order:
            g = groups[name]
            a = g['item']
            items.append({
                'vod_id': ','.join(g['ids']),
                'vod_name': name,
                'vod_pic': _https(a.get('tjpicurl') or a.get('pic')),
                'vod_remarks': str(a.get('state') or ''),
                'vod_year': str(a.get('pubtime') or '')[:4],
            })
        return items

    def _gen_account(self):
        if self.login_mode == 2:
            s = ''.join(random.choice('0123456789abcdef') for _ in range(16))
        elif self.login_mode == 3:
            s = ''.join('%02X' % random.randint(0, 255) for _ in range(6))
        else:
            s = ''.join(str(random.randint(0, 9)) for _ in range(9))
        return s, s, s

    def ensure_token(self):
        if self.token:
            return True
        if not (self.user and self.pwd and self.markcode):
            self.user, self.pwd, self.markcode = self._gen_account()
        try:
            ip = self._request(self.yry_url + '/ip.json', timeout=10).text.strip()
            reg = ('user=%s&password=%s&markcode=%s&t=%s&name=%s&phone=%s'
                   % (self.user, self.pwd, self.markcode, int(time.time()), 'xiaomi', 'xiaomi'))
            self._request('http://%s/api.php?app=10000&act=user_reg' % ip,
                          method='post', data={'data': _rc4_hex(reg, self.yry_key),
                                               'sign': _md5(reg + '&' + self.pg_key)}, timeout=10)
        except Exception:
            pass
        login = ('account=%s&password=%s&markcode=%s&t=%s'
                 % (self.user, self.pwd, self.markcode, int(time.time())))
        r = self._request(self.yry_url + '/api.php?app=10000&act=user_logon',
                          method='post', data={'data': _rc4_hex(login, self.yry_key),
                                               'sign': _md5(login + '&' + self.pg_key)}, timeout=10)
        msg = json.loads(r.text).get('msg')
        try:
            info = json.loads(_rc4_utf8(msg, self.yry_key))
        except Exception:
            info = json.loads(msg) if isinstance(msg, str) else {}
        self.token = str(info.get('token') or '')
        if self.token:
            self._save_state()
        return bool(self.token)

    def _motion(self):
        if not self.ensure_token():
            return False
        try:
            n = 'token=%s&t=%s' % (self.token, int(time.time()))
            r = self._request(self.yry_url + '/api.php?app=10000&act=motion',
                              method='post', data={'data': _rc4_hex(n, self.yry_key),
                                                   'sign': _md5(n + '&' + self.pg_key)}, timeout=10)
            msg = json.loads(r.text).get('msg')
            if isinstance(msg, str):
                try:
                    msg = json.loads(_rc4_utf8(msg, self.yry_key))
                except Exception:
                    msg = json.loads(msg)
            self.client_mode = int(msg.get('Clientmode') or 0)
            return True
        except Exception as e:
            print('[剧迷] motion 失败: %s' % e)
            return False

    def homeContent(self, filter):
        classes = []
        if self.ensure_ready():
            try:
                data = self._api('Category')
                if isinstance(data, list):
                    for a in data:
                        if a and str(a.get('type_status')) == '1':
                            classes.append({'type_id': str(a.get('type_en') or ''),
                                            'type_name': str(a.get('type_name') or '')})
            except Exception:
                pass
        return {'class': classes}

    def homeVideoContent(self):
        videos = []
        if self.ensure_ready():
            try:
                videos = self._parse_items((self._api('top') or {}).get('data'))
            except Exception:
                pass
        return {'list': videos}

    def categoryContent(self, tid, pg, filter, extend):
        videos = []
        try:
            page = max(1, int(pg))
        except Exception:
            page = 1
        pagecount = page
        if self.ensure_ready():
            try:
                data = self._api('vod/?ac=list&class=%s&page=%s' % (urllib.parse.quote(str(tid)), page))
                videos = self._parse_items(data.get('data'))
                pagecount = int(data.get('totalpage') or page) or page
            except Exception:
                pass
        return {'list': videos, 'page': page, 'pagecount': pagecount, 'limit': 30, 'total': 0}

    def searchContent(self, key, quick, pg="1"):
        videos = []
        try:
            page = max(1, int(pg))
        except Exception:
            page = 1
        pagecount = page
        if self.ensure_ready():
            try:
                data = self._api('So/?ac=list&zm=%s&page=%s' % (urllib.parse.quote(str(key)), page))
                videos = self._parse_items(data.get('data'))
                pagecount = int(data.get('totalpage') or 0) or (page + 1 if len(videos) >= 10 else page)
            except Exception:
                pass
        return {'list': videos, 'page': page, 'pagecount': pagecount, 'limit': 30, 'total': 0}

    def _detail_one(self, vod_id):
        data = self._api('vod/?ac=detail&ids=%s' % vod_id)
        if not isinstance(data, dict) or not data.get('title'):
            return None, []
        players = []
        try:
            players = json.loads(_rc4_utf8(data.get('player') or '', self.pg_key))
        except Exception:
            try:
                players = json.loads(data.get('player') or '[]')
            except Exception:
                players = []
        show_map = {}
        for p in players:
            if isinstance(p, dict) and p.get('from') and p.get('show') and p['from'] != p['show']:
                show_map[p['from']] = p['show']
        title = str(data.get('title') or '')
        lines = []
        for line, eps in (data.get('videolist') or {}).items():
            if not isinstance(eps, list) or not eps:
                continue
            urls = []
            for ep in eps:
                if not isinstance(ep, dict):
                    continue
                ename = str(ep.get('title') or '').replace('$', '').replace('#', '')
                if not ename:
                    continue
                play_id = urllib.parse.quote(title + '-' + ename).replace('%20', '+')
                urls.append('%s$%s@%s' % (ename, play_id, str(ep.get('url') or '')))
            if urls:
                lines.append((show_map.get(line) or str(line), '#'.join(urls)))
        def arr(v):
            return ','.join(str(x) for x in v) if isinstance(v, list) else (str(v) if v else '')
        vod = {
            'vod_name': title,
            'vod_pic': _https(data.get('img_url')),
            'vod_remarks': str(data.get('trunk') or ''),
            'vod_year': str(data.get('pubtime') or '')[:4],
            'vod_area': arr(data.get('area')),
            'vod_actor': arr(data.get('actor')),
            'vod_director': arr(data.get('director')),
            'vod_content': str(data.get('intro') or ''),
        }
        return vod, lines

    @staticmethod
    def _is_4k(name):
        s = str(name).lower()
        return '4k' in s or '2160' in s or 'meilinvps' in s

    def detailContent(self, ids):
        if not ids or not self.ensure_ready():
            return {'list': []}
        raw = str(ids[0])
        vod_ids = []
        for part in raw.split(','):
            m = re.search(r'ids=(\d+)', part)
            if m:
                vod_ids.append(m.group(1))
            else:
                s = part.split('?')[-1].split('/')[0].strip()
                if s.isdigit():
                    vod_ids.append(s)
        if not vod_ids:
            return {'list': []}
        try:
            if not self._motion():
                return {'list': []}
            cache = {vod_ids[0]: self._detail_one(vod_ids[0])}
            # 分类/封面进入只有一个资源 id（4K 版常挂在其它分类），补搜同名资源合并线路
            if len(vod_ids) == 1 and cache[vod_ids[0]][0]:
                title = cache[vod_ids[0]][0]['vod_name']
                try:
                    data = self._api('So/?ac=list&zm=%s&page=1' % urllib.parse.quote(title))
                    for item in self._parse_items(data.get('data')):
                        if item['vod_name'] == title:
                            for x in item['vod_id'].split(','):
                                if x.isdigit() and x not in vod_ids:
                                    vod_ids.append(x)
                except Exception:
                    pass
            base, plays_from, plays_url = None, [], []
            seen = set()
            for vid in vod_ids:
                vod, lines = cache.get(vid) or (None, None)
                if vod is None:
                    vod, lines = self._detail_one(vid)
                if not vod:
                    continue
                if base is None:
                    base = dict(vod)
                    base['vod_id'] = vod_ids[0]
                for name, urls in lines:
                    key = name.strip()
                    if key in seen:
                        continue
                    seen.add(key)
                    plays_from.append(name)
                    plays_url.append(urls)
            if base is None or not plays_from:
                return {'list': []}
            pairs = list(zip(plays_from, plays_url))
            if self.line4k_last:
                pairs.sort(key=lambda p: 1 if self._is_4k(p[0]) else 0)
            else:
                pairs.sort(key=lambda p: 0 if self._is_4k(p[0]) else 1)
            base['vod_play_from'] = '$$$'.join(p[0] for p in pairs)
            base['vod_play_url'] = '$$$'.join(p[1] for p in pairs)
            return {'list': [base]}
        except Exception as e:
            print('[剧迷] 详情失败: %s' % e)
            return {'list': []}

    def playerContent(self, flag, id, vipFlags):
        if not id or not self.ensure_ready():
            return {'parse': 0, 'url': ''}
        c = str(id)
        at = c.find('@')
        series = c[:at] if at > -1 else ''
        url = c[at + 1:] if at > -1 else c
        if self.isVideoFormat(url):
            return {'parse': 0, 'url': url, 'header': {}}
        if not self._motion():
            return {'parse': 0, 'url': ''}
        f = '&account=%s&password=%s&series=%s&edition=1.0' % (
            urllib.parse.quote(self.user), urllib.parse.quote(self.pwd), urllib.parse.quote(series))
        for i in range(1, 4):
            try:
                if not self.client or not self.client.startswith('http'):
                    break
                target = self.client + (('/?url=' if i == 1 else '%d/?url=' % i) + url)
                if self.client_mode == 1:
                    r = self._request(target, method='post',
                                      data={'app': '10000', 'key': _rc4_hex(f, self.yry_key)}, timeout=10)
                else:
                    r = self._request(target + '&app=10000' + f, method='post', timeout=10)
                result = json.loads(_rc4_utf8(r.text.strip(), self.pg_key))
                real = str(result.get('url') or '')
                if real.startswith('http'):
                    return {'parse': 0, 'url': real,
                            'header': {'User-Agent': result.get('UserAgent') or 'Mozilla/5.0'}}
            except Exception as e:
                print('[剧迷] 播放第%d次失败: %s' % (i, e))
                continue
        try:
            plain = _rc4_utf8(url, self.pg_key)
            if re.search(r'(?:www\.iqiyi|v\.qq|v\.youku|www\.mgtv|www\.bilibili)\.com', plain):
                return {'parse': 1, 'url': plain, 'header': {}}
        except Exception:
            pass
        return {'parse': 1, 'url': id, 'header': {}}

    def localProxy(self, param):
        return [404, "text/plain", "", None]

    def destroy(self):
        if self.session:
            try:
                self.session.close()
            except Exception:
                pass
