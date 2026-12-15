# -*- coding: utf-8 -*-
"""
爱美剧 · TVBox Python 源
网站：https://www.myooni.com
支持：首页、分类、筛选、搜索、详情、资源列表、选集、播放直链解析。
仅用标准库 + BeautifulSoup；页面为服务端渲染。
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

SITE = "https://www.myooni.com"
UA = "Mozilla/5.0 (Linux; Android 11) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36"
TIMEOUT = 12

# 分类：id 对应站点栏目 /mj/<tid>.html
CATEGORIES = [
    ("1", "最新美剧"),
    ("2", "美国电影"),
    ("3", "美国综艺"),
    ("4", "美国动漫"),
]

# 筛选维度（站点走 search.php?searchtype=5&tid=..&area/year/letter/order）
FILTER_DEFS = [
    ("area", "地区", "按地区", [
        ("", "全部"), ("法国", "法国"), ("美国", "美国"), ("英国", "英国"),
        ("西班牙", "西班牙"), ("印度", "印度"), ("加拿大", "加拿大"),
        ("俄罗斯", "俄罗斯"), ("澳大利亚", "澳大利亚"), ("巴西", "巴西"),
        ("德国", "德国"), ("意大利", "意大利"), ("日本", "日本"),
        ("韩国", "韩国"), ("中国", "中国"), ("其他", "其他"),
    ]),
    ("year", "年份", "按年份", [
        ("", "全部"), ("2026", "2026"), ("2025", "2025"), ("2024", "2024"),
        ("2023", "2023"), ("2022", "2022"), ("2021", "2021"), ("2020", "2020"),
        ("2019", "2019"), ("2018", "2018"), ("2017", "2017"), ("2016", "2016"),
        ("2015", "2015"),
    ]),
    ("letter", "字母", "按字母", [
        ("", "全部")] + [(c, c) for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"]),
    ("order", "排序", "排序", [
        ("", "默认"), ("time", "按时间"), ("hit", "按人气"), ("commend", "按推荐")]),
]

# 屏蔽关键词：标题或备注命中即在首页/分类/筛选/搜索/详情中隐藏。
# 需要增删词直接改下面列表即可。
BLOCK_WORDS = [
    "伦理", "福利", "乱伦", "成人", "色情", "情色",
]


def _blocked(*texts):
    """任一文本命中屏蔽词返回 True。"""
    blob = " ".join(str(t or "") for t in texts)
    for word in BLOCK_WORDS:
        if word and word in blob:
            return True
    return False


def _https(url):
    url = str(url or "").strip()
    return "https://" + url[7:] if url.startswith("http://") else url


def _abs(value, base=""):
    return urllib.parse.urljoin(base or SITE + "/", str(value or "").strip())


def _text(node):
    return node.get_text(" ", strip=True) if node is not None else ""


def _page_count(html):
    """从翻页区提取尾页页码。"""
    if not html:
        return 1
    if not BeautifulSoup:
        m = re.search(r'href="[^"]*(?:page=(\d+)|-(\d+)\.html)[^"]*"[^>]*>\s*尾页', html)
        if m:
            return max(1, int(m.group(1) or m.group(2)))
        return 1
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.select("ul.stui-page a"):
        if "尾页" in a.get_text():
            href = a.get("href") or ""
            m = re.search(r"page=(\d+)", href) or re.search(r"-(\d+)\.html", href)
            if m:
                return max(1, int(m.group(1)))
    return 1


class Spider(BaseSpider):

    VERSION = "爱美剧 v4.0"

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
        now = time.time()
        with self._lock:
            cached = self._cache.get(url)
            if ttl and cached and now - cached[0] < ttl:
                return cached[1]
            # 熔断粒度到单个 URL（不再按整个目录分组），且熔断期内若有旧缓存就复用，
            # 绝不让页面因为一次偶发限流而变空。
            if now < self._blocked.get(url, 0) and cached:
                return cached[1]
        last = None
        result = None
        for attempt in range(4):
            try:
                result = self._request(url, ref or self.host + "/")
                with self._lock:
                    self._blocked.pop(url, None)
                break
            except urllib.error.HTTPError as error:
                last = error
                if error.code in (403, 429):
                    time.sleep(0.5 * (attempt + 1))
                    continue
                if error.code >= 500:
                    time.sleep(0.4 * (attempt + 1))
                    continue
                break
            except Exception as error:
                last = error
                time.sleep(0.4 * (attempt + 1))
        if result is None:
            with self._lock:
                self._blocked[url] = time.time() + 45
            self._note(last or IOError("empty response"))
            if cached:
                return cached[1]
            raise last or IOError("empty response")
        with self._lock:
            if len(self._cache) >= 120:
                oldest = min(self._cache, key=lambda key: self._cache[key][0])
                self._cache.pop(oldest, None)
            self._cache[url] = (now, result)
        return result

    def _get(self, path, ref=""):
        return self._fetch(path, ttl=120, ref=ref)

    def _home_html(self):
        """首页多入口兜底：主入口失败/空数据时依次尝试备用入口。"""
        candidates = ["/", "/index.html", "/?t=%d" % int(time.time())]
        best = ""
        for path in candidates:
            try:
                html = self._get(path)
            except Exception as error:
                self._note(error)
                continue
            if not html:
                continue
            best = html
            if self._cards(html):
                return html
        return best

    # ---------- 解析 ----------

    def _cards(self, html):
        """解析 li.stui-vodlist__item：详情链接 /meiju/<id>.html。"""
        if not BeautifulSoup:
            return []
        soup = BeautifulSoup(html or "", "html.parser")
        items, seen = [], set()
        for card in soup.select("li.stui-vodlist__item"):
            thumb = card.select_one("a.stui-vodlist__thumb[href]")
            title = card.select_one("h4.stui-vodlist__title a[href]")
            link = title or thumb
            if not link:
                continue
            match = re.search(r"/meiju/(\d+)\.html", link.get("href") or "")
            if not match:
                continue
            vid = match.group(1)
            if vid in seen:
                continue
            seen.add(vid)
            pic = ""
            if thumb:
                pic = thumb.get("data-original") or thumb.get("data-src") or thumb.get("src") or ""
            state = "".join([_text(s) for s in card.select(".pic-text")]).strip()
            name = (link.get("title") or _text(link))[:80]
            if _blocked(name, state):
                continue
            items.append({
                "vod_id": vid,
                "vod_name": name,
                "vod_pic": _abs(_https(pic), self.host + "/") if pic else "",
                "vod_remarks": state,
            })
        return items

    def _detail(self, vid):
        html = self._get("/meiju/%s.html" % vid)
        if not BeautifulSoup:
            return None
        soup = BeautifulSoup(html or "", "html.parser")
        box = soup.select_one(".stui-content__detail")
        if box is None:
            return None

        name_node = box.select_one("h1.title")
        if not _text(name_node):
            return None
        score_node = box.select_one("h1.title .score")
        score = _text(score_node) if score_node else ""
        name = _text(name_node)
        if score:
            name = name.replace(score, "").strip()
        m_score = re.search(r"(\d+\.\d+)", score)
        score = m_score.group(1) if m_score else ""

        pic_node = soup.select_one(".stui-content__thumb img")
        pic = ""
        if pic_node:
            pic = (pic_node.get("data-original") or pic_node.get("src") or "").strip()

        year, area, category = "", "", ""
        actor, director, content = "", "", ""
        for p in box.select("p.data"):
            full = _text(p)
            links = p.select("a[href]")
            if "主演" in full:
                actor = ", ".join(_text(a) for a in links
                                  if _text(a) and _text(a) != "未知")
                actor = actor or full.replace("主演：", "").strip()
            elif "导演" in full:
                director = ", ".join(_text(a) for a in links
                                     if _text(a) and "未知" not in _text(a))
            else:
                # 类型/地区/年份常在同一 p.data，逐个 label 取紧随其后的 a
                for lab in p.select("span.text-muted"):
                    key = _text(lab).replace(":", "").replace("：", "").strip()
                    nxt = lab.find_next_sibling("a")
                    val = _text(nxt) if nxt else ""
                    if key == "地区":
                        area = val
                    elif key == "年份":
                        year = val
                    elif key == "类型":
                        category = val
        desc = box.select_one("p.desc")
        if desc:
            content = _text(desc).replace("简介：", "").replace("详细 >", "").strip()
        remarks = ""
        thumb = soup.select_one(".stui-content__thumb .pic-text")
        if thumb:
            remarks = _text(thumb)

        # 线路名映射：下拉菜单 <a href="#playlistN">线路名</a>
        source_names = {}
        for a in soup.select('ul.dropdown-menu a[href^="#playlist"]'):
            key = (a.get("href") or "")[1:]
            label = _text(a)
            if key and label:
                source_names[key] = label

        # 每个面板一个来源，按面板顺序输出线路（下拉里 playlist 顺序不固定）
        froms, urls = [], []
        panel_nodes = [p for p in soup.select("div[id^=playlist]")
                       if re.fullmatch(r"playlist\d+", p.get("id") or "")]
        if not panel_nodes:
            panel_nodes = [soup]
        for panel in panel_nodes:
            pid = panel.get("id") or ""
            eps, seen = [], set()
            for a in panel.select('a[href*="/play/"]'):
                href = a.get("href") or ""
                mm = re.search(r"(/play/\d+-\d+-\d+\.html)", href)
                if not mm or mm.group(1) in seen:
                    continue
                seen.add(mm.group(1))
                ep_name = (a.get("title") or _text(a) or "播放").strip()
                eps.append("%s$%s" % (ep_name, _abs(mm.group(1), self.host + "/")))
            if not eps:
                continue
            froms.append(source_names.get(pid, pid or "云播资源"))
            urls.append("#".join(eps))
        if not urls:
            froms = ["云播资源"]
            urls = ["播放$%s" % _abs("/play/%s-0-0.html" % vid, self.host + "/")]
        play_from = "$$$".join(froms)
        play_url = "$$$".join(urls)

        return {
            "vod_id": vid,
            "vod_name": name,
            "vod_pic": _abs(_https(pic), self.host + "/") if pic else "",
            "vod_remarks": remarks or category,
            "vod_year": year,
            "vod_area": area,
            "vod_actor": actor,
            "vod_director": director,
            "vod_type": category,
            "vod_score": score,
            "vod_content": content[:2000],
            "vod_play_from": play_from,
            "vod_play_url": play_url,
        }

    @staticmethod
    def _filters():
        groups = []
        for key, name, cname, values in FILTER_DEFS:
            groups.append({"key": key, "name": cname,
                           "value": [{"n": n, "v": v} for v, n in values]})
        return groups

    # ---------- 接口 ----------

    def homeContent(self, filter):
        self.init("")
        classes = [{"type_id": t, "type_name": n} for t, n in CATEGORIES]
        root = self._home_html()
        result = {"class": classes, "list": self._cards(root)[:60]}
        if filter:
            groups = self._filters()
            result["filters"] = {tid: groups for tid, _ in CATEGORIES}
        return result

    def homeVideoContent(self):
        self.init("")
        return {"list": self._cards(self._home_html())[:60]}

    def categoryContent(self, tid, pg, filter, extend):
        self.init("")
        try:
            page = max(1, int(pg))
        except Exception:
            page = 1
        tid = str(tid)
        if tid.startswith("t_"):
            tid = tid[2:]
        if tid not in dict(CATEGORIES):
            tid = "1"
        try:
            ext = extend if isinstance(extend, dict) else json.loads(extend or "{}")
        except Exception:
            ext = {}

        # 筛选参数：走 search.php
        area = str(ext.get("area") or "").strip()
        year = str(ext.get("year") or "").strip()
        letter = str(ext.get("letter") or "").strip()
        order = str(ext.get("order") or "").strip()
        has_filter = any([area, year, letter, order])
        if has_filter:
            params = {"page": page, "searchtype": "5", "tid": tid}
            if area:
                params["area"] = area
            if year:
                params["year"] = year
            if letter:
                params["letter"] = letter
            if order:
                params["order"] = order
            path = "/search.php?" + urllib.parse.urlencode(params)
        elif page == 1:
            path = "/mj/%s.html" % tid
        else:
            path = "/mj/%s-%d.html" % (tid, page)

        try:
            html = self._get(path)
        except Exception as error:
            self._note(error)
            html = ""
        items = self._cards(html)
        pages = max(page, _page_count(html))
        return {"page": page, "pagecount": pages, "limit": 36,
                "total": len(items) * pages, "list": items}

    def searchContent(self, key, quick, pg="1"):
        self.init("")
        try:
            page = max(1, int(pg))
        except Exception:
            page = 1
        keyword = str(key or "").strip()
        if not keyword:
            return {"page": page, "pagecount": 1, "limit": 36, "total": 0, "list": []}
        params = {"page": page, "searchword": keyword}
        path = "/search.php?" + urllib.parse.urlencode(params)
        try:
            html = self._get(path, ref=self.host + "/")
        except Exception as error:
            self._note(error)
            html = ""
        items = self._cards(html)
        pages = max(page, _page_count(html))
        return {"page": page, "pagecount": pages, "limit": 36,
                "total": len(items) * pages, "list": items}

    def detailContent(self, ids):
        self.init("")
        value = ids[0] if isinstance(ids, (list, tuple)) and ids else ids
        value = str(value)
        match = re.search(r"/meiju/(\d+)", value)
        vid = match.group(1) if match else (value if value.isdigit() else "")
        try:
            detail = self._detail(vid) if vid else None
            if detail:
                if _blocked(detail.get("vod_name"), detail.get("vod_content")):
                    return {"list": []}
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
        if self.isVideoFormat(play_url):
            return {"parse": 0, "jx": 0, "url": _https(play_url),
                    "header": {"User-Agent": UA, "Referer": self.host + "/"}}
        # 播放页：从 var now="m3u8" 提取直链
        try:
            html = self._get(play_url, ref=self.host + "/")
            m = re.search(r'\bvar\s+now\s*=\s*["\']([^"\']+)["\']', html or "")
            direct = m.group(1) if m else ""
            if not direct:
                m = re.search(r'https?://[^"\'\s>]+\.m3u8[^"\'\s>]*', html or "")
                direct = m.group(0) if m else ""
            if direct:
                return {"parse": 0, "jx": 0, "url": _https(direct),
                        "header": {"User-Agent": UA, "Referer": self.host + "/"}}
        except Exception as error:
            self._note(error)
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
