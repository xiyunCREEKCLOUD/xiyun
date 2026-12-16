# -*- coding: utf-8 -*-
"""
cilixiong.org（磁力熊）纯磁力源

只保留详情页【磁力下载地址】区块里的 magnet 链接，
在线播放（jx.php iframe）一律不取。
磁力交给壳子（FongMi 自带 P2P 下载），playerContent 只回 parse:0 + 磁力地址。
配置全在本文件常量里，ext 留空对象即可。
"""

from base.spider import Spider as BaseSpider
from html import unescape as _unescape
import json
import re
import time
import threading
import urllib.parse

# ======================== 站点 ========================
SITE = "https://www.cilixiong.org"
UA_PC = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
         "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

MIN_GAP = 0.6
PAGE_SIZE = 20
TTL_LIST = 90 * 1000
TTL_DETAIL = 5 * 60 * 1000
TTL_SEARCH = 3 * 60 * 1000

# ======================== 分类 ========================
CATEGORIES = [
    {"type_id": "movie", "type_name": "电影"},
    {"type_id": "drama", "type_name": "剧集"},
    {"type_id": "top250", "type_name": "豆瓣电影Top250"},
    {"type_id": "s/imdbtop250", "type_name": "IMDB Top250"},
    {"type_id": "s/suspense", "type_name": "高分悬疑片"},
    {"type_id": "s/comedy", "type_name": "高分喜剧片"},
    {"type_id": "s/biopic", "type_name": "高分传记片"},
    {"type_id": "s/romance", "type_name": "高分爱情片"},
    {"type_id": "s/crime", "type_name": "高分犯罪片"},
    {"type_id": "s/horror", "type_name": "高分恐怖片"},
    {"type_id": "s/adventure", "type_name": "高分冒险片"},
    {"type_id": "s/martial", "type_name": "高分武侠片"},
    {"type_id": "s/fantasy", "type_name": "高分奇幻片"},
    {"type_id": "s/history", "type_name": "高分历史片"},
    {"type_id": "s/war", "type_name": "高分战争片"},
    {"type_id": "s/musical", "type_name": "高分歌舞片"},
    {"type_id": "s/disaster", "type_name": "高分灾难片"},
    {"type_id": "s/erotic", "type_name": "高分情色片"},
    {"type_id": "s/west", "type_name": "高分西部片"},
    {"type_id": "s/music", "type_name": "高分音乐片"},
    {"type_id": "s/sci-fi", "type_name": "高分科幻片"},
    {"type_id": "s/action", "type_name": "高分动作片"},
    {"type_id": "s/animation", "type_name": "高分动画片"},
    {"type_id": "s/documentary", "type_name": "高分纪录片"},
    {"type_id": "s/unpopular", "type_name": "冷门佳片"},
]

# 筛选条件取自站点 /movie/、/drama/ 的 sort-box 链接
_FILTER_TYPES = [
    ("0", "全部"), ("1", "剧情"), ("2", "喜剧"), ("3", "惊悚"), ("4", "动作"),
    ("5", "爱情"), ("6", "犯罪"), ("7", "恐怖"), ("8", "冒险"), ("9", "悬疑"),
    ("10", "科幻"), ("11", "家庭"), ("12", "奇幻"), ("13", "动画"), ("14", "战争"),
    ("15", "历史"), ("16", "传记"), ("17", "音乐"), ("18", "歌舞"), ("19", "运动"),
    ("20", "西部"), ("21", "灾难"), ("22", "古装"), ("23", "情色"), ("24", "同性"),
    ("25", "儿童"), ("26", "纪录片"),
]
_FILTER_AREAS = [
    ("0", "全部"), ("1", "大陆"), ("2", "香港"), ("3", "台湾"), ("4", "美国"),
    ("5", "日本"), ("6", "韩国"), ("7", "英国"), ("8", "法国"), ("9", "德国"),
    ("10", "印度"), ("11", "泰国"), ("12", "丹麦"), ("13", "瑞典"), ("14", "巴西"),
    ("15", "加拿大"), ("16", "俄罗斯"), ("17", "意大利"), ("18", "比利时"), ("19", "爱尔兰"),
    ("20", "西班牙"), ("21", "澳大利亚"), ("22", "波兰"), ("23", "土耳其"), ("24", "越南"),
]


