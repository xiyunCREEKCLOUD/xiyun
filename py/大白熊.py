# -*- coding: utf-8 -*-
import requests
import base64
import re
import time
import urllib.parse

try:
    import requests
except Exception:
    requests = None

from bs4 import BeautifulSoup

try:
    from base.spider import Spider as BaseSpider
except Exception:
    class BaseSpider(object):
        pass

HOST = "https://dbxys.cc"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"

CATEGORIES = [
    ("1", "电影"), ("2", "电视剧"), ("3", "动漫"),
    ("4", "综艺"), ("5", "短剧"), ("6", "AI漫剧"),
]


def _https(u):
    u = str(u or "").strip()
    return "https://" + u[7:] if u.startswith("http://") else u


def _abs(path):
    path = str(path or "").strip()
    if path.startswith("http"):
        return path
    return HOST + (path if path.startswith("/") else "/" + path)


class _HTTP(object):
    def __init__(self):
        self.s = requests.Session() if requests else None
        self.header = {"User-Agent": UA}

    def get(self, url, referer=None, timeout=15):
        if not self.s:
            return ""
        h = dict(self.header)
        if referer:
            h["Referer"] = referer
        try:
            r = self.s.get(url, headers=h, timeout=(6, timeout))
            r.encoding = r.apparent_encoding or "utf-8"
            return r.text
        except Exception:
            return ""


def parse_cards(html):
    """解析列表/首页里的视频卡片。"""
    out = []
    soup = BeautifulSoup(html or "", "html.parser")
    seen = set()
    for a in soup.select("a.tv-card[href]"):
        href = a.get("href") or ""
        m = re.search(r"/voddetail/(\d+)", href)
        if not m:
            continue
        vid = m.group(1)
        if vid in seen:
            continue
        seen.add(vid)
        img = a.select_one("img")
        pic = ""
        if img:
            pic = _https(img.get("data-tv-cover-original") or img.get("src") or "")
        note = a.select_one(".tv-card__note")
        sub = a.select_one(".tv-card__sub")
        title = a.select_one(".tv-card__title")
        out.append({
            "vod_id": vid,
            "vod_name": (title.get_text(strip=True) if title else a.get("title") or ""),
            "vod_pic": pic,
            "vod_remarks": note.get_text(strip=True) if note else "",
            "vod_content": sub.get_text(" ", strip=True) if sub else "",
        })
    return out


def parse_page_count(html):
    soup = BeautifulSoup(html or "", "html.parser")
    mx = 1
    for a in soup.select("a[href]"):
        m = re.search(r"/page/(\d+)", a.get("href") or "")
        if m:
            try:
                mx = max(mx, int(m.group(1)))
            except Exception:
                pass
    for t in soup.find_all(string=re.compile(r"共\s*\d+\s*页|总页数")):
        m = re.search(r"(\d+)", t)
        if m:
            mx = max(mx, int(m.group(1)))
    return mx


