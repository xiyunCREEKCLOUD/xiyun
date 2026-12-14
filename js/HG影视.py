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
from concurrent.futures import ThreadPoolExecutor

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
        self._filter_cache = {}  # tid -> filters, 每个分类自己的筛选组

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
        # 站点偶发超时, 失败重试 2 次(并发抓筛选时尤其需要)
        for attempt in range(3):
            try:
                r = self.session.get(_abs(path), headers=h, timeout=(6, 15))
                try:
                    r.encoding = r.apparent_encoding or "utf-8"
                except Exception:
                    pass
                if r.status_code == 200:
                    return r.text
            except Exception:
                pass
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

    # ---------- 分类 / 筛选 ----------
    # 站点筛选段顺序: area/class 在 id 之前, year/lang/letter 在 id 之后
    FILTER_KEYS = [
        ("class", "类型"),
        ("area", "地区"),
        ("year", "年份"),
        ("lang", "语言"),
        ("letter", "字母"),
    ]

    @staticmethod
    def _unquote(s):
        try:
            return urllib.parse.unquote(str(s or ""))
        except Exception:
            return str(s or "")

    @staticmethod
    def _ext_dict(value):
        """兼容 TVBox 传来的 extend: dict / JSON 串 / query 串(参照看片狂人写法)。"""
        if isinstance(value, dict):
            return value
        if isinstance(value, str) and value.strip():
            try:
                obj = json.loads(value)
                if isinstance(obj, dict):
                    return obj
            except Exception:
                pass
            try:
                return dict(urllib.parse.parse_qsl(value, keep_blank_values=True))
            except Exception:
                pass
        return {}

    @classmethod
    def _categories(cls, html):
        """从分类页 '频道' 组动态抓分类, 抓不到用硬编码兜底(参照看片狂人写法)。"""
        cats, seen = [], set()
        seg = html or ""
        i = seg.find("ec-casc-list")
        if i >= 0:
            m = re.search(r'<span>频道</span></div>([\s\S]*?)<div class="filter-text',
                          seg[i:])
            block = m.group(1) if m else seg[i:i + 3000]
            for href, name in re.findall(
                    r'<a href="[^"]*?/show/id/(\d+)\.html"[^>]*>([^<]*)</a>', block):
                if href in seen or not name.strip():
                    continue
                seen.add(href)
                cats.append({"type_id": href, "type_name": cls._clean(name)})
        return cats or [dict(c) for c in CATEGORIES]

    def _filters(self, tid, html=None):
        """从【该分类自己的】分类页解析筛选组, 返回 [filter_group,...]。

        站点每个分类的筛选项内容完全不同(如电影类型=科幻/喜剧、短剧类型=逆袭/战神),
        必须逐分类抓, 不能拿电影页一套套给所有分类(参照看片狂人写法)。
        注意: year/lang/letter 段在 URL 末尾, 值是 "2026.html" 这种带扩展名的,
        必须去掉 .html, 否则拼出的筛选 URL 是错的。"""
        tid = str(tid)
        if tid in self._filter_cache:
            return self._filter_cache[tid]
        if html is None:
            html = self._get("/index.php/vod/show/id/%s.html" % tid)
        seg_start = html.find("ec-casc-list")
        if seg_start < 0:
            return []
        seg = html[seg_start:seg_start + 20000]
        parts = re.split(r'<div class="filter-text[^"]*"><span>([^<]+)</span></div>', seg)
        name_cn = {"类型": "class", "地区": "area", "年份": "year",
                   "语言": "lang", "字母": "letter"}
        groups = []
        for k in range(1, len(parts) - 1, 2):
            label = parts[k].strip()
            key = name_cn.get(label)
            if not key:
                continue  # 跳过"已选"/"频道"
            body = parts[k + 1]
            values = []
            for href, name in re.findall(r'<a href="([^"]+)"[^>]*>([^<]*)</a>', body):
                if "javascript:" in href or not name.strip():
                    continue
                # 从 href 里抠出该 key 段的值
                pat = r'/' + key + r'/([^/]+)'
                vm = re.search(pat, href)
                if not vm:
                    continue
                val = self._unquote(vm.group(1))
                val = re.sub(r'\.html$', '', val)  # 末尾段去掉 .html 扩展名
                if val and all(v["v"] != val for v in values):
                    values.append({"n": name.strip(), "v": val})
            if values:
                groups.append({"key": key, "name": label, "value": values})
        if groups:  # 只缓存成功结果; 抓取失败(空)留空, 下次请求重试
            self._filter_cache[tid] = groups
        return groups

    @classmethod
    def _filter_path(cls, tid, extend, page=1):
        """按 TVBox extend 字典构造筛选 URL: class/../area/../id/tid/year/../lang/../letter/../page/p"""
        ext = Spider._ext_dict(extend)
        seg = []
        # class/area 在 id 之前
        for key in ("class", "area"):
            v = str(ext.get(key, "") or "").strip()
            if v:
                seg.append(key + "/" + urllib.parse.quote(v, safe=""))
        seg.append("id/" + str(tid))
        # year/lang/letter 在 id 之后
        for key in ("year", "lang", "letter"):
            v = str(ext.get(key, "") or "").strip()
            if v:
                seg.append(key + "/" + urllib.parse.quote(v, safe=""))
        path = "/index.php/vod/show/" + "/".join(seg) + ".html"
        if page and page > 1:
            path = path[:-5] + "/page/%d.html" % page
        return path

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
        # TVBox 请求筛选时(filter=True)返回 filters, 键为分类 type_id
        # 每个分类的筛选项内容不同, 并发逐分类抓自己的页面(参照看片狂人写法)
        if filter:
            try:
                base_html = self._get("/index.php/vod/show/id/1.html")
                cats = self._categories(base_html)
                if cats:
                    result["class"] = cats
                # 第一页的 html 复用给 id=1, 其余分类并发抓取
                self._filter_cache["1"] = self._filters("1", base_html)
                others = [c["type_id"] for c in result["class"] if c["type_id"] != "1"]
                if others:
                    with ThreadPoolExecutor(max_workers=5) as pool:
                        futures = {tid: pool.submit(self._get, "/index.php/vod/show/id/%s.html" % tid)
                                   for tid in others}
                        for tid, fut in futures.items():
                            try:
                                self._filters(tid, fut.result())
                            except Exception:
                                pass
                groups_map = {c["type_id"]: self._filter_cache.get(c["type_id"], [])
                              for c in result["class"]}
                groups_map = {k: v for k, v in groups_map.items() if v}
                if groups_map:
                    result["filters"] = groups_map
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
        # extend 可能是 dict / JSON 串 / query 串, 统一成字典再按站点段顺序拼 URL
        ext = self._ext_dict(extend)
        path = self._filter_path(tid, ext, page)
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
        # 电影页 tab 无集数 badge(<a ...>&nbsp;电影天堂</a>), 剧集页有
        # (<a ...>&nbsp;HG独家云<span class="badge">36</span></a>), badge 必须可选,
        # 否则电影页全部匹配不到、线路名退化成"线路N"。
        tabs = re.findall(
            r'<a class="swiper-slide"[^>]*>.*?&nbsp;([^<]+)(?:<span class="badge">\d+</span>)?</a>',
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
            lname = self._clean(str(tabs[i]).strip()) if i < len(tabs) else ""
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
