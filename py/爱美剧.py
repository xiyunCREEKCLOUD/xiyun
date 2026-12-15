# -*- coding: utf-8 -*-
"""
爱美剧 · TVBox Python 源
网站：https://aimeiju3.com
支持：首页、分类、网站筛选、搜索、详情、多线路选集、播放。
仅用标准库 + BeautifulSoup；抓取与解析均沿用通用网页爬取写法。
"""

import base64
import gzip
import http.cookiejar
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor

try:
    from bs4 import BeautifulSoup
except Exception:
    BeautifulSoup = None

try:
    from base.spider import Spider as BaseSpider
except ImportError:
    class BaseSpider(object):
        pass

SITE = "https://aimeiju3.com"
UA = "Mozilla/5.0 (Linux; Android 11) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36"
TIMEOUT = 8

CATEGORIES = [
    ("1", "电影"), ("2", "连续剧"), ("126", "短剧"),
    ("4", "动漫"), ("3", "综艺"),
]
# 筛选路径共 12 段：tid-class-area-by-lang-letter-year-state-page-...
FILTER_NAMES = {"剧情": "class", "地区": "area", "年份": "year",
                "语言": "lang", "排序": "by"}
FILTER_SLOTS = {"area": 1, "by": 2, "class": 3, "lang": 4, "year": 11}
PAGE_SLOT = 8


def _https(url):
    url = str(url or "").strip()
    return "https://" + url[7:] if url.startswith("http://") else url


def _abs(value, base=""):
    return urllib.parse.urljoin(base or SITE + "/", str(value or "").strip())


def _text(node):
    return node.get_text(" ", strip=True) if node is not None else ""


def _path(url):
    return urllib.parse.urlsplit(str(url)).path.lower()


