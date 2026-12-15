# -*- coding: utf-8 -*-
"""
多多影视 · TVBox Python 源
站点：https://dduotv.com
接口：站点前端调用的同源 JSON API（web-sign 固定头）。
支持：首页、分类筛选、公开搜索、详情、多线路剧集、播放多级回退。
仅用 Python 标准库；播放器无法直接取直链时保留播放页供嗅探。
"""

import base64
import gzip
import http.cookiejar
import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor

try:
    from base.spider import Spider as _BaseSpider
except ImportError:
    _BaseSpider = object

SITE = "https://dduotv.com"
SITE_NAME = "多多影视"
UA = "Mozilla/5.0 (Linux; Android 11) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36"
TIMEOUT = 15

# 前端固定请求头：从站点 bundle 中提取，服务端按此校验。
X_CLIENT = "8f3d2a1c7b6e5d4c9a0b1f2e3d4c5b6a"
WEB_SIGN = "ddtvf65f3a83d6d9ad6f"

CATEGORIES = [
    ("1", "电影"),
    ("2", "剧集"),
    ("3", "动漫"),
    ("4", "综艺"),
]
CAT_NAME = dict(CATEGORIES)

# 站点筛选维度（filter/vod 接口接受 class / area / year / sort）。
FILTER_GROUPS = [
    ("sort", "排序", [
        {"n": "热度", "v": "hits"},
        {"n": "最新", "v": "time"},
    ]),
    ("class", "类型", [
        {"n": "全部", "v": ""}, {"n": "喜剧", "v": "喜剧"}, {"n": "动作", "v": "动作"},
        {"n": "爱情", "v": "爱情"}, {"n": "科幻", "v": "科幻"}, {"n": "悬疑", "v": "悬疑"},
        {"n": "恐怖", "v": "恐怖"}, {"n": "动画", "v": "动画"}, {"n": "奇幻", "v": "奇幻"},
        {"n": "剧情", "v": "剧情"}, {"n": "国产剧", "v": "国产剧"}, {"n": "综艺", "v": "综艺"},
    ]),
    ("area", "地区", [
        {"n": "全部", "v": ""}, {"n": "中国大陆", "v": "中国大陆"}, {"n": "内地", "v": "内地"},
        {"n": "中国香港", "v": "中国香港"}, {"n": "中国台湾", "v": "中国台湾"},
        {"n": "美国", "v": "美国"}, {"n": "日本", "v": "日本"}, {"n": "韩国", "v": "韩国"},
        {"n": "泰国", "v": "泰国"}, {"n": "英国", "v": "英国"},
    ]),
    ("year", "年份", [
        {"n": "全部", "v": ""}, {"n": "2026", "v": "2026"}, {"n": "2025", "v": "2025"},
        {"n": "2024", "v": "2024"}, {"n": "2023", "v": "2023"}, {"n": "2022", "v": "2022"},
        {"n": "2021", "v": "2021"}, {"n": "2020", "v": "2020"}, {"n": "2019", "v": "2019"},
        {"n": "2018", "v": "2018"},
    ]),
]

API_HOME = "/api.php/web/index/home"
API_FILTER = "/api.php/web/filter/vod"
API_SEARCH = "/api.php/web/search/index"
API_DETAIL = "/api.php/web/vod/get_detail"


def _number(value, default=1):
    try:
        return max(1, int(value))
    except (ValueError, TypeError):
        return default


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
                          urllib.parse.urlsplit(value).path + ("?" + urllib.parse.urlsplit(value).query if urllib.parse.urlsplit(value).query else ""), re.I))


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


