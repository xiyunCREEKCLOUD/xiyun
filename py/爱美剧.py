# -*- coding: utf-8 -*-
"""
爱美剧 TVBox Python 源
站点：https://aimeiju3.com
页面：首页、分类、筛选、搜索、详情、多线路选集、播放解析
"""

import base64
import json
import re
import time
import urllib.parse

try:
    import requests
except Exception:
    requests = None

try:
    from bs4 import BeautifulSoup
except Exception:
    BeautifulSoup = None

try:
    from base.spider import Spider as BaseSpider
except Exception:
    class BaseSpider(object):
        pass

HOST = "https://aimeiju3.com"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

CATEGORIES = [
    ("1", "电影"), ("2", "连续剧"), ("126", "短剧"),
    ("4", "动漫"), ("3", "综艺"),
]

FILTER_NAMES = {"剧情": "class", "地区": "area", "年份": "year",
                "语言": "lang", "排序": "by"}
FILTER_SLOTS = {"area": 1, "by": 2, "class": 3, "lang": 4, "year": 11}


def _https(url):
    url = str(url or "").strip()
    return "https://" + url[7:] if url.startswith("http://") else url


def _abs(path):
    path = str(path or "").strip()
    if path.startswith("http"):
        return path
    return HOST + (path if path.startswith("/") else "/" + path)


def _text(node):
    return node.get_text(" ", strip=True) if node is not None else ""


class _HTTP(object):
    """单个 Session，带唯一查询参数绕开 CDN 的压缩缓存。"""

    def __init__(self):
        self.s = requests.Session() if requests else None
        self.last_error = ""
        self.seq = 0

    def _url(self, url):
        self.seq += 1
        sep = "&" if "?" in url else "?"
        return "%s%scb=%d%d" % (url, sep, int(time.time()), self.seq % 1000)

    def get(self, url, referer=None, timeout=15):
        if not self.s:
            self.last_error = "缺少 requests 模块"
            return ""
        headers = {"User-Agent": UA, "Accept-Encoding": "gzip, deflate"}
        if referer:
            headers["Referer"] = referer
        # 本站 CDN 对不带查询串的请求返回 zstd（requests 默认无法解码），
        # 因此所有 GET 默认带一个变化参数绕开边缘缓存，这是必须的本机适配。
        target = _abs(url)
        try:
            resp = self.s.get(self._url(target), headers=headers, timeout=(6, timeout))
            if (resp.headers.get("Content-Encoding") or "").lower() == "zstd":
                resp = self.s.get(self._url(target), headers=headers, timeout=(6, timeout))
            resp.encoding = resp.apparent_encoding or "utf-8"
            self.last_error = ""
            return resp.text
        except Exception as error:
            self.last_error = str(error)
            return ""

    def post(self, url, data, referer=None, timeout=15):
        if not self.s:
            self.last_error = "缺少 requests 模块"
            return ""
        headers = {"User-Agent": UA}
        if referer:
            headers["Referer"] = referer
        try:
            resp = self.s.post(url, data=data, headers=headers, timeout=(6, timeout))
            resp.encoding = resp.apparent_encoding or "utf-8"
            self.last_error = ""
            return resp.text
        except Exception as error:
            self.last_error = str(error)
            return ""


def parse_cards(html):
    """首页、分类页、搜索页统一用 CSS 选择器解析。"""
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
        image = card.select_one("a.feature-poster img") or card.select_one("img.feature-backdrop")
        seen.add(vid)
        items.append({
            "vod_id": vid,
            "vod_name": link.get("title") or _text(link),
            "vod_pic": _https(image.get("src") or "") if image else "",
            "vod_remarks": _text(card.select_one(".feature-meta")),
            "vod_content": _text(card.select_one(".feature-summary"))[:400],
        })

    for card in soup.select("article.film-card"):
        link = card.select_one("a.poster-link[href]") or card.select_one("h3 a[href]")
        if not link:
            continue
        match = re.search(r"/voddetail/(\d+)\.html", link.get("href") or "")
        if not match or match.group(1) in seen:
            continue
        vid = match.group(1)
        image = card.select_one("img")
        title = card.select_one("h3 a")
        seen.add(vid)
        items.append({
            "vod_id": vid,
            "vod_name": (title.get("title") or _text(title)
                         or (link.get("aria-label") or "").replace("查看", "").replace("详情", "")),
            "vod_pic": _https(image.get("src") or "") if image else "",
            "vod_remarks": _text(card.select_one(".film-state")),
            "vod_content": _text(card.select_one("p")),
        })
    return items