def _build_filters():
    return [
        {"key": "type", "name": "类型", "init": "0",
         "value": [{"n": n, "v": v} for v, n in _FILTER_TYPES]},
        {"key": "area", "name": "地区", "init": "0",
         "value": [{"n": n, "v": v} for v, n in _FILTER_AREAS]},
    ]


# 公共 Tracker：逐个 announce 实测返回 bencode（HTTP 200）
TRACKERS = [
    # 磁力熊 / 6V 两个站点种子实测均稳定返回 peer（HTTP 200 + bencode）
    "http://tracker.opentrackr.org:1337/announce",
    "http://tracker.qu.ax:6969/announce",
    "http://tracker.dler.com:6969/announce",
    "http://tracker.dler.org:6969/announce",
    "http://tracker4.itzmx.com:2710/announce",
    "http://tracker.renfei.net:8080/announce",
    "http://tracker.dhitechnical.com:6969/announce",
    "http://tracker.23794.top:6969/announce",
]

# 搜索：EmpireCMS 搜索入口，POST 后 302 到 result/?searchid=xxx
SEARCH_URL = "/e/search/index.php"
SEARCH_DATA = {"classid": "1,2", "show": "title", "tempid": "1"}
SEARCH_RESULT_URL = "/e/search/result/index.php?page=%d&searchid=%s"

_MAGNET_RE = re.compile(r'<a[^>]+href="(magnet:\?[^"]+)"[^>]*>([\s\S]*?)</a>', re.I)
_BTIH_RE = re.compile(r"xt=urn:btih:([0-9a-zA-Z]{32,40})", re.I)
_SIZE_RE = re.compile(r"\[([0-9.]+\s*[KMGT]i?B?)\]\s*$", re.I)