class Spider(_BaseSpider):

    VERSION = "多多影视 v1.0"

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
        self._lock = threading.RLock()
        self._blocked = {}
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
        return urllib.parse.urljoin(base or self.host + "/", str(value or "").strip())

    def _note(self, error):
        self.last_error = str(error)
        try:
            self.log("[多多影视] " + self.last_error)
        except Exception:
            pass

    def _request(self, url, ref="", protobuf=False, data=None):
        headers = {
            "User-Agent": UA,
            "Referer": ref or self.host + "/",
            "Accept": "application/x-protobuf" if protobuf else "application/json",
            "X-Client": X_CLIENT,
            "web-sign": WEB_SIGN,
        }
        if data is not None:
            headers["Content-Type"] = "application/x-protobuf"
            headers["Accept"] = "application/x-protobuf"
        request = urllib.request.Request(url, data=data, headers=headers)
        with self._opener.open(request, timeout=TIMEOUT) as response:
            raw = response.read(8 * 1024 * 1024)
            encoding = (response.headers.get("Content-Encoding") or "").lower()
            if encoding == "gzip":
                raw = gzip.decompress(raw)
            elif encoding == "deflate":
                raw = zlib.decompress(raw)
            return raw

    def _api(self, path, ttl=120):
        """GET 一个 JSON API，返回 dict；失败返回 {}。"""
        url = self._abs(path)
        now = time.monotonic()
        with self._lock:
            cached = self._cache.get(url)
            if ttl and cached and now - cached[0] < ttl:
                return cached[1]
        result = {}
        for attempt in range(2):
            try:
                raw = self._request(url)
                result = json.loads(raw.decode("utf-8", errors="replace"))
                break
            except Exception as error:
                self._note(error)
                if attempt == 0:
                    time.sleep(0.4)
        with self._lock:
            if len(self._cache) >= 80:
                oldest = min(self._cache, key=lambda key: self._cache[key][0])
                self._cache.pop(oldest, None)
            self._cache[url] = (now, result)
        return result

    def _picture(self, value):
        url = str(value or "").strip()
        if not url or url.startswith("data:"):
            return ""
        if url.startswith("http://"):
            url = "https://" + url[7:]
        return self.img_proxy + urllib.parse.quote(url, safe="") if self.img_proxy else url

    def _card(self, item):
        """把 API 的电影对象转换成 TVBox 卡片。"""
        if not isinstance(item, dict):
            return None
        vid = item.get("vod_id")
        name = str(item.get("vod_name") or "").strip()
        if not vid or not name:
            return None
        remarks = item.get("vod_remarks") or ""
        if isinstance(remarks, list):
            remarks = remarks[0] if remarks else ""
        area = item.get("vod_area")
        if isinstance(area, list):
            area = "/".join(str(x) for x in area)
        return {
            "vod_id": str(vid),
            "vod_name": name,
            "vod_pic": self._picture(item.get("vod_pic")),
            "vod_remarks": str(remarks or ""),
            "type_name": str(item.get("type_name") or ""),
            "vod_year": str(item.get("vod_year") or ""),
            "vod_area": str(area or ""),
        }

    def _cards(self, rows, limit=None):
        items, seen = [], set()
        for row in rows or []:
            card = self._card(row)
            if not card or card["vod_id"] in seen:
                continue
            seen.add(card["vod_id"])
            items.append(card)
            if limit and len(items) >= limit:
                break
        return items

    def _filters(self):
        groups = []
        for key, name, values in FILTER_GROUPS:
            groups.append({"key": key, "name": name, "value": [dict(v) for v in values]})
        return groups

    def homeContent(self, filter):
        self.init("")
        try:
            data = self._api(API_HOME, ttl=180).get("data") or {}
            classes = [{"type_id": tid, "type_name": name} for tid, name in CATEGORIES]
            # 站点 categories 若给出更多分类，以站点为准合并。
            for cat in data.get("categories") or []:
                tid = str(cat.get("type_id") or "")
                name = str(cat.get("type_name") or "")
                if tid.isdigit() and name and tid not in {c["type_id"] for c in classes}:
                    classes.append({"type_id": tid, "type_name": name})
            rows = list(data.get("recommend") or [])
            for cat in data.get("categories") or []:
                rows.extend(cat.get("videos") or [])
            result = {"class": classes, "list": self._cards(rows, 60)}
            if filter:
                result["filters"] = {c["type_id"]: self._filters() for c in classes}
            return result
        except Exception as error:
            self._note(error)
            return {"class": [{"type_id": t, "type_name": n} for t, n in CATEGORIES], "list": []}

    def homeVideoContent(self):
        self.init("")
        try:
            data = self._api(API_HOME, ttl=180).get("data") or {}
            rows = list(data.get("recommend") or [])
            for cat in data.get("categories") or []:
                rows.extend(cat.get("videos") or [])
            return {"list": self._cards(rows, 60)}
        except Exception as error:
            self._note(error)
            return {"list": []}

    def categoryContent(self, tid, pg, filter, ext):
        self.init("")
        page = _number(pg)
        tid = str(tid)
        if tid.startswith("t_"):
            tid = tid[2:]
        try:
            params = {"page": page, "sort": "hits"}
            values = _ext_dict(ext)
            allowed = {"class", "area", "year", "sort"}
            for key in allowed:
                val = values.get(key)
                if val not in (None, ""):
                    params[key] = str(val)
            # tid -> type_name（接口的 type_id 不可靠，type_name 才生效）。
            name = CAT_NAME.get(tid, "")
            if name:
                params["type_name"] = name
            elif tid.isdigit():
                params["type_id"] = tid
            query = urllib.parse.urlencode(params)
            data = self._api(API_FILTER + "?" + query, ttl=120)
            rows = data.get("data") if isinstance(data.get("data"), list) else []
            pagecount = _number(data.get("pageCount"), 1)
            total = _number(data.get("total"), len(rows) * pagecount)
            return {
                "page": page,
                "pagecount": max(1, pagecount),
                "limit": _number(data.get("limit"), 24),
                "total": total,
                "list": self._cards(rows),
            }
        except Exception as error:
            self._note(error)
            return {"page": page, "pagecount": 1, "limit": 24, "total": 0, "list": []}

    def searchContent(self, key, quick, pg="1"):
        self.init("")
        page = _number(pg)
        keyword = str(key).strip()[:80]
        if not keyword:
            return {"list": [], "page": page, "pagecount": 1, "limit": 20, "total": 0}
        try:
            params = urllib.parse.urlencode({"wd": keyword, "page": page, "limit": 20})
            data = self._api(API_SEARCH + "?" + params, ttl=120)
            rows = data.get("data") if isinstance(data.get("data"), list) else []
            pagecount = _number(data.get("pageCount"), 1)
            total = _number(data.get("total"), len(rows) * pagecount)
            return {
                "list": self._cards(rows),
                "page": page,
                "pagecount": max(1, pagecount),
                "limit": _number(data.get("limit"), 20),
                "total": total,
            }
        except Exception as error:
            self._note(error)
            return {"list": [], "page": page, "pagecount": 1, "limit": 20, "total": 0}

    @staticmethod
    def _video_id(value):
        value = str(value)
        if value.isdigit():
            return value
        match = re.search(r"(?:vod_id=|/play/|/voddetail/|/detail/)(\d+)", value)
        return match.group(1) if match else ""

    def _detail(self, vid):
        data = self._api(API_DETAIL + "?" + urllib.parse.urlencode({"vod_id": vid}))
        rows = data.get("data") if isinstance(data.get("data"), list) else []
        if not rows:
            return None
        row = rows[0]
        name = str(row.get("vod_name") or "").strip()
        if not name:
            return None
        area = row.get("vod_area")
        if isinstance(area, list):
            area = "/".join(str(x) for x in area)
        actor = row.get("vod_actor")
        director = row.get("vod_director")
        if isinstance(actor, list):
            actor = ",".join(str(x) for x in actor)
        if isinstance(director, list):
            director = ",".join(str(x) for x in director)
        result = {
            "vod_id": str(row.get("vod_id") or vid),
            "vod_name": name,
            "vod_pic": self._picture(row.get("vod_pic") or row.get("vod_pic_slide")),
            "type_name": str(row.get("vod_class") or row.get("type_name") or ""),
            "vod_year": str(row.get("vod_year") or ""),
            "vod_area": str(area or ""),
            "vod_lang": str(row.get("vod_lang") or ""),
            "vod_remarks": str(row.get("vod_remarks") or ""),
            "vod_actor": str(actor or ""),
            "vod_director": str(director or ""),
            "vod_content": str(row.get("vod_content") or "")[:2000],
        }
        # 线路与剧集：vod_play_from / vod_play_url 均以 $$$ 分线路。
        froms = [x.strip() for x in str(row.get("vod_play_from") or "").split("$$$") if x.strip()]
        groups = [x.strip() for x in str(row.get("vod_play_url") or "").split("$$$") if x.strip()]
        shows, plays = [], []
        for index, group in enumerate(groups):
            flag = froms[index] if index < len(froms) else "线路{}".format(index + 1)
            eps, seen = [], set()
            for ep in group.split("#"):
                parts = ep.split("$", 1)
                if len(parts) != 2:
                    continue
                ep_name, code = parts[0].strip(), parts[1].strip()
                if not code or code in seen:
                    continue
                seen.add(code)
                eps.append("{}${}".format(ep_name or "播放", code))
            if eps:
                shows.append(flag)
                plays.append("#".join(eps))
        result["vod_play_from"] = "$$$".join(shows)
        result["vod_play_url"] = "$$$".join(plays)
        self._detail_lines = dict(zip(shows, plays))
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

    def _play(self, url, ref="", content_type=""):
        headers = {"User-Agent": UA}
        if ref:
            headers["Referer"] = ref
        return {"parse": 0, "jx": 0, "url": url, "header": headers,
                "contentType": content_type}

    def _decode_via_node(self, code, flag):
        """调用随附的 Node 解码器（wasm 签名）拿直链；不可用时返回空串。"""
        here = os.path.dirname(os.path.abspath(__file__))
        script = os.path.join(here, "dduo_decode.mjs")
        if not os.path.exists(script):
            return ""
        try:
            out = subprocess.run(
                ["node", script, code, flag],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=20)
            text = out.stdout.decode("utf-8", errors="replace").strip()
            if _http_url(text):
                return text
        except Exception as error:
            self._note("decode: " + str(error))
        return ""

    def playerContent(self, flag, id, vipFlags):
        self.init("")
        raw = str(id or "").strip()
        if "$" in raw:
            raw = raw.split("$", 1)[1]
        if _is_media(raw):
            return self._play(raw, self.host + "/")
        # code 形如 "PAN1-xxxx"，前缀即线路名（vodFrom）；flag 优先，其次从 code 推断。
        from_name = str(flag or "").strip()
        if not from_name and "-" in raw:
            from_name = raw.split("-", 1)[0]
        # 若传入的 flag 不是有效线路名，用 code 前缀兜底。
        if from_name and not raw.startswith(from_name + "-"):
            if "-" in raw:
                from_name = raw.split("-", 1)[0]
        # 先试 Node 解码器（wasm 动态签名）。
        direct = self._decode_via_node(raw, from_name) if from_name else ""
        if direct:
            ct = "application/vnd.apple.mpegurl" if ".m3u8" in direct else ""
            return self._play(direct, self.host + "/", ct)
        # 兜底：返回站点播放页供 App 嗅探。
        play_id = ""
        try:
            for key, group in getattr(self, "_detail_lines", {}).items():
                if raw in group:
                    play_id = key
                    break
        except Exception:
            pass
        fallback = self._abs("/play/" + (play_id or ""))
        return {"parse": 1, "jx": 0, "url": fallback, "header": {"User-Agent": UA}}

    def isVideoFormat(self, url):
        u = str(url or "").lower()
        return u.endswith((".m3u8", ".mp4", ".flv", ".mkv", ".ts")) or "m3u8" in u

    def isTextFormat(self, url):
        return False

    def manualVideoCheck(self):
        return False

    def localProxy(self, param):
        return [404, "text/plain", "", None]

    def destroy(self):
        return "destroy"
