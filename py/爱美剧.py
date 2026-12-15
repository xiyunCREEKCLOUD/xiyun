# -*- coding: utf-8 -*-
"""
爱美剧 · OK影视 / TVBox Python 源
站点：https://aimeiju3.com
支持：首页、分类、筛选、搜索、详情、多线路选集、播放地址解析。
仅使用 Python 标准库，无第三方依赖。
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

SITE = "https://aimeiju3.com"
SITE_NAME = "爱美剧"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
TIMEOUT = 12

FALLBACK_CATEGORIES = [
    ("1", "电影"), ("2", "连续剧"), ("126", "短剧"),
    ("4", "动漫"), ("3", "综艺"),
]

# 筛选字段在 /vodshow/ 路径里的段位：id-class-area-by-lang-letter-??-??-page-??-year
FILTER_SLOTS = {"area": 1, "by": 2, "class": 3, "lang": 4, "year": 11}
FILTER_NAMES = {"剧情": "class", "地区": "area", "年份": "year",
                "语言": "lang", "排序": "by"}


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
    return bool(re.search(r"\.(?:m3u8|mp4|m4v|mov|webm|flv|mkv|ts|mpd)(?:\?|$)",
                          str(value), re.I))


def _label(value):
    return re.sub(r"[\r\n#$]+", " ", str(value)).strip()


def _quoted(value):
    return urllib.parse.quote(str(value or ""), safe="")


class Spider(_BaseSpider):

    VERSION = "爱美剧 v1.0"

    def __init__(self):
        if _BaseSpider is not object:
            try:
                _BaseSpider.__init__(self)
            except Exception:
                pass
        self.host = SITE
        self._hosts = [SITE]
        self.img_proxy = ""
        self._debug = False
        self.inited = False
        self.last_error = ""
        self._seq = 0
        self._cache = {}
        self._det_cache = {}
        self._blocked = {}
        self._lock = threading.RLock()
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self._opener_alt = self._opener
        try:
            import ssl
            context = ssl._create_unverified_context()
            self._opener_alt = urllib.request.build_opener(
                urllib.request.ProxyHandler({}),
                urllib.request.HTTPSHandler(context=context),
                urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        except Exception:
            pass

    def getName(self):
        return SITE_NAME + "┃[py]"

    def init(self, extend=""):
        if self.inited:
            return None
        config = _ext_dict(extend)
        address = str(config.get("host") or "")
        if not address and isinstance(extend, str) and _http_url(extend):
            address = extend
        if _http_url(address):
            parts = urllib.parse.urlsplit(address)
            self.host = urllib.parse.urlunsplit((parts.scheme, parts.netloc, "", "", ""))
        self._hosts = [self.host]
        for candidate in ("https://www.aimeiju3.com", "https://aimeiju.org"):
            if candidate not in self._hosts:
                self._hosts.append(candidate)
        self.img_proxy = str(config.get("img_proxy") or "")
        self._debug = str(config.get("debug") or "") in ("1", "true", "True")
        self.inited = True
        return None

    def _note(self, error):
        self.last_error = str(error)
        if not hasattr(self, "_errors"):
            self._errors = []
        self._errors.append(self.last_error)
        if len(self._errors) > 12:
            self._errors.pop(0)
        try:
            self.log("[" + SITE_NAME + "] " + self.last_error)
        except Exception:
            pass

    def _diagnose(self, items):
        if self._debug and not items:
            detail = " | ".join(getattr(self, "_errors", [])[-3:]) or "未知错误"
            return [{"vod_id": "0", "vod_name": "诊断：" + detail[:100],
                     "vod_pic": "", "vod_remarks": "仅调试模式显示"}]
        return items

    def _abs(self, value, base=""):
        return urllib.parse.urljoin(base or self.host + "/", unescape(str(value or "")).strip())

    def _bust(self, url):
        """CDN 对无查询串的页面会缓存 zstd 编码，带一个变化参数取回可解码响应。"""
        parts = urllib.parse.urlsplit(url)
        query = dict(urllib.parse.parse_qsl(parts.query, keep_blank_values=True))
        self._seq += 1
        query["_cb"] = "%d%d" % (int(time.time() * 1000) % 1000000000, self._seq % 1000)
        return urllib.parse.urlunsplit(
            (parts.scheme, parts.netloc, parts.path,
             urllib.parse.urlencode(query), parts.fragment))

    def _request(self, url, ref="", form=None):
        target = self._abs(url)
        origin = urllib.parse.urlunsplit(
            (urllib.parse.urlsplit(target).scheme,
             urllib.parse.urlsplit(target).netloc, "", "", ""))
        headers = {
            "User-Agent": UA,
            "Referer": ref or origin + "/",
            "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
            "Accept-Encoding": "gzip, deflate",
        }
        payload = None
        if form is not None:
            payload = urllib.parse.urlencode(form).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            target = self._bust(target)

        last_error = None
        openers = [self._opener]
        if self._opener_alt is not self._opener:
            openers.append(self._opener_alt)
        for attempt in range(3):
            opener = openers[1] if attempt == 2 and len(openers) > 1 else openers[0]
            request = urllib.request.Request(target, data=payload, headers=headers)
            try:
                with opener.open(request, timeout=TIMEOUT) as response:
                    encoding = (response.headers.get("Content-Encoding") or "").lower()
                    if encoding == "zstd" and attempt < 2 and form is None:
                        target = self._bust(target)
                        continue
                    raw = response.read(8 * 1024 * 1024)
                    if encoding == "gzip":
                        raw = gzip.decompress(raw)
                    elif encoding == "deflate":
                        try:
                            raw = zlib.decompress(raw)
                        except zlib.error:
                            raw = zlib.decompress(raw, -zlib.MAX_WBITS)
                    if encoding == "zstd":
                        raise IOError("无法解码站点压缩响应")
                    charset = response.headers.get_content_charset() or "utf-8"
                    if charset.lower() in ("gbk", "gb2312"):
                        charset = "gb18030"
                    return raw.decode(charset, errors="replace")
            except urllib.error.HTTPError:
                raise
            except Exception as error:
                last_error = error
                if form is not None or attempt >= 2:
                    break
                target = self._bust(target)
        if last_error is not None:
            raise last_error
        return ""

    def _fetch(self, url, ttl=120, ref="", form=None):
        if form is not None:
            return self._request(url, ref, form)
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

    def _page(self, url, ttl=120, ref=""):
        """同一路径依次尝试可用域名，任一返回成功即止。"""
        raw = str(url or "")
        absolute = _http_url(raw)
        if absolute:
            parts = urllib.parse.urlsplit(raw)
            path = parts.path or "/"
            if parts.query:
                path += "?" + parts.query
            candidates = [raw]
            for host in self._hosts:
                target = host.rstrip("/") + path
                if target not in candidates:
                    candidates.append(target)
        else:
            candidates = [host.rstrip("/") + "/" + raw.lstrip("/")
                          for host in self._hosts]
        last_error = None
        for target in candidates:
            try:
                return self._fetch(target, ttl, ref or target)
            except Exception as error:
                last_error = error
                self._note("页面请求失败 %s：%s" % (target[:70], error))
        if last_error is not None:
            raise last_error
        return ""

    def _document(self, url, ttl=120, ref=""):
        return _Document(self._page(url, ttl, ref)).root

    def _home(self):
        last_error = None
        for path in ("/", "/index.html", "/?v=1"):
            try:
                root = self._document(path)
                if root.find(cls="film-card") or root.find(cls="feature-card"):
                    return root
            except Exception as error:
                last_error = error
        if last_error is not None:
            self._note("首页加载失败：" + str(last_error))
        return _Node()

    def _items_loose(self, html):
        """页面结构变化时的正则兜底，只取详情页链接附近的海报与标题。"""
        found = {}
        for match in re.finditer(r"<a[^>]*href=[\"'](/voddetail/(\d+)\.html)[\"'][^>]*>(.*?)</a>",
                                 html or "", re.S | re.I):
            vid = match.group(2)
            info = found.setdefault(vid, {"name": "", "pic": ""})
            block = match.group(3)
            image = re.search(r"<img[^>]*src=[\"']([^\"']+)[\"']", block, re.I)
            if image and not info["pic"]:
                info["pic"] = self._picture([image.group(1)])
            name = re.sub(r"<[^>]+>", " ", block)
            name = unescape(unescape(name)).strip()
            if name and not info["name"]:
                info["name"] = name[:80]
        return [{"vod_id": vid, "vod_name": info["name"], "vod_pic": info["pic"],
                 "vod_remarks": "", "vod_content": ""}
                for vid, info in found.items() if info["name"]]

    def _picture(self, candidates):
        if isinstance(candidates, str):
            candidates = [candidates]
        candidates = [str(value) for value in (candidates or []) if value]
        for value in candidates:
            if value.startswith("data:") or re.search(r"placeholder|/logo\.", value, re.I):
                continue
            url = self._abs(value)
            if _http_url(url):
                return self.img_proxy + _quoted(url) if self.img_proxy else url
        return ""

    def _items(self, root):
        """首页轮播卡片与列表卡片统一解析。"""
        items, seen = [], set()
        for card in root.nodes("article", "feature-card"):
            title = card.find("h2")
            link = title.find("a") if title is not None else None
            match = re.search(r"/voddetail/(\d+)\.html", link.get("href") if link else "")
            if not match or match.group(1) in seen:
                continue
            vid = match.group(1)
            image = card.find(cls="feature-poster") or card
            pic = self._picture([image.find("img").get("src")]) if image.find("img") else ""
            meta = card.find(cls="feature-meta")
            summary = card.find(cls="feature-summary")
            seen.add(vid)
            items.append({
                "vod_id": vid,
                "vod_name": unescape(_text(link)),
                "vod_pic": pic,
                "vod_remarks": unescape(_text(meta)),
                "vod_content": unescape(unescape(_text(summary)))[:400],
            })
        for card in root.nodes("article", "film-card"):
            link = card.find("a", "poster-link")
            title = card.find("h3")
            title_link = title.find("a") if title is not None else None
            href = (link.get("href") if link else "") or (title_link.get("href") if title_link else "")
            match = re.search(r"/voddetail/(\d+)\.html", href)
            if not match or match.group(1) in seen:
                continue
            vid = match.group(1)
            image = link.find("img") if link else None
            state = card.find(cls="film-state")
            detail = card.find("p")
            seen.add(vid)
            items.append({
                "vod_id": vid,
                "vod_name": _text(title_link) or (link.get("aria-label") or "").replace("查看", "").replace("详情", ""),
                "vod_pic": self._picture([image.get("src")]) if image is not None else "",
                "vod_remarks": _text(state),
                "vod_content": _text(detail),
            })
        return items

    def _categories(self, root):
        nav = root.find("nav", "primary-nav") or root
        cats, seen = [], set()
        for link in nav.nodes("a"):
            match = re.fullmatch(r"/vodshow/(\d+)-+\.html", link.get("href"))
            name = _text(link)
            if match and name and match.group(1) not in seen:
                seen.add(match.group(1))
                cats.append({"type_id": match.group(1), "type_name": name})
        return cats or [{"type_id": tid, "type_name": name}
                        for tid, name in FALLBACK_CATEGORIES]

    def _filters(self, tid):
        root = self._document("/vodshow/%s-----------.html" % tid, ttl=300)
        filters = []
        for row in root.nodes(cls="pk-filter-row"):
            label = row.find(cls="pk-filter-label")
            key = FILTER_NAMES.get(_text(label), "")
            if not key:
                continue
            entries = []
            for link in row.nodes("a"):
                match = re.search(r"/vodshow/([^/]+?)\.html(?:\?|$)", link.get("href"))
                if not match:
                    continue
                parts = match.group(1).split("-")
                if len(parts) != 12:
                    continue
                value = urllib.parse.unquote(parts[FILTER_SLOTS[key]])
                name = _text(link) or value
                if all(entry["v"] != value for entry in entries):
                    entries.append({"n": name, "v": value})
            if entries:
                filters.append({"key": key, "name": _text(label), "value": entries})
        return filters

    def homeContent(self, filter):
        self.init("")
        root, html = _Node(), ""
        try:
            html = self._page(self.host + "/")
            root = _Document(html).root
        except Exception as error:
            self._note(error)
        classes = self._categories(root)
        items = self._items(root)
        if not items:
            items = self._items_loose(html)
            self._note("首页卡片结构未匹配，已用详情页链接兜底解析：" + str(len(items)) + " 条")
        result = {"class": classes, "list": self._diagnose(items)[:60]}
        if filter:
            groups = {}
            tids = [cat["type_id"] for cat in classes]
            try:
                with ThreadPoolExecutor(max_workers=3) as pool:
                    jobs = [(tid, pool.submit(self._filters, tid)) for tid in tids]
                    for tid, job in jobs:
                        try:
                            values = job.result()
                            if values:
                                groups[tid] = values
                        except Exception as error:
                            self._note(error)
            except Exception as error:
                self._note("并发筛选不可用，改用串行：" + str(error))
                for tid in tids:
                    try:
                        values = self._filters(tid)
                        if values:
                            groups[tid] = values
                    except Exception as fallback_error:
                        self._note(fallback_error)
            if groups:
                result["filters"] = groups
        return result

    def homeVideoContent(self):
        self.init("")
        try:
            html = self._page(self.host + "/")
            items = self._items(_Document(html).root)
            if not items:
                items = self._items_loose(html)
            return {"list": self._diagnose(items)[:60]}
        except Exception as error:
            self._note(error)
            return {"list": []}

    @staticmethod
    def _page_result(items, page=1, pagecount=1, total=None):
        limit = 48
        return {"page": page, "pagecount": max(1, pagecount), "limit": limit,
                "total": total if total is not None else (pagecount * limit if items else 0),
                "list": items}

    def _pagination(self, root, current, url):
        pages = {current: url}
        for nav in root.nodes(attr={"id": "page"}):
            for link in nav.nodes("a"):
                href = link.get("href")
                if not href or href.startswith(("#", "javascript:")):
                    continue
                match = re.search(r"/vodshow/([^/]+?)\.html", href)
                if not match:
                    continue
                parts = match.group(1).split("-")
                number = parts[8] if len(parts) == 12 and parts[8].isdigit() else ""
                name = _text(link)
                if number:
                    pages[int(number)] = self._abs(href, url)
                elif name.isdigit():
                    pages[int(name)] = self._abs(href, url)
                elif re.search(r"下一页|下页|next|尾页|末页", name, re.I):
                    pages[current + 1] = self._abs(href, url)
        return pages

    def categoryContent(self, tid, pg, filter, extend):
        self.init("")
        page = _number(pg)
        tid = str(tid)
        if tid.startswith("t_"):
            tid = tid[2:]
        if not tid.isdigit():
            return self._page_result([], page)
        values = {str(k): str(v) for k, v in _ext_dict(extend).items()
                  if k in FILTER_SLOTS and v}
        selected = values.pop("type", "")
        if selected.isdigit():
            tid = selected
        segments = [""] * 12
        segments[0] = tid
        for key, slot in FILTER_SLOTS.items():
            if values.get(key):
                segments[slot] = _quoted(values[key])
        if page > 1:
            segments[8] = str(page)
        path = "/vodshow/" + "-".join(segments) + ".html"
        try:
            html = self._page(path)
            root = _Document(html).root
            items = self._items(root)
            if not items:
                items = self._items_loose(html)
            pages = self._pagination(root, page, self._abs(path))
            return self._page_result(self._diagnose(items), page, max(pages),
                                     len(items) * max(pages) if items else 0)
        except Exception as error:
            self._note(error)
            if page == 1 and not values:
                try:
                    html = self._page("/vodshow/%s-----------.html" % tid)
                    root = _Document(html).root
                    items = self._items(root) or self._items_loose(html)
                    return self._page_result(self._diagnose(items), 1, 1, len(items))
                except Exception as fallback_error:
                    self._note(fallback_error)
            return self._page_result([], page)

    def searchContent(self, key, quick, pg="1"):
        self.init("")
        page = _number(pg)
        keyword = str(key).strip()[:80]
        if not keyword:
            return {"list": [], "page": page, "pagecount": 1, "limit": 48, "total": 0}
        path = "/vodsearch/-------------.html?wd=" + _quoted(keyword)
        if page > 1:
            path += "&page=%d" % page
        try:
            html = self._page(path, ttl=60)
            items = self._items(_Document(html).root) or self._items_loose(html)
            return self._page_result(self._diagnose(items), page,
                                     1 if len(items) < 48 else page + 1, len(items))
        except Exception as error:
            self._note(error)
            return {"list": [], "page": page, "pagecount": 1, "limit": 48, "total": 0}

    def _video_id(self, value):
        value = str(value)
        if value.isdigit():
            return value
        match = re.search(r"/voddetail/(\d+)(?:\.html|[-/])", value)
        return match.group(1) if match else ""

    def _detail_page(self, vid):
        now = time.time()
        hit = self._det_cache.get(vid)
        if hit and now - hit[0] < 120:
            return hit[1]
        root = self._document("/voddetail/%s.html" % vid)
        section = root.find(cls="pk-detail") or root
        heading = section.find("h1") or root.find("h1")
        if not _text(heading):
            raise ValueError("详情页面没有标题")

        image = section.find("img", "pk-detail-poster")
        if image is None:
            image = section.find("img")
        meta = section.find(cls="pk-meta")
        meta_values = [_text(node) for node in meta.nodes()
                       if node.tag in ("a", "span") and _text(node)] if meta else []
        year = next((v for v in meta_values if re.fullmatch(r"(19|20)\d{2}", v)), "")
        area = next((v for v in meta_values if v != year and not re.search(r"[,\，]", v)), "")
        genre = next((v for v in meta_values if re.search(r"[,\，]", v)), "")
        synopsis = section.find(cls="pk-synopsis")
        info = {}
        for definition in section.nodes("dl"):
            label = ""
            for child in definition.children:
                if not isinstance(child, _Node):
                    continue
                if child.tag == "dt":
                    label = _text(child).rstrip(":： ")
                elif child.tag == "dd" and label:
                    info[label] = _text(child)
                    label = ""

        sources = {}
        for link in root.nodes("a"):
            if "data-detail-source" not in link.attrs:
                continue
            sid = link.get("data-source-sid")
            if not sid:
                continue
            name = (link.get("data-source-name")
                    or _text(link.find(cls="amj-source-name"))
                    or "线路" + sid)
            sources.setdefault(sid, name)

        lines = []
        for sid, name in sources.items():
            panel = root.find(attr={"data-pk-source-panel": sid})
            episodes, seen = [], set()
            if panel is not None:
                for episode in panel.nodes("a", "module-play-list-link"):
                    href = episode.get("href")
                    if not re.search(r"/vodplay/\d+-%s-\d+\.html" % re.escape(sid), href):
                        continue
                    if href in seen:
                        continue
                    seen.add(href)
                    episodes.append([_label(_text(episode)) or "播放", self._abs(href)])
            if not episodes:
                episodes = [["正片", self._abs("/vodplay/%s-%s-1.html" % (vid, sid))]]
            lines.append((name, episodes))

        vod = {
            "vod_id": vid,
            "vod_name": _text(heading),
            "vod_pic": self._picture([image.get("src")]) if image is not None else "",
            "vod_remarks": info.get("状态") or info.get("更新") or (meta_values[-1] if meta_values else ""),
            "vod_year": year,
            "vod_area": area,
            "vod_type": genre,
            "vod_actor": info.get("主演", ""),
            "vod_director": info.get("导演", ""),
            "vod_content": _text(synopsis)[:2000],
            "vod_play_from": "$$$".join(name for name, _ in lines),
            "vod_play_url": "$$$".join(
                "#".join("%s$%s" % (label, href) for label, href in episodes)
                for _, episodes in lines),
        }
        self._det_cache[vid] = (now, vod)
        return vod

    def detailContent(self, array):
        self.init("")
        value = array[0] if isinstance(array, (list, tuple)) and array else array
        vid = self._video_id(value)
        try:
            return {"list": [self._detail_page(vid)] if vid else []}
        except Exception as error:
            self._note(error)
            return {"list": []}

    def _play(self, url, ref="", kind=""):
        headers = {"User-Agent": UA}
        if ref:
            headers["Referer"] = ref
        path = urllib.parse.urlsplit(str(url)).path.lower()
        content_type = ""
        hint = str(kind or "").lower()
        if path.endswith(".m3u8") or hint in ("hls", "m3u8", "application/x-mpegurl"):
            content_type = "application/vnd.apple.mpegurl"
        elif path.endswith((".mp4", ".m4v", ".mov")) or hint in ("mp4", "video/mp4"):
            content_type = "video/mp4"
        elif path.endswith(".mpd") or hint in ("mpd", "dash", "application/dash+xml"):
            content_type = "application/dash+xml"
        return {"parse": 0, "jx": 0, "url": url, "header": headers,
                "contentType": content_type}

    def _sniff(self, url):
        return {"parse": 1, "jx": 0, "url": url, "header": {"User-Agent": UA}}

    def playerContent(self, flag, id, vipFlags):
        self.init("")
        raw = str(id or "").strip()
        if "$" in raw:
            raw = raw.rsplit("$", 1)[-1]
        if not raw:
            return self._sniff("")
        if _is_media(raw):
            return self._play(raw, self.host + "/")

        play_url = self._abs(raw)
        try:
            html = self._page(play_url, ttl=20, ref=play_url)
        except Exception as error:
            self._note(error)
            return self._sniff(play_url)

        config = {}
        match = re.search(r'<script[^>]*id="amj-player-data"[^>]*>([\s\S]*?)</script>',
                          html, re.S)
        if match:
            try:
                config = json.loads(match.group(1))
            except (ValueError, TypeError):
                config = {}
        if not config:
            match = re.search(r"player_[a-zA-Z0-9_]+\s*=\s*(\{.*?\})", html, re.S)
            if match:
                try:
                    config = json.loads(match.group(1))
                except (ValueError, TypeError):
                    config = {}

        url = str(config.get("url") or "").replace("\\/", "/")
        encryption = _number(config.get("encrypt") or 0, 0)
        if encryption == 1:
            url = urllib.parse.unquote(url)
        elif encryption == 2:
            try:
                padded = url + "=" * (-len(url) % 4)
                url = urllib.parse.unquote(base64.b64decode(padded).decode("utf-8", "replace"))
            except Exception as error:
                self._note(error)
                url = ""
        elif encryption > 2:
            url = ""
            if encryption >= 4:
                # 私有播放令牌由站点解析接口换取真实媒体地址。
                try:
                    response = self._fetch(
                        self.host + "/amj-play.php", ttl=0, ref=play_url,
                        form={"token": str(config.get("url") or "")})
                    payload = json.loads(response)
                    if payload.get("error") or not payload.get("url"):
                        self._note(payload.get("message") or "播放令牌需要验证")
                        return self._sniff(play_url)
                    url = str(payload["url"]).replace("\\/", "/")
                    return self._play(url, self.host + "/", payload.get("type") or "")
                except Exception as error:
                    self._note(error)
                    return self._sniff(play_url)

        if _http_url(url):
            return self._play(url, self.host + "/", config.get("type") or "")
        for node in _Document(html).root.nodes():
            if node.tag in ("video", "source") and _http_url(node.get("src")):
                return self._play(node.get("src"), self.host + "/")
        return self._sniff(play_url)

    def isVideoFormat(self, url):
        return _is_media(url)

    def isTextFormat(self, url):
        return False

    def manualVideoCheck(self):
        return False

    def localProxy(self, param):
        return [404, "text/plain", "", None]

    def destroy(self):
        try:
            self._opener.close()
        except Exception:
            pass
        return None
