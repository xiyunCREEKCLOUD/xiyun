# -*- coding: utf-8 -*-
# 可可影视 Spider — 兼容 FongMi/TV & WebHomeTV
# 基于 python-spider-guide 新规范编写
# 注意: 该站有 cdndefend 反爬, 需求解 SHA1 PoW 挑战
# QQ群：807916734
import sys
import re
import json
import time
import hashlib
import hmac
import base64
from urllib.parse import quote, unquote, urljoin
from concurrent.futures import ThreadPoolExecutor, as_completed

sys.path.append('..')

# ===== 兼容导入：FM有基类，PeekPro没有就自己定义 =====
try:
    from base.spider import Spider
except ImportError:
    import requests as rq

    class Spider:
        _session = rq.Session()

        def fetch(self, url, headers=None, **kw):
            kw.pop('timeout', None)
            r = self._session.get(url, headers=headers, timeout=15, **kw)
            r.encoding = 'utf-8'
            return r

        def set_cookie(self, name, value, domain, path='/'):
            self._session.cookies.set(name, value, domain=domain, path=path)

        def get_cookies(self):
            return self._session.cookies


class Spider(Spider):

    # ===== 站点配置 =====
    DOMAINS = [
        'https://www.kkys03.com',
    ]

    # 图片 CDN 域名（主站 /vod1/ 路径有 cdndefend，CDN 可直接访问）
    PIC_CDN = 'https://vres.cyscyy.com'

    host = ''

    UA = ('Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 '
          '(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36')

    # 搜索引擎线路过滤关键词
    SKIP_KEYWORDS = ('搜索', '百度', '搜狗', '神马', '360', 'baidu', 'google',
                     'sogou', 'kuaishou', '快手')

    # 水印文本（需从标题中过滤）
    WATERMARKS = ('可可影视-kekys.com', '可可影视 kekys.com', '可可影视',
                  'kkys01.com', 'kkys', 'kekys.com')

    # ===== 4K API 配置 =====
    # APP API 域名
    API_VCACHE = 'https://vcache.mjrlin.cn'
    # AES-256-CBC 解密密钥和 IV (从 kkys.min.js KKYS.Settings.KEYS 提取)
    API_AES_KEY = b'ayt5wy5afwmwrpb19k9s3psx3dymyd0n'
    API_AES_IV = b'b3t069ijy7pirw0j'
    # HMAC-SHA1 签名密钥 (从 kkys.min.js KKYS.Settings.HASH 提取)
    API_HASH = 'te@9fs#5tbf8#dx7zw8nx'
    # 设备信息
    API_APP_ID = 'kkdy'
    API_DEVICE_ID = 'd2c2f3345d9b2b12'
    API_DEVICE_CREATED_AT = '1785930051138'
    # APP 请求头
    API_UA = ('com.kkdyC1V260805.T180309/3.5.0 Dalvik/2.1.0 '
              '(Linux; U; Android 11; KB2000 Build/RP1A.201005.001)')

    # ===== 父分类 =====
    classes = [
        {'type_name': '电影', 'type_id': '1'},
        {'type_name': '连续剧', 'type_id': '2'},
        {'type_name': '动漫', 'type_id': '3'},
        {'type_name': '综艺纪录', 'type_id': '4'},
        {'type_name': '短剧', 'type_id': '6'},
    ]

    # ===== 筛选器 =====
    # URL格式: /show/{type}-{genre}-{area}-{lang}-{year}-{sort}-{page}.html
    # sort值: 2=最新, 3=最热, 4=评分 (默认3)
    filters = {
        '1': [
            {'key': 'genre', 'name': '类型', 'value': [
                {'n': '全部', 'v': ''},
                {'n': '剧情', 'v': '剧情'},
                {'n': '喜剧', 'v': '喜剧'},
                {'n': '动作', 'v': '动作'},
                {'n': '爱情', 'v': '爱情'},
                {'n': '恐怖', 'v': '恐怖'},
                {'n': '惊悚', 'v': '惊悚'},
                {'n': '犯罪', 'v': '犯罪'},
                {'n': '科幻', 'v': '科幻'},
                {'n': '悬疑', 'v': '悬疑'},
                {'n': '奇幻', 'v': '奇幻'},
                {'n': '冒险', 'v': '冒险'},
                {'n': '战争', 'v': '战争'},
                {'n': '历史', 'v': '历史'},
                {'n': '古装', 'v': '古装'},
                {'n': '家庭', 'v': '家庭'},
                {'n': '传记', 'v': '传记'},
                {'n': '武侠', 'v': '武侠'},
                {'n': '歌舞', 'v': '歌舞'},
                {'n': '短片', 'v': '短片'},
                {'n': '动画', 'v': '动画'},
                {'n': '儿童', 'v': '儿童'},
                {'n': '职场', 'v': '职场'},
            ]},
            {'key': 'area', 'name': '地区', 'value': [
                {'n': '全部', 'v': ''},
                {'n': '中国大陆', 'v': '中国大陆'},
                {'n': '中国香港', 'v': '中国香港'},
                {'n': '中国台湾', 'v': '中国台湾'},
                {'n': '美国', 'v': '美国'},
                {'n': '日本', 'v': '日本'},
                {'n': '韩国', 'v': '韩国'},
                {'n': '英国', 'v': '英国'},
                {'n': '法国', 'v': '法国'},
                {'n': '德国', 'v': '德国'},
                {'n': '印度', 'v': '印度'},
                {'n': '泰国', 'v': '泰国'},
                {'n': '其他', 'v': '其他'},
            ]},
            {'key': 'year', 'name': '年份', 'value': [
                {'n': '全部', 'v': ''},
                {'n': '2026', 'v': '2026'},
                {'n': '2025', 'v': '2025'},
                {'n': '2024', 'v': '2024'},
                {'n': '2023', 'v': '2023'},
                {'n': '2022', 'v': '2022'},
                {'n': '2021', 'v': '2021'},
                {'n': '2020', 'v': '2020'},
                {'n': '2019', 'v': '2019'},
                {'n': '2018', 'v': '2018'},
            ]},
            {'key': 'by', 'name': '排序', 'value': [
                {'n': '最热', 'v': '3'},
                {'n': '最新', 'v': '2'},
                {'n': '评分', 'v': '4'},
            ]},
        ],
        '2': [
            {'key': 'genre', 'name': '类型', 'value': [
                {'n': '全部', 'v': ''},
                {'n': '国产剧', 'v': '国产剧'},
                {'n': '港剧', 'v': '港剧'},
                {'n': '韩剧', 'v': '韩剧'},
                {'n': '日剧', 'v': '日剧'},
                {'n': '欧美剧', 'v': '欧美剧'},
                {'n': '泰剧', 'v': '泰剧'},
                {'n': '台剧', 'v': '台剧'},
                {'n': '短剧', 'v': '短剧'},
            ]},
            {'key': 'area', 'name': '地区', 'value': [
                {'n': '全部', 'v': ''},
                {'n': '中国大陆', 'v': '中国大陆'},
                {'n': '中国香港', 'v': '中国香港'},
                {'n': '中国台湾', 'v': '中国台湾'},
                {'n': '美国', 'v': '美国'},
                {'n': '日本', 'v': '日本'},
                {'n': '韩国', 'v': '韩国'},
                {'n': '英国', 'v': '英国'},
                {'n': '其他', 'v': '其他'},
            ]},
            {'key': 'year', 'name': '年份', 'value': [
                {'n': '全部', 'v': ''},
                {'n': '2026', 'v': '2026'},
                {'n': '2025', 'v': '2025'},
                {'n': '2024', 'v': '2024'},
                {'n': '2023', 'v': '2023'},
                {'n': '2022', 'v': '2022'},
                {'n': '2021', 'v': '2021'},
                {'n': '2020', 'v': '2020'},
            ]},
            {'key': 'by', 'name': '排序', 'value': [
                {'n': '最热', 'v': '3'},
                {'n': '最新', 'v': '2'},
                {'n': '评分', 'v': '4'},
            ]},
        ],
        '3': [
            {'key': 'area', 'name': '地区', 'value': [
                {'n': '全部', 'v': ''},
                {'n': '中国大陆', 'v': '中国大陆'},
                {'n': '日本', 'v': '日本'},
                {'n': '美国', 'v': '美国'},
                {'n': '韩国', 'v': '韩国'},
                {'n': '其他', 'v': '其他'},
            ]},
            {'key': 'year', 'name': '年份', 'value': [
                {'n': '全部', 'v': ''},
                {'n': '2026', 'v': '2026'},
                {'n': '2025', 'v': '2025'},
                {'n': '2024', 'v': '2024'},
                {'n': '2023', 'v': '2023'},
                {'n': '2022', 'v': '2022'},
                {'n': '2021', 'v': '2021'},
                {'n': '2020', 'v': '2020'},
            ]},
            {'key': 'by', 'name': '排序', 'value': [
                {'n': '最热', 'v': '3'},
                {'n': '最新', 'v': '2'},
                {'n': '评分', 'v': '4'},
            ]},
        ],
        '4': [
            {'key': 'year', 'name': '年份', 'value': [
                {'n': '全部', 'v': ''},
                {'n': '2026', 'v': '2026'},
                {'n': '2025', 'v': '2025'},
                {'n': '2024', 'v': '2024'},
                {'n': '2023', 'v': '2023'},
                {'n': '2022', 'v': '2022'},
                {'n': '2021', 'v': '2021'},
                {'n': '2020', 'v': '2020'},
            ]},
            {'key': 'by', 'name': '排序', 'value': [
                {'n': '最热', 'v': '3'},
                {'n': '最新', 'v': '2'},
                {'n': '评分', 'v': '4'},
            ]},
        ],
        '6': [
            {'key': 'year', 'name': '年份', 'value': [
                {'n': '全部', 'v': ''},
                {'n': '2026', 'v': '2026'},
                {'n': '2025', 'v': '2025'},
                {'n': '2024', 'v': '2024'},
                {'n': '2023', 'v': '2023'},
            ]},
            {'key': 'by', 'name': '排序', 'value': [
                {'n': '最热', 'v': '3'},
                {'n': '最新', 'v': '2'},
                {'n': '评分', 'v': '4'},
            ]},
        ],
    }

    # ===== 初始化 =====
    def init(self, extend=""):
        self.host = self.DOMAINS[0]
        self.header = {
            'User-Agent': self.UA,
            'Referer': self.host + '/',
        }
        self._home_cache = []
        self._home_cache_time = 0
        self._cdndefend_cookie = None
        self._search_token = None
        self._search_token_time = 0
        # 4K API 缓存: {vodId: {'sources': [...], 'time': ts}}
        self._api_detail_cache = {}
        self._probe_domain()

    def getName(self):
        return '可可影视'

    def isVideoFormat(self, url):
        pass

    def manualVideoCheck(self):
        pass

    def destroy(self):
        pass

    # ===== 多域名探测与切换 =====
    def _probe_domain(self):
        for domain in self.DOMAINS:
            try:
                te