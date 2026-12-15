# -*- coding: utf-8 -*-
"""
未知搜索 · OK影视 / TVBox Python 源
站点：https://projext.run

站点本身是聚合搜索引擎，结果指向第三方影视站；本源通过站点公开的数据接口取结构化结果，
再按 maccms 通用规则解析第三方播放页直链，失败时回退 parse:1 交给播放器嗅探。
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
from html import unescape

try:
    import concurrent.futures
    _HAS_FUTURES = True
except ImportError:
    concurrent.futures = None
    _HAS_FUTURES = False

try:
    from base.spider import Spider as _BaseSpider
except ImportError:
    _BaseSpider = object

SITE = "https://projext.run"
SITE_NAME = "未知搜索"
UA = ("Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36")
TIMEOUT = 8
CACHE_TTL = 120
CACHE_MAX = 120
_BREAK_SEC = 180

_HOLE, _NAN, _NEG_INF, _NEG_ZERO, _NULL, _POS_INF, _UNDEF = -1, -2, -3, -4, -5, -6, -7


def _b64e(obj):
    try:
        raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    except Exception:
        return ""


def _b64d(text):
    try:
        pad = "=" * (-len(text) % 4)
        return json.loads(base64.urlsafe_b64decode(text + pad).decode("utf-8"))
    except Exception:
        return {}


def _abs_url(url, base=SITE):
    try:
        return urllib.parse.urljoin(base, url)
    except Exception:
        return url or ""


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


def _pick_image(value):
    if isinstance(value, list):
        for item in value:
            if isinstance(item, str) and item.startswith("http"):
                return item
        return ""
    if isinstance(value, str) and value.startswith("http"):
        return value
    return ""


def _clean(text, limit=800):
    if not isinstance(text, str):
        return ""
    text = re.sub(r"\s+", " ", unescape(text)).strip()
    return text[:limit]


# ---------------------------------------------------------------------------
# React Router single-fetch (turbo-stream) decoder
# ---------------------------------------------------------------------------

def _unflatten(values, deferred=None):
    deferred = deferred or {}
    hydrated = [None] * len(values)
    hole = object()

    def hyd(index):
        if isinstance(index, str):
            try:
                index = int(index)
            except ValueError:
                return index
        if isinstance(index, float):
            return index
        if index == _HOLE:
            return hole
        if index == _NAN:
            return float("nan")
        if index == _NEG_INF:
            return float("-inf")
        if index == _NEG_ZERO:
            return -0.0
        if index == _NULL:
            return None
        if index == _POS_INF:
            return float("inf")
        if index == _UNDEF:
            return None
        if 0 <= index < len(hydrated) and hydrated[index] is not None:
            return hydrated[index]
        value = values[index]
        if not isinstance(value, (dict, list)):
            hydrated[index] = value
            return value
        if isinstance(value, list):
            if value and isinstance(value[0], str):
                tag = value[0]
                if tag == "P":
                    deferred_id = value[1] if len(value) > 1 else None
                    target = deferred.get(deferred_id)
                    out = hyd(target) if target is not None else None
                elif tag == "Z":
                    out = hyd(value[1] if len(value) > 1 else 0)
                elif tag in ("D", "U", "B", "E"):
                    out = value[1] if len(value) > 1 else None
                elif tag == "R":
                    out = "/".join(str(x) for x in value[1:])
                elif tag == "S":
                    out = [hyd(x) for x in value[1:]]
                elif tag == "M":
                    out = {str(hyd(value[i])): hyd(value[i + 1])
                           for i in range(1, len(value) - 1, 2)}
                elif tag == "N":
                    out = {str(hyd(int(k))): hyd(v) for k, v in value[1].items()} \
                        if len(value) > 1 and isinstance(value[1], dict) else {}
                else:
                    out = value
                hydrated[index] = out
                return out
            out = []
            hydrated[index] = out
            for n in value:
                item = hyd(n)
                if item is not hole:
                    out.append(item)
            return out
        out = {}
        hydrated[index] = out
        for key, val in value.items():
            if isinstance(key, str) and key.startswith("_") and key[1:].isdigit():
                real_key = hyd(int(key[1:]))
            else:
                real_key = hyd(key)
            out[str(real_key)] = hyd(val)
        return out

    return hyd(0)


def _json_object_after(text, marker):
    """从 marker 后按花括号配对提取完整 JSON 对象。"""
    try:
        pos = text.find(marker)
        if pos < 0:
            return None
        pos = text.find("{", pos)
        if pos < 0:
            return None
        depth, in_str, escaped = 0, False, False
        for index in range(pos, len(text)):
            char = text[index]
            if in_str:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_str = False
                continue
            if char == '"':
                in_str = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return json.loads(text[pos:index + 1])
    except Exception:
        return None
    return None


def _decode_data(text):
    text = (text or "").strip()
    if not text:
        return {}
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    if not lines or not lines[0].startswith("["):
        return {}
    values = json.loads(lines[0])
    if not isinstance(values, list) or not values:
        return {}
    # deferred lines: "P<id>:[...]" — values appended to the same pool
    deferred = {}
    for line in lines[1:]:
        match = re.match(r"^[PNE](\d+):(\[.*\]|-?\d+)$", line)
        if not match:
            continue
        deferred_id = int(match.group(1))
        payload = match.group(2)
        try:
            parsed = json.loads(payload)
        except Exception:
            continue
        if isinstance(parsed, list):
            start = len(values)
            values.extend(parsed)
            deferred[deferred_id] = start
        elif isinstance(parsed, int):
            deferred[deferred_id] = parsed
    decoded = _unflatten(values, deferred)
    return decoded if isinstance(decoded, dict) else {}


class Spider(_BaseSpider):
    VERSION = "未知搜索 v1.0"

    def __init__(self):
        if _BaseSpider is not object:
            try:
                _BaseSpider.__init__(self)
            except Exception:
                pass
        self.host = SITE
        self.inited = False
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
        )
        self._cache = {}
        self._lock = threading.RLock()
        self._failed_until = {}
        self._alt_urls = []
        self.last_error = ""

    # ------------------------------------------------------------------ net

    def _note(self, where, exc):
        self.last_error = "%s: %s" % (where, exc)
        try:
            self.log(self.last_error)
        except Exception:
            pass

    def _request(self, url, data=None, headers=None, method=None):
        req_headers = {
            "User-Agent": UA,
            "Accept": "*/*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }
        if url.startswith(SITE):
            req_headers["Referer"] = SITE + "/"
        if headers:
            req_headers.update(headers)
        body = None
        if data is not None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            req_headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
        resp = self._opener.open(req, timeout=TIMEOUT)
        raw = resp.read()
        enc = (resp.headers.get("Content-Encoding") or "").lower()
        if "gzip" in enc:
            raw = gzip.decompress(raw)
        elif "deflate" in enc:
            try:
                raw = zlib.decompress(raw)
            except zlib.error:
                raw = zlib.decompress(raw, -zlib.MAX_WBITS)
        charset = "utf-8"
        ctype = resp.headers.get("Content-Type") or ""
        match = re.search(r"charset=([\w-]+)", ctype)
        if match:
            charset = match.group(1).lower().replace("gb2312", "gb18030")
        return raw.decode(charset, "replace"), resp.geturl()

    def _fetch(self, url, ttl=CACHE_TTL, headers=None):
        now = time.time()
        with self._lock:
            cached = self._cache.get(url)
            if cached and now - cached[0] < ttl:
                return cached[1]
            scope = urllib.parse.urlsplit(url).netloc
            until = self._failed_until.get(scope, 0)
            if until > now:
                return ""
        try:
            text, _ = self._request(url, headers=headers)
        except Exception as exc:
            self._note("fetch " + url[:80], exc)
            with self._lock:
                self._failed_until[urllib.parse.urlsplit(url).netloc] = now + _BREAK_SEC
            return ""
        with self._lock:
            self._cache[url] = (now, text)
            if len(self._cache) > CACHE_MAX:
                for key in list(self._cache)[: len(self._cache) - CACHE_MAX]:
                    self._cache.pop(key, None)
        return text

    def _api(self, path):
        url = SITE + "/.data" if path in ("", "/") else SITE + path + ".data"
        text = self._fetch(url, ttl=60)
        try:
            root = _decode_data(text)
            for value in root.values():
                if isinstance(value, dict) and "data" in value:
                    return value["data"] or {}
            return root
        except Exception as exc:
            self._note("decode " + path, exc)
            return {}

    # ------------------------------------------------------------- interface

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
        self.inited = True

    def isVideoFormat(self, url):
        return bool(re.search(r"\.(m3u8|mp4|mkv|avi|flv|ts|wmv)(\?|$)", str(url), re.I))

    def isTextFormat(self, url):
        return not self.isVideoFormat(url)

    def manualVideoCheck(self):
        return False

    def localProxy(self, param):
        return {}

    def destroy(self):
        with self._lock:
            self._cache.clear()
            self._failed_until.clear()

    # ------------------------------------------------------------------ data

    def _search_data(self, key):
        path = "/search/" + urllib.parse.quote(str(key or ""))
        data = self._api(path)
        return data.get("result") or data

    def _groups(self, key):
        data = self._search_data(key)
        video = data.get("video") or {}
        return video.get("group") or [], data

    def _video_from_group(self, group, index=0):
        tmdb = group.get("tmdb") if isinstance(group.get("tmdb"), dict) else {}
        title = _clean(tmdb.get("title") or group.get("title"), 120)
        image = _pick_image(tmdb.get("image")) or _pick_image(group.get("image"))
        desc = _clean(tmdb.get("snippet") or group.get("snippet"))
        items = [it for it in (group.get("item") or []) if isinstance(it, dict)]
        remarks = []
        score = tmdb.get("voteAverage")
        if isinstance(score, (int, float)) and score > 0:
            remarks.append("TMDB %.1f" % float(score))
        if items:
            remarks.append("%d 个来源" % len(items))
        payload = {"g": {"t": title, "im": image, "d": desc, "i": items}}
        return {
            "vod_id": _b64e(payload),
            "vod_name": title or "未知影视",
            "vod_pic": image,
            "vod_remarks": " · ".join(remarks),
        }

    def _video_from_item(self, item):
        title = _clean(item.get("title"), 120)
        link = item.get("link") or ""
        site = _clean(item.get("websiteName") or item.get("websiteID"), 40) or "资源"
        return {
            "vod_id": _b64e({"u": link, "t": title, "n": site}),
            "vod_name": title,
            "vod_pic": "",
            "vod_remarks": site,
        }

    def _video_from_query(self, title, image="", remark=""):
        return {
            "vod_id": _b64e({"q": title, "t": title}),
            "vod_name": _clean(title, 120),
            "vod_pic": _pick_image(image),
            "vod_remarks": _clean(remark, 60),
        }

    def _calendar(self, year=None, season=None):
        now = time.localtime()
        month = now.tm_mon
        default_season = {1: "winter", 2: "winter", 3: "winter",
                          4: "spring", 5: "spring", 6: "spring",
                          7: "summer", 8: "summer", 9: "summer",
                          10: "autumn", 11: "autumn", 12: "autumn"}[month]
        year = year or now.tm_year
        season = season or default_season
        data = self._api("/bangumi/calendar/%s/%s" % (year, season))
        items = data.get("bangumi") or []
        result = []
        for item in items:
            if not isinstance(item, dict):
                continue
            title = _clean(item.get("title"), 120)
            if not title:
                continue
            pub = item.get("publishedAt") or item.get("airDate") or ""
            remark = ""
            if isinstance(pub, str) and pub:
                remark = pub[:10]
            result.append(self._video_from_query(title, item.get("image"), remark))
        return result

    # --------------------------------------------------------------- content

    # 网站番组日历的真实维度：年份 × 季度
    YEARS = ["2026", "2025"]
    SEASONS = [("winter", "冬季"), ("spring", "春季"),
               ("summer", "夏季"), ("autumn", "秋季")]

    def _categories(self):
        """按网站结构生成导航：年份新番 + 热门推荐。"""
        cats = [{"type_id": "rec", "type_name": "热门推荐"}]
        for year in self.YEARS:
            cats.append({"type_id": year, "type_name": year + "新番"})
        return cats

    def _filters(self, tid):
        """对应网站日历的季度筛选（年份已作为导航分类）。"""
        season_values = [{"n": "全部", "v": ""}]
        season_values += [{"n": name, "v": key} for key, name in self.SEASONS]
        return [{"key": "season", "name": "季度", "value": season_values}]

    def _current_season(self):
        month = time.localtime().tm_mon
        return {1: "winter", 2: "winter", 3: "winter",
                4: "spring", 5: "spring", 6: "spring",
                7: "summer", 8: "summer", 9: "summer",
                10: "autumn", 11: "autumn", 12: "autumn"}[month]

    def homeContent(self, filter):
        self.init("")
        result = {"class": self._categories(), "list": []}
        try:
            result["list"] = self._calendar()[:24]
            if filter:
                groups = {}
                for cat in result["class"]:
                    values = self._filters(cat["type_id"])
                    if values:
                        groups[cat["type_id"]] = values
                if groups:
                    result["filters"] = groups
        except Exception as exc:
            self._note("homeContent", exc)
        return result

    def homeVideoContent(self):
        result = {"list": []}
        try:
            result["list"] = self._calendar()[:24]
        except Exception as exc:
            self._note("homeVideoContent", exc)
        return result

    def categoryContent(self, tid, pg, filter, extend):
        result = {"list": [], "page": 1, "pagecount": 1, "limit": 24, "total": 0}
        try:
            extend = extend or {}
            tid = str(tid)
            limit = 24
            if tid == "rec":
                data = self._api("/")
                videos = [self._video_from_query(t) for t in (data.get("recommendation") or [])]
                if not videos:
                    videos = self._calendar()
            elif tid in self.YEARS:
                year = extend.get("year") or tid
                season = extend.get("season") or self._current_season()
                videos = self._calendar(year, season)
            else:
                videos = self._calendar()
            start = (max(1, int(pg or 1)) - 1) * limit
            page = videos[start:start + limit]
            result["list"] = page
            result["page"] = max(1, int(pg or 1))
            result["pagecount"] = max(1, (len(videos) + limit - 1) // limit)
            result["total"] = len(videos)
            result["limit"] = limit
        except Exception as exc:
            self._note("categoryContent", exc)
        return result

    def detailContent(self, array):
        result = {"list": []}
        try:
            vod_id = array[0] if array else ""
            info = _b64d(vod_id)
            title = _clean(info.get("t"), 120)
            pic = _pick_image(info.get("im"))
            desc = _clean(info.get("d"))

            sources = []  # (flag, [(name, play_id), ...])
            if info.get("g"):
                group = info["g"]
                title = title or _clean(group.get("t"), 120)
                pic = pic or _pick_image(group.get("im"))
                desc = desc or _clean(group.get("d"))
                for item in (group.get("i") or []):
                    link = item.get("link") or ""
                    if not link:
                        continue
                    name = _clean(item.get("title"), 80) or title
                    site = _clean(item.get("websiteName") or item.get("websiteID"), 40) or "线路"
                    sources.append((site, [(name, link)]))
            elif info.get("u"):
                link = info["u"]
                site = _clean(info.get("n"), 40) or "线路"
                sources.append((site, [(title or "播放", link)]))
            elif info.get("q"):
                groups, _ = self._groups(info["q"])
                for group in groups:
                    for item in (group.get("item") or []):
                        link = item.get("link") or ""
                        if not link:
                            continue
                        name = _clean(item.get("title"), 80) or title
                        site = _clean(item.get("websiteName") or item.get("websiteID"), 40) or "线路"
                        sources.append((site, [(name, link)]))
                if groups:
                    first = groups[0]
                    tmdb = first.get("tmdb") if isinstance(first.get("tmdb"), dict) else {}
                    title = title or _clean(tmdb.get("title") or first.get("title"), 120)
                    pic = pic or _pick_image(tmdb.get("image")) or _pick_image(first.get("image"))
                    desc = desc or _clean(tmdb.get("snippet") or first.get("snippet"))

            # 同名站点合并为一条线路
            merged = []
            seen = {}
            for site, episodes in sources:
                key = site
                if key in seen:
                    seen[key] += 1
                    flag = "%s%d" % (site, seen[key] + 1)
                else:
                    seen[key] = 1
                    flag = site
                merged.append([flag, site, list(episodes)])

            # 静态排序：优先同域、无加密、标准端口的直链站（FongMi/TVBox 默认点第一条）
            # 番茄(fqdm)的分片在 9999 非标准端口、部分盒子网络连不上，降级到第二梯队。
            def _rank(entry):
                low = (entry[0] + entry[1]).lower()
                if any(k in low for k in ("饭搭子", "fdzys", "lzfile")):
                    return 0
                if any(k in low for k in ("番茄", "fqdm", "xluuss")):
                    return 1
                if any(k in low for k in ("sotvla", "ikanbot", "爱看", "机器人", "netflix")):
                    return 3
                return 2

            merged.sort(key=_rank)

            flags, plays = [], []
            for entry in merged:
                flags.append(entry[0])
                plays.append("#".join("%s$%s" % (n, u) for n, u in entry[2]))

            # 把每条线路的首个分集链接编码进 vod_id，供 playerContent 跨线路回退解析
            probe_urls = []
            for entry in merged:
                if entry[2]:
                    probe_urls.append(entry[2][0][1])
            self._alt_urls = probe_urls
            detail_id = vod_id

            result["list"] = [{
                "vod_id": detail_id,
                "vod_name": title,
                "vod_pic": pic,
                "vod_content": desc,
                "vod_play_from": "$$$".join(flags),
                "vod_play_url": "$$$".join(plays),
            }]
        except Exception as exc:
            self._note("detailContent", exc)
        return result

    def searchContent(self, key, quick, pg="1"):
        result = {"list": []}
        try:
            groups, data = self._groups(key)
            videos = []
            for group in groups:
                if isinstance(group, dict):
                    videos.append(self._video_from_group(group, len(videos)))
            # 兜底：未被归类的散装结果
            rest = (data.get("video") or {}).get("item") or []
            for item in rest:
                if isinstance(item, dict) and item.get("link"):
                    videos.append(self._video_from_item(item))
            result["list"] = videos
        except Exception as exc:
            self._note("searchContent", exc)
        return result

    # ------------------------------------------------------------------ play

    def _first_episode(self, html_text, base):
        """从详情页提取第一个分集播放链接，兼容 maccms 及常见模板。"""
        patterns = (
            r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>\s*第[\s\d零一二三四五六七八九十]+集',
            r'href=["\']([^"\']*(?:/play/|/vod/play|play\.php|/detail/)[^"\']*)["\']',
            r'<div\s+class="listitem[^"]*"[^>]*>\s*<a\s+href="([^"]+)"',
            r'<a[^>]+class="[^"]*(?:play-list-link|stui-vodlist__btn|module-play-list-link)[^"]*"[^>]*href="([^"]+)"',
        )
        for pattern in patterns:
            match = re.search(pattern, html_text, re.I)
            if match:
                href = unescape(match.group(1))
                if href.startswith("javascript:") or href.startswith("#"):
                    continue
                target = _abs_url(href, base)
                if target != base:
                    return target
        return ""

    # 各类第三方播放页里承载媒体地址的 JS 变量名（按命中优先级排列）
    _MEDIA_VARS = (
        "player_aaaa", "player_data", "player_config", "play_config",
        "main", "url", "video_url", "playurl", "play_url", "m3u8", "video", "src",
    )

    def _extract_media(self, html_text, base):
        """从任意页面 HTML 中提取媒体直链；返回绝对 url 或 ''。集中所有常见写法。"""
        if not html_text:
            return ""
        # 1) JSON 形式（player_aaaa / player_data 等），含 encrypt 解密
        for marker in ("player_aaaa", "player_data", "player_config", "play_config"):
            obj = _json_object_after(html_text, marker)
            if not obj:
                continue
            try:
                value = obj.get("url") or obj.get("link") or obj.get("playUrl") or ""
                encrypt = str(obj.get("encrypt", "0"))
                if encrypt == "1":
                    value = urllib.parse.unquote(value)
                elif encrypt == "2":
                    try:
                        value = urllib.parse.unquote(base64.b64decode(value).decode("utf-8"))
                    except Exception:
                        pass
                value = str(value).replace("\\/", "/")
                if value and self.isVideoFormat(value):
                    return _abs_url(value, base)
            except Exception as exc:
                self._note("media json", exc)
        # 2) JS 变量赋值：var/const/let + 变量名 = "地址"（地址含 m3u8/mp4）
        media_pat = r"[^" + "\x27\"" + r"]*?(?:\.m3u8|\.mp4)[^" + "\x27\"" + r"]*"
        for name in self._MEDIA_VARS:
            for quote in ("\"", "\x27"):
                pat = r"(?:var|const|let)\s+" + re.escape(name) + r"\s*=\s*" + quote + "(" + media_pat + ")" + quote
                match = re.search(pat, html_text, re.I)
                if match:
                    value = unescape(match.group(1)).replace("\\/", "/")
                    return _abs_url(value, base)
        # 3) <video>/<source src>，以及 data-* 里的直链
        for pat in (r"<(?:video|source)[^>]+src=[\"\x27]([^\"\x27]+)[\"\x27]",
                    r"data-(?:url|video|src)=[\"\x27]([^\"\x27]+)[\"\x27]"):
            match = re.search(pat, html_text, re.I)
            if match and self.isVideoFormat(match.group(1)):
                return _abs_url(unescape(match.group(1)), base)
        # 4) 内联 m3u8 / mp4（绝对或相对）
        for pat in (r"https?://[^\s\"\'<>\\]+\.m3u8[^\s\"\'<>\\]*",
                    r"(?:https?:)?//[^\s\"\'<>\\]+\.m3u8[^\s\"\'<>\\]*",
                    r"/[^\s\"\'<>\\]+\.m3u8[^\s\"\'<>\\]*",
                    r"https?://[^\s\"\'<>\\]+\.mp4[^\s\"\'<>\\]*"):
            match = re.search(pat, html_text, re.I)
            if match:
                return _abs_url(unescape(match.group(0)), base)
        return ""

    def _resolve_page(self, url, _depth=0):
        """多轮解析第三方页：JSON / JS变量 / 分集页 / iframe / 落地页 / maccms API。
        返回 (play_url, need_parse)。"""
        if _depth > 4:
            return url, 1
        html_text = self._fetch(url, ttl=180)
        if not html_text:
            return url, 1

        # 当前页直接出直链
        direct = self._extract_media(html_text, url)
        if direct:
            return direct, 0

        # player_aaaa 里的 url 若是落地页（非媒体），跟进
        obj = (_json_object_after(html_text, "player_aaaa")
               or _json_object_after(html_text, "player_data"))
        landing = ""
        if obj:
            try:
                cand = str(obj.get("url") or obj.get("link") or "").replace("\\/", "/")
                encrypt = str(obj.get("encrypt", "0"))
                if encrypt == "1":
                    cand = urllib.parse.unquote(cand)
                elif encrypt == "2":
                    cand = urllib.parse.unquote(base64.b64decode(cand).decode("utf-8"))
                if cand.startswith("http"):
                    landing = cand
            except Exception:
                pass

        # 跟进顺序：分集页 → iframe → 落地页
        following = []
        ep = self._first_episode(html_text, url)
        if ep and ep != url:
            following.append(ep)
        for pat in (r"<iframe[^>]+src=[\"\x27]([^\"\x27]+)[\"\x27]",
                    r"<frame[^>]+src=[\"\x27]([^\"\x27]+)[\"\x27]"):
            m = re.search(pat, html_text, re.I)
            if m:
                following.append(_abs_url(unescape(m.group(1)), url))
        if landing:
            following.append(landing)

        visited = {url}
        for next_url in following:
            if not next_url or next_url in visited:
                continue
            visited.add(next_url)
            nxt = self._fetch(next_url, ttl=180)
            if not nxt:
                continue
            direct = self._extract_media(nxt, next_url)
            if direct:
                return direct, 0
            # 下一层（例如 detail → 分集页 → share 落地页）
            deeper, need = self._resolve_page(next_url, _depth + 1)
            if not need and deeper and deeper != next_url:
                return deeper, 0

        # maccms API 兜底：从域名推导 api.php/provide/vod，用 URL 里的数字 id 查询
        api_direct = self._maccms_api(url)
        if api_direct:
            return api_direct, 0
        return url, 1

    def _maccms_api(self, url):
        """maccms 站兜底：api.php/provide/vod/?ac=detail&ids=<id> 取 vod_play_url。"""
        try:
            parts = urllib.parse.urlsplit(url)
            if not parts.netloc:
                return ""
            ids = ""
            for pat in (r"[?&](?:vod_)?id=(\d+)", r"/(?:id|play)/(\d+)", r"vod_id=(\d+)", r"(\d+)\.html"):
                m = re.search(pat, url, re.I)
                if m:
                    ids = m.group(1)
                    break
            if not ids:
                return ""
            base = "%s://%s" % (parts.scheme or "http", parts.netloc)
            for api in (base + "/api.php/provide/vod/?ac=detail&ids=" + ids,
                        base + "/api.php/provide/vod?ac=detail&ids=" + ids):
                text = self._fetch(api, ttl=300)
                if not text or "closed" in text.lower() or len(text) < 40:
                    continue
                try:
                    data = json.loads(text)
                    videos = (data.get("list") or []) if isinstance(data, dict) else []
                    if not videos:
                        continue
                    play_url = str(videos[0].get("vod_play_url") or "")
                    # 取第一段：$ 后是地址，# 分隔集
                    first = play_url.split("#", 1)[0]
                    addr = first.split("$", 1)[-1]
                    if self.isVideoFormat(addr):
                        return _abs_url(unescape(addr), api)
                except Exception:
                    continue
        except Exception as exc:
            self._note("maccms api", exc)
        return ""

    def _flatten_m3u8(self, url, referer=""):
        """把 master playlist 展开为第一个子 m3u8 绝对地址（部分内核不解析嵌套 playlist）。
        仅当内容确为 master（含 #EXT-X-STREAM-INF）时展开；普通/加密 m3u8 原样返回。"""
        try:
            if not re.search(r"\.m3u8(\?|$)", url, re.I):
                return url
            ref = referer or self._ref_for(url)
            text = self._fetch(url, ttl=300, headers={"User-Agent": UA, "Referer": ref}) or ""
            if "#EXT-X-STREAM-INF" in text:
                for line in text.splitlines():
                    line = line.strip()
                    if line and not line.startswith("#"):
                        child = _abs_url(unescape(line), url)
                        if re.search(r"\.m3u8(\?|$)", child, re.I) and child != url:
                            return child
        except Exception as exc:
            self._note("flatten m3u8", exc)
        return url

    def _ref_for(self, source_url):
        """生成 Referer：用来源站域名（模板 self.host 语义）。
        来源站 CDN 通常要求 Referer 指向它自己（如饭搭子要求 fdzys.com）。"""
        try:
            parts = urllib.parse.urlsplit(source_url or "")
            if parts.netloc:
                return "%s://%s/" % (parts.scheme or "https", parts.netloc)
        except Exception:
            pass
        return ""

    def _finish_play(self, url, referer=""):
        """按 TVBox / OK影视 通用契约组播放结果；直链用 url 字段。"""
        headers = {"User-Agent": UA}
        if referer:
            headers["Referer"] = referer
        content_type = ""
        path = urllib.parse.urlsplit(url).path.lower()
        if path.endswith(".m3u8"):
            content_type = "application/vnd.apple.mpegurl"
        elif path.endswith((".mp4", ".m4v")):
            content_type = "video/mp4"
        return {"parse": 0, "jx": 0, "url": url, "playUrl": url,
                "header": headers, "contentType": content_type}

    def playerContent(self, flag, id, vipFlags):
        raw = str(id or "").strip()
        # 关键：TVBox 可能把 "集名$URL" 整串传入，先剥离分隔符取真正的 URL
        for sep in ("$", "@"):
            if sep in raw:
                tail = raw.rsplit(sep, 1)[-1].strip()
                if _http_url(tail):
                    raw = tail
                    break
        if not raw:
            return {"parse": 0, "jx": 0, "url": "", "playUrl": "", "header": {}}
        if self.isVideoFormat(raw):
            raw_ref = self._ref_for(raw)
            raw = self._flatten_m3u8(raw, raw_ref)
            return self._finish_play(raw, raw_ref)

        result = {"parse": 1, "jx": 0, "url": raw, "playUrl": raw, "header": {"User-Agent": UA}}
        try:
            target, need_parse = self._resolve_page(raw)
            # 当前线路解析不出直链时，跨线路找第一条能出直链的（只要用户网络能通任一源即可播）
            if need_parse:
                for alt in (self._alt_urls or []):
                    if not alt or alt == raw:
                        continue
                    try:
                        alt_target, alt_parse = self._resolve_page(alt)
                        if not alt_parse and alt_target:
                            target, need_parse = alt_target, 0
                            raw = alt
                            break
                    except Exception:
                        continue
            if not need_parse and target:
                # 展开 master playlist 到子 m3u8（部分内核不解析嵌套列表 → 一直转圈）
                source_ref = self._ref_for(raw)
                target = self._flatten_m3u8(target, source_ref)
                # Referer 用来源站（raw 详情页）域名：
                # 饭搭子 v4.ppqrrs.com 的 CDN 要求 Referer=fdzys.com，用直链同源反而超时；
                # 番茄 xluuss 两种都接受。模板的 self.host 也是"来源站"语义。
                return self._finish_play(target, source_ref)
            result["url"] = target
            result["playUrl"] = target
        except Exception as exc:
            self._note("playerContent", exc)
        return result