def parse_cards_loose(html):
    """选择器失配时从详情页链接兜底取标题。"""
    if not BeautifulSoup:
        return []
    soup = BeautifulSoup(html or "", "html.parser")
    items, seen = [], set()
    for link in soup.select("a[href*='/voddetail/']"):
        match = re.search(r"/voddetail/(\d+)\.html", link.get("href") or "")
        if not match or match.group(1) in seen:
            continue
        vid = match.group(1)
        name = _text(link)
        image = link.find("img")
        if not name:
            continue
        seen.add(vid)
        items.append({
            "vod_id": vid,
            "vod_name": name[:80],
            "vod_pic": _https(image.get("src") or "") if image is not None else "",
            "vod_remarks": "",
            "vod_content": "",
        })
    return items


def parse_page_count(html):
    if not BeautifulSoup:
        return 1
    soup = BeautifulSoup(html or "", "html.parser")
    pages = 1
    for link in soup.select("#page a[href]"):
        match = re.search(r"/vodshow/([^/]+?)\.html", link.get("href") or "")
        if match:
            parts = match.group(1).split("-")
            if len(parts) == 12 and parts[8].isdigit():
                pages = max(pages, int(parts[8]))
        if _text(link).isdigit():
            pages = max(pages, int(_text(link)))
    return pages


def parse_detail(html, vid):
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
                episodes.append("%s$%s" % (_text(link) or "播放", _abs(link.get("href"))))
        if not episodes:
            episodes = ["正片$%s" % _abs("/vodplay/%s-%s-1.html" % (vid, sid))]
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


