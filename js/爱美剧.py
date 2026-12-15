# -*- coding: utf-8 -*-
"""
爱美剧 · TVBox Python 源
网站：https://amj9.com.cn
支持：首页、分类、网站筛选、搜索、详情、资源列表。
仅用标准库 + BeautifulSoup；页面为服务端渲染的展示站，播放走嗅探。
"""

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

try:
    from bs4 import BeautifulSoup
except Exception:
    BeautifulSoup = None

try:
    from base.spider import Spider as BaseSpider
except ImportError:
    class BaseSpider(object):
        pass

SITE = "https://www.amj9.com.cn"
UA = "Mozilla/5.0 (Linux; Android 11) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36"
TIMEOUT = 12

# 分类：id 对应站点栏目路径
CATEGORIES = [
    ("drama", "美剧精选"),
    ("short", "短剧速看"),
    ("anime", "动漫番剧"),
    ("variety", "热门综艺"),
    ("movie", "高分电影"),
]

# 页面内 data-meta 形如「悬疑 / 犯罪 · 全10集 · 2025」，据此生成网站筛选
FILTER_DEFS = [
    ("by", "排序", ["default", "score", "year"], ["默认", "评分", "年份"]),
    ("year", "年份", ["2025", "2024", "2023"], ["2025", "2024", "2023"]),
    ("area", "地区", ["美剧", "国产", "日韩", "欧美"], ["美剧", "国产", "日韩", "欧美"]),
]


def _https(url):
    url = str(url or "").strip()
    return "https://" + url[7:] if url.startswith("http://") else url


def _abs(value, base=""):
    return urllib.parse.urljoin(base or SITE + "/", str(value or "").strip())


def _text(node):
    return node.get_text(" ", strip=True) if node is not None else ""


