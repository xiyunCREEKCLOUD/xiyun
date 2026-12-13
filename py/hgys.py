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
    {'type_id': '1', 'type_name': '电影'},
    {'type_id': '2', 'type_name': '电视剧'},
    {'type_id': '3', 'type_name': '综艺'},
    {'type_id': '4', 'type_name': '动漫'},
    {'type_id': '20', 'type_name': '短剧'}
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

    def _get(self, params):
        txt = _fetch(API + '?' + _parse.urlencode(params))
        try: return json.loads(txt)
        except Exception: return {}

    def _vod(self, v):
        return {
            'vod_id': str(v.get('vod_id', '')), 
            'vod_name': v.get('vod_name', ''),
            'vod_pic': v.get('vod_pic', ''), 
            'vod_remarks': v.get('vod_remarks', '')
        }

    def homeContent(self, filter=False):
        """
        首页内容。这里直接返回写死的分类，并绝对不返回 filters 字段，
        这样壳子就不会显示乱糟糟的筛选界面，Web 端也能正常渲染。
        """
        # 首页推荐数据请求
        d = self._get({'ac': 'list'})
        return {
            'class': CLASSES, 
            'list': [self._vod(v) for v in d.get('list', [])]
            # 注意：这里完全没有 'filters' 字段
        }

    def homeVideoContent(self):
        try:
            d = self._get({'ac': 'list'})
            return {'list': [self._vod(v) for v in d.get('list', [])]}
        except Exception:
            return {'list': []}

    def categoryContent(self, tid, pg, filter=False, extend=None):
        try:
            # 苹果CMS标准分类请求，不传多余的筛选参数
            d = self._get({'ac': 'list', 't': tid, 'pg': pg})
            return {
                'list': [self._vod(v) for v in d.get('list', [])],
                'page': int(d.get('page', pg)),
                'pagecount': int(d.get('pagecount', 1)),
                'limit': int(d.get('limit', 20)),
                'total': int(d.get('total', 0))
            }
        except Exception:
            return {'list': [], 'page': int(pg), 'pagecount': 1, 'limit': 20, 'total': 0}

    def detailContent(self, ids):
        try:
            d = self._get({'ac': 'detail', 'ids': ids[0] if isinstance(ids, (list, tuple)) else ids})
            out = []
            for v in d.get('list', []):
                vod = self._vod(v)
                vod.update({
                    'type_name': v.get('type_name', ''),
                    'vod_year': str(v.get('vod_year', '')),
                    'vod_area': v.get('vod_area', ''),
                    'vod_actor': v.get('vod_actor', ''),
                    'vod_director': v.get('vod_director', ''),
                    'vod_content': v.get('vod_content') or v.get('vod_blurb', ''),
                    'vod_play_from': v.get('vod_play_from', ''),
                    'vod_play_url': v.get('vod_play_url', '')
                })
                out.append(vod)
            return {'list': out}
        except Exception:
            return {'list': []}

    def searchContent(self, key, quick=False, pg='1'):
        try:
            d = self._get({'ac': 'detail', 'wd': key, 'pg': pg})
            return {
                'list': [self._vod(v) for v in d.get('list', [])],
                'page': int(d.get('page', pg)),
                'pagecount': int(d.get('pagecount', 1)),
                'limit': int(d.get('limit', 20)),
                'total': int(d.get('total', 0))
            }
        except Exception:
            return {'list': []}

    def _extract_from_playpage(self, page_url):
        """请求网页播放页，从 player_aaaa 变量或 HTML 中提取真实播放地址"""
        html = _fetch(page_url)
        if not html:
            return ''
        m = re.search(r'player_aaaa\s*=\s*(\{.*?\})\s*[;<]', html, re.S)
        if m:
            try:
                cfg = json.loads(m.group(1))
                url = cfg.get('url', '')
                if url:
                    if str(cfg.get('encrypt', '0')) == '1':
                        try: url = base64.b64decode(url).decode('utf-8', 'ignore')
                        except Exception: pass
                    if url.startswith('http'):
                        return url
            except Exception:
                pass
        m = re.search(r'(https?://[^\s"\'<>\\]+\.(?:m3u8|mp4)[^\s"\'<>\\]*)', html)
        if m:
            return m.group(1).replace('\\/', '/')
        return ''

    def playerContent(self, flag, pid, vipFlags=None):
        pid = str(pid or '')
        header = {'User-Agent': UA, 'Referer': HOST + '/'}
        if '.m3u8' in pid or '.mp4' in pid:
            return {'parse': 0, 'url': pid, 'header': header}
        real = self._extract_from_playpage(pid)
        if real:
            return {'parse': 0, 'url': real, 'header': header}
        return {'parse': 1, 'url': PARSE_API + pid, 'header': header}