class Spider(BaseSpider):

    VERSION = "爱美剧 v1.0"

    def __init__(self):
        self.http = _HTTP()
        self.show_diag = True
        self.host = HOST
        self._det_cache = {}
        self._det_at = 0

    def getName(self):
        return "爱美剧┃[py]"

    def init(self, extend=""):
        config = {}
        if isinstance(extend, dict):
            config = extend
        elif isinstance(extend, str) and extend.strip():
            try:
                config = json.loads(extend)
            except Exception:
                config = {}
            if extend.startswith("http"):
                self.host = extend.rstrip("/")
        if not isinstance(config, dict):
            config = {}
        host = str(config.get("host") or "")
        if host.startswith("http"):
            self.host = host.rstrip("/")
        if str(config.get("debug") or "") in ("0", "false", "False"):
            self.show_diag = False
        return None

    def _get(self, path, referer=None):
        return self.http.get(_abs(path), referer=referer or self.host + "/")

    def _diag(self, items):
        if items or not self.show_diag:
            return items
        return [{"vod_id": "0", "vod_name": "诊断：" + (self.http.last_error or "页面无数据")[:100],
                 "vod_pic": "", "vod_remarks": "仅调试显示"}]

    @staticmethod
    def _result(items, page=1, pagecount=1, total=None):
        return {"page": page, "pagecount": max(1, pagecount), "limit": 48,
                "total": total if total is not None else pagecount * 48,
                "list": items}

    def homeContent(self, filter):
        classes = [{"type_id": tid, "type_name": name} for tid, name in CATEGORIES]
        html = self._get("/")
        cards = parse_cards(html) or parse_cards_loose(html)
        result = {"class": classes, "list": self._diag(cards)[:60]}
        if filter:
            groups = {}
            for tid, _ in CATEGORIES:
                try:
                    values = self._filters(tid)
                    if values:
                        groups[tid] = values
                except Exception:
                    pass
            if groups:
                result["filters"] = groups
        return result

    def homeVideoContent(self):
        html = self._get("/")
        return {"list": self._diag(parse_cards(html) or parse_cards_loose(html))[:60]}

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
                match = re.search(r"/vodshow/([^/]+?)\.html", link.get("href") or "")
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
            segments[8] = str(page)
        html = self._get("/vodshow/" + "-".join(segments) + ".html")
        cards = parse_cards(html) or parse_cards_loose(html)
        count = parse_page_count(html)
        return self._result(self._diag(cards), page, count, len(cards) * count if cards else 0)

    def searchContent(self, key, quick, pg="1"):
        try:
            page = max(1, int(pg))
        except Exception:
            page = 1
        keyword = str(key or "").strip()[:80]
        if not keyword:
            return self._result([], page)
        path = "/vodsearch/-------------.html?wd=" + urllib.parse.quote(keyword)
        if page > 1:
            path += "&page=%d" % page
        html = self._get(path)
        cards = parse_cards(html) or parse_cards_loose(html)
        return self._result(self._diag(cards), page, 1, len(cards))

    def _video_id(self, value):
        value = str(value)
        if value.isdigit():
            return value
        match = re.search(r"/voddetail/(\d+)", value)
        return match.group(1) if match else ""

    def detailContent(self, ids):
        value = ids[0] if isinstance(ids, (list, tuple)) and ids else ids
        vid = self._video_id(value)
        if not vid:
            return {"list": []}
        now = time.time()
        hit = self._det_cache.get(vid)
        if hit and now - self._det_at < 120:
            return {"list": [hit]}
        html = self._get("/voddetail/%s.html" % vid)
        detail = parse_detail(html, vid)
        if detail:
            self._det_cache[vid] = detail
            self._det_at = now
            return {"list": [detail]}
        if self.show_diag and not html:
            return {"list": [{
                "vod_id": vid, "vod_name": "诊断：详情页面为空",
                "vod_content": self.http.last_error or "请求未返回内容",
                "vod_play_from": "", "vod_play_url": "",
            }]}
        return {"list": []}

    def _play(self, url, kind=""):
        path = urllib.parse.urlsplit(str(url)).path.lower()
        ctype = ""
        if path.endswith(".m3u8") or "m3u8" in str(kind).lower():
            ctype = "application/vnd.apple.mpegurl"
        elif path.endswith((".mp4", ".m4v", ".mov")):
            ctype = "video/mp4"
        elif path.endswith(".mpd"):
            ctype = "application/dash+xml"
        return {"parse": 0, "jx": 0, "url": url,
                "header": {"Referer": self.host + "/", "User-Agent": UA},
                "contentType": ctype}

    def playerContent(self, flag, id, vipFlags):
        raw = str(id or "").strip()
        if "$" in raw:
            raw = raw.rsplit("$", 1)[-1]
        if not raw:
            return {"parse": 1, "jx": 0, "url": "", "header": {}}
        if re.search(r"\.(m3u8|mp4|m4v|mov|mpd)(?:\?|$)", raw, re.I):
            return self._play(raw)

        play_url = _abs(raw)
        html = self._get(play_url, referer=play_url)
        config = {}
        match = re.search(r'<script[^>]*id="amj-player-data"[^>]*>([\s\S]*?)</script>', html)
        if match:
            try:
                config = json.loads(match.group(1))
            except Exception:
                pass
        if not config:
            match = re.search(r"player_[a-zA-Z0-9_]+\s*=\s*(\{.*?\})", html, re.S)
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
            response = self.http.post(self.host + "/amj-play.php",
                                      data={"token": str(config.get("url") or "")},
                                      referer=play_url)
            try:
                payload = json.loads(response)
            except Exception:
                payload = {}
            if payload.get("error") or not payload.get("url"):
                return {"parse": 1, "jx": 0, "url": play_url,
                        "header": {"User-Agent": UA}}
            return self._play(str(payload["url"]).replace("\\/", "/"),
                              payload.get("type") or "")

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
        try:
            if self.http.s:
                self.http.s.close()
        except Exception:
            pass