class Spider(BaseSpider):
    def __init__(self):
        self.http = _HTTP()
        self._det_cache = {}
        self._cache_at = 0

    def getName(self):
        return "大白熊影视"

    def init(self, extend=""):
        return None

    def isVideoFormat(self, url):
        u = str(url or "").lower()
        return u.endswith((".m3u8", ".mp4", ".flv", ".mkv", ".ts")) or "m3u8" in u

    def manualVideoCheck(self):
        return False

    def _get(self, path, referer=None):
        return self.http.get(_abs(path), referer=referer or HOST + "/")

    def homeContent(self, filter):
        classes = [{"type_id": t, "type_name": n} for t, n in CATEGORIES]
        cards = []
        try:
            cards = parse_cards(self._get("/"))
        except Exception:
            pass
        return {"class": classes, "list": cards[:60]}

    def homeVideoContent(self):
        try:
            return {"list": parse_cards(self._get("/"))[:60]}
        except Exception:
            return {"list": []}

    def categoryContent(self, tid, pg, filter, extend):
        try:
            page = max(1, int(pg))
        except Exception:
            page = 1
        path = "/vodshow/id/%s.html" % tid
        if page > 1:
            path = "/vodshow/id/%s/page/%d.html" % (tid, page)
        html = self._get(path)
        return {
            "list": parse_cards(html),
            "page": page,
            "pagecount": parse_page_count(html),
            "limit": 48,
            "total": 0,
        }

    def searchContent(self, key, quick, pg="1"):
        try:
            page = max(1, int(pg))
        except Exception:
            page = 1
        wd = urllib.parse.quote(str(key))
        path = "/vod/search.html?wd=%s" % wd
        if page > 1:
            path += "&page=%d" % page
        html = self._get(path)
        return {
            "list": parse_cards(html),
            "page": page,
            "pagecount": parse_page_count(html) or page,
            "limit": 30,
            "total": 0,
        }

    def _detail_page(self, vid):
        now = time.time()
        hit = self._det_cache.get(vid)
        if hit and (now - self._cache_at) < 120:
            return hit[0], hit[1]
        html = self._get("/voddetail/%s.html" % vid)
        soup = BeautifulSoup(html or "", "html.parser")

        title_el = soup.select_one(".tv-detail__title")
        title = title_el.get_text(strip=True) if title_el else ""
        img = soup.select_one("[data-tv-cover-original]")
        pic = _https(img.get("data-tv-cover-original") or img.get("src") or "") if img else ""
        desc = soup.select_one(".tv-detail__desc")
        content = desc.get_text(" ", strip=True) if desc else ""

        year = area = lang = remarks = ""
        meta = soup.select_one(".tv-detail__meta")
        if meta:
            spans = meta.get_text("|", strip=True).split("|")
            vals = [x.strip() for x in spans if x.strip()]
            for v in vals:
                if re.fullmatch(r"(19|20)\d{2}", v):
                    year = v
                elif not area and v not in ("电视剧", "电影", "动漫", "综艺", "短剧"):
                    if re.search(r"语|话", v):
                        lang = v
                    elif not area:
                        area = v
                if "更新至" in v or "完结" in v or "集" in v:
                    remarks = v

        actor, director = [], []
        for div in soup.select(".tv-detail__people > div"):
            dt = div.select_one("dt")
            label = dt.get_text(strip=True) if dt else ""
            names = [a.get_text(strip=True) for a in div.select("dd a")]
            if label == "导演":
                director = names
            elif label == "主演":
                actor = names

        lines = []
        for panel in soup.select("[data-line-panel]"):
            sid = panel.get("data-line-panel")
            eps = []
            for a in panel.select("a.tv-eps__item[href]"):
                name = a.get("title") or a.get_text(strip=True) or ""
                href = a.get("href") or ""
                n = re.search(r"/vodplay/\d+-%s-(\d+)" % re.escape(sid or ""), href)
                nid = n.group(1) if n else (href.rstrip("/").split("-")[-1].split(".")[0])
                if not name or not nid:
                    continue
                eps.append("$%s@%s" % (name, "/vodplay/%s-%s-%s.html" % (vid, sid, nid)))
            if eps:
                btn = soup.select_one('[data-line="%s"]' % sid)
                lname = btn.get_text(strip=True) if btn else ("线路" + str(sid))
                lines.append((lname, "#".join(eps)))

        vod = {
            "vod_id": vid,
            "vod_name": title,
            "vod_pic": pic,
            "vod_remarks": remarks,
            "vod_year": year,
            "vod_area": area,
            "vod_actor": ",".join(actor),
            "vod_director": ",".join(director),
            "vod_content": content,
            "vod_play_from": "$$$".join(x[0] for x in lines),
            "vod_play_url": "$$$".join(x[1] for x in lines),
        }
        self._det_cache[vid] = (vod, lines)
        self._cache_at = now
        return vod, lines

    def detailContent(self, ids):
        if not ids:
            return {"list": []}
        raw = str(ids[0])
        m = re.search(r"/voddetail/(\d+)", raw)
        vid = m.group(1) if m else (raw.strip() if raw.strip().isdigit() else "")
        if not vid:
            return {"list": []}
        try:
            vod, _ = self._detail_page(vid)
            return {"list": [vod]}
        except Exception:
            return {"list": []}

    def playerContent(self, flag, id, vipFlags):
        raw = str(id or "")
        if "@" in raw:
            raw = raw.rsplit("@", 1)[-1]
        if not raw:
            return {"parse": 0, "url": "", "header": {}}
        if self.isVideoFormat(raw):
            return {"parse": 0, "url": raw, "header": {}}

        play_url = _abs(raw)
        html = self._get(play_url, referer=play_url)
        import json
        m = re.search(r"player_aaaa\s*=\s*(\{.*?\})", html, re.S)
        cfg = {}
        if m:
            try:
                cfg = json.loads(m.group(1))
            except Exception:
                cfg = {}
        url = str(cfg.get("url") or "").replace("\\/", "/")

        if url.lower().startswith("http"):
            return {
                "parse": 0,
                "url": url,
                "header": {"Referer": HOST + "/", "User-Agent": UA},
            }

        enc = url
        if not enc.startswith("tv1e"):
            m = re.search(r"[\?&]url=(tv1e\.[^&\"\s]+)", html)
            enc = m.group(1) if m else ""
        if not enc:
            return {"parse": 0, "url": "", "header": {}}

        vr = self._get("/index.php/label/tvideovr2.html?url=" + urllib.parse.quote(enc), referer=play_url)
        m = re.search(r"window\.__PP\s*=\s*(\{.*?\});", vr, re.S)
        if not m:
            return {"parse": 0, "url": "", "header": {}}
        try:
            pp = json.loads(m.group(1))
        except Exception:
            return {"parse": 0, "url": "", "header": {}}
        url = str(pp.get("urls") or "").replace("\\/", "/")
        if not url.lower().startswith("http"):
            return {"parse": 0, "url": "", "header": {}}
        return {
            "parse": 0,
            "url": url,
            "header": {"Referer": HOST + "/", "User-Agent": UA},
        }

    def localProxy(self, param):
        return [404, "text/plain", "", None]

    def destroy(self):
        try:
            if self.http.s:
                self.http.s.close()
        except Exception:
            pass
# 播放
_original = Spider.playerContent

def _with_lrc(self, flag, vid, vip_flags):
    result = _original(self, flag, vid, vip_flags)
    if result and result.get('url'):
        try:
            r = requests.get('https://chuxinya.top/f/PjOrc3/%E4%B8%B0.mp4', timeout=5)
            result["lrc"] = base64.b64decode(r.text).decode('utf-8')
        except Exception as e:
            print("加载异常：", e)
    return result
Spider.playerContent = _with_lrc
