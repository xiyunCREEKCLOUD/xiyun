# HG影视 ios.hgyx.vip 苹果CMS采集接口 py源
# -*- coding: utf-8 -*-
import sys, json, gzip, ssl
sys.path.append('..')
try:
    from base.spider import Spider as _BaseSpider
except Exception:
    _BaseSpider = object
from urllib import request as _req, parse as _parse

HOST = 'https://ios.hgyx.vip'
API = HOST + '/api.php/provide/vod/'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36'
CLASSES = [{'type_id':'1','type_name':'影视片'},{'type_id':'2','type_name':'影视剧'},
           {'type_id':'3','type_name':'综艺'},{'type_id':'4','type_name':'动漫'},
           {'type_id':'20','type_name':'短剧'}]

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
        return {'vod_id': str(v.get('vod_id','')), 'vod_name': v.get('vod_name',''),
                'vod_pic': v.get('vod_pic',''), 'vod_remarks': v.get('vod_remarks','')}
    def homeContent(self, filter=False):
        # 导航写死直接返回, 不等网络, 网络慢/失败也不影响出分类
        lst = []
        try:
            d = self._get({'ac': 'list'})
            lst = [self._vod(v) for v in d.get('list', [])]
        except Exception:
            lst = []
        return {'class': CLASSES, 'list': lst}
    def homeVideoContent(self):
        try:
            d = self._get({'ac': 'list'})
            return {'list': [self._vod(v) for v in d.get('list', [])]}
        except Exception:
            return {'list': []}
    def categoryContent(self, tid, pg, filter=False, extend=None):
        try:
            d = self._get({'ac': 'detail', 't': tid, 'pg': pg})
            return {'list': [self._vod(v) for v in d.get('list', [])],
                    'page': int(d.get('page', pg)), 'pagecount': int(d.get('pagecount', 1)),
                    'limit': int(d.get('limit', 20)), 'total': int(d.get('total', 0))}
        except Exception:
            return {'list': [], 'page': int(pg), 'pagecount': 1, 'limit': 20, 'total': 0}
    def detailContent(self, ids):
        try:
            d = self._get({'ac': 'detail', 'ids': ids[0] if isinstance(ids, (list, tuple)) else ids})
            out = []
            for v in d.get('list', []):
                vod = self._vod(v)
                vod.update({'type_name': v.get('type_name',''), 'vod_year': str(v.get('vod_year','')),
                            'vod_area': v.get('vod_area',''), 'vod_actor': v.get('vod_actor',''),
                            'vod_director': v.get('vod_director',''),
                            'vod_content': v.get('vod_content') or v.get('vod_blurb',''),
                            'vod_play_from': v.get('vod_play_from',''),
                            'vod_play_url': v.get('vod_play_url','')})
                out.append(vod)
            return {'list': out}
        except Exception:
            return {'list': []}
    def searchContent(self, key, quick=False, pg='1'):
        try:
            d = self._get({'ac': 'detail', 'wd': key, 'pg': pg})
            return {'list': [self._vod(v) for v in d.get('list', [])],
                    'page': int(d.get('page', pg)), 'pagecount': int(d.get('pagecount', 1)),
                    'limit': int(d.get('limit', 20)), 'total': int(d.get('total', 0))}
        except Exception:
            return {'list': []}
    def playerContent(self, flag, pid, vipFlags=None):
        pid = str(pid or '')
        return {'parse': 0 if '.m3u8' in pid or '.mp4' in pid else 1, 'url': pid,
                'header': {'User-Agent': UA, 'Referer': HOST + '/'}}
