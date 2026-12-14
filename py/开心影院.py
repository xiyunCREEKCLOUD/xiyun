# -*- coding: utf-8 -*-
"""
开心影院 TVBox Python 采集源 —— 标准 TVBox Python 插件接口
站点: https://www.kxyy1.cc  (备用 https://www.kxyy.app)

接口名严格遵循 TVBox Python 插件规范:
  getName / init / homeContent / homeVideoContent / categoryContent /
  detailContent / searchContent / playerContent / localProxy /
  isVideoFormat / manualVideoCheck

已逆向要点:
  1. 列表/搜索页有滑动验证 (403 -> huadong js): 从拦截页的 huadong_*.js
     取动态 key/value, value 每字符 charCode+1 拼接取 MD5, 请求
     /a20be899_..._yanzheng_huadong.php 后 session 放行。
  2. 搜索页另有图形验证码, 插件无法 OCR, 故 search 采用
     「分类页本地过滤」实现。
  3. 播放页 /vodplay/{id}-{sid}-{nid}.html 内嵌 player_data JSON,
     encrypt=0 时 url 即真实 m3u8 直链。
"""
import re
import json
import hashlib
import urllib.parse

try:
    import requests
except ImportError:
    requests = None

try:
    from base.spider import Spider as BaseSpider
except Exception:
    class BaseSpider(object):
        pass

SITE = "https://www.kxyy1.cc"
SITE_BACKUP = "https://www.kxyy.app"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

# 分类: type_id 与 vodshow tid 对应
CATEGORIES = [
    {"type_id": "1", "type_name": "电影"},
    {"type_id": "2", "type_name": "电视剧"},
    {"type_id": "3", "type_name": "综艺"},
    {"type_id": "4", "type_name": "动漫"},
    {"type_id": "duanju", "type_name": "短剧"},
]

# 首页推荐板块 (标题, vodshow 路径)
HOME_SECTIONS = [
    ("最新电影", "/vodshow/1-----------.html"),
    ("最新剧集", "/vodshow/2-----------.html"),
    ("动漫", "/vodshow/4-----------.html"),
    ("王牌综艺", "/vodshow/3-----------.html"),
]


def _join_url(base, path):
    return base + path if path.startswith("/") else base + "/" + path


