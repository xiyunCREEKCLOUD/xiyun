# -*- coding: utf-8 -*-
"""
开心影院 TVBox Python 采集源
站点: https://www.kxyy1.cc  (备用 https://www.kxyy.app)

已逆向要点:
  1. 列表页/搜索页有「滑动验证」(403 -> huadong js)。绕过流程:
     403 页面里的 huadong_*.js 内含动态 key/value，
     value 每个字符 charCode+1 拼接后取 MD5，请求
     /a20be899_..._yanzheng_huadong.php 后 session 放行。
  2. 搜索页额外有图形验证码，插件无法 OCR，故 search 采用
     「分类页本地过滤」实现(遍历几个大类前几页，按关键词匹配)。
  3. 播放页 /vodplay/{id}-{sid}-{nid}.html 内嵌 player_data JSON，
     encrypt=0 时 url 即真实 m3u8/直链；NBY-/covip_ 等为需解析的资源 ID，
     本源优先返回 http(s) 直链。
接口遵循 TVBox Python 插件规范 (Spider 类)。
"""
import re
import json
import hashlib
import urllib.parse

try:
    import requests
except ImportError:
    requests = None

SITE = "https://www.kxyy1.cc"
SITE_BACKUP = "https://www.kxyy.app"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

# 分类: id -> 名称 (与 vodshow tid 对应)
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


