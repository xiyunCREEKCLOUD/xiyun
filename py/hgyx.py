# HG影视 ios.hgyx.vip 苹果CMS采集接口 py源
import sys
sys.path.append('..')
try:
    from base.spider import Spider as _BaseSpider
except Exception:
    _BaseSpider = object
import json, urllib.request, urllib.parse

HOST = 'https://ios.hgyx.vip'
API = HOST + '/api.php/provide/vod/'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36'

class Spider(_BaseSpider):
    def init(self, extend=''):
        pass
    def getName(self):
        return 'HG影视'
    def _get(self, params):
        url = API + '?' + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={'User-Agent': UA, 'Referer': HOST + '/'})
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode('utf-8', 'ignore'))
    def _vod(self, v):
        return {'vod_id': str(v.get('vod_id','')), 'vod_name': v.get('vod_name',''),
                'vod_pic': v.get('vod_pic',''), 'vod_remarks': v.get('vod_remarks','')}
    def homeContent(self, filter=False):
        try:
            d = self._get({'ac': 'list'})
            classes = [{'type_id': str(c['type_id']), 'type_name': c['type_name']} for c in d.get('class', [])]
            return {'class': classes, 'list': [self._vod(v) for v in d.get('list', [])]}
        except Exception:
            return {'class': [{'type_id':'1','type_name':'影视片'},{'type_id':'2','type_name':'影视剧'},
                              {'type_id':'3','type_name':'综艺'},{'type_id':'4','type_name':'动漫'},
                              {'type_id':'20','type_name':'短剧'}], 'list': []}
    def homeVideoContent(self):
        d = self._get({'ac': 'list'})
        return {'list': [self._vod(v) for v in d.get('list', [])]}
    def categoryContent(self, tid, pg, filter=False, extend=None):
        d = self._get({'ac': 'detail', 't': tid, 'pg': pg})
        return {'list': [self._vod(v) for v in d.get('list', [])],
                'page': int(d.get('page', pg)), 'pagecount': int(d.get('pagecount', 1)),
                'limit': int(d.get('limit', 20)), 'total': int(d.get('total', 0))}
    def detailContent(self, ids):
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
    def searchContent(self, key, quick=False, pg='1'):
        d = self._get({'ac': 'detail', 'wd': key, 'pg': pg})
        return {'list': [self._vod(v) for v in d.get('list', [])],
                'page': int(d.get('page', pg)), 'pagecount': int(d.get('pagecount', 1)),
                'limit': int(d.get('limit', 20)), 'total': int(d.get('total', 0))}
    def playerContent(self, flag, pid, vipFlags=None):
        # pid 为 vod_play_url 里的播放地址, 多为 m3u8 直链
        return {'parse': 0 if '.m3u8' in pid or '.mp4' in pid else 1, 'url': pid,
                'header': {'User-Agent': UA, 'Referer': HOST + '/'}}
