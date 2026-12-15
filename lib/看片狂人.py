# -*- coding: utf-8 -*-
"""
看片狂人 · OK影视 / TVBox Python 源
网站：https://www.kpkuang.fun
按「OK影视一键写py升级版.py」的 Spider 接口编写，适配 kpkuangloop 页面。
支持：首页、分类、网站筛选、公开快搜、详情、多线路、剧集分页、播放。
仅使用 Python 标准库；播放器无法直接提取时保留网站播放页供嗅探。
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
from html import unescape
from html.parser import HTMLParser

try:
    from base.spider import Spider as _BaseSpider
except ImportError:
    _BaseSpider = object

SITE = "https://www.kpkuang.fun"
SITE_NAME = "看片狂人"
UA = "Mozilla/5.0 (Linux; Android 11) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36"
TIMEOUT = 12


class _Node(object):

    def __init__(self, tag="", attrs=None, parent=None):
        self.tag = tag
        self.attrs = dict(attrs or [])
        self.parent = parent
        self.children = []

    def get(self, key, default=""):
        return self.attrs.get(key, default) or default

    def has_class(self, name):
        return name in self.get("class").split()

    def nodes(self, tag="", cls="", attr=None):
        for child in self.children:
            if not isinstance(child, _Node):
                continue
            if (not tag or child.tag == tag) and (not cls or child.has_class(cls)):
                if not attr or all(child.get(k) == v for k, v in attr.items()):
                    yield child
            for descendant in child.nodes(tag, cls, attr):
                yield descendant

    def find(self, tag="", cls="", attr=None):
        return next(self.nodes(tag, cls, attr), None)

    def raw_text(self):
        return "".join(child.raw_text() if isinstance(child, _Node) else child
                       for child in self.children)

    def text(self):
        return re.sub(r"\s+", " ", self.raw_text()).strip()


class _Document(HTMLParser):

    VOID = set("area base br col embed hr img input link meta param source track wbr".split())

    def __init__(self, text):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.root = _Node("document")
        self.stack = [self.root]
        self.feed(text or "")
        self.close()

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, attrs, self.stack[-1])
        self.stack[-1].children.append(node)
        if tag not in self.VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1].children.append(_Node(tag, attrs, self.stack[-1]))

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def _text(node):
    return node.text() if node is not None else ""


def _number(value, default=1):
    try:
        return max(1, int(value))
    except (ValueError, TypeError):
        return default


def _ext_dict(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            result = json.loads(value)
            if isinstance(result, dict):
                return result
        except (ValueError, TypeError):
            return dict(urllib.parse.parse_qsl(value, keep_blank_values=True))
    return {}


def _http_url(value):
    try:
        parts = urllib.parse.urlsplit(str(value))
        return parts.scheme.lower() in ("http", "https") and bool(parts.netloc)
    except ValueError:
        return False


def _is_media(value):
    if not _http_url(value):
        return False
    return bool(re.search(r"\.(?:m3u8|mp4|m4v|flv|mkv|ts|mpd)$",
                          urllib.parse.urlsplit(value).path, re.I))


def _label(value):
    return re.sub(r"[\r\n#$]+", " ", str(value)).strip()


class Spider(_BaseSpider):

    VERSION = "看片狂人 v1.0"

    def __init__(self):
        if _BaseSpider is not object:
            try:
                _BaseSpider.__init__(self)
            except Exception:
                pass
        self.host = SITE
        self.img_proxy = ""
        self.kpdata = "https://kpdata.flixfiend.top"
        self.inited = False
        self.last_error = ""
        self._cache = {}
        self._search_cache = {}
        self._search_meta = {}
        self._page_urls = {}
        self._blocked = {}
        self._lock = threading.RLock()
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def getName(self):
        return SITE_NAME + "┃[py]"

    def init(self, extend=""):
        if self.inited:
            return
        config = _ext_dict(extend)
        address = str(config.get("host") or "")
        if not address and isinstance(extend, str) and _http_url(extend):
            address = extend
        if _http_url(address):
            parts = urllib.parse.urlsplit(address)
            self.host = urllib.parse.urlunsplit((parts.scheme, parts.netloc, "", "", ""))
        self.img_proxy = str(config.get("img_proxy") or "")
        self.inited = True

    def _abs(self, value, base=""):
        return urllib.parse.urljoin(base or self.host + "/", unescape(str(value or "")).strip())

    def _note(self, error):
        self.last_error = str(error)
        try:
            self.log("[看片狂人] " + self.last_error)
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
                raw = zlib.decompress(raw)
            charset = response.headers.get_content_charset() or "utf-8"
            if charset.lower() in ("gbk", "gb2312"):
                charset = "gb18030"
            return raw.decode(charset, errors="replace")

    def _fetch(self, url, ttl=120, ref=""):
        url = self._abs(url)
        parts = urllib.parse.urlsplit(url)
        scope = (parts.netloc, parts.path.strip("/").split("/")[0])
        now = time.monotonic()
        with self._lock:
            cached = self._cache.get(url)
            if ttl and cached and now - cached[0] < ttl:
                return cached[1]
            if now - self._blocked.get(scope, -1000) < 180:
                raise IOError("该页面暂不可访问（HTTP 403/429），稍后重试")
        try:
            result = self._request(url, ref)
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

    def _document(self, url, ttl=120):
        return _Document(self._fetch(url, ttl)).root

    def _home(self):
        root = self._document(self.host + "/")
        for script in root.nodes("script"):
            if "quick-search.js" in script.get("src") and _http_url(script.get("data-kpdata")):
                self.kpdata = script.get("data-kpdata").rstrip("/")
                break
        return root

    def _picture(self, candidates):
        if isinstance(candidates, str):
            candidates = [candidates]
        candidates = [str(value) for value in (candidates or []) if value]
        # 本站上传图优先，避免把横版背景或共用占位图当作海报。
        candidates.sort(key=lambda value: 0 if value.lstrip("/").startswith("upload/") else 1)
        for value in candidates:
            if value.startswith("data:") or re.search(r"placeholder|/logo\.", value, re.I):
                continue
            url = self._abs(value)
            if _http_url(url):
                return self.img_proxy + urllib.parse.quote(url, safe="") if self.img_proxy else url
        return ""

    def _items(self, root):
        items, seen = [], set()
        for card in root.nodes("article", "al-card"):
            title = card.find("a", "al-card-title")
            if title is None:
                continue
            match = re.search(r"/voddetail/(\d+)\.html", title.get("href"))
            if not match or match.group(1) in seen:
                continue
            vid = match.group(1)
            meta = {}
            for node in card.nodes(attr={"data-video-id": vid}):
                if node.get("data-video-card"):
                    try:
                        meta = json.loads(node.get("data-video-card"))
                    except (ValueError, TypeError):
                        pass
                    break
            name = title.get("title") or _text(title) or str(meta.get("name") or "")
            if not name:
                continue
            images = meta.get("images") or []
            image = card.find("img")
            if not images and image is not None:
                try:
                    images = json.loads(image.get("data-image-sources") or "[]")
                except (ValueError, TypeError):
                    images = []
                images = images or [image.get("data-src") or image.get("src")]
            remark = _text(card.find(cls="al-remarks")) or str(meta.get("status") or "")
            seen.add(vid)
            items.append({"vod_id": vid, "vod_name": name,
                          "vod_pic": self._picture(images), "vod_remarks": remark})
        return items

    def _categories(self, root):
        nav = root.find("nav", attr={"aria-label": "主导航"}) or root
        cats, seen = [], set()
        for link in nav.nodes("a"):
            match = re.fullmatch(r"/vodtype/(\d+)/?", link.get("href"))
            name = _text(link)
            if match and name and match.group(1) not in seen:
                seen.add(match.group(1))
                cats.append({"type_id": match.group(1), "type_name": name})
        return cats or [{"type_id": tid, "type_name": name} for tid, name in
                        (("1", "电影"), ("2", "连续剧"), ("4", "动漫"),
                         ("3", "综艺"), ("37", "短剧"))]

    def _filters(self, tid):
        root = self._document("/vodtype/{}/".format(tid), ttl=300)
        filters = []
        for row in root.nodes(cls="al-category-row"):
            entries, key = [], ""
            for link in row.nodes("a"):
                if link.has_class("al-filter-more"):
                    continue
                address = urllib.parse.urlsplit(link.get("href"))
                match = re.fullmatch(r"/vodshow/(\d+)\.html", address.path)
                if not match:
                    continue
                params = dict(urllib.parse.parse_qsl(address.query, keep_blank_values=True))
                if params:
                    field = next((field for field in ("year", "area", "lang", "class", "letter", "by")
                                  if field in params), "")
                    if not field:
                        continue
                    key, value = field, params[field]
                else:
                    key, value = "type", "" if match.group(1) == str(tid) else match.group(1)
                name = _text(link)
                if name and all(entry["v"] != value for entry in entries):
                    entries.append({"n": name, "v": value})
            if key and entries:
                names = {"type": "分类", "year": "年份", "area": "地区", "lang": "语言",
                         "class": "类型", "letter": "字母", "by": "排序"}
                filters.append({"key": key, "name": names[key], "value": entries})
        return filters

    def homeContent(self, filter):
        self.init("")
        try:
            root = self._home()
            result = {"class": self._categories(root), "list": self._items(root)[:60]}
            if filter:
                groups = {}
                with ThreadPoolExecutor(max_workers=3) as pool:
                    jobs = [(cat["type_id"], pool.submit(self._filters, cat["type_id"]))
                            for cat in result["class"]]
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
        except Exception as error:
            self._note(error)
            return {"class": self._categories(_Node()), "list": []}

    def homeVideoContent(self):
        self.init("")
        try:
            return {"list": self._items(self._home())[:60]}
        except Exception as error:
            self._note(error)
            return {"list": []}

    def _pagination(self, root, current, url):
        pages = {current: url}
        for nav in root.nodes():
            if nav.tag not in ("nav", "ul", "div"):
                continue
            classes = nav.get("class").lower()
            if "pagination" not in classes and "分页" not in nav.get("aria-label"):
                continue
            for link in nav.nodes("a"):
                href, name = link.get("href"), _text(link)
                if not href or href.startswith(("#", "javascript:")):
                    continue
                target = self._abs(href, url)
                if urllib.parse.urlsplit(target).netloc != urllib.parse.urlsplit(self.host).netloc:
                    continue
                if re.fullmatch(r"\d+", name):
                    pages[int(name)] = target
                elif re.search(r"下一页|下页|next|›|»", name, re.I):
                    pages[current + 1] = target
        return pages

    @staticmethod
    def _page_result(items, page=1, pagecount=1, total=None):
        limit = 60
        return {"page": page, "pagecount": max(1, pagecount), "limit": limit,
                "total": total if total is not None else (pagecount * limit if items else 0),
                "list": items}

    def categoryContent(self, tid, pg, filter, ext):
        self.init("")
        page = _number(pg)
        tid = str(tid)
        if tid.startswith("t_"):
            tid = tid[2:]
        if not tid.isdigit():
            return self._page_result([], page)
        values = {str(k): str(v) for k, v in _ext_dict(ext).items()
                  if k in ("type", "year", "area", "lang", "class", "letter", "by") and v}
        selected = values.pop("type", tid)
        if not selected.isdigit():
            selected = tid
        state = (tid, selected, tuple(sorted(values.items())))
        url = self._abs("/vodshow/{}.html".format(selected))
        if values:
            url += "?" + urllib.parse.urlencode(values)
        try:
            if page > 1 and page not in self._page_urls.get(state, {}):
                first = self._document(url)
                self._page_urls.setdefault(state, {}).update(self._pagination(first, 1, url))
            if page > 1:
                url = self._page_urls.get(state, {}).get(page, "")
                if not url:
                    return self._page_result([], page, max(self._page_urls.get(state, {1: ""})))
            root = self._document(url)
            pages = self._pagination(root, page, url)
            self._page_urls.setdefault(state, {}).update(pages)
            items = self._items(root)
            return self._page_result(items, page, max(self._page_urls[state]))
        except Exception as error:
            self._note(error)
            # 分类推荐页公开可读；筛选失败时不能把未筛选结果冒充筛选结果。
            if page == 1 and not values and selected == tid:
                try:
                    items = self._items(self._document("/vodtype/{}/".format(tid)))
                    return self._page_result(items, 1, 1, len(items))
                except Exception as fallback_error:
                    self._note(fallback_error)
            return self._page_result([], page)

    def _search(self, keyword):
        now = time.monotonic()
        cached = self._search_cache.get(keyword)
        if cached and now - cached[0] < 180:
            return cached[1]
        query = urllib.parse.urlencode({"kw": keyword, "callback": "kpSearchCrawler",
                                        "ts": int(time.time() * 1000)})
        raw = self._fetch(self.kpdata + "/esearch/index?" + query).strip().lstrip("\ufeff")
        if not raw.startswith("{"):
            match = re.fullmatch(r"kpSearchCrawler\s*\(([\s\S]*)\)\s*;?", raw)
            if not match:
                raise ValueError("公开快搜返回格式不正确")
            raw = match.group(1)
        response = json.loads(raw)
        if str(response.get("code")) != "1":
            raise ValueError("公开快搜暂不可用")
        blob = response.get("js") or ""
        rows = json.loads(base64.b64decode(blob + "=" * (-len(blob) % 4)).decode("utf-8")) if blob else []
        items, seen = [], set()
        for row in rows[:60]:
            data = row.get("data") or {}
            vid = str(row.get("id") or "")
            if not vid.isdigit() or vid in seen or not data.get("vod_name"):
                continue
            seen.add(vid)
            self._search_meta[vid] = data
            items.append({"vod_id": vid, "vod_name": str(data["vod_name"]),
                          "vod_pic": self._picture([data.get("vod_pic"), data.get("vod_imdb_poster"),
                                                    data.get("vod_douban_cover")]),
                          "vod_remarks": str(data.get("vod_update") or data.get("vod_remarks") or "")})
        if len(self._search_cache) >= 12:
            self._search_cache.pop(next(iter(self._search_cache)), None)
        self._search_cache[keyword] = (now, items)
        return items

    def searchContent(self, key, quick, pg="1"):
        self.init("")
        page = _number(pg)
        keyword = str(key).strip()[:80]
        try:
            items = self._search(keyword) if keyword else []
            return {"list": items[(page - 1) * 20:page * 20], "page": page,
                    "pagecount": max(1, (len(items) + 19) // 20), "limit": 20, "total": len(items)}
        except Exception as error:
            self._note(error)
            return {"list": [], "page": page, "pagecount": 1, "limit": 20, "total": 0}

    @staticmethod
    def _video_id(value):
        value = str(value)
        if value.isdigit():
            return value
        match = re.search(r"/vod(?:detail|play)/(\d+)(?:\.html|[-/])", value)
        return match.group(1) if match else ""

    def _episode(self, vid, name, href):
        url = self._abs(href)
        parts = urllib.parse.urlsplit(url)
        if parts.netloc != urllib.parse.urlsplit(self.host).netloc:
            return None
        if not re.fullmatch(r"/vodplay/" + re.escape(vid) + r"-\d+-\d+\.html", parts.path):
            return None
        return [_label(name) or "播放", url]

    def _expand_line(self, vid, section, panel, episodes):
        seen = {entry[1] for entry in episodes}
        pages = _number(panel.get("data-pages"))
        complete = True
        for page in range(2, pages + 1):
            params = {"action": "episodes", "id": vid, "line": panel.get("data-line-key"),
                      "context": section.get("data-episode-context", "detail"),
                      "preview": section.get("data-preview-links", "0"),
                      "sid": section.get("data-current-sid", "0"),
                      "nid": section.get("data-current-nid", "0"), "page": page, "order": "asc"}
            try:
                response = json.loads(self._fetch("/kpkuangloop.php?" + urllib.parse.urlencode(params)))
                rows = response.get("items")
                if not isinstance(rows, list) or not rows:
                    raise ValueError("剧集分页未返回数据")
                for row in rows:
                    entry = self._episode(vid, row.get("label"), row.get("url"))
                    if entry and entry[1] not in seen:
                        seen.add(entry[1])
                        episodes.append(entry)
            except Exception as error:
                self._note("{} 第{}页：{}".format(panel.get("data-label"), page, error))
                complete = False
                break
        return episodes, complete

    def _detail(self, vid):
        root = self._document("/voddetail/{}.html".format(vid))
        heading = root.find("h1", attr={"id": "al-video-title"}) or root.find("h1")
        if not _text(heading):
            return None
        poster = root.find(cls="al-detail-poster")
        image = poster.find("img") if poster is not None else None
        images = []
        if image is not None:
            try:
                images = json.loads(image.get("data-image-sources") or "[]")
            except (ValueError, TypeError):
                pass
            images = images or [image.get("src")]
        facts = root.find(cls="al-detail-facts")
        values = [_text(node) for node in facts.nodes("span")] if facts is not None else []
        meta = self._search_meta.get(vid, {})
        info = {}
        for term in root.nodes("dt"):
            label = _text(term).rstrip(":： ")
            if label in ("导演", "主演", "演员", "语言", "地区", "年份"):
                info[label] = _text(term.parent.find("dd"))
        content = _text(root.find(cls="al-about-plot")) or _text(root.find(cls="al-hero-plot"))
        result = {"vod_id": vid, "vod_name": _text(heading), "vod_pic": self._picture(images),
                  "type_name": values[2] if len(values) > 2 else "",
                  "vod_year": values[0] if values else str(meta.get("vod_year") or ""),
                  "vod_area": values[1] if len(values) > 1 else str(meta.get("vod_area") or ""),
                  "vod_remarks": values[-1] if len(values) > 4 else "",
                  "vod_actor": info.get("主演") or info.get("演员") or str(meta.get("vod_actor") or ""),
                  "vod_director": info.get("导演") or str(meta.get("vod_director") or ""),
                  "vod_content": content[:2000]}
        section = root.find(cls="al-episode-panel")
        shows, groups, incomplete = [], [], False
        if section is not None:
            lines = []
            for panel in section.nodes(cls="al-episode-line"):
                episodes, seen = [], set()
                for link in panel.nodes("a", "al-episode"):
                    entry = self._episode(vid, _text(link.find("span")) or _text(link), link.get("href"))
                    if entry and entry[1] not in seen:
                        seen.add(entry[1])
                        episodes.append(entry)
                if episodes or _number(panel.get("data-pages")) > 1:
                    lines.append((panel, episodes))
            with ThreadPoolExecutor(max_workers=3) as pool:
                jobs = [(panel, pool.submit(self._expand_line, vid, section, panel, episodes))
                        for panel, episodes in lines]
                for panel, job in jobs:
                    episodes, complete = job.result()
                    incomplete = incomplete or not complete
                    if episodes:
                        name = _label(panel.get("data-label")) or "线路{}".format(len(shows) + 1)
                        if name in shows:
                            name += " ({})".format(panel.get("data-line-key"))
                        shows.append(name)
                        groups.append("#".join("{}${}".format(name, url) for name, url in episodes))
        result["vod_play_from"] = "$$$".join(shows)
        result["vod_play_url"] = "$$$".join(groups)
        if incomplete:
            result["vod_content"] += "\n部分线路后续集数加载失败，请稍后刷新详情。"
        return result

    def detailContent(self, array):
        self.init("")
        value = array[0] if isinstance(array, (list, tuple)) and array else array
        vid = self._video_id(value)
        try:
            detail = self._detail(vid) if vid else None
            return {"list": [detail] if detail else []}
        except Exception as error:
            self._note(error)
            return {"list": []}

    def _play(self, url, ref="", kind=""):
        headers = {"User-Agent": UA}
        if ref:
            headers["Referer"] = ref
        path = urllib.parse.urlsplit(url).path.lower()
        content_type = "application/vnd.apple.mpegurl" if kind == "hls" or path.endswith(".m3u8") else ""
        if path.endswith((".mp4", ".m4v")):
            content_type = "video/mp4"
        return {"parse": 0, "jx": 0, "url": url, "header": headers, "contentType": content_type}

    def playerContent(self, flag, id, vipFlags):
        self.init("")
        raw = str(id).strip()
        if "$" in raw and _http_url(raw.split("$", 1)[1]):
            raw = raw.split("$", 1)[1]
        if _is_media(raw):
            return self._play(raw, self.host + "/")
        current = self._abs(raw)
        fallback, visited = current, set()
        try:
            for _ in range(3):
                if current in visited:
                    break
                visited.add(current)
                html = self._fetch(current, ttl=20)
                root = _Document(html).root
                script = root.find("script", attr={"id": "al-playback-config"})
                if script is not None:
                    config = json.loads(script.raw_text())
                    direct = str(config.get("url") or "").replace("\\/", "/")
                    kind = str(config.get("engine") or "")
                    iframe = root.find("iframe", "al-player-iframe")
                    ref = "" if iframe is not None and iframe.get("referrerpolicy") == "no-referrer" else self.host + "/"
                    if _is_media(direct) or (kind in ("hls", "video") and _http_url(direct)):
                        return self._play(direct, ref, kind)
                    frame = self._abs(config.get("frameUrl"), current) if config.get("frameUrl") else ""
                    if frame:
                        target = urllib.parse.urlsplit(frame)
                        if target.netloc == urllib.parse.urlsplit(self.host).netloc:
                            current = frame
                            continue
                        # 只取播放器公开参数里的媒体地址，不把运营商网页误当直链。
                        nested = dict(urllib.parse.parse_qsl(target.query)).get("url", "")
                        if _is_media(nested):
                            return self._play(nested, ref)
                        fallback = frame
                        break
                match = re.search(r"player_[a-zA-Z0-9_]+\s*=\s*", html)
                if match:
                    data, _ = json.JSONDecoder().raw_decode(html[match.end():])
                    value = str(data.get("url") or "")
                    if str(data.get("encrypt")) == "1":
                        value = urllib.parse.unquote(value)
                    elif str(data.get("encrypt")) == "2":
                        value = urllib.parse.unquote(base64.b64decode(value).decode("utf-8"))
                    if _is_media(value):
                        return self._play(value, self.host + "/")
                for node in root.nodes():
                    if node.tag in ("video", "source") and _is_media(node.get("src")):
                        return self._play(node.get("src"), self.host + "/")
                break
        except Exception as error:
            self._note(error)
        return {"parse": 1, "jx": 0, "url": fallback, "header": {"User-Agent": UA}}

    def isVideoFormat(self, url):
        return False

    def isTextFormat(self, url):
        return False

    def manualVideoCheck(self):
        return False

    def localProxy(self, param):
        return None

    def destroy(self):
        return "destroy"
