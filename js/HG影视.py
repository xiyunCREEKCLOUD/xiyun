# -*- coding: utf-8 -*-
"""
HG影视 TVBox Python 采集源 —— 标准 TVBox Python 插件接口
站点: https://ios.hgyx.vip

接口名严格遵循 TVBox Python 插件规范:
  getName / init / isVideoFormat / manualVideoCheck /
  homeContent / homeVideoContent / categoryContent /
  detailContent / searchContent / playerContent / localProxy

逆向要点:
  1. MacCMS v6 (ds3 模板), 路径形如 /index.php/vod/detail/id/{id}.html、
     /index.php/vod/show/id/{tid}/page/{p}.html、/index.php/vod/play/id/{id}/sid/{sid}/nid/{n}.html。
  2. 播放页内嵌 var player_aaaa={...}; encrypt=1 时 url 为 URL 编码,
     urllib.parse.unquote 后多数线路即是 m3u8 直链(lzm3u8/bfzym3u8/dyttm3u8 等)。
     PAN1/爱奇艺等少数线路需二次解析, 本源优先返回直链线路。
  3. 站内搜索有图形验证码, 插件不可行 -> search 用「遍历分类页本地过滤标题」。
  4. 分类页/首页/详情/播放页均无滑块验证, 单一 Session 即可稳定抓取。
"""
import re
import json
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

SITE = "https://ios.hgyx.vip"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

# 分类: 与 /index.php/vod/show/id/{tid} 对应
CATEGORIES = [
    {"type_id": "1", "type_name": "电影"},
    {"type_id": "2", "type_name": "电视剧"},
    {"type_id": "3", "type_name": "综艺"},
    {"type_id": "4", "type_name": "动漫"},
    {"type_id": "20", "type_name": "短剧"},
]

DETAIL_RE = r"/index\.php/vod/detail/id/(\d+)\.html"
PLAY_RE = r"/index\.php/vod/play/id/(\d+)/sid/(\d+)/nid/(\d+)\.html"


def _abs(path):
    path = str(path or "").strip()
    if path.startswith("http"):
        return path.replace("\\/", "/")
    return SITE + (path if path.startswith("/") else "/" + path)


