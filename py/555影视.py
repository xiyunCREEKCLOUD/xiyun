# -*- coding: utf-8 -*-
"""
555影视 · OK影视 / TVBox Python 源
站点：https://555dy3.com
基于海洋CMS(maccms v10) 页面结构，仅用 Python 标准库实现。
支持：首页、分类、站点筛选、搜索、详情、多线路剧集、播放直链解析。
播放器无法直接提取时保留站点播放页供嗅探。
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
from html import unescape
from html.parser import HTMLParser

try:
    from base.spider import Spider as _BaseSpider
except ImportError:
    _BaseSpider = object

SITE = "https://555dy3.com"
SITE_NAME = "555影视"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
TIMEOUT = 15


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
    return bool(re.search(r"\.(?:m3u8|mp4|m4v|flv|mkv|ts|mpd)(?:\?|$)",
                          urllib.parse.urlsplit(value).path, re.I))


def _label(value):
    return re.sub(r"[\r\n#$]+", " ", str(value)).strip()


class Spider(_BaseSpider):
    VERSION = "555影视 v1.0"

    # 12 段筛选路径：id-area-by-class-lang-letter-?-?-page-?-?-year
    _SEG = {"area": 1, "by": 2, "class": 3, "lang": 4, "letter": 5, "page": 8, "year": 11}

    def __init__(self):
        if _BaseSpider is not object:
            try:
                _BaseSpider.__init__(self)
            except Exception:
                pass
        self.host = SITE
        self.img_proxy = ""
        self.inited = False
        self.last_error = ""
        self._cache = {}
        self._page_urls = {}
        self._blocked = {}
        self._lock = threading.RLock()
        # 走系统代理（若播放器/系统配置了）；无代理环境等同直连，不影响。
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler(),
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
            self.log("[555影视] " + self.last_error)
        except Exception:
            pass

    def _request(self, url, ref=""):
        headers = {"User-Agent": UA, "Referer": ref or self.host + "/",
                   "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
                   "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                   "Accept-Encoding": "gzip, deflate"}
        # 优先使用播放器内置 fetch：它与浏览器走同一网络栈，能访问需要系统
        # 代理/白名单的站点；urllib 裸连在部分环境会失败导致列表与详情全空。
        base_fetch = getattr(self, "fetch", None)
        if callable(base_fetch):
            for call in (lambda: base_fetch(url, headers), lambda: base_fetch(url)):
                try:
                    result = call()
                    if isinstance(result, bytes):
                        result = result.decode("utf-8", "replace")
                    if isinstance(result, str) and result.strip():
                        return result
                except Exception as error:
                    self._note("播放器fetch: " + str(error))
                    continue
        request = urllib.request.Request(url, headers=headers)
        with self._opener.open(request, timeout=TIMEOUT) as response:
            raw = response.read(12 * 1024 * 1024)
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

    def _picture(self, candidates):
        if isinstance(candidates, str):
            candidates = [candidates]
        candidates = [str(v) for v in (candidates or []) if v]
        for value in candidates:
            if value.startswith("data:"):
                continue
            url = self._abs(value)
            if _http_url(url):
                return self.img_proxy + urllib.parse.quote(url, safe="") if self.img_proxy else url
        return ""

    def _item_from_anchor(self, anchor):
        """从指向 voddetail 的 <a> 解析单条；兼容海报/卡片/轮播三种排布。"""
        href = anchor.get("href") or ""
        match = re.search(r"/voddetail/(\d+)\.html", href)
        if not match:
            return None
        vid = match.group(1)
        name = anchor.get("title") or ""
        pic = ""
        remark = ""

        # 海报式：<a class="module-poster-item" title=..> 内含 img[data-original] / .module-item-note
        if anchor.has_class("module-poster-item"):
            img = anchor.find("img")
            if img is not None:
                pic = img.get("data-original") or img.get("src") or ""
            title_node = anchor.find(cls="module-poster-item-title")
            name = name or _text(title_node)
            note = anchor.find(cls="module-item-note")
            remark = _text(note)
        # 卡片式：<a class="module-card-item-poster">，标题在兄弟 .module-card-item-title
        elif anchor.has_class("module-card-item-poster"):
            img = anchor.find("img")
            if img is not None:
                pic = img.get("data-original") or img.get("src") or ""
            note = anchor.find(cls="module-item-note")
            remark = _text(note)
            parent = anchor.parent
            if parent is not None:
                title_box = parent.find(cls="module-card-item-title")
                if title_box is not None:
                    name = name or _text(title_box)
                info = parent.find(cls="module-info-item-content")
                if info is not None and not remark:
                    remark = _text(info)
        # 轮播式：<a class="banner lazyload-bg" data-bg=..> 标题在兄弟 .mobile-v-info .v-title
        elif anchor.has_class("banner") or anchor.get("data-bg"):
            pic = anchor.get("data-bg") or ""
            parent = anchor.parent
            if parent is not None:
                title_box = parent.find(cls="v-title")
                name = name or _text(title_box)
                ins = parent.find(cls="v-ins")
                if ins is not None:
                    remark = _text(ins.find("p"))

        # 通用兜底：向上找容器里的图片与标题
        if not name:
            parent = anchor.parent
            for _ in range(3):
                if parent is None:
                    break
                img = parent.find("img")
                if img is not None and (img.get("data-original") or img.get("src")):
                    pic = pic or (img.get("data-original") or img.get("src"))
                name = name or _text(parent.find(cls="module-poster-item-title"))
                parent = parent.parent
        if not pic:
            style = anchor.get("style") or ""
            bg = re.search(r"url\(([^)]+)\)", style)
            if bg:
                pic = bg.group(1).strip('"\' ')

        name = re.sub(r"<[^>]+>", "", unescape(name)).strip()
        if not name:
            return None
        return {"vod_id": vid, "vod_name": name,
                "vod_pic": self._picture(pic), "vod_remarks": _label(remark)}

    def _items(self, root):
        items, seen = [], set()
        for anchor in root.nodes("a"):
            if "/voddetail/" not in anchor.get("href"):
                continue
            item = self._item_from_anchor(anchor)
            if not item or item["vod_id"] in seen:
                continue
            seen.add(item["vod_id"])
            items.append(item)
        return items

    def _categories(self, root):
        nav = root.find(cls="navbar-items") or root
        cats, seen = [], set()
        for link in nav.nodes("a"):
            href = link.get("href") or ""
            match = re.search(r"/vodtype/(\d+)\.html", href)
            name = link.get("title") or _text(link)
            # 站外推广链接与无标题导航不算分类
            if not match or not name or _http_url(href) and self.host not in href:
                continue
            tid = match.group(1)
            if tid in seen:
                continue
            seen.add(tid)
            cats.append({"type_id": tid, "type_name": name})
        if not cats:
            cats = [{"type_id": tid, "type_name": name} for tid, name in
                    (("1", "电影"), ("2", "连续剧"), ("126", "短剧"),
                     ("4", "动漫"), ("3", "综艺纪录"))]
        return cats

    def _filters(self, tid, root=None):
        """从分类筛选页抓取各维度候选值。"""
        try:
            root = root or self._document("/vodshow/{}.html".format(tid), ttl=300)
        except Exception as error:
            self._note(error)
            return []
        names = {"area": "地区", "by": "排序", "class": "类型", "lang": "语言",
                 "letter": "字母", "year": "年份"}
        groups = {}
        for box in root.nodes(cls="module-class-item"):
            title_node = box.find(cls="module-item-title")
            label = _text(title_node).replace("选择", "").strip()
            if not label:
                continue
            key = ""
            for candidate, text in names.items():
                if label.startswith(text) or text in label:
                    key = candidate
                    break
            if not key:
                continue
            entries = []
            for link in box.nodes("a"):
                href = _text(link) and link.get("href") or ""
                match = re.search(r"/vodshow/[^/]*\.html", href)
                if not match:
                    continue
                segs = match.group(0).split("/vodshow/")[-1].replace(".html", "").split("-")
                idx = self._SEG.get(key)
                if idx is None or idx >= len(segs):
                    continue
                value = urllib.parse.unquote(segs[idx])
                name = link.get("title") or _text(link)
                if name and value and all(e["v"] != value for e in entries):
                    entries.append({"n": name, "v": value})
            if entries:
                groups.setdefault(key, {"key": key, "name": label, "value": []})
                groups[key]["value"].extend(entries)
        return list(groups.values())

    def _vodshow_url(self, tid, page=1, ext=None):
        segs = [""] * 12
        segs[0] = str(tid)
        for key, value in _ext_dict(ext).items():
            idx = self._SEG.get(str(key).lower())
            if idx is not None and str(value):
                segs[idx] = urllib.parse.quote(str(value), safe="")
        if page > 1:
            segs[self._SEG["page"]] = str(page)
        return "/vodshow/{}.html".format("-".join(segs))

    @staticmethod
    def _page_result(items, page=1, pagecount=1, limit=24, total=None):
        return {"page": page, "pagecount": max(1, pagecount), "limit": limit,
                "total": total if total is not None else (pagecount * limit if items else 0),
                "list": items}

    def homeContent(self, filter):
        self.init("")
        # class / filters 必须先给兜底，任何异常路径都要返回完整三字段结构，
        # 否则部分播放器不渲染首页分类导航。
        classes = self._categories(_Node())
        result = {"class": classes, "list": [], "filters": {}}
        try:
            root = self._document(self.host + "/")
            fetched = self._categories(root)
            if fetched:
                result["class"] = fetched
            result["list"] = self._items(root)[:60]
            if filter:
                groups = {}
                for cat in result["class"]:
                    try:
                        values = self._filters(cat["type_id"])
                        if values:
                            groups[cat["type_id"]] = values
                    except Exception as error:
                        self._note(error)
                result["filters"] = groups
            return result
        except Exception as error:
            self._note(error)
            return result

    def homeVideoContent(self):
        self.init("")
        try:
            return {"list": self._items(self._document(self.host + "/"))[:60]}
        except Exception as error:
            self._note(error)
            return {"list": []}

    def _pagination(self, root, current, url):
        """从 #page 分页条解析页码与末页。"""
        pages = {current: url}
        nav = root.find(attr={"id": "page"}) or root
        for link in nav.nodes("a"):
            href = link.get("href") or ""
            name = _text(link)
            title = link.get("title") or ""
            if not href or href.startswith(("#", "javascript:")):
                continue
            target = self._abs(href, url)
            if urllib.parse.urlsplit(target).netloc != urllib.parse.urlsplit(self.host).netloc:
                continue
            if re.fullmatch(r"\d+", name):
                pages[int(name)] = target
            elif "尾页" in title or "尾页" in name:
                match = re.search(r"-(\d+)---\.html", target)
                if match:
                    pages[_number(match.group(1))] = target
            elif re.search(r"下一页|下页|next", title + name, re.I):
                pages[current + 1] = target
        return pages

    def categoryContent(self, tid, pg, filter, extend):
        self.init("")
        page = _number(pg)
        tid = str(tid)
        if not tid.isdigit():
            return self._page_result([], page)
        key = (tid, tuple(sorted((str(k), str(v)) for k, v in _ext_dict(extend).items() if v)))
        url = self._vodshow_url(tid, 1, extend)
        try:
            root = self._document(url)
            abs_url = self._abs(url)
            pages = self._pagination(root, 1, abs_url)
            self._page_urls.setdefault(key, {}).update(pages)
            if page > 1:
                target = self._page_urls.get(key, {}).get(page) or self._abs(
                    self._vodshow_url(tid, page, extend))
                root = self._document(target)
                self._page_urls.setdefault(key, {}).update(self._pagination(root, page, target))
            items = self._items(root)
            return self._page_result(items, page, max(self._page_urls.get(key, {1: 1})))
        except Exception as error:
            self._note(error)
            return self._page_result([], page)

    def searchContent(self, key, quick, pg="1"):
        self.init("")
        page = _number(pg)
        keyword = str(key or "").strip()[:80]
        if not keyword:
            return {"list": [], "page": page, "pagecount": 1, "limit": 24, "total": 0}
        try:
            path = "/vodsearch/{}.html".format(urllib.parse.quote(keyword) + "-" * 13)
            root = self._document(path)
            items = self._items(root)
            return self._page_result(items, page, 1, 24, len(items))
        except Exception as error:
            self._note(error)
            return {"list": [], "page": page, "pagecount": 1, "limit": 24, "total": 0}

    @staticmethod
    def _video_id(value):
        value = str(value)
        if value.isdigit():
            return value
        match = re.search(r"/vod(?:detail|play)/(\d+)(?:\.html|[-/])", value)
        return match.group(1) if match else ""

    def _detail(self, vid):
        root = self._document("/voddetail/{}.html".format(vid))
        heading = root.find("h1")
        if not _text(heading):
            return None
        # 海报：详情信息区 .module-info-poster .module-item-pic img
        pic = ""
        poster_box = root.find(cls="module-info-poster")
        if poster_box is not None:
            img = poster_box.find("img")
            if img is not None:
                pic = img.get("data-original") or img.get("src") or ""
        # 详情信息：导演/主演/简介从 .module-info-item，年份地区从 .module-info-tag-link
        actor = director = content = area = year = ""
        for item in root.nodes(cls="module-info-item"):
            key_node = item.find(cls="module-info-item-title")
            val_node = item.find(cls="module-info-item-content")
            key = _text(key_node).rstrip(":： ")
            value = _text(val_node).replace(" / ", ",").strip(" ,")
            if key in ("导演",) and not director:
                director = value
            elif key in ("主演", "演员") and not actor:
                actor = value
            elif key in ("地区",) and not area:
                area = value
            elif not key and len(value) > 30 and not content:
                content = value
        tag_box = root.find(cls="module-info-tag")
        if tag_box is not None:
            tags = [_text(a) for a in tag_box.nodes("a")]
            for tag in tags:
                if re.fullmatch(r"(?:19|20)\d{2}", tag) and not year:
                    year = tag
                elif tag in ("大陆", "香港", "台湾", "美国", "日本", "韩国", "英国", "法国") and not area:
                    area = tag
        raw = root.raw_text()
        m = re.search(r"player_[a-zA-Z0-9_]+\s*=\s*", raw)
        if m:
            try:
                data, _ = json.JSONDecoder().raw_decode(raw[m.end():])
                vod = data.get("vod_data") or {}
                actor = actor or str(vod.get("vod_actor") or "").replace(", ", ",")
                director = director or str(vod.get("vod_director") or "").replace(", ", ",")
            except Exception:
                pass
        if not year:
            ym = re.search(r"(?:19|20)\d{2}", _text(root.find(cls="module-info-tag")))
            year = ym.group(0) if ym else ""

        # 线路名与播放块严格按 DOM 顺序对应
        tabs = [x.get("data-dropdown-value") for x in
                root.nodes(cls="module-tab-item") if x.get("data-dropdown-value")]
        blocks = list(root.nodes(cls="module-play-list"))
        shows, groups = [], []
        for idx, block in enumerate(blocks):
            episodes, seen = [], set()
            for link in block.nodes("a", "module-play-list-link"):
                href = link.get("href") or ""
                if "/vodplay/" not in href:
                    continue
                target = self._abs(href)
                if urllib.parse.urlsplit(target).netloc != urllib.parse.urlsplit(self.host).netloc:
                    continue
                name = _text(link.find("span")) or _text(link) or "播放"
                name = _label(name)
                if target in seen:
                    continue
                seen.add(target)
                episodes.append("{}${}".format(name, target))
            if not episodes:
                continue
            line_name = tabs[idx] if idx < len(tabs) else "线路{}".format(idx + 1)
            if line_name in shows:
                line_name = "{} ({})".format(line_name, idx + 1)
            shows.append(line_name)
            groups.append("#".join(episodes))
        return {"vod_id": vid, "vod_name": _text(heading),
                "vod_pic": self._picture(pic), "vod_content": content[:2000],
                "vod_actor": _label(actor), "vod_director": _label(director),
                "vod_area": _label(area), "vod_year": year,
                "vod_play_from": "$$$".join(shows), "vod_play_url": "$$$".join(groups)}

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

    def _play(self, url, ref="", content_type=""):
        headers = {"User-Agent": UA}
        if ref:
            headers["Referer"] = ref
        if not content_type:
            path = urllib.parse.urlsplit(url).path.lower()
            if path.endswith(".m3u8"):
                content_type = "application/vnd.apple.mpegurl"
            elif path.endswith((".mp4", ".m4v")):
                content_type = "video/mp4"
        return {"parse": 0, "jx": 0, "url": url, "header": headers,
                "contentType": content_type}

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
            for _ in range(4):
                if current in visited:
                    break
                visited.add(current)
                html = self._fetch(current, ttl=20, ref=self.host + "/")
                root = _Document(html).root
                # player_xxx={...} 直链
                m = re.search(r"player_[a-zA-Z0-9_]+\s*=\s*", html)
                if m:
                    try:
                        data, _ = json.JSONDecoder().raw_decode(html[m.end():])
                        value = str(data.get("url") or "").replace("\\/", "/")
                        encrypt = str(data.get("encrypt") or "0")
                        if encrypt == "1":
                            value = urllib.parse.unquote(value)
                        elif encrypt == "2":
                            value = urllib.parse.unquote(
                                __import__("base64").b64decode(value).decode("utf-8"))
                        if _is_media(value):
                            return self._play(value, self.host + "/")
                        link = str(data.get("link") or "")
                        if link and self._abs(link) not in visited:
                            current = self._abs(link)
                            continue
                    except Exception as error:
                        self._note("player 变量解析: " + str(error))
                # video / source 标签
                for node in root.nodes():
                    if node.tag in ("video", "source") and _is_media(node.get("src")):
                        return self._play(node.get("src"), self.host + "/")
                # 页面内 m3u8
                found = re.search(r"(https?://[^\s\"']+\.m3u8[^\s\"']*)", html)
                if found:
                    return self._play(found.group(1), self.host + "/")
                # iframe 递归
                iframe = root.find("iframe")
                if iframe is not None and iframe.get("src"):
                    target = self._abs(iframe.get("src"), current)
                    if target not in visited and _http_url(target):
                        current = target
                        continue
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
        pass