class Spider(BaseSpider):

    VERSION = "爱美剧 v1.0"

    def __init__(self):
        if BaseSpider is not object:
            try:
                BaseSpider.__init__(self)
            except Exception:
                pass
        self.host = SITE
        self.inited = False
        self.last_error = ""
        self._det_cache = {}
        self._cache_at = 0
        self._cache = {}
        self._blocked = {}
        self._lock = threading.RLock()
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def getName(self):
        return "爱美剧┃[py]"

    def init(self, extend=""):
        if self.inited:
            return
        if isinstance(extend, str) and extend.startswith("http"):
            self.host = extend.rstrip("/")
        self.inited = True
        return None

    def _note(self, error):
        self.last_error = str(error)
        try:
            self.log("[爱美剧] " + self.last_error)
        except Exception:
            pass

    def _request(self, url, ref=""):
        headers = {"User-Agent": UA, "Referer": ref or self.host + "/",
                   "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
                   "Accept-Encoding": "gzip, deflate"}
        request = urllib.request.Request(url, headers=headers)
        with self._opener.open(request, timeout=TIMEOUT) as response:
            raw = response.read(8 * 1024 * 1024)
            encoding = (response.headers.get("Content-Encoding") or "").lower()
            if encoding == "gzip":
                raw = gzip.decompress(raw)
            elif encoding == "deflate":
                try:
                    raw = zlib.decompress(raw)
                except zlib.error:
                    raw = zlib.decompress(raw, -zlib.MAX_WBITS)
            charset = response.headers.get_content_charset() or "utf-8"
            if charset.lower() in ("gbk", "gb2312"):
                charset = "gb18030"
            return raw.decode(charset, errors="replace")

    def _fetch(self, path, ttl=120, ref=""):
        url = _abs(path, self.host + "/")
        parts = urllib.parse.urlsplit(url)
        scope = (parts.netloc, parts.path.strip("/").split("/")[0])
        now = time.time()
        with self._lock:
            cached = self._cache.get(url)
            if ttl and cached and now - cached[0] < ttl:
                return cached[1]
            if now - self._blocked.get(scope, -1000) < 180:
                raise IOError("该页面暂不可访问，稍后重试")
        try:
            result = self._request(url, ref or self.host + "/")
        except urllib.error.HTTPError as error:
            if error.code in (403, 429):
                with self._lock:
                    self._blocked[scope] = now
            raise
        with self._lock:
            if len(self._cache) >= 80:
                oldest = min(self._cache, key=lambda key: self._cache[key][0])
                self._cache.pop(oldest, None)
            self._cache[url] = (now, result)
        return result

    def _get(self, path, ref=""):
        return self._fetch(path, ttl=120, ref=ref)

    # ---------- 解析 ----------

    def _cards(self, html):
        if not BeautifulSoup:
            return []
        soup = BeautifulSoup(html or "", "html.parser")
        items, seen = [], set()

        for link in soup.select("article.feature-card h2 a[href]"):
            match = re.search(r"/voddetail/(\d+)\.html", link.get("href") or "")
            if not match or match.group(1) in seen:
                continue
            vid = match.group(1)
            card = link.find_parent("article")
            image = (card.select_one("a.feature-poster img")
                     or card.select_one("img.feature-backdrop")
                     or card.select_one("img")) if card else None
            seen.add(vid)
            items.append({
                "vod_id": vid,
                "vod_name": link.get("title") or _text(link),
                "vod_pic": _https(image.get("src") or "") if image else "",
                "vod_remarks": _text(card.select_one(".feature-meta")) if card else "",
                "vod_content": "",
            })

        for card in soup.select("article.film-card"):
            link = card.select_one("a.poster-link[href]") or card.select_one("h3 a[href]")
            if not link:
                continue
            match = re.search(r"/voddetail/(\d+)\.html", link.get("href") or "")
            if not match or match.group(1) in seen:
                continue
            vid = match.group(1)
            title = card.select_one("h3 a")
            image = card.select_one("img")
            seen.add(vid)
            items.append({
                "vod_id": vid,
                "vod_name": (title.get("title") or _text(title)
                             or _text(link))[:80],
                "vod_pic": _https(image.get("src") or "") if image else "",
                "vod_remarks": _text(card.select_one(".film-state")),
                "vod_content": _text(card.select_one("p")),
            })
        return items

    def _page_count(self, html):
        if not BeautifulSoup:
            return 1
        soup = BeautifulSoup(html or "", "html.parser")
        pages = 1
        for link in soup.select("#page a[href]"):
            match = re.search(r"/vodshow/([^/?]+)\.html", link.get("href") or "")
            if match:
                parts = match.group(1).split("-")
                if len(parts) == 12 and parts[PAGE_SLOT].isdigit():
                    pages = max(pages, int(parts[PAGE_SLOT]))
            name = _text(link)
            if name.isdigit():
                pages = max(pages, int(name))
        return pages

    def _filters(self, tid):
        html = self._get("/vodshow/%s-----------.html" % tid)
        if not BeautifulSoup:
            return []
        soup = BeautifulSoup(html or "", "html.parser")
        filters = []
        for row in soup.select(".pk-filter-row"):
            label = row.select_one(".pk-filter-label")
            key = FILTER_NAMES.get(_text(label), "")
            if not key:
                continue
            entries = []
            for link in row.select("a[href]"):
                match = re.search(r"/vodshow/([^/?]+)\.html", link.get("href") or "")
                if not match:
                    continue
                parts = match.group(1).split("-")
                if len(parts) != 12:
                    continue
                value = urllib.parse.unquote(parts[FILTER_SLOTS[key]])
                name = _text(link) or value
                if all(e["v"] != value for e in entries):
                    entries.append({"n": name, "v": value})
            if entries:
                filters.append({"key": key, "name": _text(label), "value": entries})
        return filters

    def _detail(self, vid):
        html = self._get("/voddetail/%s.html" % vid)
        if not BeautifulSoup:
            return None
        soup = BeautifulSoup(html or "", "html.parser")
        section = soup.select_one(".pk-detail")
        if section is None:
            return None
        title = section.select_one("h1")
        if not _text(title):
            return None

        image = section.select_one("img.pk-detail-poster") or section.select_one("img")
        meta = section.select_one(".pk-meta")
        values = [v for v in meta.get_text("|", strip=True).split("|") if v] if meta else []
        year = next((v for v in values if re.fullmatch(r"(19|20)\d{2}", v)), "")
        area = next((v for v in values if v != year and "," not in v and "，" not in v), "")
        genre = next((v for v in values if "," in v or "，" in v), "")

        info = {}
        for dl in section.select("dl"):
            label = ""
            for child in dl.children:
                if getattr(child, "name", None) == "dt":
                    label = _text(child).rstrip(":： ")
                elif getattr(child, "name", None) == "dd" and label:
                    info[label] = _text(child)
                    label = ""

        sources = {}
        for link in soup.select("a[data-detail-source][data-source-sid]"):
            sid = link.get("data-source-sid") or ""
            if sid and sid not in sources:
                sources[sid] = (link.get("data-source-name")
                                or _text(link.select_one(".amj-source-name"))
                                or "线路" + sid)

        lines, groups = [], []
        for sid, name in sources.items():
            panel = soup.select_one('div[data-pk-source-panel="%s"]' % sid)
            episodes = []
            if panel is not None:
                for link in panel.select("a.module-play-list-link[href]"):
                    if not re.search(r"/vodplay/\d+-%s-\d+\.html" % re.escape(sid),
                                     link.get("href") or ""):
                        continue
                    episodes.append("%s$%s" % (_text(link) or "播放",
                                               _abs(link.get("href"), self.host + "/")))
            if not episodes:
                episodes = ["正片$%s" % _abs("/vodplay/%s-%s-1.html" % (vid, sid),
                                             self.host + "/")]
            lines.append(name)
            groups.append("#".join(episodes))

        return {
            "vod_id": vid,
            "vod_name": _text(title),
            "vod_pic": _https(image.get("src") or "") if image else "",
            "vod_remarks": info.get("状态") or info.get("更新") or (values[-1] if values else ""),
            "vod_year": year,
            "vod_area": area,
            "vod_type": genre,
            "vod_actor": info.get("主演", ""),
            "vod_director": info.get("导演", ""),
            "vod_content": _text(section.select_one(".pk-synopsis"))[:2000],
            "vod_play_from": "$$$".join(lines),
            "vod_play_url": "$$$".join(groups),
        }

    # ---------- 接口 ----------

    def homeContent(self, filter):
        classes = [{"type_id": tid, "type_name": name} for tid, name in CATEGORIES]
        try:
            root = self._get("/")
        except Exception as error:
            self._note(error)
            return {"class": classes, "list": []}
        result = {"class": classes, "list": self._cards(root)[:60]}
        if filter:
            groups = {}
            with ThreadPoolExecutor(max_workers=3) as pool:
                jobs = [(tid, pool.submit(self._filters, tid))
                        for tid, _ in CATEGORIES]
                for tid, job in jobs:
                    try:
                        values = job.result()
                        if values:
                            groups[tid] = values
                    except Exception as error:
                        self._note(error)
            if groups:
                result["filters"] = groups
        return result

    def homeVideoContent(self):
        try:
            return {"list": self._cards(self._get("/"))[:60]}
        except Exception as error:
            self._note(error)
            return {"list": []}

    def categoryContent(self, tid, pg, filter, extend):
        try:
            page = max(1, int(pg))
        except Exception:
            page = 1
        tid = str(tid)
        if tid.startswith("t_"):
            tid = tid[2:]
        if not tid.isdigit():
            return self._result([], page)
        try:
            ext = extend if isinstance(extend, dict) else json.loads(extend or "{}")
        except Exception:
            ext = {}
        values = {str(k): str(v) for k, v in ext.items() if k in FILTER_SLOTS and v}
        segments = [""] * 12
        segments[0] = tid
        for key, slot in FILTER_SLOTS.items():
            if values.get(key):
                segments[slot] = urllib.parse.quote(values[key], safe="")
        if page > 1:
            segments[PAGE_SLOT] = str(page)
        html = self._get("/vodshow/" + "-".join(segments) + ".html")
        return self._result(self._cards(html), page, self._page_count(html))

    def searchContent(self, key, quick, pg="1"):
        try:
            page = max(1, int(pg))
        except Exception:
            page = 1
        keyword = str(key or "").strip()
        if not keyword:
            return self._result([], page)
        path = "/vodsearch/-------------.html?wd=" + urllib.parse.quote(keyword)
        if page > 1:
            path += "&page=%d" % page
        html = self._get(path)
        return self._result(self._cards(html), page, 1)

    @staticmethod
    def _result(items, page=1, pagecount=1):
        return {"page": page, "pagecount": max(1, pagecount), "limit": 48,
                "total": 0, "list": items}

    def _video_id(self, value):
        value = str(value)
        if value.isdigit():
            return value
        match = re.search(r"/voddetail/(\d+)", value)
        return match.group(1) if match else ""

    def detailContent(self, ids):
        self.init("")
        value = ids[0] if isinstance(ids, (list, tuple)) and ids else ids
        vid = self._video_id(value)
        now = time.time()
        hit = self._det_cache.get(vid)
        if hit and (now - self._cache_at) < 120:
            return {"list": [hit]}
        try:
            detail = self._detail(vid) if vid else None
            if detail:
                self._det_cache[vid] = detail
                self._cache_at = now
            return {"list": [detail] if detail else []}
        except Exception as error:
            self._note(error)
            return {"list": []}

    def _play(self, url, kind=""):
        ctype = ""
        path = _path(url)
        if "m3u8" in str(kind).lower() or path.endswith(".m3u8"):
            ctype = "application/vnd.apple.mpegurl"
        elif path.endswith((".mp4", ".m4v", ".mov")):
            ctype = "video/mp4"
        return {"parse": 0, "jx": 0, "url": url,
                "header": {"Referer": self.host + "/", "User-Agent": UA},
                "contentType": ctype}

    def playerContent(self, flag, id, vipFlags):
        self.init("")
        raw = str(id or "").strip()
        if "$" in raw:
            raw = raw.rsplit("$", 1)[-1]
        if not raw:
            return {"parse": 1, "jx": 0, "url": "", "header": {}}
        if self.isVideoFormat(raw):
            return self._play(raw)

        play_url = _abs(raw, self.host + "/")
        try:
            html = self._request(play_url, play_url)
        except Exception as error:
            self._note(error)
            html = ""
        config = {}
        match = re.search(r'<script[^>]*id="amj-player-data"[^>]*>([\s\S]*?)</script>', html)
        if match:
            try:
                config = json.loads(match.group(1))
            except Exception:
                pass
        token = str(config.get("url") or "").replace("\\/", "/")
        encrypt = int(config.get("encrypt") or 0)
        if encrypt == 1:
            token = urllib.parse.unquote(token)
        elif encrypt == 2:
            try:
                token = urllib.parse.unquote(base64.b64decode(
                    token + "=" * (-len(token) % 4)).decode("utf-8", "replace"))
            except Exception:
                token = ""
        elif encrypt >= 4:
            try:
                form = urllib.parse.urlencode({"token": str(config.get("url") or "")}).encode()
                req = urllib.request.Request(
                    self.host + "/amj-play.php", data=form,
                    headers={"User-Agent": UA, "Referer": play_url,
                             "Content-Type": "application/x-www-form-urlencoded"})
                with self._opener.open(req, timeout=TIMEOUT) as response:
                    payload = json.loads(response.read().decode("utf-8", "replace"))
                if payload.get("url"):
                    return self._play(str(payload["url"]).replace("\\/", "/"),
                                      payload.get("type") or "")
            except Exception as error:
                self._note(error)
            return {"parse": 1, "jx": 0, "url": play_url, "header": {"User-Agent": UA}}

        if token.startswith("http"):
            return self._play(token, config.get("type") or "")
        return {"parse": 1, "jx": 0, "url": play_url, "header": {"User-Agent": UA}}

    def isVideoFormat(self, url):
        return bool(re.search(r"\.(m3u8|mp4|m4v|mov|mpd)(?:\?|$)", str(url), re.I))

    def isTextFormat(self, url):
        return False

    def manualVideoCheck(self):
        return False

    def localProxy(self, param):
        return [404, "text/plain", "", None]

    def destroy(self):
        return "destroy"