class Spider(BaseSpider):

    VERSION = "爱美剧 v3.0"

    def __init__(self):
        if BaseSpider is not object:
            try:
                BaseSpider.__init__(self)
            except Exception:
                pass
        self.host = SITE
        self.inited = False
        self.last_error = ""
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
                   "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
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
            try:
                charset = response.headers.get_content_charset() or "utf-8"
            except AttributeError:
                charset = "utf-8"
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
        last = None
        for attempt in range(3):
            try:
                result = self._request(url, ref or self.host + "/")
                break
            except urllib.error.HTTPError as error:
                if error.code in (403, 429):
                    with self._lock:
                        self._blocked[scope] = now
                raise
            except Exception as error:
                last = error
                time.sleep(0.3 * (attempt + 1))
        else:
            self._note(last)
            raise last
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
        """解析 article.poster-card：详情链接 /v/<id>.html。"""
        if not BeautifulSoup:
            return []
        soup = BeautifulSoup(html or "", "html.parser")
        items, seen = [], set()
        for card in soup.select("article.poster-card"):
            link = card.select_one("h3.poster-title a[href]")
            if not link:
                continue
            match = re.search(r"/v/(\d+)\.html", link.get("href") or "")
            if not match:
                continue
            vid = match.group(1)
            if vid in seen:
                continue
            seen.add(vid)
            image = card.select_one("img")
            score = _text(card.select_one(".poster-score"))
            state = _text(card.select_one(".badge-update"))
            meta = card.get("data-meta") or _text(card.select_one(".poster-sub"))
            pic = (image.get("src") if image else "") or card.get("data-img") or ""
            items.append({
                "vod_id": vid,
                "vod_name": (link.get("title") or _text(link)
                             or card.get("data-title") or "")[:80],
                "vod_pic": _abs(_https(pic), self.host + "/") if pic else "",
                "vod_remarks": state or score or "",
                "vod_content": (card.get("data-desc") or "")[:400],
                "vod_year": (re.search(r"(19|20)\d{2}", meta).group(0)
                             if re.search(r"(19|20)\d{2}", meta) else ""),
                "vod_type": meta,
                "vod_score": score,
            })
        return items

    def _detail(self, vid):
        html = self._get("/v/%s.html" % vid)
        if not BeautifulSoup:
            return None
        soup = BeautifulSoup(html or "", "html.parser")
        card = soup.select_one(".detail-card")
        if card is None:
            return None
        title = card.select_one("h1")
        if not _text(title):
            return None
        image = card.select_one(".poster img")
        facts = _text(card.select_one(".detail-facts"))
        content = _text(card.select_one(".prose"))
        # 年份/题材在页面的 schema.org/ld+json 里
        year = ""
        genre = ""
        for script in soup.select('script[type="application/ld+json"]'):
            try:
                data = json.loads(script.get_text())
            except Exception:
                continue
            if data.get("@type") in ("Movie", "TVEpisode", "VideoObject"):
                year = str(data.get("datePublished") or "")[:4]
                g = data.get("genre") or []
                genre = "/".join(g) if isinstance(g, list) else str(g)
                break
        if not year:
            m = re.search(r"(19|20)\d{2}", facts)
            year = m.group(0) if m else ""
        score = (re.search(r"(\d+\.\d+)\s*分", facts).group(1)
                 if re.search(r"(\d+\.\d+)\s*分", facts) else "")
        return {
            "vod_id": vid,
            "vod_name": _text(title),
            "vod_pic": _abs(_https(image.get("src") or ""), self.host + "/") if image else "",
            "vod_remarks": facts,
            "vod_year": year,
            "vod_type": genre or facts,
            "vod_score": score,
            "vod_content": content[:2000],
            "vod_play_from": "嗅探",
            "vod_play_url": "播放$%s" % _abs("/v/%s.html" % vid, self.host + "/"),
        }

    @staticmethod
    def _filters():
        groups = {}
        for key, name, values, labels in FILTER_DEFS:
            groups[key] = {"key": key, "name": name,
                           "value": [{"n": labels[i], "v": values[i]}
                                     for i in range(len(values))]}
        return groups

    @staticmethod
    def _sort(items, extend):
        """按网站筛选条件本地排序/过滤（页面本身筛选是前端 JS）。"""
        if not isinstance(extend, dict) or not extend:
            return items
        by = extend.get("by") or ""
        if by == "score":
            return sorted(items, key=lambda x: float(x.get("vod_score") or 0), reverse=True)
        if by == "year":
            return sorted(items, key=lambda x: x.get("vod_year") or "", reverse=True)
        year = extend.get("year") or ""
        if year:
            hit = [x for x in items if x.get("vod_year") == year]
            if hit:
                return hit
        return items

    # ---------- 接口 ----------

    def homeContent(self, filter):
        classes = [{"type_id": t, "type_name": n} for t, n in CATEGORIES]
        try:
            root = self._get("/")
        except Exception as error:
            self._note(error)
            root = ""
        result = {"class": classes, "list": self._cards(root)[:60]}
        if filter:
            result["filters"] = {"drama": list(self._filters().values())}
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
        if tid not in dict(CATEGORIES):
            tid = "drama"
        try:
            ext = extend if isinstance(extend, dict) else json.loads(extend or "{}")
        except Exception:
            ext = {}
        try:
            html = self._get("/%s/" % tid)
        except Exception as error:
            self._note(error)
            html = ""
        items = self._sort(self._cards(html), ext)
        return {"page": page, "pagecount": 1, "limit": 48,
                "total": len(items), "list": items}

    def searchContent(self, key, quick, pg="1"):
        """站点无搜索接口：在本地已抓资源标题中匹配。"""
        try:
            page = max(1, int(pg))
        except Exception:
            page = 1
        keyword = str(key or "").strip()
        if not keyword:
            return {"page": page, "pagecount": 1, "limit": 48, "total": 0, "list": []}
        pool = []
        for tid, _ in CATEGORIES:
            try:
                pool.extend(self._cards(self._get("/%s/" % tid)))
            except Exception as error:
                self._note(error)
        seen, items = set(), []
        for item in pool:
            if item["vod_id"] in seen:
                continue
            if keyword.lower() in (item.get("vod_name") or "").lower() \
                    or keyword.lower() in (item.get("vod_content") or "").lower():
                seen.add(item["vod_id"])
                items.append(item)
        return {"page": page, "pagecount": 1, "limit": 48,
                "total": len(items), "list": items}

    def detailContent(self, ids):
        self.init("")
        value = ids[0] if isinstance(ids, (list, tuple)) and ids else ids
        value = str(value)
        match = re.search(r"/v/(\d+)", value)
        vid = match.group(1) if match else (value if value.isdigit() else "")
        try:
            detail = self._detail(vid) if vid else None
            if detail:
                return {"list": [detail]}
        except Exception as error:
            self._note(error)
        return {"list": []}

    def playerContent(self, flag, id, vipFlags):
        self.init("")
        raw = str(id or "").strip()
        if "$" in raw:
            raw = raw.rsplit("$", 1)[-1]
        play_url = _abs(raw, self.host + "/")
        # 站点无真实播放地址，交给 App 嗅探播放页
        return {"parse": 1, "jx": 0, "url": play_url,
                "header": {"User-Agent": UA, "Referer": self.host + "/"}}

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
