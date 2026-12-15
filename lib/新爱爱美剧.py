# -*- coding: utf-8 -*-
"""
爱美剧 OK影视 / TVBox Python 源
站点：http://amj8.com（镜像站会换域名，可在配置里覆盖 host）
仅用 Python 标准库实现：首页、分类、搜索、详情多线路剧集、播放多级回退。
播放地址不在列表/详情 HTML 中，播放器为外链 ArtPlayer；能取到直链则直接返回，
取不到则回退把播放页交给 App 嗅探。
"""

import base64
import gzip
import http.cookiejar
import json
import re
import sys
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

# 站点强制 br/zstd 压缩；这两个是可选增强（缺失时标准库仅解 gzip/deflate）。
try:
    import brotli as _brotli
except ImportError:
    _brotli = None
try:
    import zstandard as _zstandard
    import io as _io
except ImportError:
    _zstandard = None

# 镜像域名轮换：主站放首位，其余为备用（站点 canonical/回家地址显示会变）
DOMAINS = [
    "http://amj8.com",
    "http://amj75.com",
    "https://aimeiju.org",
    "http://www.amj8.com",
]
SITE_NAME = "爱美剧"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
TIMEOUT = 12

# 首页/兜底分类（tid 来自导航 /vodshow/{tid}-----------.html）
CATEGORIES = [
    ("1", "电影"), ("2", "连续剧"), ("126", "短剧"),
    ("4", "动漫"), ("3", "综艺"),
]
CATEGORY_NAMES = dict(CATEGORIES)
# 屏蔽分类：不出现在导航，访问其内容直接返回空
BLOCKED_TIDS = {"124"}
BLOCKED_NAMES = {"福利"}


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
                if not attr or all((child.get(k) == v if v is not None else k in child.attrs)
                                   for k, v in attr.items()):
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
                          urllib.parse.urlsplit(value).path + "?", re.I))


def _label(value):
    return re.sub(r"[\r\n#$]+", " ", str(value)).strip()