class Spider(BaseSpider):

    # ======================== 初始化 ========================
    def init(self, extend=""):
        self._cacheLock = threading.Lock()
        self._thrLock = threading.Lock()
        self._lastReq = 0.0
        self._homeCache = {}
        self._listCache = {}
        self._detailCache = {}
        self._searchCache = {}
        self._sidCache = {}
        return ""

    # ======================== 基础工具 ========================
    @staticmethod
    def _strip(s):
        s = _unescape(re.sub(r"<[^>]+>", " ", str(s or "")))
        return re.sub(r"\s+", " ", s).strip()

    @staticmethod
    def _rich_text(s):
        s = re.sub(r"<br\s*/?>", "\n", str(s or ""), flags=re.I)
        s = re.sub(r"</(?:p|div)>", "\n", s, flags=re.I)
        s = _unescape(re.sub(r"<[^>]+>", "", s))
        lines = [ln.strip(" \t\r\n\u3000") for ln in s.split("\n")]
        return "\n".join([ln for ln in lines if ln]).strip()

    @staticmethod
    def _pick(pattern, s):
        m = re.search(pattern, s or "")
        return (m.group(1) or "").strip() if m else ""

    @staticmethod
    def _abs(u):
        u = _unescape(str(u or "").strip())
        if not u:
            return ""
        if u.startswith("//"):
            return "https:" + u
        if re.match(r"^https?://", u, re.I):
            return u
        return SITE + (u if u.startswith("/") else "/" + u)

    @staticmethod
    def _decode(c):
        if c is None:
            return ""
        if isinstance(c, str):
            return c
        try:
            return c.decode("utf-8")
        except Exception:
            return ""

    @staticmethod
    def _pg(pg):
        s = str(pg if pg is not None else "").strip()
        return int(s) if re.match(r"^\d+$", s) and int(s) > 0 else 1

    @staticmethod
    def _digits(v):
        s = str(v if v is not None else "").strip()
        return s if re.match(r"^\d+$", s) else "0"

    @staticmethod
    def _extend_map(extend):
        if isinstance(extend, dict):
            return extend
        if isinstance(extend, str) and extend.strip():
            try:
                v = json.loads(extend)
                return v if isinstance(v, dict) else {}
            except Exception:
                return {}
        return {}

    @staticmethod
    def _ep_title(name):
        return str(name).replace("$", "＄").replace("#", "＃").strip()

    @staticmethod
    def _header(resp, name):
        hdrs = (resp or {}).get("headers") or {}
        if not isinstance(hdrs, dict):
            return ""
        want = name.lower()
        for k, v in hdrs.items():
            if str(k).lower() == want:
                if isinstance(v, (list, tuple)):
                    return str(v[0]) if v else ""
                return str(v or "")
        return ""

    @staticmethod
    def _has_list_container(html):
        return "row-cols-2 row-cols-lg-4 align-items-stretch" in (html or "")

    @staticmethod
    def _message(html):
        m = re.search(r"<h5[^>]*>\s*信息提示\s*</h5>\s*<p[^>]*>([\s\S]*?)</p>", html or "")
        return Spider._strip(m.group(1)) if m else ""

    def _cache_get(self, cache, key, ttl):
        with self._cacheLock:
            v = cache.get(key)
            if v and time.time() * 1000 - v["t"] < ttl:
                return v["v"]
            return None

    def _cache_set(self, cache, key, val, cap=0):
        with self._cacheLock:
            cache[key] = {"t": time.time() * 1000, "v": val}
            if cap and len(cache) > cap:
                try:
                    oldest = min(cache.items(), key=lambda kv: kv[1].get("t", 0))[0]
                    if oldest != key:
                        cache.pop(oldest, None)
                except Exception:
                    pass

    # ======================== 网络层 ========================
    def _throttle(self):
        with self._thrLock:
            gap = time.time() - self._lastReq
            if gap < MIN_GAP:
                time.sleep(MIN_GAP - gap)
            self._lastReq = time.time()

    def _send(self, url, opt=None):
        opt = opt or {}
        self._throttle()
        headers = {"User-Agent": UA_PC, "Referer": SITE + "/"}
        headers.update(opt.get("headers") or {})
        o = {"headers": headers, "timeout": 15000}
        for k in ("method", "postType", "data", "redirect"):
            if k in opt:
                o[k] = opt[k]
        try:
            resp = self.net.req(url, o) or {}
        except Exception as ex:
            raise RuntimeError("请求失败 %s: %s" % (url, ex))
        if resp.get("error"):
            raise RuntimeError("请求失败 %s: %s" % (url, resp.get("error")))
        return resp, self._decode(resp.get("content"))

    def _request(self, url, opt=None):
        resp, text = self._send(url, opt)
        code = resp.get("code")
        if not isinstance(code, int) or code < 200 or code >= 300:
            raise RuntimeError("HTTP %s %s" % (code, url))
        return text, resp

    def _get(self, url):
        return self._request(url)[0]

    def _page(self, url):
        html = self._get(url)
        if not html or len(html) < 1500:
            raise RuntimeError("站点返回空页（可能被限流）：%s" % url)
        return html

    # ======================== 列表解析 ========================
    def _parse_cards(self, html):
        out = []
        seen = set()
        for m in re.finditer(r'<a href="/((?:movie|drama)/\d+\.html)">([\s\S]*?)</a>', html or ""):
            vid, inner = m.group(1), m.group(2)
            if 'class="card-img"' not in inner or vid in seen:
                continue
            name = self._strip(self._pick(r"<h2[^>]*>([\s\S]*?)</h2>", inner))
            if not name:
                continue
            pic = self._pick(r'''class="card-img" style="background-image:\s*url\(\s*['"]?([^'")]+)['"]?\s*\)''', inner)
            rank = self._strip(self._pick(r'<span class="rank[^"]*">([\s\S]*?)</span>', inner))
            year = self._strip(self._pick(r'<li class="d-flex align-items-center small">([\s\S]*?)</li>', inner))
            if not re.match(r"^\d{4}$", year):
                year = ""
            seen.add(vid)
            out.append({
                "vod_id": vid,
                "vod_name": name,
                "vod_pic": self._abs(pic),
                "vod_remarks": rank,
                "vod_year": year,
                "style": {"type": "rect", "ratio": 0.75},
            })
        return out

    @staticmethod
    def _page_count(html, cur):
        s = html or ""
        nums_filter = [int(x) for x in re.findall(r'href="/\d+-\d+-\d+-(\d+)\.html"', s)]
        if nums_filter:
            return max([cur, max(nums_filter) + 1])
        nums_index = [int(x) for x in re.findall(r'href="[^"]*index_(\d+)\.html"', s)]
        if nums_index:
            return max([cur, max(nums_index)])
        return cur

    def _cat_url(self, tid, pg, ext):
        tid = str(tid or "").strip().strip("/")
        if tid in ("movie", "drama"):
            cls = "1" if tid == "movie" else "2"
            return "%s/%s-%s-%s-%d.html" % (
                SITE, cls, self._digits(ext.get("type")), self._digits(ext.get("area")), pg - 1)
        if tid == "top250" or re.match(r"^s/[a-z0-9-]+$", tid):
            base = SITE + "/" + tid + "/"
            return base if pg <= 1 else base + "index_%d.html" % pg
        raise RuntimeError("未知分类：%s" % tid)

    # ======================== 入口：首页 / 分类 ========================
    def _home_html(self):
        html = self._cache_get(self._homeCache, "home", 60 * 1000)
        if html is None:
            html = self._page(SITE + "/")
            if not self._has_list_container(html):
                raise RuntimeError("首页结构异常：%s/" % SITE)
            self._cache_set(self._homeCache, "home", html, 1)
        return html

    def homeContent(self, filter):
        res = {"class": [dict(c) for c in CATEGORIES]}
        if filter:
            res["filters"] = {tid: [dict(f, value=[dict(v) for v in f["value"]])
                                    for f in _build_filters()]
                              for tid in ("movie", "drama")}
        else:
            res["filters"] = {}
        return res

    def homeVideoContent(self):
        try:
            return {"list": self._parse_cards(self._home_html())[:24]}
        except Exception as ex:
            self.log("首页推荐获取失败：%s" % ex)
            return {"list": []}

    def categoryContent(self, tid, pg, filter, extend):
        p = self._pg(pg)
        ext = self._extend_map(extend)
        url = self._cat_url(tid, p, ext)
        html = self._cache_get(self._listCache, url, TTL_LIST)
        if html is None:
            html = self._page(url)
            if not self._has_list_container(html):
                raise RuntimeError("分类页结构异常：%s" % url)
            self._cache_set(self._listCache, url, html, 60)
        items = self._parse_cards(html)
        pc = self._page_count(html, p)
        return {"list": items, "page": p, "pagecount": pc, "limit": PAGE_SIZE}

    # ======================== 入口：搜索 ========================
    def _search_once(self, kw):
        sid = self._cache_get(self._sidCache, kw, TTL_SEARCH)
        if sid:
            return sid, None
        data = dict(SEARCH_DATA)
        data["keyboard"] = kw
        resp, body = self._send(SITE + SEARCH_URL, {
            "method": "post", "postType": "form", "data": data, "redirect": 0,
            "headers": {"Content-Type": "application/x-www-form-urlencoded",
                        "Referer": SITE + "/"},
        })
        code = resp.get("code")
        loc = self._header(resp, "location")
        sid = self._pick(r"searchid=(\d+)", loc)
        if not sid:
            sid = self._pick(r"searchid=(\d+)", body)
        if sid:
            self._cache_set(self._sidCache, kw, sid, 100)
            return sid, None
        if code == 200:
            return None, body
        if isinstance(code, int) and 300 <= code < 400:
            if body and ("找到" in body or "信息提示" in body):
                return None, body
            raise RuntimeError("搜索跳转异常：HTTP %s %s" % (code, kw))
        raise RuntimeError("搜索请求失败：HTTP %s %s" % (code, kw))

    def searchContent(self, key, quick, pg="1"):
        p = self._pg(pg)
        kw = (key or "").strip()
        if not kw:
            return {"list": [], "page": p, "pagecount": 1, "limit": PAGE_SIZE, "total": 0}
        ck = kw + "::" + str(p)
        cached = self._cache_get(self._searchCache, ck, TTL_SEARCH)
        if cached is not None:
            return cached

        sid, html = self._search_once(kw)
        if sid:
            url = SITE + (SEARCH_RESULT_URL % (p - 1, sid))
            html = self._cache_get(self._listCache, url, TTL_LIST)
            if html is None:
                html = self._page(url)
                self._cache_set(self._listCache, url, html, 60)
        else:
            msg = self._message(html)
            if msg and "没有搜索到" in msg:
                res = {"list": [], "page": p, "pagecount": 1, "limit": PAGE_SIZE, "total": 0, "msg": msg}
                self._cache_set(self._searchCache, ck, res, 80)
                return res
            if msg:
                raise RuntimeError(msg)
            if not ("搜索结果" in (html or "") and "找到" in (html or "")):
                raise RuntimeError("搜索响应异常：%s" % kw)
            if p > 1:
                sid2 = self._pick(r"searchid=(\d+)", html)
                if not sid2:
                    raise RuntimeError("搜索分页缺少 searchid：%s" % kw)
                url = SITE + (SEARCH_RESULT_URL % (p - 1, sid2))
                html = self._page(url)

        if not self._has_list_container(html):
            raise RuntimeError("搜索结果页结构异常：%s" % kw)
        m = re.search(r"找到\s*(\d+)\s*条", html) or re.search(r'title="总数">\s*(\d+)\s*<', html)
        if not m:
            raise RuntimeError("搜索结果缺少总数：%s" % kw)
        total = int(m.group(1))
        pc = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
        items = self._parse_cards(html) if p <= pc else []
        if p <= pc and total > 0 and not items:
            raise RuntimeError("搜索结果页无条目：%s 第 %d 页" % (kw, p))
        res = {"list": items, "page": p, "pagecount": pc, "limit": PAGE_SIZE, "total": total}
        if items or total == 0:
            self._cache_set(self._searchCache, ck, res, 80)
        return res

    # ======================== 入口：详情 ========================
    def _field(self, block, label):
        m = re.search(r"<p[^>]*>\s*" + re.escape(label) + r"[：:]\s*([\s\S]*?)</p>", block or "")
        return self._strip(m.group(1)) if m else ""

    def _magnets(self, seg):
        out = []
        seen = set()
        for href, text in _MAGNET_RE.findall(seg or ""):
            href = _unescape(href).replace("&amp;", "&")
            mb = _BTIH_RE.search(href)
            if not mb:
                continue
            btih = mb.group(1)
            if btih.upper() in seen:
                continue
            seen.add(btih.upper())
            label = self._strip(text)
            size = ""
            m = _SIZE_RE.search(label)
            if m:
                size = m.group(1).replace(" ", "")
                label = label[:m.start()].strip()
            if not label:
                label = "磁力 %s" % btih[:8]
            out.append((btih, size, label))
        return out

    def _detail_one(self, raw):
        vid = str(raw or "").strip().lstrip("/")
        if not re.match(r"^(movie|drama)/\d+\.html$", vid):
            raise RuntimeError("非法详情 id：%s" % vid)
        url = SITE + "/" + vid
        html = self._cache_get(self._detailCache, vid, TTL_DETAIL)
        if html is None:
            html = self._page(url)
            if 'class="mv_detail' not in html:
                raise RuntimeError("详情页结构异常：%s" % url)
            self._cache_set(self._detailCache, vid, html, 40)

        mb = re.search(r'<div class="mv_detail[^"]*">([\s\S]*?)</div>', html)
        if not mb:
            raise RuntimeError("详情页缺信息区：%s" % url)
        info = mb.group(1)
        name = self._strip(self._pick(r"<h1>([\s\S]*?)</h1>", info))
        if not name:
            raise RuntimeError("详情页缺片名：%s" % url)
        pic = self._abs(self._pick(r'<img class="rounded-2"[^>]+src="([^"]+)"', html))
        score = self._strip(self._pick(r'<span class="db_rank">([\s\S]*?)</span>', info))
        release = self._field(info, "上映日期")
        genre_raw = self._field(info, "类型")
        genres = [x.strip() for x in genre_raw.split("|") if x.strip()]
        area = self._field(info, "上映地区")
        actor = self._field(info, "主演")
        updated = self._field(info, "最后更新于")

        ib = re.search(r'<div class="mv_card_box">([\s\S]*?)</div>', html)
        if not ib:
            raise RuntimeError("详情页缺简介区：%s" % url)
        intro = self._rich_text(ib.group(1))

        di = html.find('class="mv_down')
        if di < 0:
            raise RuntimeError("详情页缺下载区：%s" % url)
        magnets = self._magnets(html[di:])

        eps = []
        used = {}
        for btih, size, label in magnets:
            title = ("[%s] %s" % (size, label)) if size else label
            title = self._ep_title(title)
            if title in used:
                used[title] += 1
                title = "%s %d" % (title, used[title])
            else:
                used[title] = 1
            eps.append("%s$mg|%s" % (title, btih))

        year = ""
        ym = re.search(r"(\d{4})", release)
        if ym:
            year = ym.group(1)

        content = intro
        if eps:
            play_from = "磁力"
            play_url = "#".join(eps)
        else:
            play_from = ""
            play_url = ""
            content = "本片暂无磁力链接" + ("\n" + intro if intro else "")

        vod = {
            "vod_id": vid,
            "vod_name": name,
            "vod_pic": pic,
            "vod_year": year,
            "vod_area": area,
            "vod_remarks": ("豆瓣 %s" % score) if score else updated,
            "vod_actor": actor,
            "vod_director": "",
            "vod_content": content,
            "type_name": genres[0] if genres else "",
            "vod_play_from": play_from,
            "vod_play_url": play_url,
        }
        if eps:
            vod["vod_play_id"] = "mg|" + magnets[0][0]
        return vod

    def detailContent(self, ids):
        raws = ids if isinstance(ids, list) else [ids]
        if not raws:
            return {"list": []}
        return {"list": [self._detail_one(raw) for raw in raws]}

    # ======================== 入口：播放 ========================
    def playerContent(self, flag, id, vipFlags=None):
        parts = str(id or "").split("|")
        if len(parts) != 2 or parts[0] != "mg":
            raise RuntimeError("非法播放值：%s" % str(id)[:40])
        btih = parts[1].strip()
        if not re.match(r"^[0-9a-zA-Z]{32,40}$", btih):
            raise RuntimeError("非法 btih：%s" % btih)
        url = "magnet:?xt=urn:btih:" + btih
        for t in TRACKERS:
            url += "&tr=" + urllib.parse.quote(t, safe=":/")
        return {"parse": 0, "url": url, "header": {}}

    def destroy(self):
        with self._cacheLock:
            self._homeCache = {}
            self._listCache = {}
            self._detailCache = {}
            self._searchCache = {}
            self._sidCache = {}
        return None