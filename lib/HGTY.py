# HG影视 ios.hgyx.vip 苹果CMS采集接口 py源
# -*- coding: utf-8 -*-
import sys, json, gzip, ssl, re, base64
sys.path.append('..')
try:
    from base.spider import Spider as _BaseSpider
except Exception:
    _BaseSpider = object
from urllib import request as _req, parse as _parse

HOST = 'https://ios.hgyx.vip'
API = HOST + '/api.php/provide/vod/'
PARSE_API = 'https://jx.hgyx.vip/?url='   # 解析接口兜底
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36'

# 锁死分类，绝不让壳子去拉取乱七八糟的接口分类
CLASSES = [
    {'type_id': '1',  'type_name': '电影'},
    {'type_id': '2',  'type_name': '电视剧'},
    {'type_id': '3',  'type_name': '综艺'},
    {'type_id': '4',  'type_name': '动漫'},
    {'type_id': '20', 'type_name': '短剧'},
]

def _fetch(url, timeout=8):
    try:
        r = _req.Request(url, headers={'User-Agent': UA, 'Referer': HOST + '/'})
        ctx = ssl._create_unverified_context()
        with _req.urlopen(r, timeout=timeout, context=ctx) as resp:
            raw = resp.read()
            if resp.headers.get('Content-Encoding') == 'gzip' or raw[:2] == b'\x1f\x8b':
                try: raw = gzip.decompress(raw)
                except Exception: pass
            return raw.decode('utf-8', 'ignore')
    except Exception:
        return ''

class Spider(_BaseSpider):
    name = 'HG影视'

    def init(self, extend=''):
        pass

    def getName(self):
        return self.name

    # ---- 兼容部分壳子的可选接口 ----
    def isVideoFormat(self, url):
        return any(x in (url or '') for x in ('.m3u8', '.mp4', '.flv', '.ts'))

    def manualVideoCheck(self):
        return False

    def _get(self, params):
        txt = _fetch(API + '?' + _parse.urlencode(params))
        try: return json.loads(txt)
        except Exception: return {}

    def _vod(self, v):
        return {
            'vod_id':      str(v.get('vod_id', '')),
            'vod_name':    v.get('vod_name', ''),
            'vod_pic':     v.get('vod_pic', ''),
            'vod_remarks': v.get('vod_remarks', ''),
        }

    # ---------- 首页 ----------
    def homeContent(self, filter=False):
        """
        关键：无论如何都要返回写死的 class，避免壳子导航栏空白。
        filters 显式给空字典，防止壳子自己补筛选 UI。
        """
        d = self._get({'ac': 'list'})
        return {
            'class':   CLASSES,
            'filters': {},          # 显式空，壳子就不会乱补筛选
            'list':    [self._vod(v) for v in (d.get('list') or [])],
        }

    def homeVideoContent(self):
        """独立首页推荐，不参与导航渲染，失败也不影响分类栏"""
        try:
            d = self._get({'ac': 'list'})
            return {'list': [self._vod(v) for v in (d.get('list') or [])]}
        except Exception:
            return {'list': []}

    # ---------- 分类 ----------
    def categoryContent(self, tid, pg, filter=False, extend=None):
        try:
            d = self._get({'ac': 'list', 't': tid, 'pg': pg})
            return {
                'list':      [self._vod(v) for v in (d.get('list') or [])],
                'page':      int(d.get('page', pg)),
                'pagecount': int(d.get('pagecount', 1)),
                'limit':     int(d.get('limit', 20)),
                'total':     int(d.get('total', 0)),
            }
        except Exception:
            return {'list': [], 'page': int(pg), 'pagecount': 1, 'limit': 20, 'total': 0}

    # ---------- 详情 ----------
    def detailContent(self, ids):
        try:
            _id = ids[0] if isinstance(ids, (list, tuple)) else ids
            d = self._get({'ac': 'detail', 'ids': _id})
            out = []
            for v in (d.get('list') or []):
                vod = self._vod(v)
                vod.update({
                    'type_name':    v.get('type_name', ''),
                    'vod_year':     str(v.get('vod_year', '')),
                    'vod_area':     v.get('vod_area', ''),
                    'vod_actor':    v.get('vod_actor', ''),
                    'vod_director': v.get('vod_director', ''),
                    'vod_content':  v.get('vod_content') or v.get('vod_blurb', ''),
                    'vod_play_from': v.get('vod_play_from', ''),
                    'vod_play_url':  v.get('vod_play_url', ''),
                })
                out.append(vod)
            return {'list': out}
        except Exception:
            return {'list': []}

    # ---------- 搜索 ----------
    def searchContent(self, key, quick=False, pg='1'):
        try:
            d = self._get({'ac': 'detail', 'wd': key, 'pg': pg})
            return {
                'list':      [self._vod(v) for v in (d.get('list') or [])],
                'page':      int(d.get('page', pg)),
                'pagecount': int(d.get('pagecount', 1)),
                'limit':     int(d.get('limit', 20)),
                'total':     int(d.get('total', 0)),
            }
        except Exception:
            return {'list': []}

    # ---------- 播放页地址提取 ----------
    def _extract_from_playpage(self, page_url):
        html = _fetch(page_url)
        if not html:
            return ''
        # 优先 player_aaaa 配置
        m = re.search(r'player_aaaa\s*=\s*(\{.*?\})\s*[;<]', html, re.S)
        if m:
            try:
                cfg = json.loads(m.group(1))
                url = cfg.get('url', '') or ''
                enc = str(cfg.get('encrypt', '0'))
                if url and enc == '1':
                    try: url = base64.b64decode(url).decode('utf-8', 'ignore')
                    except Exception: pass
                elif url and enc == '2':
                    try: url = _parse.unquote(url)
                    except Exception: pass
                if url.startswith('http'):
                    return url
            except Exception:
                pass
        # 兜底：从 HTML 里抠直链
        m = re.search(r'(https?://[^\s"\'<>\\]+\.(?:m3u8|mp4)[^\s"\'<>\\]*)', html)
        if m:
            return m.group(1).replace('\\/', '/')
        return ''

    # ---------- 播放 ----------
    def playerContent(self, flag, pid, vipFlags=None):
        pid = str(pid or '')
        header = {'User-Agent': UA, 'Referer': HOST + '/'}
        # 直链直接播
        if '.m3u8' in pid or '.mp4' in pid:
            return {'parse': 0, 'url': pid, 'header': header}
        # 尝试从播放页挖真实地址
        real = self._extract_from_playpage(pid)
        if real:
            return {'parse': 0, 'url': real, 'header': header}
        # 最后走解析接口
        return {'parse': 1, 'url': PARSE_API + pid, 'header': header}