class Spider(BaseSpider):
    def __init__(self):
        self.session = requests.Session() if requests else None
        if self.session:
            self.session.headers.update({"User-Agent": UA, "Referer": SITE + "/"})

    # ---------- 标准元信息 ----------
    def getName(self):
        return "HG影视"

    def init(self, extend=""):
        return None

    def isVideoFormat(self, url):
        u = str(url or "").lower()
        return ".m3u8" in u or u.endswith((".mp4", ".flv", ".mkv", ".ts"))

    def manualVideoCheck(self):
        return False

    # ---------- 网络层 ----------
    def _get(self, path, referer=None):
        """稳定 GET: 单一 Session + 连接/read 超时分离 + 自动编码(参照大白熊写法)。"""
        if not self.session:
            try:
                self.session = requests.Session()
                self.session.headers.update({"User-Agent": UA, "Referer": SITE + "/"})
            except Exception:
                return ""
        h = {}
        if referer:
            h["Referer"] = referer
        try:
            r = self.session.get(_abs(path), headers=h, timeout=(6, 15))
            try:
                r.encoding = r.apparent_encoding or "utf-8"
            except Exception:
                pass
            return r.text if r.status_code == 200 else ""
        except Exception:
            return ""

    # ---------- 解析工具 ----------
    @staticmethod
    def _clean(s):
        if not s:
            return ""
        s = re.sub(r"<[^>]+>", "", s)
        s = (s.replace("&amp;", "&").replace("&nbsp;", " ")
              .replace("&quot;", '"').replace("&#39;", "'"))
        return s.strip()

    @staticmethod
    def _cards(html):
        """解析列表/首页卡片 (class=public-list-exp, data-src 图片, title 名称)。"""
        out, seen = [], set()
        pat = (r'<a[^>]*class="[^"]*public-list-exp[^"]*"[^>]*'
               r'href="[^"]*?' + DETAIL_RE + r'"[^>]*title="([^"]*)"[^>]*>'
               r'(.*?)</a>')
        for m in re.findall(pat, html or "", re.S):
            vid, title, inner = m[0], m[1], m[2]
            if vid in seen:
                continue
            seen.add(vid)
            pm = re.search(r'data-src="([^"]+)"', inner)
            pic = pm.group(1) if pm else ""
            rm = re.search(r'public-list-prb[^"]*"[^>]*>([^<]*)<', inner)
            out.append({
                "vod_id": vid,
                "vod_name": Spider._clean(title),
                "vod_pic": pic,
                "vod_remarks": Spider._clean(rm.group(1)) if rm else "",
            })
        # 兜底: 若无 public-list-exp, 用宽松结构 href + img(data-src)
        if not out:
            pat2 = (r'<a[^>]*href="[^"]*?' + DETAIL_RE + r'"[^>]*title="([^"]*)"[^>]*>\s*'
                    r'<img[^>]*data-src="([^"]*)"')
            for vid, title, pic in re.findall(pat2, html or "", re.S):
                if vid in seen:
                    continue
                seen.add(vid)
                out.append({"vod_id": vid, "vod_name": Spider._clean(title),
                            "vod_pic": pic, "vod_remarks": ""})
        return out

    @staticmethod
    def _page_count(html):
        nums = re.findall(r'/page/(\d+)\.html', html or "")
        return max([int(n) for n in nums if n.isdigit()] + [1])

    def _vod(self, c):
        return {
            "vod_id": c["vod_id"],
            "vod_name": c.get("vod_name", ""),
            "vod_pic": c.get("vod_pic", ""),
            "vod_remarks": c.get("vod_remarks", ""),
        }

    # ---------- 标准 TVBox 接口 ----------
    def homeContent(self, filter):
        result = {"class": [dict(c) for c in CATEGORIES], "list": []}
        try:
            cards = self._cards(self._get("/"))
            seen = set()
            for c in cards:
                if c["vod_id"] not in seen:
                    seen.add(c["vod_id"])
                    result["list"].append(self._vod(c))
        except Exception:
            pass
        return result

    def homeVideoContent(self):
        try:
            return {"list": [self._vod(c) for c in self._cards(self._get("/"))]}
        except Exception:
            return {"list": []}

    def categoryContent(self, tid, pg, filter, extend):
        try:
            page = max(1, int(pg))
        except Exception:
            page = 1
        path = "/index.php/vod/show/id/%s.html" % tid
        if page > 1:
            path = "/index.php/vod/show/id/%s/page/%d.html" % (tid, page)
        html = self._get(path)
        return {
            "list": [self._vod(c) for c in self._cards(html)],
            "page": page,
            "pagecount": self._page_count(html),
            "limit": 24,
            "total": 0,
        }

    def detailContent(self, ids):
        raw = str(ids[0] if isinstance(ids, (list, tuple)) and ids else ids or "")
        m = re.search(DETAIL_RE, raw)
        if m:
            vid = m.group(1)
        else:
            # 也可能是纯数字 id
            mn = re.search(r"(\d+)", raw)
            vid = mn.group(1) if mn else ""
        if not vid:
            return {"list": []}
        html = self._get("/index.php/vod/detail/id/%s.html" % vid)
        if not html:
            return {"list": []}

        # 标题
        name = ""
        mm = re.search(r'<h3[^>]*class="slide-info-title[^"]*"[^>]*>([^<]+)</h3>', html)
        if mm:
            name = self._clean(mm.group(1))
        if not name:
            mm = re.search(r'<title>([^<]+)</title>', html)
            if mm:
                name = self._clean(mm.group(1)).split("-")[0].strip()
        # 图片
        pic = ""
        mm = re.search(r'class="detail-pic"[^>]*>.*?data-src="([^"]+)"', html, re.S)
        if not mm:
            mm = re.search(r'class="slide-time-img2"[^>]*>\s*<img src="([^"]+)"', html, re.S)
        if mm:
            pic = mm.group(1)
        # 参数(主演/导演/类型/上映/状态/语言)
        def param(label):
            mm = re.search(r'<em[^>]*>' + label + r'：?</em>(.*?)</li>', html, re.S)
            if not mm:
                return ""
            parts = re.findall(r'>([^<]+)</a>', mm.group(1))
            if parts:
                return ",".join(self._clean(x) for x in parts)
            return self._clean(mm.group(1))
        actor = param("主演")
        director = param("导演")
        cls = param("类型") or param("频道")
        area = ""
        year_m = re.search(r'(19|20)\d{2}', param("上映") or "")
        year = year_m.group(0) if year_m else ""
        remarks = param("状态")
        # 简介
        content = ""
        mm = re.search(r'id="height_limit"[^>]*>(.*?)</div>', html, re.S)
        if mm:
            content = self._clean(mm.group(1))

        # 线路与剧集: 线路 tab 顺序 <-> anthology-list-box 顺序一一对应
        tabs = re.findall(
            r'<a class="swiper-slide"[^>]*>.*?&nbsp;([^<]+?)<span class="badge">(\d+)</span></a>',
            html, re.S)
        boxes = re.findall(r'<div class="anthology-list-box[^"]*">(.*?)</div>\s*</div>', html, re.S)
        # 不能直接播的源(需二次解析/网页跳转), 排到末尾, 保证默认线路是 m3u8 直链
        BAD_SRC = ("PAN1", "爱奇艺", "腾讯", "优酷", "芒果", "乐视", "搜狐", "哔哩")
        lines = []
        for i, box in enumerate(boxes):
            eps = re.findall(r'href="[^"]*?' + PLAY_RE + r'"[^>]*>([^<]*)</a>', box)
            if not eps:
                continue
            sids = set(x[1] for x in eps)
            sid = sids.pop() if len(sids) == 1 else eps[0][1]
            lname = self._clean(tabs[i][0].strip()) if i < len(tabs) else ""
            lname = lname or ("线路" + sid)
            is_bad = any(b in lname for b in BAD_SRC)
            url_line = "#".join(
                "%s$%s/index.php/vod/play/id/%s/sid/%s/nid/%s.html" %
                (self._clean(e[3]) or ("第" + e[2] + "集"), SITE, e[0], sid, e[2])
                for e in eps)
            lines.append((1 if is_bad else 0, i, lname, url_line))
        lines.sort(key=lambda x: (x[0], x[1]))
        play_from = [x[2] for x in lines]
        play_url = [x[3] for x in lines]
        vod = {
            "vod_id": vid,
            "vod_name": name,
            "vod_pic": pic,
            "vod_content": content,
            "vod_actor": actor,
            "vod_director": director,
            "vod_year": year,
            "vod_area": area,
            "vod_remarks": remarks,
            "vod_play_from": "$$$".join(play_from),
            "vod_play_url": "$$$".join(play_url),
        }
        return {"list": [vod]}

    def searchContent(self, key, quick, pg="1"):
        """站内搜索有图形验证码 -> 遍历分类页前 8 页本地过滤标题。"""
        key = str(key or "").strip()
        if not key:
            return {"list": [], "pagecount": 1, "page": 1, "limit": 24, "total": 0}
        results, seen = [], set()
        for tid in ("1", "2", "3", "4", "20"):
            for p in range(1, 9):
                path = "/index.php/vod/show/id/%s.html" % tid
                if p > 1:
                    path = "/index.php/vod/show/id/%s/page/%d.html" % (tid, p)
                for c in self._cards(self._get(path)):
                    if c["vod_id"] in seen:
                        continue
                    if key.lower() in c.get("vod_name", "").lower():
                        seen.add(c["vod_id"])
                        results.append(self._vod(c))
            if len(results) >= 60:
                break
        return {
            "list": results, "pagecount": 1, "page": 1,
            "limit": len(results), "total": len(results),
        }

    def playerContent(self, flag, id, vipFlags):
        raw = str(id or "")
        # 已是直链
        if raw.startswith("http") and "/vod/play/" not in raw:
            return {"parse": 0, "url": raw, "header": {"Referer": SITE + "/", "User-Agent": UA}}
        # 已是 m3u8
        if self.isVideoFormat(raw):
            return {"parse": 0, "url": raw, "header": {"Referer": SITE + "/", "User-Agent": UA}}
        m = re.search(PLAY_RE, raw)
        if not m:
            return {"parse": 0, "url": "", "header": {}}
        html = self._get(raw if raw.startswith("http") else
                         "/index.php/vod/play/id/%s/sid/%s/nid/%s.html" %
                         (m.group(1), m.group(2), m.group(3)))
        i = html.find("var player_aaaa=")
        if i < 0:
            return {"parse": 0, "url": "", "header": {}}
        try:
            dec = json.JSONDecoder()
            d, _ = dec.raw_decode(html[i + len("var player_aaaa="):])
        except Exception:
            return {"parse": 0, "url": "", "header": {}}
        u = str(d.get("url", ""))
        enc = str(d.get("encrypt", "0"))
        if enc == "1":
            u = urllib.parse.unquote(u)
        elif enc == "2":
            try:
                import base64
                u = urllib.parse.unquote(base64.b64decode(u).decode("utf-8", "ignore"))
            except Exception:
                pass
        if u.startswith("http"):
            return {"parse": 0, "url": u.replace("\\/", "/"),
                    "header": {"Referer": SITE + "/", "User-Agent": UA}}
        # PAN1 / 爱奇艺等需二次解析, 本源跳过
        return {"parse": 0, "url": "", "header": {}}

    def localProxy(self, param):
        return None


if __name__ == "__main__":
    sp = Spider()
    sp.init()
    print("getName:", sp.getName())
    h = sp.homeContent("")
    print("== HOME ==  class:", [c["type_name"] for c in h["class"]], "list:", len(h["list"]))
    print("  sample:", h["list"][0] if h["list"] else "none")
    c = sp.categoryContent("2", "1", "", "")
    print("== CATEGORY 电视剧 ==  list:", len(c["list"]), "pagecount:", c["pagecount"])
    if c["list"]:
        vid = c["list"][0]["vod_id"]
    else:
        vid = "209846"
    d = sp.detailContent([vid])["list"][0] if sp.detailContent([vid])["list"] else {}
    print("== DETAIL", vid, "==", d.get("vod_name"), "| lines:", d.get("vod_play_from"))
    first = d.get("vod_play_url", "").split("$$$")[0].split("#")[0].split("$")[-1]
    if first:
        p = sp.playerContent("", first, "")
        print("== PLAY ==  url:", p["url"][:100])
    s = sp.searchContent("两京", "", "1")
    print("== SEARCH 两京 ==  results:", len(s["list"]), s["list"][:2])