class Spider(BaseSpider):
    def __init__(self):
        self.session = requests.Session() if requests else None
        if self.session:
            self.session.headers.update({"User-Agent": UA})
        self._verified = False
        self._probed = False
        self.base = SITE

    # ---------- 标准元信息 ----------
    def getName(self):
        return "开心影院"

    def init(self, extend=""):
        if extend and str(extend).startswith("http"):
            self.base = str(extend).rstrip("/")
        return None

    def isVideoFormat(self, url):
        u = str(url or "").lower()
        return ".m3u8" in u or u.endswith((".mp4", ".flv", ".mkv", ".ts"))

    def manualVideoCheck(self):
        return False

    # ---------- 网络层 ----------
    def _probe(self):
        if self._probed or not self.session:
            return
        self._probed = True
        for b in (SITE, SITE_BACKUP):
            try:
                r = self.session.get(b, timeout=8)
                if r.status_code == 200 and ("开心影院" in r.text or "voddetail" in r.text):
                    self.base = b
                    return
            except Exception:
                continue

    def _bypass_slide(self, html):
        if not self.session or not html:
            return False
        m = re.search(r'src="(/huadong_[^"]+\.js\?id=\d+)"', html)
        if not m:
            return False
        try:
            js = self.session.get(_join_url(self.base, m.group(1)), timeout=12).text
            key = re.search(r'key="([0-9a-f]+)"', js)
            val = re.search(r'value="([0-9a-f]+)"', js)
            if not (key and val):
                return False
            md5 = hashlib.md5(
                "".join(str(ord(c) + 1) for c in val.group(1)).encode("utf-8")
            ).hexdigest()
            vurl = (_join_url(self.base, "/a20be899_96a6_40b2_88ba_32f1f75f1552"
                              "_yanzheng_huadong.php")
                    + "?type=ad82060c2e67cc7e2cc47552a4fc1242"
                    + "&key=" + key.group(1) + "&value=" + md5)
            self.session.get(vurl, headers={"X-Requested-With": "XMLHttpRequest"},
                             timeout=12)
            self._verified = True
            return True
        except Exception:
            return False

    def fetch(self, path, retry=True):
        if not self.session:
            try:
                self.session = requests.Session()
                self.session.headers.update({"User-Agent": UA})
            except Exception:
                return ""
        url = _join_url(self.base, path)
        try:
            r = self.session.get(url, timeout=15)
            if r.status_code == 403 and "滑动验证" in r.text and retry:
                if self._bypass_slide(r.text):
                    r = self.session.get(url, timeout=15)
            return r.text if r.status_code == 200 else ""
        except Exception:
            if self.base != SITE_BACKUP:
                self.base = SITE_BACKUP
                if retry:
                    return self.fetch(path, retry=False)
            return ""

    # ---------- 解析工具 ----------
    @staticmethod
    def _clean(s):
        if not s:
            return ""
        s = re.sub(r"<[^>]+>", "", s)
        s = s.replace("&amp;", "&").replace("&nbsp;", " ").replace("&quot;", '"')
        return s.strip()

    @staticmethod
    def _cards(html):
        pat = (r'<a[^>]*href="(/voddetail/\d+\.html)"[^>]*class="[^"]*cover2[^"]*">'
               r'<img src="([^"]+)"[^>]*>(?:<span class="badge[^"]*">([^<]*)</span>)?</a>'
               r'\s*<div class="card-body p-2">\s*'
               r'<h3 class="mb-0 card-title text-truncate">([^<]+)</h3>\s*'
               r'<p class="mb-0 text-muted">([^<]*)</p>')
        out = []
        for m in re.findall(pat, html):
            vid = re.search(r"(\d+)", m[0]).group(1)
            out.append({
                "id": vid,
                "pic": m[1].strip(),
                "remarks": Spider._clean(m[2]).strip() if m[2] else "",
                "name": Spider._clean(m[3]).strip(),
                "date": m[4].strip(),
            })
        return out

    @staticmethod
    def _home_cards(html):
        pat = (r'<a title="([^"]*)" href="(/voddetail/\d+\.html)" class="d-block cover">'
               r'<img[^>]*data-src="([^"]*)"[^>]*>'
               r'(?:<span class="badge[^"]*">([^<]*)</span>)?</a>'
               r'\s*<div class="card-body">\s*<h3[^>]*>([^<]+)</h3>\s*'
               r'<p class="text-muted">([^<]*)</p>')
        out = []
        for m in re.findall(pat, html):
            vid = re.search(r"(\d+)", m[1]).group(1)
            out.append({
                "id": vid,
                "name": Spider._clean(m[0] or m[4]).strip(),
                "pic": m[2].strip(),
                "remarks": Spider._clean(m[5]).strip() if m[5] else "",
                "date": m[3].strip(),
            })
        return out

    @staticmethod
    def _vod(c):
        return {
            "vod_id": c["id"],
            "vod_name": c["name"],
            "vod_pic": c["pic"],
            "vod_remarks": c.get("remarks", ""),
            "vod_year": (c.get("date", "") or "")[:4],
        }

    @staticmethod
    def _page_count(html):
        nums = re.findall(r'page-link"[^>]*href="[^"]*?(\d+)---\.html"', html)
        nums += re.findall(r'href="/vodshow/[^"]*?(\d+)---\.html"', html)
        return max([int(n) for n in nums if n.isdigit()] + [1])

    @staticmethod
    def _make_vodshow_path(tid, page, area="", year="", cls="", lang="", letter=""):
        segs = [str(tid), area, year, cls, lang, letter, "", "", str(page), "", "", ""]
        return "/vodshow/" + "-".join(segs[:12]) + ".html"

    # ---------- 标准 TVBox 接口 ----------
    def homeContent(self, filter):
        """返回导航分类(class) + 首页推荐(list) —— 导航分类就靠这里的 class 字段"""
        self._probe()
        html = self.fetch("/")
        result = {"class": [dict(c) for c in CATEGORIES], "list": []}
        seen = set()
        for title, path in HOME_SECTIONS:
            for c in self._cards(self.fetch(path)):
                if c["id"] not in seen:
                    seen.add(c["id"])
                    result["list"].append(self._vod(c))
        for c in self._home_cards(html):
            if c["id"] not in seen:
                seen.add(c["id"])
                result["list"].append(self._vod(c))
        return result

    def homeVideoContent(self):
        return {"list": [self._vod(c) for c in
                         self._cards(self.fetch("/vodshow/1-----------.html"))]}

    def categoryContent(self, tid, pg, filter, extend):
        area = year = cls = ""
        cfg = filter if isinstance(filter, dict) else {}
        if not cfg and filter:
            try:
                cfg = json.loads(filter)
            except Exception:
                cfg = {}
        if not cfg and extend:
            try:
                cfg = extend if isinstance(extend, dict) else json.loads(extend)
            except Exception:
                cfg = {}
        area = cfg.get("area", "") or ""
        year = cfg.get("year", "") or ""
        cls = cfg.get("class", "") or ""
        try:
            page = max(1, int(pg))
        except Exception:
            page = 1
        html = self.fetch(self._make_vodshow_path(tid, page, area, year, cls))
        return {
            "list": [self._vod(c) for c in self._cards(html)],
            "page": page,
            "pagecount": self._page_count(html),
            "limit": 24,
            "total": 0,
        }

    def detailContent(self, ids):
        raw = ids[0] if isinstance(ids, (list, tuple)) and ids else ids
        m = re.search(r"(\d+)", str(raw))
        if not m:
            return {"list": []}
        vid = m.group(1)
        html = self.fetch("/voddetail/%s.html" % vid)
        if not html:
            return {"list": []}

        name = ""
        mm = re.search(r"<h1[^>]*>([^<]+)</h1>", html)
        if mm:
            name = self._clean(mm.group(1)).strip()
        if not name:
            mm = re.search(r'<meta property="og:title" content="([^"]+)"', html)
            if mm:
                name = self._clean(mm.group(1)).split("《")[-1].split("》")[0]

        pic = ""
        mm = re.search(r'property="og:image" content="([^"]+)"', html)
        if mm:
            pic = mm.group(1)
        if not pic:
            mm = re.search(r'cover-lg-max-25">\s*<img[^>]*src="([^"]+)"', html)
            if mm:
                pic = mm.group(1)

        content = ""
        mm = re.search(r'id="synopsis".*?<div class="card-body"><p>(.*?)</p>', html, re.S)
        if mm:
            content = self._clean(mm.group(1))
        actor = director = ""
        mm = re.search(r"<strong>主演：</strong>(.*?)</p>", html, re.S)
        if mm:
            actor = ",".join(re.findall(r'>([^<]+)</a>', mm.group(1)))
        mm = re.search(r"<strong>导演：</strong>(.*?)</p>", html, re.S)
        if mm:
            director = ",".join(re.findall(r'>([^<]+)</a>', mm.group(1)))
        year = ""
        mm = re.search(r"(20\d{2})", html)
        if mm:
            year = mm.group(1)
        remarks = ""
        mm = re.search(r'badge bg-green-lt">豆瓣评分：([^<]+)</span>', html)
        if mm:
            remarks = "评分" + self._clean(mm.group(1))

        # 线路 tab: href="#tabs-home-{sid}" ... {源名} <span class="badge">{集数}</span>
        tabs = re.findall(r'href="#tabs-home-(\d+)"[^>]*>(.*?)</a>', html, re.S)
        cleaned = []
        for sid, inner in tabs:
            txt = self._clean(inner).replace("\u00a0", " ").strip()
            cnt = re.search(r"(\d+)", txt)
            src = re.sub(r"\d+\s*$", "", txt).strip() or ("线路" + sid)
            cleaned.append((sid, src, cnt.group(1) if cnt else "0"))
        tabs = cleaned
        if not tabs:
            sids = sorted(set(re.findall(r'/vodplay/%s-(\d+)-\d+\.html' % vid, html)),
                          key=int)
            tabs = [(s, "线路" + s, "0") for s in sids]
        play_from, play_url = [], []
        for sid, src, cnt in tabs:
            eps = re.findall(r'/vodplay/%s-%s-(\d+)\.html' % (vid, sid), html)
            if not eps:
                continue
            eps = sorted(set(eps), key=int)
            play_from.append(src)
            play_url.append("#".join(
                "第%02d集$%s/vodplay/%s-%s-%s.html" % (int(e), self.base, vid, sid, e)
                for e in eps))
        vod = {
            "vod_id": vid,
            "vod_name": name,
            "vod_pic": pic,
            "vod_content": content,
            "vod_actor": actor,
            "vod_director": director,
            "vod_year": year,
            "vod_remarks": remarks,
            "vod_play_from": "$$$".join(play_from),
            "vod_play_url": "$$$".join(play_url),
        }
        return {"list": [vod]}

    def searchContent(self, key, quick, pg="1"):
        """站内搜索有图形验证码, 改为遍历各分类页前 10 页本地过滤"""
        key = str(key or "").strip()
        if not key:
            return {"list": [], "pagecount": 1, "page": 1, "limit": 24, "total": 0}
        results, seen = [], set()
        for tid in ("1", "2", "3", "4"):
            for p in range(1, 11):
                for c in self._cards(self.fetch(self._make_vodshow_path(tid, p))):
                    if c["id"] not in seen and key.lower() in c["name"].lower():
                        seen.add(c["id"])
                        results.append(self._vod(c))
            if len(results) >= 80:
                break
        return {
            "list": results, "pagecount": 1, "page": 1,
            "limit": len(results), "total": len(results),
        }

    def _resolve_play(self, id):
        url = str(id or "")
        if url.startswith("http") and "/vodplay/" not in url:
            return url
        m = re.search(r"(/vodplay/\d+-\d+-\d+\.html)", url)
        if not m:
            return ""
        html = self.fetch(m.group(1))
        pm = re.search(r"var player_data=(\{.*?\})</script>", html, re.S)
        if not pm:
            return ""
        try:
            data = json.loads(pm.group(1))
        except Exception:
            return ""
        enc = str(data.get("encrypt", "0"))
        u = str(data.get("url", ""))
        if enc == "1":
            u = urllib.parse.unquote(u)
        elif enc == "2":
            try:
                import base64
                u = urllib.parse.unquote(base64.b64decode(u).decode("utf-8", "ignore"))
            except Exception:
                pass
        if u.startswith("http"):
            return u
        nxt = str(data.get("url_next", ""))
        return nxt if nxt.startswith("http") else ""

    def playerContent(self, flag, id, vipFlags):
        url = self._resolve_play(id)
        if url and url.startswith("http"):
            return {"parse": 0, "url": url,
                    "header": {"Referer": self.base + "/", "User-Agent": UA}}
        return {"parse": 0, "url": "", "header": {}}

    def localProxy(self, param):
        return None

    # ---------- 兼容旧测试用简写别名 ----------
    def home(self, major="0"):
        return self.homeContent(major)

    def homeVideo(self, page="1"):
        return self.homeVideoContent()

    def category(self, tid, page, filter, ext):
        return self.categoryContent(tid, page, filter, ext)

    def detail(self, id):
        d = self.detailContent([id])
        return {"vod": (d.get("list") or [{}])[0], "list": []}

    def search(self, key, page="1"):
        return self.searchContent(key, "", page)

    def play(self, flag, id, flags, skip):
        return self.playerContent(flag, id, flags)["url"]


if __name__ == "__main__":
    sp = Spider()
    sp.init()
    print("getName:", sp.getName())
    h = sp.homeContent("")
    print("== HOME ==  class:", len(h["class"]), [c["type_name"] for c in h["class"]],
          "list:", len(h["list"]))
    c = sp.categoryContent("1", "1", "", "")
    print("== CATEGORY ==  list:", len(c["list"]), "pagecount:", c["pagecount"])
    if c["list"]:
        vid = c["list"][0]["vod_id"]
        d = sp.detailContent([vid])["list"][0]
        print("== DETAIL", vid, "==", d["vod_name"], "|", d["vod_play_from"])
        first = d["vod_play_url"].split("$$$")[0].split("#")[0].split("$")[-1]
        p = sp.playerContent("XG", first, "")
        print("== PLAY ==  parse:", p["parse"], "url:", p["url"][:90])
    s = sp.searchContent("凡人", "", "1")
    print("== SEARCH ==  results:", len(s["list"]), s["list"][:2])