class Spider(_BaseSpider):
    VERSION = "爱美剧 v1.0"

    def __init__(self):
        if _BaseSpider is not object:
            try:
                _BaseSpider.__init__(self)
            except Exception:
                pass
        self.host = DOMAINS[0]
        self.img_proxy = ""
        self.inited = False
        self.last_error = ""
        self._cache = {}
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
            self.log("[爱美剧] " + self.last_error)
        except Exception:
            pass

    @staticmethod
    def _decode_body(raw, encoding, charset="utf-8"):
        """按 Content-Encoding 解压；br/zstd 需要可选模块，缺失时降级。"""
        encoding = (encoding or "").lower()
        try:
            if "gzip" in encoding:
                raw = gzip.decompress(raw)
            elif "deflate" in encoding:
                try:
                    raw = zlib.decompress(raw)
                except zlib.error:
                    raw = zlib.decompress(raw, -zlib.MAX_WBITS)
            elif "br" in encoding and _brotli is not None:
                raw = _brotli.decompress(raw)
            elif "zstd" in encoding and _zstandard is not None:
                raw = _zstandard.ZstdDecompressor().stream_reader(_io.BytesIO(raw)).read()
        except Exception as error:
            # 解压失败时先按原始字节尝试解码，至少不抛异常给引擎
            Spider._note_static(raw, error)
        if charset.lower() in ("gbk", "gb2312"):
            charset = "gb18030"
        return raw.decode(charset, errors="replace")

    @staticmethod
    def _note_static(raw, error):
        try:
            sys.stderr.write("解压失败: {} (前16字节 {})\n".format(error, raw[:16]))
        except Exception:
            pass

    def _request(self, url, ref=""):
        headers = {"User-Agent": UA, "Referer": ref or self.host + "/",
                   "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
                   "Accept-Language": "zh-CN,zh;q=0.9"}
        request = urllib.request.Request(url, headers=headers)
        with self._opener.open(request, timeout=TIMEOUT) as response:
            raw = response.read(8 * 1024 * 1024)
            charset = response.headers.get_content_charset() or "utf-8"
            return self._decode_body(raw, response.headers.get("Content-Encoding"), charset)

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
                raise IOError("该页面暂不可访问，稍后重试")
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

    def _post(self, url, data, ref=""):
        """POST 表单请求，返回解码后的文本（沿用同一 cookie 容器）。"""
        headers = {"User-Agent": UA,
                   "Referer": ref or self.host + "/",
                   "Origin": self.host,
                   "Content-Type": "application/x-www-form-urlencoded",
                   "Accept": "application/json,text/plain,*/*",
                   "X-Requested-With": "XMLHttpRequest"}
        body = urllib.parse.urlencode(data).encode("utf-8")
        request = urllib.request.Request(url, data=body, headers=headers)
        with self._opener.open(request, timeout=TIMEOUT) as response:
            raw = response.read(4 * 1024 * 1024)
            charset = response.headers.get_content_charset() or "utf-8"
            return self._decode_body(raw, response.headers.get("Content-Encoding"), charset)

    def _document(self, url, ttl=120):
        return _Document(self._fetch(url, ttl)).root

    def _picture(self, candidates):
        if isinstance(candidates, str):
            candidates = [candidates]
        candidates = [str(value) for value in (candidates or []) if value]
        for value in candidates:
            if value.startswith("data:"):
                continue
            url = self._abs(value)
            if _http_url(url):
                return self.img_proxy + urllib.parse.quote(url, safe="") if self.img_proxy else url
        return ""

    # ---------- 列表卡片：article.film-card ----------
    def _cards(self, root):
        items, seen = [], set()
        for card in root.nodes("article", "film-card"):
            link = card.find("a", "poster-link")
            heading = card.find("h3")
            if link is None and heading is not None:
                link = heading.find("a")
            if link is None:
                continue
            href = link.get("href")
            match = re.search(r"/voddetail/(\d+)", href)
            if not match:
                continue
            vid = match.group(1)
            if vid in seen:
                continue
            seen.add(vid)
            img = card.find("img")
            pic = self._picture(img.get("src") or img.get("data-src") or img.get("data-original")) if img else ""
            title_node = card.find("h3")
            name = _text(title_node).strip() if title_node else (link.get("aria-label") or "").strip()
            name = re.sub(r"^查看.*?详情$", "", name).strip() or (link.get("title") or "")
            if not name:
                continue
            state = card.find(cls="film-state")
            remark = _text(state)
            items.append({"vod_id": vid, "vod_name": name, "vod_pic": pic,
                          "vod_remarks": remark})
        return items

    def _categories(self, root):
        cats, seen = [], set()
        nav = root.find(cls="primary-nav") or root
        for link in nav.nodes("a"):
            href = link.get("href")
            match = re.search(r"/vodshow/(\d+)-----------\.html", href)
            name = _text(link).strip()
            if match and name and match.group(1) not in seen:
                if match.group(1) in BLOCKED_TIDS or name in BLOCKED_NAMES:
                    continue
                seen.add(match.group(1))
                cats.append({"type_id": match.group(1), "type_name": name})
        if not cats:
            cats = [{"type_id": tid, "type_name": name} for tid, name in CATEGORIES]
        return cats

    def homeContent(self, filter):
        self.init("")
        try:
            root = self._document(self.host + "/")
            result = {"class": self._categories(root), "list": self._cards(root)[:60]}
            if filter:
                filters = self._filters()
                if filters:
                    result["filters"] = filters
            return result
        except Exception as error:
            self._note(error)
            return {"class": [{"type_id": t, "type_name": n} for t, n in CATEGORIES], "list": []}

    def homeVideoContent(self):
        self.init("")
        try:
            return {"list": self._cards(self._document(self.host + "/"))[:60]}
        except Exception as error:
            self._note(error)
            return {"list": []}

    def _filters(self):
        # 分类筛选为可选增强：抓不到时不影响其它功能
        try:
            root = self._document(self.host + "/vodshow/1-----------.html", ttl=600)
        except Exception:
            return {}
        groups = {}
        for block in root.nodes():
            if not (block.has_class("filter") or block.has_class("screen") or block.has_class("amj-filter")):
                continue
            for sel in block.nodes("select"):
                key = sel.get("name") or sel.get("data-key") or sel.get("id") or ""
                values = []
                for opt in sel.nodes("option"):
                    val = opt.get("value")
                    name = _text(opt)
                    if val and name:
                        values.append({"n": name, "v": val})
                if key and values:
                    groups[key] = values
        return groups

    def _slug_page(self, url):
        """从苹果CMS 伪静态 slug 提取页码，如 /vodshow/2--------2167---.html -> 2167"""
        path = urllib.parse.urlsplit(url).path
        name = path.rsplit("/", 1)[-1]
        if not name.endswith(".html") or "-" not in name:
            return None
        parts = name[:-5].split("-")
        if len(parts) > 8 and parts[8].isdigit():
            return int(parts[8])
        return None

    def _pagination(self, root, current, url):
        pages = {current: url}
        for node in root.nodes("a"):
            href, name = node.get("href"), _text(node)
            if not href or href.startswith(("#", "javascript:")):
                continue
            target = self._abs(href, url)
            if urllib.parse.urlsplit(target).netloc != urllib.parse.urlsplit(self.host).netloc:
                continue
            # 苹果CMS slug 页码（最可靠）
            slug_page = self._slug_page(target)
            if slug_page:
                pages[slug_page] = target
                continue
            if re.fullmatch(r"\d+", name):
                pages[int(name)] = target
                continue
            m = re.search(r"(?:page|/page/)(\d+)", target)
            if m:
                pages[int(m.group(1))] = target
            elif re.search(r"下一页|下页|next|›|»", name, re.I):
                pages[current + 1] = target
        return pages

    @staticmethod
    def _page_result(items, page=1, pagecount=1, total=None):
        limit = 60
        return {"page": page, "pagecount": max(1, pagecount), "limit": limit,
                "total": total if total is not None else (pagecount * limit if items else 0),
                "list": items}

    def _list_url(self, tid, page, ext):
        tid = str(tid)
        if tid.startswith("t_"):
            tid = tid[2:]
        # MacCMS 伪静态：11 个筛选位，页码放最后一位
        values = {str(k): str(v) for k, v in _ext_dict(ext).items() if v}
        slots = [""] * 11
        for key in ("area", "lang", "by", "year", "letter", "class", "state", "version", "plot", "sort"):
            if key in values:
                slots[["area", "lang", "by", "year", "letter", "class", "state", "version", "plot", "sort"].index(key)] = values[key]
        # 页码槽位在 slug 的第 8 段（对应 slots[7]）；第 1 页留空
        slots[7] = "" if page <= 1 else str(page)
        tail = "-".join(slots)
        return self.host + "/vodshow/{}-{}.html".format(tid, tail)

    def categoryContent(self, tid, pg, filter, ext):
        self.init("")
        page = _number(pg)
        tid = str(tid)
        if tid.startswith("t_"):
            tid = tid[2:]
        if not tid.isdigit() or tid in BLOCKED_TIDS:
            return self._page_result([], page)
        state = (tid, tuple(sorted((str(k), str(v)) for k, v in _ext_dict(ext).items() if v)))
        url = self._list_url(tid, page, ext)
        try:
            if page > 1 and page not in self._page_urls.get(state, {}):
                first = self._document(self._list_url(tid, 1, ext))
                self._page_urls.setdefault(state, {}).update(self._pagination(first, 1, self._list_url(tid, 1, ext)))
            if page > 1:
                cached = self._page_urls.get(state, {})
                if page in cached:
                    url = cached[page]
            root = self._document(url)
            pages = self._pagination(root, page, url)
            self._page_urls.setdefault(state, {}).update(pages)
            items = self._cards(root)
            if not items and page == 1:
                # 回退：分类推荐页
                root = self._document(self.host + "/vodshow/{}.html".format(tid))
                items = self._cards(root)
            return self._page_result(items, page, max(max(pages), max(self._page_urls.get(state, {1: 1}))))
        except Exception as error:
            self._note(error)
            return self._page_result([], page)

    def _search(self, keyword):
        query = urllib.parse.urlencode({"wd": keyword})
        url = self.host + "/vodsearch/-------------.html?" + query
        root = self._document(url, ttl=60)
        return self._cards(root)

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
        match = re.search(r"/vod(?:detail|play)/(\d+)", value)
        return match.group(1) if match else ""

    def _detail(self, vid):
        root = self._document(self.host + "/voddetail/{}.html".format(vid))
        heading = root.find("h1")
        if not _text(heading):
            return None
        poster = root.find(cls="pk-detail-poster")
        image = poster if poster is not None and poster.tag == "img" else (poster.find("img") if poster is not None else None)
        pic = self._picture(image.get("src") or image.get("data-src")) if image else ""
        synopsis = root.find(cls="pk-synopsis")
        content = _text(synopsis)[:2000]
        year = area = type_name = actor = director = remarks = ""
        meta = root.find(cls="pk-meta")
        meta_vals = [_text(a) for a in meta.nodes("a")] if meta else []
        for value in meta_vals:
            if re.fullmatch(r"(?:19|20)\d{2}", value):
                year = value
            elif not area and value not in ("电影", "连续剧", "短剧", "动漫", "综艺", "福利"):
                area = value
            elif value in CATEGORY_NAMES.values():
                type_name = value
        for dl in root.nodes("dl"):
            terms = [n for n in dl.children if isinstance(n, _Node) and n.tag == "dt"]
            defs = [n for n in dl.children if isinstance(n, _Node) and n.tag == "dd"]
            for index, term in enumerate(terms):
                label = _text(term).rstrip(":： ")
                value = _text(defs[index]) if index < len(defs) else ""
                if label == "导演":
                    director = value
                elif label in ("主演", "演员"):
                    actor = value
                elif label in ("状态", "更新"):
                    remarks = remarks or value
        result = {"vod_id": vid, "vod_name": _text(heading), "vod_pic": pic,
                  "type_name": type_name, "vod_year": year, "vod_area": area,
                  "vod_remarks": remarks, "vod_actor": actor, "vod_director": director,
                  "vod_content": content}
        # 线路：详情页内嵌所有线路面板 data-pk-source-panel="{sid}"
        line_names = {}
        source_btns = list(root.nodes(attr={"data-source-sid": None}))
        for btn in source_btns:
            sid = btn.get("data-source-sid")
            name = btn.get("data-source-name") or _text(btn)
            if sid and sid not in line_names:
                line_names[sid] = _label(name) or ("线路" + sid)
        shows, groups = [], []
        for panel in root.nodes(attr={"data-pk-source-panel": None}):
            sid = panel.get("data-pk-source-panel")
            if not sid:
                continue
            episodes, seen = [], set()
            for link in panel.nodes("a", "module-play-list-link"):
                href = link.get("href")
                m = re.search(r"/vodplay/" + re.escape(vid) + r"-" + re.escape(sid) + r"-(\d+)\.html", href)
                name = _text(link) or ("第" + m.group(1) + "集" if m else "播放")
                if m and href not in seen:
                    seen.add(href)
                    episodes.append("{}@{}".format(_label(name), self._abs(href)))
            if episodes:
                shows.append(line_names.get(sid, "线路" + sid))
                groups.append("#".join(episodes))
        if not shows:
            # 回退：当前线路选集面板（新版播放页结构 pk-episode-panel / module-play-list-content）
            active_sid = ""
            for btn in source_btns:
                classes = btn.get("class") or ""
                if isinstance(classes, (list, tuple)):
                    classes = " ".join(classes)
                if "active" in classes:
                    active_sid = btn.get("data-source-sid") or ""
                    break
            for panel in list(root.nodes("a", "pk-episode-panel")) + \
                         list(root.nodes(attr={"data-episode-panel": None})) + \
                         list(root.nodes("div", "pk-episodes")) + \
                         list(root.nodes("div", "module-play-list-content")):
                episodes, seen = [], set()
                for link in panel.nodes("a", "module-play-list-link"):
                    href = link.get("href")
                    m = re.search(r"/vodplay/[^/]*?-(\d+)-(\d+)\.html", href or "")
                    name = _text(link)
                    if m and href not in seen:
                        seen.add(href)
                        episodes.append("{}@{}".format(_label(name) or "第" + m.group(2) + "集", self._abs(href)))
                if episodes:
                    shows.append(line_names.get(active_sid, "默认线路"))
                    groups.append("#".join(episodes))
                    break
        if not shows:
            # 回退：用主播放按钮的单条线路
            main = None
            for anchor in root.nodes("a", "main-btn"):
                if "/vodplay/" in anchor.get("href"):
                    main = anchor.get("href")
                    break
            if not main:
                for anchor in root.nodes("a"):
                    if "/vodplay/" in (anchor.get("href") or ""):
                        main = anchor.get("href")
                        break
            if main:
                shows.append("默认线路")
                groups.append("播放@" + self._abs(main))
        result["vod_play_from"] = "$$$".join(shows)
        result["vod_play_url"] = "$$$".join(groups)
        return result

    def detailContent(self, array):
        self.init("")
        value = array[0] if isinstance(array, (list, tuple)) and array else array
        vid = self._video_id(value)
        try:
            detail = self._detail(vid) if vid else None
            if detail and detail.get("type_name") in BLOCKED_NAMES:
                detail = None
            return {"list": [detail] if detail else []}
        except Exception as error:
            self._note(error)
            return {"list": []}

    def _play(self, url, ref="", kind=""):
        headers = {"User-Agent": UA}
        if ref:
            headers["Referer"] = ref
        path = urllib.parse.urlsplit(url).path.lower()
        content_type = ""
        if kind == "hls" or path.endswith(".m3u8"):
            content_type = "application/vnd.apple.mpegurl"
        elif path.endswith((".mp4", ".m4v")):
            content_type = "video/mp4"
        return {"parse": 0, "jx": 0, "url": url, "header": headers, "contentType": content_type}

    def _decode_player_url(self, raw, encrypt):
        value = str(raw or "")
        value = value.replace("\\/", "/")
        try:
            if str(encrypt) == "1":
                value = urllib.parse.unquote(value)
            elif str(encrypt) == "2":
                decoded = base64.b64decode(value + "=" * (-len(value) % 4)).decode("utf-8", "replace")
                value = urllib.parse.unquote(decoded)
            elif str(encrypt) in ("0", ""):
                pass
        except Exception:
            pass
        return value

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
                html = self._fetch(current, ttl=20, ref=self.host + "/")
                # 站点播放器配置：优先读 <script id="amj-player-data"> 的 JSON
                config = None
                m = re.search(r'<script id="amj-player-data"[^>]*>(.*?)</script>', html, re.S)
                if m:
                    try:
                        config = json.loads(m.group(1).strip())
                    except Exception:
                        config = None
                if config is None:
                    match = re.search(r"player_[a-zA-Z0-9_]+\s*=\s*", html)
                    if match:
                        try:
                            config, _ = json.JSONDecoder().raw_decode(html[match.end():].lstrip())
                        except Exception:
                            config = None
                if config:
                    encrypt = str(config.get("encrypt", ""))
                    token = str(config.get("url") or "")
                    # 新版私有加密：把 token 提交给服务端接口换取真实直链
                    if encrypt == "4" and token:
                        resolved = self._resolve_token(token, current)
                        if resolved:
                            direct = str(resolved.get("url") or "").replace("\\/", "/")
                            if _http_url(direct):
                                headers = {"User-Agent": UA, "Referer": self.host + "/"}
                                return {"parse": 0, "jx": 0, "url": direct,
                                        "header": headers,
                                        "contentType": self._content_type(direct, resolved.get("type"))}
                    else:
                        direct = self._decode_player_url(token, encrypt)
                        if _is_media(direct) or _http_url(direct):
                            return self._play(direct, self.host + "/", str(config.get("from") or ""))
                # 直接内嵌的媒体地址
                m = re.search(r"https?://[^\"'\s<>]+?\.(?:m3u8|mp4|flv|ts)(?:\?[^\"'\s<>]*)?", html, re.I)
                if m:
                    return self._play(m.group(0), self.host + "/")
                # iframe 的 url 参数（播放器壳）
                for iframe in _Document(html).root.nodes("iframe"):
                    src = self._abs(iframe.get("src"), current)
                    nested = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(src).query)).get("url", "")
                    if _is_media(nested):
                        return self._play(nested, self.host + "/")
                    if iframe.get("src") and iframe.get("src") != current and src not in visited:
                        try:
                            sub = self._fetch(src, ttl=20, ref=current)
                            sm = re.search(r"https?://[^\"'\s<>]+?\.(?:m3u8|mp4|flv|ts)(?:\?[^\"'\s<>]*)?", sub, re.I)
                            if sm:
                                return self._play(sm.group(0), self.host + "/")
                        except Exception:
                            pass
                break
        except Exception as error:
            self._note(error)
        # 取不到直链：把播放页交给 App 内置嗅探
        return {"parse": 1, "jx": 0, "url": fallback, "header": {"User-Agent": UA, "Referer": self.host + "/"}}

    def _content_type(self, url, kind=""):
        path = urllib.parse.urlsplit(url).path.lower()
        if "m3u8" in str(kind).lower() or path.endswith(".m3u8"):
            return "application/vnd.apple.mpegurl"
        if path.endswith((".mp4", ".m4v")):
            return "video/mp4"
        return ""

    def _resolve_token(self, token, page_url):
        """encrypt=4：向取流接口提交 token 换取真实直链。"""
        # 接口地址来自播放器脚本 data-endpoint，缺省 /amj-play.php；
        # 取流接口在 https 下（http 会 302 到 https 致 POST 变 GET），统一用 https。
        secure = "https://" + urllib.parse.urlsplit(self.host).netloc
        endpoints = [secure + "/amj-play.php", self.host + "/amj-play.php"]
        for endpoint in endpoints:
            try:
                text = self._post(endpoint, {"token": token}, ref=page_url)
                data = json.loads(text)
                if data.get("url") and not data.get("error"):
                    return data
                if data.get("error") == "captcha_required":
                    # 触发人机验证，无法自动过验证码；交回 App 嗅探
                    self._note("播放需验证码，已回退嗅探")
                    return None
            except Exception as error:
                self._note(error)
        return None

    def isVideoFormat(self, url):
        return _is_media(url)

    def isTextFormat(self, url):
        return False

    def manualVideoCheck(self):
        return False

    def localProxy(self, param):
        return [404, "text/plain", "", None]

    def destroy(self):
        return "destroy"
