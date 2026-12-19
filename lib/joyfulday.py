# -*- coding: utf-8 -*-
"""
一键写PY 定制源：JOYFULDAY影视（web.joyfulday.me）
================================================
模式：纯网页直抓（不走苹果CMS JSON 接口）
- 分类/列表/搜索：解析站内 HTML 卡片
- 详情：详情页取信息；选集来自播放页（详情页选集是JS渲染的，HTML里为空）
- 播放：播放页 player_ 配置（encrypt=1 即 URL 百分号编码）→ unescape 解出地址
        html 线路的地址是中间页，再抓一次取出 var url = "...m3u8" 直链
生成时间：2026-12-17
"""

import json
import re
import ssl
import urllib.parse
import urllib.request

try:
    from base.spider import Spider as _BaseSpider
except Exception:
    _BaseSpider = object

BASES = ["https://web.joyfulday.me"]
SITE_NAME = "JOYFULDAY影视"
UA = ("Mozilla/5.0 (Linux; Android 11) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36")
UA_PC = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
         "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
TIMEOUT = 10

_ctx = ssl.create_default_context()
_ctx.check_hostname = False
_ctx.verify_mode = ssl.CERT_NONE


def _fetch(url, ref=None, ua=None, retry=1):
    last_err = None
    for _ in range(retry + 1):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": ua or UA,
                "Referer": ref or (BASES[0] + "/"),
                "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9",
            })
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({}),
                urllib.request.HTTPSHandler(context=_ctx))
            with opener.open(req, timeout=TIMEOUT) as r:
                raw = r.read()
                if (r.headers.get("Content-Encoding") or "") == "gzip":
                    import gzip as _gz
                    try:
                        raw = _gz.decompress(raw)
                    except Exception:
                        pass
                return raw.decode("utf-8", errors="ignore")
        except Exception as e:
            last_err = e
    raise last_err if last_err else IOError("fetch failed")


def _abs(u):
    u = (u or "").strip()
    if not u:
        return ""
    if u.startswith("//"):
        return "https:" + u
    if u.startswith("http"):
        return u
    if not u.startswith("/"):
        u = "/" + u
    return BASES[0] + u


