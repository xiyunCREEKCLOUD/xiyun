# -*- coding: utf-8 -*-
"""
咸鱼影视 (jxw888.cn) · TVBox Python 源

站点：https://www.jxw888.cn
类型：通用网页 HTML 爬取
支持：首页、分类、动态筛选、搜索、详情、多线路分集、播放直链。

仅使用 Python 标准库；网络层带缓存、熔断与并发锁；所有公开方法均有异常兜底。
播放页内嵌的 VOD 配置包含全部线路与分集直链，优先据此返回可直连地址，
无法直连时保留播放页地址交播放器嗅探。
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

SITE = "https://www.jxw888.cn"
SITE_NAME = "咸鱼影视"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
TIMEOUT = 12

# 一级导航分类（与站点首页 chips 完全一致，含“全部”）
CATEGORIES = [
    ("0", "全部"), ("kids", "儿童专区"), ("1", "电影片"), ("2", "连续剧"),
    ("3", "综艺片"), ("4", "动漫片"), ("35", "电影解说"), ("36", "体育"),
    ("46", "短剧剧场"),
]

# 线路英文标识 -> 官网展示中文名（取自站点播放器 lineMeta 映射）
LINE_META = {
    "youzi": "佛爷", "ffm3u8": "非凡", "dyttm3u8": "高清", "lzm3u8": "量子",
    "jsm3u8": "迅捷", "wsym3u8": "备用", "rym3u8": "如意短剧", "ruyi": "如意备用",
    "ikm3u8": "爱坤", "zuidam3u8": "最大", "modum3u8": "魔都", "z360m3u8": "快",
    "xiguam3u8": "西瓜", "snm3u8": "索尼", "tpm3u8": "淘片", "tpiframe": "淘片网页版",
    "360zy": "快备用", "zhuzhu": "咸鱼", "daqi": "玫瑰",
    "zhuzhu4k": "咸鱼4K", "daqi4k": "玫瑰4K",
}
# 支持子线路（/sub.php）的主线路标识
SUB_SRC_CODES = ("zhuzhu", "youzi", "daqi", "zhuzhu4k", "daqi4k")
# 子线路中走 mp4 直连后缀的代码（其余走 m3u8）
MP4_SUB_CODES = ("bytedance", "BBA", "Ace", "youku", "qq", "qiyi")


class _Node(object):
    """轻量 DOM 节点。"""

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
    """用标准库 HTMLParser 构建的节点树。"""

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
        return max(1, int(str(value).strip()))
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
                          urllib.parse.urlsplit(value).path, re.I)) \
        or "m3u8" in value.lower()


def _label(value):
    return re.sub(r"[\r\n#$]+", " ", str(value)).strip()


def _page_num(text):
    """从 '共 12,129 页' 这类文本里取最大页码。"""
    cleaned = re.sub(r"[,\s]", "", str(text or ""))
    nums = re.findall(r"(\d+)", cleaned)
    return max([int(n) for n in nums], default=1)


class Spider(_BaseSpider):
    VERSION = "jxw888 v1.0"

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
        self._det_cache = {}
        self._page_urls = {}
        self._blocked = {}
        self._lock = threading.RLock()
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    # ---------- 基础接口 ----------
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

    # ---------- 网络层 ----------
    def _note(self, error):
        self.last_error = str(error)
        try:
            self.log("[" + SITE_NAME + "] " + self.last_error)
        except Exception:
            pass

    def _abs(self, value, base=""):
        return urllib.parse.urljoin(base or self.host + "/", unescape(str(value or "")).strip())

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

    def _fetch(self, url, ttl=120, ref=""):
        url = self._abs(url)
        parts = urllib.parse.urlsplit(url)
        segments = [seg for seg in parts.path.strip("/").split("/") if seg]
        scope = (parts.netloc, "/".join(segments[:2]))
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
            if len(self._cache) >= 100:
                oldest = min(self._cache, key=lambda key: self._cache[key][0])
                self._cache.pop(oldest, None)
            self._cache[url] = (now, result)
        return result

    def _document(self, url, ttl=120, ref=""):
        return _Document(self._fetch(url, ttl, ref)).root

    # ---------- 解析工具 ----------
    def _picture(self, value, base=""):
        src = unescape(str(value or "")).strip()
        if not src:
            return ""
        match = re.search(r"/pic\.php\?u=([^&]+)", src)
        if match:
            real = urllib.parse.unquote(match.group(1))
            if _http_url(real):
                url = real
            else:
                url = self._abs(src, base)
        elif src.startswith("data:"):
            return ""
        else:
            url = self._abs(src, base)
        if not _http_url(url):
            return ""
        return self.img_proxy + urllib.parse.quote(url, safe="") if self.img_proxy else url

    def _items(self, root):
        """只解析 .grid 内的正常资源卡片 a.card；热榜 a.hcard 不是资源列表，需排除。"""
        items, seen = [], set()
        grid = root.find(cls="grid") if root is not None else None
        scope = grid if grid is not None else root
        cards = scope.nodes("a", "card") if scope is not None else []
        for card in cards:
            match = re.search(r"/detail/(\d+)", card.get("href"))
            if not match:
                continue
            vid = match.group(1)
            if vid in seen:
                continue
            seen.add(vid)
            img = card.find("img")
            pic = self._picture(img.get("src") if img is not None else "")
            name = card.get("title") or _text(card.find(cls="nm")) or _text(card.find(cls="title"))
            if not name:
                continue
            remark = _text(card.find(cls="rm"))
            badge = _text(card.find("b"))
            if badge and not remark:
                remark = badge
            tags = [_text(tag) for tag in card.nodes(cls="ctag")]
            items.append({"vod_id": vid, "vod_name": _label(name), "vod_pic": pic,
                          "vod_remarks": _label(remark), "vod_content": " ".join(tags)})
        return items

    def _kids_items(self, root):
        """儿童专区：a.kcard[href=/play.php?id=N&from=kids]"""
        items, seen = [], set()
        grid = root.find(cls="kgrid") if root is not None else None
        scope = grid if grid is not None else root
        for card in (scope.nodes("a", "kcard") if scope is not None else []):
            match = re.search(r"[?&]id=(\d+)", card.get("href"))
            if not match:
                continue
            num = match.group(1)
            if num in seen:
                continue
            seen.add(num)
            img = card.find("img")
            pic = self._picture(img.get("src") or "") if img is not None else ""
            name = _text(card.find(cls="kname")) or (img.get("alt") if img is not None else "")
            remark = _text(card.find(cls="kep"))
            if not name:
                continue
            items.append({"vod_id": "kids:" + num, "vod_name": _label(name),
                          "vod_pic": pic, "vod_remarks": _label(remark)})
        return items

    def _home(self):
        root = self._document(self.host + "/")
        return root

    def _categories(self, root):
        # 一级导航：严格按 CATEGORIES 的 8 项；动态抓到的名称只用于纠错。
        names = {}
        if root is not None:
            for link in root.nodes("a"):
                href = link.get("href")
                cls = link.get("class") or ""
                if "chip" not in cls.split():
                    continue
                tid = None
                if re.fullmatch(r"/", href):
                    tid = "0"
                elif "kids.php" in href:
                    tid = "kids"
                else:
                    match = re.fullmatch(r"/list/(\d+)/?\.?.*", href)
                    if match:
                        tid = match.group(1)
                if not tid:
                    continue
                name = re.sub(r"^[\U0001F300-\U0001FAFF\u2600-\u27BF\s]+", "", _text(link)).strip()
                if name:
                    names.setdefault(tid, name)
        return [{"type_id": tid, "type_name": names.get(tid, name)} for tid, name in CATEGORIES]

    def _filters(self, tid):
        root = self._document("/list/{}.html".format(tid), ttl=300)
        filters = []
        # 二级分类：只从「二级分类条」这个 div.chips 容器里抓。
        # 页面有 4 个 div.chips：一级导航 / 二级分类 / 年份 / 地区，
        # 不能全局抓 a.chip（会把一级导航混进来）。用「含 /list/数字.html
        # 且不含 ? 查询」的链接数最多、且不是当前分类自身的那个容器来定位。
        entries = []
        sub_box = None
        for box in root.nodes("div", "chips"):
            links = [a.get("href") or "" for a in box.nodes("a")]
            if not links:
                continue
            # 一级导航容器含 href="/"（首页）或 djchip；年份/地区容器含 "?"。
            # 二级分类容器：链接全是 /list/数字.html（无分页、无查询）。
            if any(href == "/" or "kids.php" in href or "?" in href for href in links):
                continue
            if all(re.fullmatch(r"/list/(\d+)\.html", href) for href in links):
                sub_box = box
                break
        if sub_box is not None:
            for link in sub_box.nodes("a"):
                href = link.get("href") or ""
                match = re.fullmatch(r"/list/(\d+)\.html", href)
                name = _text(link)
                if match and name and name != "全部" and match.group(1) != str(tid):
                    if all(e["v"] != match.group(1) for e in entries):
                        entries.append({"n": name, "v": match.group(1)})
        if entries:
            filters.append({"key": "class", "name": "分类",
                            "value": [{"n": "全部", "v": ""}] + entries})
        # 年份 / 地区（带 ?y= / ?area= 的横滑条）
        for box_id, key, name, param in (("chipsYear", "year", "年份", "y"),
                                         ("chipsArea", "area", "地区", "area")):
            box = root.find(attr={"id": box_id})
            if box is None:
                continue
            values = []
            for link in box.nodes("a"):
                query = urllib.parse.urlsplit(link.get("href")).query
                val = dict(urllib.parse.parse_qsl(query)).get(param, "")
                label = _text(link)
                if val and label and all(e["v"] != val for e in values):
                    values.append({"n": label, "v": val})
            if values:
                filters.append({"key": key, "name": name,
                                "value": [{"n": "全部", "v": ""}] + values})
        return filters

    # ---------- 首页 ----------
    def homeContent(self, filter):
        self.init("")
        try:
            root = self._home()
            result = {"class": self._categories(root), "list": self._items(root)[:60]}
            if filter:
                groups = {}
                with ThreadPoolExecutor(max_workers=4) as pool:
                    jobs = [(cat["type_id"], pool.submit(self._filters, cat["type_id"]))
                            for cat in result["class"] if cat["type_id"] not in ("0", "kids")]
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
            return {"class": [{"type_id": t, "type_name": n} for t, n in CATEGORIES], "list": []}

    def homeVideoContent(self):
        self.init("")
        try:
            return {"list": self._items(self._home())[:60]}
        except Exception as error:
            self._note(error)
            return {"list": []}

    # ---------- 分类 ----------
    @staticmethod
    def _page_result(items, page=1, pagecount=1, limit=60, total=None):
        return {"page": page, "pagecount": max(1, pagecount), "limit": limit,
                "total": total if total is not None else (pagecount * limit if items else 0),
                "list": items}

    def _pagination(self, root, current, url):
        pages = {current: url}
        for nav in root.nodes():
            if nav.tag not in ("div", "nav", "ul"):
                continue
            if "pager" not in nav.get("class"):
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

    def categoryContent(self, tid, pg, filter, extend):
        self.init("")
        page = _number(pg)
        tid = str(tid)
        if tid.startswith("t_"):
            tid = tid[2:]
        if tid == "0":
            try:
                root = self._home()
                return self._page_result(self._items(root), page, 1)
            except Exception as error:
                self._note(error)
                return self._page_result([], page)
        if tid == "kids":
            try:
                url = "/kids.php" + ("?pg={}".format(page) if page > 1 else "")
                root = self._document(url)
                items = self._kids_items(root)
                pagecount = max([1] + list(self._pagination(root, page, self._abs(url)).keys()))
                jump = root.find(cls="pgjump")
                if jump is not None:
                    numbers = re.findall(r"\d[\d,]*", jump.text())
                    if numbers:
                        pagecount = max(pagecount, _page_num(numbers[0]))
                return self._page_result(items, page, pagecount)
            except Exception as error:
                self._note(error)
                return self._page_result([], page)
        values = {str(k): str(v) for k, v in _ext_dict(extend).items() if v}
        class_id = values.pop("class", "")
        selected = class_id if class_id.isdigit() else tid
        if not selected.isdigit():
            return self._page_result([], page)
        query = {k: v for k, v in values.items() if k in ("y", "year", "area")}
        if "year" in query:
            query["y"] = query.pop("year")
        url = self._abs("/list/{}.html".format(selected))
        if page > 1 or query:
            url = self._abs("/list/{}-{}.html".format(selected, page))
            if query:
                url += "?" + urllib.parse.urlencode(query)
        state = (selected, tuple(sorted(query.items())))
        try:
            if page > 1 and page not in self._page_urls.get(state, {}):
                first = self._document(self._abs("/list/{}.html".format(selected)) +
                                       ("?" + urllib.parse.urlencode(query) if query else ""))
                self._page_urls.setdefault(state, {}).update(self._pagination(first, 1, url))
            if page > 1:
                url = self._page_urls.get(state, {}).get(page, "")
                if not url:
                    return self._page_result([], page, max(self._page_urls.get(state, {1: ""})))
            root = self._document(url)
            self._page_urls.setdefault(state, {}).update(self._pagination(root, page, url))
            # 分页总数：优先从“共 N 页”文本读取
            pagecount = max([1] + list(self._page_urls[state].keys()))
            jump = root.find(cls="pgjump")
            if jump is not None:
                numbers = re.findall(r"\d[\d,]*", jump.text())
                if numbers:
                    pagecount = max(pagecount, _page_num(numbers[0]))
            items = self._items(root)
            return self._page_result(items, page, pagecount)
        except Exception as error:
            self._note(error)
            return self._page_result([], page)

    # ---------- 搜索 ----------
    def searchContent(self, key, quick, pg="1"):
        self.init("")
        page = _number(pg)
        keyword = str(key).strip()[:80]
        if not keyword:
            return self._page_result([], page, limit=20)
        try:
            wd = urllib.parse.quote(keyword)
            url = "/?wd={}&pg={}".format(wd, page)
            root = self._document(url)
            items = self._items(root)
            pagecount = page
            jump = root.find(cls="pgjump")
            if jump is not None:
                numbers = re.findall(r"\d[\d,]*", jump.text())
                if numbers:
                    pagecount = max(pagecount, _page_num(numbers[0]))
            for nav in root.nodes():
                if nav.tag == "div" and "pager" in nav.get("class"):
                    for link in nav.nodes("a"):
                        n = _text(link)
                        if re.fullmatch(r"\d+", n):
                            pagecount = max(pagecount, int(n))
            return self._page_result(items, page, pagecount, limit=30,
                                     total=pagecount * 30 if items else 0)
        except Exception as error:
            self._note(error)
            return self._page_result([], page, limit=20)

    # ---------- 详情 ----------
    @staticmethod
    def _video_id(value):
        value = str(value)
        if value.startswith("kids:"):
            return value
        if value.isdigit():
            return value
        if "kids.php" in value or "from=kids" in value or "/play.php" in value:
            match = re.search(r"[?&]id=(\d+)", value)
            return ("kids:" + match.group(1)) if match else ""
        match = re.search(r"/detail/(\d+)", value)
        return match.group(1) if match else ""

    @staticmethod
    def _vod_config(html):
        match = re.search(r"const\s+VOD\s*=\s*", html or "")
        if not match:
            return None
        try:
            obj, _ = json.JSONDecoder().raw_decode(html[match.end():])
            if not isinstance(obj, dict):
                return None
            # 站点给 lines 做了精简（部分线路被丢弃），而 play_from_raw / play_url_raw
            # 保留了全部线路。用原始字段重建完整 lines，避免漏线路。
            raw_from = str(obj.get("play_from_raw") or "")
            raw_url = str(obj.get("play_url_raw") or "")
            names = [n for n in raw_from.split("$$$") if n]
            groups = [g for g in raw_url.split("$$$") if g]
            if names and groups:
                built = []
                for i, name in enumerate(names):
                    eps = []
                    if i < len(groups):
                        for piece in groups[i].split("#"):
                            if "$" not in piece:
                                continue
                            title, url = piece.split("$", 1)
                            url = url.replace("\\/", "/")
                            if url:
                                eps.append({"t": title.strip(), "u": url})
                    if eps:
                        built.append({"name": name, "eps": eps})
                if built:
                    obj["lines"] = built
            # 解析子线路源 id：window.__SUB_SRC = {"zhuzhu":"1189178"}
            sub_match = re.search(r"window\.__SUB_SRC\s*=\s*(\{[^}]*\})", html or "")
            if sub_match:
                try:
                    obj["__sub_src"] = json.loads(sub_match.group(1))
                except (ValueError, TypeError):
                    obj["__sub_src"] = {}
            return obj
        except (ValueError, TypeError):
            return None

    def _sub_lines(self, src, vid):
        """调 /sub.php 拉某主线路的中文子线路列表：[(name, code, n), ...]。"""
        if not src or not vid:
            return []
        url = "/sub.php?src={}&v={}".format(urllib.parse.quote(str(src)), urllib.parse.quote(str(vid)))
        try:
            text = self._fetch(url, ttl=600)
            obj = json.loads(text)
            if not obj.get("ok"):
                return []
            result = []
            for item in obj.get("lines") or []:
                name = str(item.get("name") or "").strip()
                code = str(item.get("code") or "").strip()
                n = item.get("n")
                if name and code:
                    result.append((name, code, n))
            return result
        except Exception as error:
            self._note("子线路 {}: {}".format(src, error))
            return []

    @staticmethod
    def _rewrite_sub_url(url, code, n):
        """把主线路某集的 URL 改写成指定子线路（line=n、code、后缀）。"""
        if not url:
            return url
        # line 序号
        if n is not None:
            url = re.sub(r"([?&])line=\d+", lambda m: m.group(1) + "line=" + str(n), url)
        # code
        if code:
            if re.search(r"[?&]code=", url):
                url = re.sub(r"([?&]code=)[^&]*", lambda m: m.group(1) + code, url)
            else:
                url += "&code=" + code
        # 后缀：mp4 类子线路改 .mp4
        ext = "mp4" if code in MP4_SUB_CODES else "m3u8"
        url = re.sub(r"/fenzhu/play\.(?:mp4|m3u8)\?", "/fenzhu/play." + ext + "?", url)
        return url

    def _assemble_lines(self, cfg):
        """把 VOD 线路组装成 (线路名, 分集串) 列表。
        - 线路名按官网中文映射（LINE_META）
        - 有子线路的主线路展开成多条中文子线路，每条给出可直接播放的分集 URL
        """
        shows, groups = [], []
        sub_src = cfg.get("__sub_src") or {}
        used = set()
        for line in cfg.get("lines") or []:
            raw_name = str(line.get("name") or "").strip()
            eps = line.get("eps") or []
            if not eps:
                continue
            base_label = LINE_META.get(raw_name) or _label(raw_name) or "线路"
            # 有子线路：展开成多条中文子线路
            if raw_name in SUB_SRC_CODES and sub_src.get(raw_name):
                subs = self._sub_lines(raw_name, sub_src.get(raw_name))
                if subs:
                    for sub_name, code, n in subs:
                        show = "{}·{}".format(base_label, sub_name)
                        if show in used:
                            continue
                        pieces = []
                        for ep in eps:
                            title = _label(ep.get("t") or "") or "播放"
                            url = self._rewrite_sub_url(str(ep.get("u") or "").replace("\\/", "/"), code, n)
                            if url:
                                pieces.append("{}${}".format(title, url))
                        if pieces:
                            used.add(show)
                            shows.append(show)
                            groups.append("#".join(pieces))
                    continue
            # 普通线路：中文名 + 原始分集
            if base_label in used:
                base_label = raw_name or base_label
            pieces = []
            for ep in eps:
                title = _label(ep.get("t") or "") or "播放"
                url = str(ep.get("u") or "").replace("\\/", "/")
                if url:
                    pieces.append("{}${}".format(title, url))
            if pieces:
                used.add(base_label)
                shows.append(base_label)
                groups.append("#".join(pieces))
        return shows, groups

    def _play_page(self, vid):
        """播放页（第1集/默认线路）包含完整 VOD 配置。"""
        vid = str(vid)
        if vid.startswith("kids:"):
            html = self._fetch("/play.php?id={}&from=kids".format(vid[5:]), ttl=120)
        else:
            html = self._fetch("/detail/{}-1-0.html".format(vid), ttl=120)
        return self._vod_config(html), html

    def _kids_detail(self, num):
        """儿童专区详情：数据全在 play.php 的 VOD 配置里。"""
        cfg, _ = self._play_page("kids:" + num)
        if not cfg or not cfg.get("name"):
            return None
        result = {"vod_id": "kids:" + num, "vod_name": _label(cfg.get("name")),
                  "vod_pic": self._picture(str(cfg.get("pic") or "")),
                  "type_name": _label(cfg.get("type_name")) or "儿童专区",
                  "vod_year": str(cfg.get("year") or ""), "vod_area": str(cfg.get("area") or ""),
                  "vod_remarks": _label(cfg.get("remarks")),
                  "vod_actor": str(cfg.get("actor") or ""), "vod_director": str(cfg.get("director") or ""),
                  "vod_content": str(cfg.get("content") or "")[:2000]}
        shows, groups = self._assemble_lines(cfg)
        if shows:
            result["vod_play_from"] = "$$$".join(shows)
            result["vod_play_url"] = "$$$".join(groups)
        return result

    def _detail(self, vid):
        vid = str(vid)
        if vid.startswith("kids:"):
            return self._kids_detail(vid[5:])
        root = self._document("/detail/{}.html".format(vid), ttl=120)
        heading = root.find("h1")
        if not _text(heading):
            return None
        poster = root.find(cls="poster")
        image = poster.find("img") if poster is not None else None
        pic = self._picture(image.get("src") if image is not None else "")
        crumb = root.find(cls="crumb")
        cat_links = [a for a in (crumb.nodes("a") if crumb is not None else [])
                     if re.search(r"/list/\d+\.html", a.get("href"))]
        type_name = _text(cat_links[-1]) if cat_links else ""
        meta = root.find(cls="meta")
        values = [_text(node) for node in meta.nodes("span")] if meta is not None else []
        year = next((v for v in values if re.fullmatch(r"(?:19|20)\d{2}", v)), "")
        area = next((v for v in values if re.search(r"中国|大陆|香港|台湾|美国|日本|韩国|泰国|欧洲|海外|其它|其他", v)
                     and not re.search(r"语|话", v)), "")
        lang = next((v for v in values if "语" in v or "话" in v), "")
        remarks = next((v for v in values if re.search(r"更新|完结|集|期", v)), "")
        director = actor = ""
        for node in root.nodes(cls="people"):
            label = node.text()
            if label.startswith("导演"):
                director = label.split("：", 1)[-1].split(":", 1)[-1].strip()
            elif label.startswith("主演"):
                actor = label.split("：", 1)[-1].split(":", 1)[-1].strip()
        content = _text(root.find(attr={"id": "content"}))

        result = {"vod_id": vid, "vod_name": _text(heading), "vod_pic": pic,
                  "type_name": type_name, "vod_year": year, "vod_area": area,
                  "vod_remarks": remarks, "vod_actor": actor, "vod_director": director,
                  "vod_content": content[:2000]}

        # 播放配置：优先用内嵌 VOD 的线路与直链
        try:
            cfg, _ = self._play_page(vid)
        except Exception as error:
            self._note("播放配置：{}".format(error))
            cfg = None
        if cfg:
            # 播放页 VOD 的元数据更完整，用它补齐 HTML 里缺失的字段
            if not result.get("vod_year") and cfg.get("year"):
                result["vod_year"] = str(cfg["year"])
            if not result.get("vod_area") and cfg.get("area"):
                result["vod_area"] = str(cfg["area"])
            if not result.get("vod_actor") and cfg.get("actor"):
                result["vod_actor"] = str(cfg["actor"])
            if not result.get("vod_director") and cfg.get("director"):
                result["vod_director"] = str(cfg["director"])
            if not result.get("vod_remarks") and cfg.get("remarks"):
                result["vod_remarks"] = str(cfg["remarks"])
            if not result.get("vod_content") and cfg.get("content"):
                result["vod_content"] = str(cfg["content"])[:2000]
            if not result.get("type_name") and cfg.get("type_name"):
                result["type_name"] = str(cfg["type_name"])
        if cfg and cfg.get("lines"):
            shows, groups = self._assemble_lines(cfg)
            if shows:
                result["vod_play_from"] = "$$$".join(shows)
                result["vod_play_url"] = "$$$".join(groups)
                return result

        # 兜底：从详情页选区构造播放页地址，交给播放器嗅探
        shows, groups = [], []
        block = root.find(attr={"id": "epsdt"})
        if block is not None:
            eps = []
            for link in block.nodes("a"):
                name = _text(link) or "播放"
                href = link.get("href")
                if re.search(r"/detail/\d+-\d+-\d+\.html", href):
                    eps.append("{}${}".format(_label(name), self._abs(href)))
            if eps:
                shows.append("默认")
                groups.append("#".join(eps))
        result["vod_play_from"] = "$$$".join(shows)
        result["vod_play_url"] = "$$$".join(groups)
        return result

    def detailContent(self, array):
        self.init("")
        value = array[0] if isinstance(array, (list, tuple)) and array else array
        vid = self._video_id(value)
        if not vid:
            return {"list": []}
        try:
            now = time.time()
            cached = self._det_cache.get(vid)
            if cached and now - cached[0] < 120:
                return {"list": [cached[1]]}
            detail = self._detail(vid)
            if detail:
                self._det_cache[vid] = (now, detail)
                if len(self._det_cache) > 60:
                    self._det_cache.pop(next(iter(self._det_cache)), None)
            return {"list": [detail] if detail else []}
        except Exception as error:
            self._note(error)
            return {"list": []}

    # ---------- 播放 ----------
    def _play(self, url, content_type=""):
        headers = {"User-Agent": UA, "Referer": self.host + "/"}
        if not content_type:
            lower = url.lower()
            if ".m3u8" in lower:
                content_type = "application/vnd.apple.mpegurl"
            elif ".mp4" in lower:
                content_type = "video/mp4"
        return {"parse": 0, "jx": 0, "url": url, "header": headers,
                "contentType": content_type}

    def playerContent(self, flag, id, vipFlags):
        self.init("")
        raw = str(id or "").strip()
        if "$" in raw and _http_url(raw.split("$", 1)[1]):
            raw = raw.split("$", 1)[1]
        if "@" in raw and _http_url(raw.rsplit("@", 1)[1]):
            raw = raw.rsplit("@", 1)[1]
        if _is_media(raw):
            return self._play(raw)

        current = self._abs(raw)
        fallback, visited = current, set()
        try:
            for _ in range(3):
                if current in visited:
                    break
                visited.add(current)
                html = self._fetch(current, ttl=20, ref=self.host + "/")
                cfg = self._vod_config(html)
                if cfg:
                    lines = cfg.get("lines") or []
                    try:
                        ep = int(cfg.get("CUR_EP", 1))
                    except (ValueError, TypeError):
                        ep = 1
                    try:
                        line = int(cfg.get("CUR_LINE", 0))
                    except (ValueError, TypeError):
                        line = 0
                    match = re.search(r"/detail/(\d+)-(\d+)-(\d+)", current)
                    if match:
                        ep, line = int(match.group(2)), int(match.group(3))
                    if 0 <= line < len(lines):
                        eps = lines[line].get("eps") or []
                        if 1 <= ep <= len(eps):
                            url = str(eps[ep - 1].get("u") or "").replace("\\/", "/")
                            if _http_url(url):
                                return self._play(url)
                # 内联 player_xxx={} 配置
                match = re.search(r"player_[a-zA-Z0-9_]+\s*=\s*", html)
                if match:
                    try:
                        data, _ = json.JSONDecoder().raw_decode(html[match.end():])
                        value = str(data.get("url") or "")
                        if str(data.get("encrypt")) == "1":
                            value = urllib.parse.unquote(value)
                        elif str(data.get("encrypt")) == "2":
                            value = urllib.parse.unquote(base64.b64decode(value).decode("utf-8"))
                        if _http_url(value):
                            return self._play(value)
                    except (ValueError, TypeError):
                        pass
                # video / source 直链
                root = _Document(html).root
                for node in root.nodes():
                    if node.tag in ("video", "source") and _is_media(node.get("src")):
                        return self._play(node.get("src"))
                break
        except Exception as error:
            self._note(error)
        return {"parse": 1, "jx": 0, "url": fallback, "header": {"User-Agent": UA}}