class Spider(object):
    def __init__(self):
        self.session = None
        self._verified = False
        self.base = SITE

    # ---------- 基础设施 ----------
    def init(self, extend=""):
        try:
            self.session = requests.Session()
            self.session.headers.update({"User-Agent": UA})
        except Exception:
            self.session = None
        if extend and extend.startswith("http"):
            self.base = extend.rstrip("/")
        return self

    def _probe(self):
        """探测主/备域名可用性"""
        if not self.session:
            return
        for b in (SITE, SITE_BACKUP):
            try:
                r = self.session.get(b, timeout=8)
                if r.status_code == 200 and "开心影院" in r.text:
                    self.base = b
                    return
            except Exception:
                continue

    def _bypass_slide(self, html):
        """从拦截页提取并绕过滑动验证, 返回是否成功"""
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
        """带滑动验证绕过的 GET"""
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
            # 切备用域名重试一次
            if self.base != SITE_BACKUP:
                self.base = SITE_BACKUP
                if retry:
                    return self.fetch(path, retry=False)
            return ""

    # ---------- 解析工具 ----------
    @staticmethod
    def _cards(html):
        """解析列表卡片, 返回 [{id,pic,remarks,name,date}]"""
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
        """解析首页卡片 (用 data-src / lozad)"""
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
    def _clean(s):
        if not s:
            return ""
        s = re.sub(r"<[^>]+>", "", s)
        s = s.replace("&amp;", "&").replace("&nbsp;", " ").replace("&quot;", '"')
        return s.strip()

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
        segs = segs[:12]
        return "/vodshow/" + "-".join(segs) + ".html"

    # ---------- TVBox 接口 ----------
    def home(self, major):
        self.init()
        self._probe()
        html = self.fetch("/")
        result = {"class": [dict(c) for c in CATEGORIES], "list": []}
        seen = set()
        for title, path in HOME_SECTIONS:
            h = self.fetch(path)
            for c in self._cards(h):
                if c["id"] not in seen:
                    seen.add(c["id"])
                    result["list"].append(self._vod(c))
        # 首页本体卡片也纳入
        for c in self._home_cards(html):
            if c["id"] not in seen:
                seen.add(c["id"])
                result["list"].append(self._vod(c))
        return result

    def homeVideo(self, page):
        self.init()
        h = self.fetch("/vodshow/1-----------.html")
        return {"list": [self._vod(c) for c in self._cards(h)]}

    def category(self, tid, page, filter, ext):
        self.init()
        area = year = cls = ""
        if filter:
            try:
                f = json.loads(filter) if isinstance(filter, str) else filter
                area = f.get("area", "") or ""
                year = f.get("year", "") or ""
                cls = f.get("class", "") or ""
            except Exception:
                pass
        path = self._make_vodshow_path(tid, page, area, year, cls)
        html = self.fetch(path)
        return {
            "list": [self._vod(c) for c in self._cards(html)],
            "pagecount": self._page_count(html),
            "page": int(page) if str(page).isdigit() else 1,
            "limit": 24,
            "total": 0,
        }

    def detail(self, id):
        self.init()
        vid = re.search(r"(\d+)", str(id)).group(1)
        html = self.fetch("/voddetail/%s.html" % vid)
        if not html:
            return {"vod": {}, "list": []}

        name = ""
        m = re.search(r"<h1[^>]*>([^<]+)</h1>", html)
        if m:
            name = self._clean(m.group(1)).strip()
        if not name:
            m = re.search(r'<meta property="og:title" content="([^"]+)"', html)
            if m:
                name = self._clean(m.group(1)).split("《")[-1].split("》")[0]

        pic = ""
        m = re.search(r'property="og:image" content="([^"]+)"', html)
        if m:
            pic = m.group(1)
        if not pic:
            m = re.search(r'cover-lg-max-25">\s*<img[^>]*src="([^"]+)"', html)
            if m:
                pic = m.group(1)

        content = ""
        m = re.search(r'id="synopsis".*?<div class="card-body"><p>(.*?)</p>', html, re.S)
        if m:
            content = self._clean(m.group(1))

        actor = ""
        m = re.search(r"<strong>主演：</strong>(.*?)</p>", html, re.S)
        if m:
            actor = ",".join(re.findall(r'>([^<]+)</a>', m.group(1)))
        director = ""
        m = re.search(r"<strong>导演：</strong>(.*?)</p>", html, re.S)
        if m:
            director = ",".join(re.findall(r'>([^<]+)</a>', m.group(1)))
        year = ""
        m = re.search(r"(20\d{2})", html)
        if m:
            year = m.group(1)
        remarks = ""
        m = re.search(r'badge bg-green-lt">豆瓣评分：([^<]+)</span>', html)
        if m:
            remarks = "评分" + self._clean(m.group(1))

        # 线路 tab: href="#tabs-home-{sid}" ... {源名} &nbsp; <span class="badge">{集数}</span>
        tabs = re.findall(
            r'href="#tabs-home-(\d+)"[^>]*>(.*?)</a>', html, re.S)
        cleaned = []
        for sid, inner in tabs:
            txt = Spider._clean(inner)
            txt = txt.replace("\u00a0", " ").strip()
            cnt_m = re.search(r"(\d+)", txt)
            src = re.sub(r"\d+\s*$", "", txt).strip() or ("线路" + sid)
            cleaned.append((sid, src, cnt_m.group(1) if cnt_m else "0"))
        tabs = cleaned
        play_from, play_url = [], []
        if not tabs:
            # 兜底: 从 vodplay 链接推断
            sids = sorted(set(re.findall(r'/vodplay/%s-(\d+)-\d+\.html' % vid, html)),
                          key=int)
            tabs = [(s, "线路" + s, "0") for s in sids]
        for sid, src, cnt in tabs:
            src = self._clean(src).strip() or ("线路" + sid)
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
        return {"vod": vod, "list": []}

    def search(self, key, page):
        """站内搜索需图形验证码, 改为遍历分类页本地过滤"""
        self.init()
        self._probe()
        key = str(key).strip()
        if not key:
            return {"list": [], "pagecount": 1, "page": 1, "limit": 24, "total": 0}
        results = []
        seen = set()
        try:
            page_no = max(1, int(page))
        except Exception:
            page_no = 1
        # 站内搜索需图形验证码, 改为遍历主要分类前 10 页本地过滤
        for tid in ("1", "2", "3", "4"):
            for p in range(1, 11):
                h = self.fetch(self._make_vodshow_path(tid, p))
                for c in self._cards(h):
                    if c["id"] in seen:
                        continue
                    if key.lower() in c["name"].lower():
                        seen.add(c["id"])
                        results.append(self._vod(c))
            if len(results) >= 80:
                break
        return {
            "list": results,
            "pagecount": 1,
            "page": 1,
            "limit": len(results),
            "total": len(results),
        }

    def play(self, flag, id, flags, skip):
        """解析播放页 player_data, 优先返回 http(s) 直链"""
        self.init()
        url = str(id)
        # 已是真实播放直链(m3u8/mp4)才直接返回; vodplay 页链接必须解析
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
        # 加密资源 ID (NBY-/covip_ 等): 尝试下一集/下一线路直链兜底
        nxt = str(data.get("url_next", ""))
        if nxt.startswith("http"):
            return nxt
        return ""

    def localProxy(self, param):
        return None


# 允许直接运行自测
if __name__ == "__main__":
    sp = Spider().init()
    print("== HOME ==")
    h = sp.home("0")
    print("class:", len(h["class"]), "list:", len(h["list"]))
    print(h["list"][0] if h["list"] else "none")
    print("== CATEGORY 电影 page1 ==")
    c = sp.category("1", "1", "", "")
    print("list:", len(c["list"]), "pagecount:", c["pagecount"])
    print(c["list"][0] if c["list"] else "none")
    vid = c["list"][0]["vod_id"] if c["list"] else "165943"
    print("== DETAIL", vid, "==")
    d = sp.detail(vid)
    print("name:", d["vod"].get("vod_name"), "from:", d["vod"].get("vod_play_from"))
    print("playurl sample:", d["vod"].get("vod_play_url", "")[:120])
    print("== PLAY ==")
    first = d["vod"].get("vod_play_url", "").split("$$$")[0].split("#")[0].split("$")[-1]
    print("url:", sp.play("XG源", first, "", 0))
    print("== SEARCH 凡人 ==")
    s = sp.search("凡人", "1")
    print("results:", len(s["list"]), s["list"][:2])