def _txt(raw):
    t = re.sub(r"<script[\s\S]*?</script>", "", raw or "", flags=re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    t = t.replace("&nbsp;", " ").replace("&amp;", "&")
    return re.sub(r"\s+", " ", t).strip()


def _first(html, pats, group=1, flags=re.S | re.I):
    for p in pats:
        m = re.search(p, html or "", flags)
        if m:
            v = m.group(group).strip()
            if v:
                return v
    return ""


CARD_RE = re.compile(
    r'<a class="poster" data-vod="(\d+)" href="([^"]+)">([\s\S]*?)</a>', re.I)


def _cards(html):
    """解析列表/首页/搜索页里的 .poster 卡片"""
    items, seen = [], set()
    for vid, href, block in CARD_RE.findall(html or ""):
        if vid in seen:
            continue
        seen.add(vid)
        name = _txt(_first(block, [r"<h3>([^<]{1,60})</h3>"]))
        pic = _first(block, [r'<img[^>]+src="([^"]+)"'])
        pic = _abs(pic)
        remark = _txt(_first(block, [r"<div><span>([^<]{1,30})</span>",
                                     r'<span class="tag">([^<]{1,15})</span>']))
        items.append({"id": vid, "name": name, "pic": pic,
                      "remark": remark, "url": _abs(href)})
    return items


def _cats():
    """从首页导航取分类：/index.php/vod/show/id/N.html"""
    try:
        html = _fetch(BASES[0] + "/")
    except Exception:
        return []
    cats, seen = [], set()
    for tid, block in re.findall(
            r'<a href="/index\.php/vod/show/id/(\d+)\.html"[^>]*>([\s\S]{1,500}?)</a>',
            html, re.I):
        name = _txt(block)
        if tid not in seen and name and len(name) <= 12:
            seen.add(tid)
            cats.append((tid, name))
    return cats


def _page_url(tid, pg):
    """分类分页：第1页 /index.php/vod/show/id/{tid}.html，第N页 .../id/{tid}-{N}.html"""
    if int(pg) <= 1:
        return _abs("/index.php/vod/show/id/{}.html".format(tid))
    return _abs("/index.php/vod/show/id/{}-{}.html".format(tid, pg))


PLAYER_RE = re.compile(
    r"player_[a-zA-Z]*\s*=\s*(\{[\s\S]*?\})\s*;?\s*</script>")


def _play_cfg(vid, sid=1, nid=1):
    """抓播放页并取出 player_ 配置（含加密的 url）"""
    url = _abs("/index.php/vod/play/id/{}/sid/{}/nid/{}.html".format(vid, sid, nid))
    try:
        html = _fetch(url)
    except Exception:
        return None, ""
    m = PLAYER_RE.search(html)
    if not m:
        return None, html
    try:
        cfg = json.loads(m.group(1))
    except Exception:
        return None, html
    return cfg, html


def _resolve_play(raw):
    """player_ 里的 url（encrypt=1 是百分号编码）→ 真实播放地址
    - dplayer 线路：解出来就是 m3u8 直链
    - html 线路：解出来是 jx.joyfulday.me/index.php/play/N.html 中间页，
      再抓一次，页面里有 var url = "https://.../index.m3u8"
    """
    if not raw:
        return ""
    url = urllib.parse.unquote(str(raw))
    if re.search(r"\.(?:m3u8|mp4)(?:\?|$)", url, re.I):
        return url
    try:
        html = _fetch(url, ref=BASES[0] + "/")
    except Exception:
        return ""
    m = re.search(r'var\s+url\s*=\s*"([^"]+\.(?:m3u8|mp4)[^"]*)"', html, re.I)
    if m:
        return m.group(1).replace("\\/", "/")
    m = re.search(r'(https?:[^"\'\s<>]+\.(?:m3u8|mp4)[^"\'\s<>]*)', html, re.I)
    return m.group(1).replace("\\/", "/") if m else ""


EP_GROUP_RE = re.compile(
    r'<details[^>]*>\s*<summary>([^<]{1,20})</summary>'
    r'<div class="episodes">([\s\S]*?)</div>\s*</details>', re.I)
EP_LINK_RE = re.compile(
    r'<a[^>]+href="([^"]*/play/id/\d+/sid/\d+/nid/\d+\.html)"[^>]*>([^<]{0,20})</a>',
    re.I)


def _episodes(vid):
    """选集列表只在播放页 HTML 里（详情页是 JS 渲染的空壳）"""
    cfg, html = _play_cfg(vid, 1, 1)
    shows, urls = [], []
    for name, block in EP_GROUP_RE.findall(html or ""):
        eps = []
        for href, label in EP_LINK_RE.findall(block):
            eps.append([label.strip() or "播放", _abs(href)])
        if eps:
            shows.append(name.strip())
            urls.append(eps)
    return shows, urls


def _detail(vid):
    """详情页取标题/封面/简介；选集从播放页补"""
    url = _abs("/index.php/vod/detail/id/{}.html".format(vid))
    try:
        html = _fetch(url)
    except Exception:
        return None
    name = _txt(_first(html, [r'<div class="hero-copy">[\s\S]{0,300}?<h1>([^<]+)</h1>',
                              r"<h1>([^<]+)</h1>"]))
    pic = _first(html, [r'class="portrait-art"[^>]+src="([^"]+)"',
                        r'<div class="detail-hero"[^>]*>[\s\S]{0,200}?<img[^>]+src="([^"]+)"'])
    pic = _abs(pic)
    info = _txt(_first(html, [r"<h1>[^<]*</h1>\s*<p>([^<]{1,120})</p>"]))
    year = area = ""
    parts = [x.strip() for x in info.split("·")] if info else []
    if len(parts) >= 2:
        year, area = parts[0], parts[1]
    content = _txt(_first(html, [r'<section class="panel">\s*<h2>[^<]*</h2>\s*<p>[\s\S]{0,120}?</p>\s*<p>([\s\S]{5,800}?)</p>',
                                 r'<section class="panel">[\s\S]{0,300}?<p>([\s\S]{5,800}?)</p>']))
    shows, urls = _episodes(vid)
    if not shows:
        shows, urls = ["在线播放"], []
    return {"id": vid, "name": name or vid, "pic": pic, "typename": "",
            "year": year, "area": area, "remarks": "", "actor": "", "director": "",
            "content": content[:600], "shows": shows, "urls": urls}


# ==================================================================
# 主 Spider
# ==================================================================
class Spider(_BaseSpider):

    VERSION = "JOYFULDAY 网页直抓版 v1.0"

    def __init__(self):
        if _BaseSpider is not object:
            try:
                _BaseSpider.__init__(self)
            except Exception:
                pass
        self._cats_cache = None
        self._home_cache = ""
        self._play_ref = {}   # 剧集播放页URL -> (vid, sid, nid)，供 playerContent 解直链

    def getName(self):
        return SITE_NAME + "┃[py]"

    def init(self, extend=""):
        return

    def _home_html(self):
        if not self._home_cache:
            try:
                self._home_cache = _fetch(BASES[0] + "/")
            except Exception:
                self._home_cache = ""
        return self._home_cache

    def homeContent(self, filter):
        cats = self._cats_cache
        if cats is None:
            cats = _cats()
            self._cats_cache = cats
        lst = _cards(self._home_html())[:60]
        out = {"class": [{"type_id": t, "type_name": n} for t, n in cats],
               "list": [self._vod(x) for x in lst]}
        return out

    def homeVideoContent(self):
        return {"list": [self._vod(x) for x in _cards(self._home_html())[:60]]}

    def categoryContent(self, tid, pg, filter, ext):
        try:
            page = max(1, int(pg))
        except Exception:
            page = 1
        try:
            html = _fetch(_page_url(tid, page))
        except Exception:
            return {"page": page, "pagecount": 1, "limit": 60,
                    "total": 0, "list": []}
        items = _cards(html)
        pc = page + 1 if items else page
        return {"page": page, "pagecount": max(1, pc), "limit": 60,
                "total": max(1, pc) * 60, "list": [self._vod(x) for x in items]}

    def detailContent(self, array):
        vid = str(array[0]) if isinstance(array, (list, tuple)) else str(array)
        v = _detail(vid)
        if not v:
            return {"list": []}
        # 记录每个剧集播放页对应的 (vid,sid,nid)，播放时按 nid 解直链
        for g in v["urls"]:
            for e in g:
                m = re.search(r"/play/id/(\d+)/sid/(\d+)/nid/(\d+)\.html", e[1])
                if m:
                    self._play_ref[e[1]] = (m.group(1), m.group(2), m.group(3))
        return {"list": [{
            "vod_id": v["id"], "vod_name": v["name"], "vod_pic": v["pic"],
            "type_name": v.get("typename", ""), "vod_year": v.get("year", ""),
            "vod_area": v.get("area", ""), "vod_remarks": v.get("remarks", ""),
            "vod_actor": v.get("actor", ""), "vod_director": v.get("director", ""),
            "vod_content": v.get("content", ""),
            "vod_play_from": "$$$".join(v["shows"]),
            "vod_play_url": "$$$".join(
                "#".join("{}${}".format(e[0], e[1]) for e in g) for g in v["urls"]),
        }]}

    def searchContent(self, key, quick, pg="1"):
        try:
            page = max(1, int(pg))
        except Exception:
            page = 1
        kw = urllib.parse.quote(str(key))
        url = _abs("/index.php/vod/search.html?wd=" + kw)
        if page > 1:
            url += "&page=" + str(page)
        try:
            html = _fetch(url)
        except Exception:
            return {"list": [], "page": page}
        return {"list": [self._vod(x) for x in _cards(html)], "page": page}

    def playerContent(self, flag, id, vipFlags):
        raw = str(id).strip()
        # 直链直接返回
        if re.search(r"\.(?:m3u8|mp4|flv)(?:\?|$)", raw, re.I):
            return self._play(raw)
        # 站内播放页：取 player_ 配置里的加密 url → unescape → 必要时再抓中间页
        m = re.search(r"/play/id/(\d+)/sid/(\d+)/nid/(\d+)\.html", raw)
        cfg = None
        if m:
            cfg, _ = _play_cfg(m.group(1), int(m.group(2)), int(m.group(3)))
        if cfg is None:
            cfg, _ = _play_cfg(raw, 1, 1) if raw.isdigit() else (None, "")
        if cfg:
            url = _resolve_play(cfg.get("url", ""))
            if url:
                return self._play(url)
        # 兜底：把播放页交给播放器自己的解析
        return {"parse": 1, "url": raw}

    def _play(self, url):
        low = url.lower().split("?")[0]
        ct = ""
        if ".m3u8" in low:
            ct = "application/vnd.apple.mpegurl"
        elif ".mp4" in low:
            ct = "video/mp4"
        return {"parse": 0, "url": url, "header": {"User-Agent": UA},
                "contentType": ct}

    def _vod(self, x):
        return {"vod_id": str(x["id"]), "vod_name": x["name"],
                "vod_pic": x.get("pic", ""), "vod_remarks": x.get("remark", "")}

    def isVideoFormat(self, url):
        return False

    def isTextFormat(self, url):
        return False

    def manualVideoCheck(self):
        return False

    def destroy(self):
        return "destroy"
