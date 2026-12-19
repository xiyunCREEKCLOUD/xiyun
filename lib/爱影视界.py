# -*- coding: utf-8 -*-
"""
爱影视界 自定义爬虫 (CatVod / TVBox  Python-Spider 规范)
=====================================================================
来源: 对 爱影视界.apk (com.aysj.app) 的静态逆向分析 + 抓包验证

[逆向结论]
  API baseURL : /api
  服务地址   : http://192.140.166.32:8070 (备 192.140.167.127:8070)
  公开接口   :
    GET  /api/categories              分类
    GET  /api/videos?page=&limit=&t=  列表 (t=分类ID)
    GET  /api/videos/{id}             详情(含播放源)
    GET  /api/search?wd=&limit=       搜索
    GET  /api/ranking /home/banners /home/sections
    POST /api/parse  {from,url,vod_id} 播放解析 (需登录, RRRR 源可用)
    POST /api/auth/register       {phone,password,nickname?}  注册->直接返回token
    POST /api/auth/login-password {phone,password}            登录
    POST /api/auth/refresh        {refresh_token}             刷新
  返回约定: {"code":0,"message":"success","data":...}

[随机注册登录模式 —— 核心机制]
  服务端注册"不校验手机号真假": 随机生成一个未注册的手机号+密码即可注册,
  注册成功即返回 token, 且新注册用户自带约 2 小时 VIP (可解析播放)。
  本文件实现:
    1) init 时用随机中国大陆手机号注册 -> 立即登录;
    2) token/VIP 失效(40100/40101/40110)时自动换下一个随机号重新注册;
    4. App 内 action=register / randomreg 可手动换号重注册。
  注意: 服务端对未知来源有风控(沙箱实测返回 40342 "请更新到最新版本App"),
        在你自己的设备/IP 环境注册可正常通过; 失败会自动换下一个号重试。
  账号池 CONFIG.accounts 作为可选补充(随机注册不可用时的兜底)。

[登录配置] ext 优先级高于文件内 CONFIG:
    {"random_register":true, "captcha_token":"...", "accounts":[...]}
    或 {"user":"手机号","pass":"密码"} 或 "手机号:密码"

[字段风格]
  内部使用通用字段名, 仅在返回 CatVod 的边界映射为协议 vod_* 键。
"""

import json
import time
import random
import urllib.parse
import urllib.request

from base.spider import Spider as BaseSpider

HOSTS = [
    "http://192.140.166.32:8070",
    "http://192.140.167.127:8070",
]
UA = ("Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36")

MAP = {
    "vod_id": "id", "vod_name": "title", "vod_sub": "subtitle",
    "type_id": "category_id", "type_name": "category", "vod_class": "tags",
    "vod_area": "region", "vod_year": "year", "vod_score": "rating",
    "vod_remarks": "status", "vod_actor": "actors", "vod_director": "director",
    "vod_content": "description", "vod_blurb": "summary", "vod_pic": "cover",
    "vod_play_from": "sources", "vod_play_url": "source_urls", "play_list": "play_list",
}


def to_generic(item):
    out = {}
    for src, dst in MAP.items():
        if src in item and item[src] is not None:
            out[dst] = item[src]
    return out


class Spider(BaseSpider):

    # ============================================================
    # 登录配置(写在这里, 保存并重载配置生效)
    #   random_register : True=随机手机号自动注册登录(主模式)
    #   reg_tries       : 每次失效时最多随机注册几个号
    #   accounts        : 可选账号池(随机注册失败时的兜底)
    #   captcha_token   : 可选, 需人机验证时的 token
    #   host            : 可选, 留空用内置主/备 IP
    # 站点 ext 若配置同名项, 优先级更高。
    # ============================================================
    CONFIG = {
        "random_register": True,
        "reg_tries": 4,
        "user": "",
        "pass": "",
        "accounts": [],
        "random_account": True,
        "captcha_token": "",
        "host": "",
    }

    # 私有播放码前缀 -> 服务端源名(flag 为空时据此推断)
    PREFIX2FROM = {
        "zijian": "zijianm3u8", "qsvip": "qsvip", "BBA": "BBA",
        "jjkk": "BBA", "NBY": "NBY", "RRRR": "RRRR", "CO4K": "CO4K",
    }
    # 官方线路: 官网 URL 域名关键字 -> 源名。这类是官网地址, 直接交回 App 解析,
    # 不走服务端 /parse (APP 内置官方解析器对此更稳, 也不消耗登录态)
    OFFICIAL_FROM = {
        "mgtv.com": "mgtv", "v.qq.com": "qq", "qq.com": "qq",
        "iqiyi.com": "qiyi", "youku.com": "youku", "bilibili.com": "bili",
        "sohu.com": "sohu", "m1905.com": "m1905", "le.com": "le",
    }
    PREFER_SOURCE = "RRRR"   # 私有码优先源(实测登录态可解出 m3u8)

    def init(self, extend=""):
        self.hosts = list(HOSTS)
        self._idx = 0
        self.timeout = 12
        self.user = ""
        self.passwd = ""
        self.access_token = ""
        self.refresh_token = ""
        self.token_expire = 0
        self._login_failed = False
        self.captcha_token = ""
        self.random_register = True
        self.reg_tries = 4
        self.random_account = True
        self._pool = []
        self._tried = set()
        self._code_index = {}   # 播放码 -> {"from":源, "vod_id":id}
        self._device_id = "mobile_" + format(random.getrandbits(48), "012x")
        self._sec_token = ""    # 安全认证 token(challenge->attest 获取, 解决40342)
        self._sec_expire = 0

        cfg = dict(self.CONFIG) if isinstance(getattr(self, "CONFIG", None), dict) else {}
        if extend:
            ext_cfg = {}
            if isinstance(extend, str):
                try:
                    ext_cfg = json.loads(extend)
                    if not isinstance(ext_cfg, dict):
                        ext_cfg = {}
                except Exception:
                    if extend.startswith("http"):
                        ext_cfg = {"host": extend.rstrip("/")}
                    else:
                        parts = extend.replace("：", ":").split(":", 1)
                        if len(parts) == 1:
                            parts = extend.split()
                        if len(parts) >= 2:
                            ext_cfg = {"user": parts[0], "pass": parts[1]}
            elif isinstance(extend, dict):
                ext_cfg = extend
            cfg.update(ext_cfg)

        host = cfg.get("host") or cfg.get("api") or cfg.get("url")
        if host and isinstance(host, str) and host.startswith("http"):
            self.hosts.insert(0, host.rstrip("/"))
        self.captcha_token = str(cfg.get("captcha_token") or "")
        self.random_register = bool(cfg.get("random_register", True))
        try:
            self.reg_tries = max(1, int(cfg.get("reg_tries", 4)))
        except Exception:
            self.reg_tries = 4
        self.random_account = bool(cfg.get("random_account", True))

        # 账号池(可选补充)
        accs = cfg.get("accounts") or []
        for a in accs:
            if isinstance(a, dict):
                u = str(a.get("user") or a.get("username") or a.get("phone") or "")
                p = str(a.get("pass") or a.get("password") or a.get("pwd") or "")
            elif isinstance(a, str):
                parts = a.replace("：", ":").split(":", 1)
                u, p = (parts[0], parts[1]) if len(parts) >= 2 else (a, "")
            else:
                u = p = ""
            if u and p:
                self._pool.append((u, p))
        single_u = str(cfg.get("user") or cfg.get("username") or cfg.get("phone") or "")
        single_p = str(cfg.get("pass") or cfg.get("password") or cfg.get("pwd") or "")
        if single_u and single_p and (single_u, single_p) not in self._pool:
            self._pool.append((single_u, single_p))
        if self.random_account:
            random.shuffle(self._pool)

        # 主登录: 随机注册新号(送2小时VIP); 失败则回退账号池
        if self.random_register:
            self._bootstrap()
        if not self.access_token and self._pool:
            self._login_next()

    def getName(self):
        return "爱影视界"

    # ------------------------------------------------------------ 安全认证(解决40342)
    def _get_sec(self, force=False):
        """challenge -> attest 获取 X-Sec-Token。服务端要求注册/登录前先过安全认证,
        否则返回 40342 请更新到最新版本App。实测该链路可成功拿到 sec_token。"""
        if not force and self._sec_token and time.time() < self._sec_expire:
            return self._sec_token
        try:
            plat = "web"
            url = self._host() + "/api/sec/challenge?" + \
                  urllib.parse.urlencode({"platform": plat})
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                ch = json.loads(r.read().decode("utf-8"))
            challenge = (ch.get("data") or {}).get("challenge")
            if not challenge:
                return self._sec_token
            at = self._post("/sec/attest",
                            {"challenge": challenge, "platform": plat},
                            {"User-Agent": UA})
            sec = (at or {}).get("data", {}).get("sec_token")
            if sec:
                self._sec_token = sec
                self._sec_expire = time.time() + 3000  # 略小于 expires_in=3600
        except Exception:
            pass
        return self._sec_token

    # ------------------------------------------------------------ 随机注册 / 登录
    def _device_headers(self):
        # 加入安全认证头(X-Sec-Token 解决 40342), 并置 X-Client-Proto:2
        self._get_sec()
        h = {
            "User-Agent": UA,
            "X-Device-Type": "mobile",
            "X-Device-ID": self._device_id,
            "X-Device-Name": "Linux",
            "X-Device-Model": "Chrome",
            "X-Client-Proto": "2",
        }
        if self._sec_token:
            h["X-Sec-Token"] = self._sec_token
        return h

    def _auth_headers(self):
        h = {"User-Agent": UA, "Accept": "application/json"}
        if self.access_token:
            h["Authorization"] = "Bearer " + self.access_token
        return h

    def _post(self, path, body, headers=None):
        url = self._host() + "/api" + path
        hd = {"Content-Type": "application/json", "Accept": "application/json"}
        hd.update(headers or {})
        try:
            req = urllib.request.Request(
                url, data=json.dumps(body).encode("utf-8"),
                method="POST", headers=hd)
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception:
            return None

    def _rand_phone(self):
        """生成一个随机中国大陆手机号 1[3-9]xxxxxxxxx。"""
        seg = random.choice("3456789")
        return "1" + seg + "".join(random.choice("0123456789") for _ in range(9))

    def _rand_password(self):
        """随机 6 位数字密码(与站点实际密码风格一致)。"""
        return "".join(random.choice("0123456789") for _ in range(6))

    def _save_token(self, token):
        if not isinstance(token, dict) or not token.get("access_token"):
            return False
        self.access_token = token["access_token"]
        self.refresh_token = token.get("refresh_token") or self.refresh_token
        self.token_expire = time.time() + 2 * 3600  # access_token 实测 7200s
        self._login_failed = False
        return True

    def _register_auto(self):
        """随机手机号注册 -> 保存 token。成功 True。"""
        phone = self._rand_phone()
        pwd = self._rand_password()
        body = {"phone": phone, "password": pwd, "nickname": "用户" + phone[-4:]}
        payload = self._post("/auth/register", body, self._device_headers())
        # 40342: 安全认证失效 -> 强制刷新 sec_token 后重试
        if payload and payload.get("code") == 40342:
            self._get_sec(force=True)
            payload = self._post("/auth/register", body, self._device_headers())
        # 40350: 需滑块验证, 若配置了 captcha_token 再试一次
        if payload and payload.get("code") == 40350 and self.captcha_token:
            body["captcha_token"] = self.captcha_token
            payload = self._post("/auth/register", body, self._device_headers())
        if payload and payload.get("code") == 0:
            tok = (payload.get("data") or {}).get("token")
            if self._save_token(tok):
                self.user, self.passwd = phone, pwd
                return True
        # 手机号已注册: 尝试直接用该号登录
        if payload and "注册" in str(payload.get("message", "")):
            if self._login(phone, pwd):
                return True
        if payload:
            self._last_reg_msg = "code=%s %s" % (
                payload.get("code"), payload.get("message") or payload.get("msg") or "")
        return False

    def _bootstrap(self, tries=None):
        """随机注册, 失败换下一个号重试。"""
        tries = tries or self.reg_tries
        for _ in range(tries):
            if self._register_auto():
                return True
        self._login_failed = True
        return False

    def _login(self, user=None, passwd=None):
        u = user if user is not None else self.user
        p = passwd if passwd is not None else self.passwd
        if not u or not p:
            return False
        payload = self._post("/auth/login-password", {"phone": u, "password": p},
                             self._device_headers())
        if payload and payload.get("code") == 0:
            if self._save_token((payload.get("data") or {}).get("token")):
                self.user, self.passwd = u, p
                return True
        return False

    def _login_next(self):
        """从账号池轮换一个可用账号登录。"""
        if not self._pool:
            return False
        candidates = [x for x in self._pool if x not in self._tried] or self._pool
        for u, p in candidates:
            self._tried.add((u, p))
            if self._login(u, p):
                return True
        return False

    def _refresh(self):
        if not self.refresh_token:
            return False
        payload = self._post("/auth/refresh", {"refresh_token": self.refresh_token},
                             self._device_headers())
        if payload and payload.get("code") == 0:
            data = payload.get("data") or {}
            return self._save_token(data.get("token") or data)
        return False

    def _ensure_token(self):
        """保证可用 token: 未过期直接用 -> refresh -> 随机重注册 -> 账号池。"""
        if self.access_token and time.time() < self.token_expire:
            return True
        if self.refresh_token and self._refresh():
            return True
        # 失效 -> 随机注册下一个新号(核心: VIP/token 过期自动换号)
        if self.random_register and self._bootstrap():
            return True
        if self._login_next():
            return True
        return False

    # ------------------------------------------------------------ 网络请求
    def _host(self):
        return self.hosts[self._idx % len(self.hosts)]

    def _request(self, path, params=None, post=False, auth=False, _retried=False):
        params = {k: v for k, v in (params or {}).items() if v is not None}
        query = urllib.parse.urlencode(params)
        if auth and not self._ensure_token():
            return {"__error__": 40100, "__msg__": "注册登录失败"}

        for _ in range(len(self.hosts) * 2):
            url = self._host() + "/api" + path + (("?" + query) if (query and not post) else "")
            try:
                headers = self._auth_headers()
                if post:
                    headers["Content-Type"] = "application/json"
                    req = urllib.request.Request(
                        url, data=json.dumps(params).encode("utf-8"),
                        method="POST", headers=headers)
                else:
                    req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    payload = json.loads(r.read().decode("utf-8"))
                code = payload.get("code")
                # 登录/VIP失效 -> 强制随机重注册新号后重试一次
                if code in (40100, 40101, 40110) and not _retried:
                    self.access_token = ""
                    self.refresh_token = ""
                    if self.random_register:
                        self._bootstrap()
                    if self._ensure_token():
                        return self._request(path, params, post, auth, _retried=True)
                if code != 0:
                    return {"__error__": code,
                            "__msg__": payload.get("message") or payload.get("msg")}
                return payload.get("data")
            except Exception:
                self._idx += 1
        return None

    def _cards(self, items):
        cards = []
        for raw in items or []:
            g = to_generic(raw)
            cards.append({
                "vod_id": str(g.get("id", "")), "vod_name": str(g.get("title", "")),
                "vod_pic": str(g.get("cover", "")), "vod_remarks": str(g.get("status", "")),
                "type_name": str(g.get("category", "")), "vod_year": str(g.get("year", "")),
                "vod_area": str(g.get("region", "")), "vod_actor": str(g.get("actors", "")),
                "vod_score": g.get("rating", 0), "vod_class": str(g.get("tags", "")),
                "vod_content": str(g.get("description", "")),
            })
        return cards

    def _page(self, items, pg, limit, total=None):
        pg = max(1, int(pg or 1))
        limit = max(1, int(limit or 20))
        if total is None:
            total = len(items)
        return {
            "list": items[(pg - 1) * limit: pg * limit], "page": pg,
            "pagecount": max(1, (int(total) + limit - 1) // limit),
            "limit": limit, "total": int(total),
        }

    def _server_page(self, data, pg, limit):
        """服务端已按 page 返回当前页数据, 直接包装分页(禁止本地二次切片)。

        服务端 /videos、/search 返回 {list, total, page, page_size},
        其中 list 已是当前页内容; 若再像 _page 那样 items[(pg-1)*limit:pg*limit]
        会把第2页起的数据切空 —— 这正是"大类无翻页"的根因。
        """
        if not isinstance(data, dict):
            return {"list": [], "page": pg, "pagecount": 1, "limit": limit, "total": 0}
        items = data.get("list") or []
        cards = self._cards(items)
        total = int(data.get("total") or len(items))
        page_size = int(data.get("page_size") or limit)
        pagecount = max(1, (total + page_size - 1) // page_size)
        return {
            "list": cards,
            "page": int(data.get("page") or pg),
            "pagecount": pagecount,
            "limit": page_size,
            "total": total,
        }

    # ------------------------------------------------------------ 内容接口
    def homeContent(self, filter):
        data = self._request("/categories") or []
        classes = [{"type_id": str(c.get("type_id", "")),
                    "type_name": str(c.get("type_name", ""))} for c in data]
        result = {"class": classes}
        if filter:
            filters = {}
            for c in data:
                tid = str(c.get("type_id", ""))
                filters[tid] = [
                    {"key": "year", "name": "年份", "value": [
                        {"n": str(y), "v": str(y)} for y in (2026, 2025, 2024, 2023)]},
                    {"key": "area", "name": "地区", "value": [
                        {"n": a, "v": a} for a in ("内地", "美国", "日本", "韩国")]},
                ]
            result["filters"] = filters
        return result

    def homeVideoContent(self):
        data = self._request("/videos", {"page": 1, "limit": 12}) or {}
        items = data.get("list", []) if isinstance(data, dict) else []
        return {"list": self._cards(items)}

    def categoryContent(self, tid, pg, filter, extend):
        params = {"page": pg, "limit": 24, "t": tid}
        if isinstance(extend, dict):
            for k in ("year", "area", "class", "t"):
                if extend.get(k):
                    params[k] = extend[k]
        data = self._request("/videos", params) or {}
        if isinstance(data, dict) and "__error__" in data:
            return {"list": []}
        # 服务端已按 page 返回当前页, 不要本地二次切片(否则第2页起为空)
        return self._server_page(data, pg, 24)

    def detailContent(self, ids):
        vid = ids[0] if isinstance(ids, (list, tuple)) else ids
        data = self._request("/videos/%s" % vid)
        if not isinstance(data, dict) or "__error__" in (data or {}):
            return {"list": []}
        g = to_generic(data)
        card = self._cards([data])[0] if data else {}
        srcs = str(g.get("sources", "") or data.get("vod_play_from", ""))
        play = str(g.get("source_urls", "") or data.get("vod_play_url", ""))
        froms = srcs.split("$$$")
        groups = play.split("$$$")

        # 缓存 + 把私有播放码编码为 "真实码|vod_id|源名"。
        # 服务端 /parse 必须带 vod_id, 而 CatVod 播放时常是新实例/从历史进入,
        # 内存映射 _code_index 会丢失 -> 把 vod_id 直接编进码里, playerContent 才不会丢。
        # 官方线路(http 官网 URL)保持原样, 交回 App 解析。
        new_groups = []
        for i, fr in enumerate(froms):
            grp = groups[i] if i < len(groups) else ""
            eps = []
            for ep in grp.split("#"):
                if not ep:
                    continue
                if "$" in ep:
                    name, code = ep.rsplit("$", 1)
                else:
                    name, code = "", ep
                code = code.strip()
                if not code:
                    eps.append(ep)
                    continue
                self._code_index.setdefault(code, {"from": fr, "vod_id": str(vid)})
                # 所有线路(含官方URL)统一编码 vod_id/源, 走服务端 /parse 解析口。
                # 官方 URL 也必须带正确 vod_id, 否则 /parse 返回 40410 视频不存在。
                eps.append((name + "$" if name else "") +
                           code + "|" + str(vid) + "|" + fr)
            new_groups.append("#".join(eps))
        play_out = "$$$".join(new_groups)

        card["vod_play_from"] = srcs
        card["vod_play_url"] = play_out
        card["vod_director"] = str(g.get("director", "") or data.get("vod_director", ""))
        card["vod_id"] = str(vid)
        return {"list": [card]}

    def searchContent(self, key, quick, pg="1"):
        # 服务端 /search 支持 page 参数, 返回当前页数据, 不能本地二次切片
        data = self._request("/search", {"wd": key, "limit": 60, "page": pg}) or {}
        if isinstance(data, dict) and "__error__" in data:
            return {"list": []}
        return self._server_page(data, pg, 60)

    def _is_official(self, url):
        """官方线路: id 是官网网页 URL (mgtv/qq/iqiyi...), 返回源名, 否则 None。"""
        if not isinstance(url, str):
            return None
        low = url.lower()
        if not (low.startswith("http://") or low.startswith("https://")):
            return None
        for domain, frm in self.OFFICIAL_FROM.items():
            if domain in low:
                return frm
        # 任意 http(s) 直链也视为官方/直链线路, 交回 App 解析
        return ""

    def playerContent(self, flag, id, vipFlags):
        # 全部线路(含官方URL)统一走服务端 /parse 解析口。
        # App 内置 hook 无法解这些源(日志里 parse:1 后 useTimer 一直转),
        # 实测官方 URL(mgtv/iqiyi/qiyi)带正确 vod_id 时 /parse 能解出真实 m3u8。
        #
        # 解码 detailContent 编码的 "真实码|vod_id|源名"。
        # 关键: /parse 必须带 vod_id, 而 CatVod 播放时常是新实例, _code_index 为空,
        # 因此把 vod_id 编进码里随 id 一起传回, 不依赖内存映射。
        real_id, vid_hint, frm_hint = id, None, ""
        if isinstance(id, str) and "|" in id:
            parts = id.rsplit("|", 2)
            # 官方 URL 本身可能含 "|"? 官网地址一般不含; 但以防万一,
            # 只有当末尾两段是 "数字|源名" 时才视为我们的编码。
            if len(parts) == 3 and parts[1].isdigit() and parts[2]:
                real_id, vid_hint, frm_hint = parts[0], parts[1], parts[2]

        info = self._code_index.get(real_id) or self._code_index.get(id) or {}
        frm = flag or frm_hint or info.get("from")
        # 官方 URL 用域名推断源名(mgtv/qq/iqiyi...), 私有码用前缀推断
        if not frm:
            frm = self._official_from(real_id) or self._guess_from(real_id)
        data = {"from": frm, "url": real_id}
        vid = vid_hint if vid_hint is not None else info.get("vod_id")
        if vid is None and isinstance(real_id, str) and real_id.startswith("xyep:"):
            parts = real_id[5:].split(":")
            if parts and parts[0].isdigit():
                vid = parts[0]
        if vid is not None:
            data["vod_id"] = int(vid) if str(vid).isdigit() else vid
        res = self._request("/parse", data, post=True, auth=True)
        if isinstance(res, dict) and "__error__" not in res and res:
            url = res.get("url") or res.get("play_url") or ""
            if url:
                return {"parse": 0, "url": url, "header": ""}
        # 解析失败: 私有码交回原码让 App 兜底; 官方 URL 也交回原 URL
        return {"parse": 1, "url": real_id}

    def _official_from(self, url):
        """官方URL -> 源名(仅用于 /parse 的 from 参数), 非 http 返回空串。"""
        low = str(url).lower()
        if not (low.startswith("http://") or low.startswith("https://")):
            return ""
        for domain, frm in self.OFFICIAL_FROM.items():
            if domain in low:
                return frm
        return ""

    def _guess_from(self, code):
        if not isinstance(code, str):
            return ""
        prefix = code.replace("_", "-").split("-")[0].upper()
        if prefix in self.PREFIX2FROM:
            return self.PREFIX2FROM[prefix]
        for k, v in self.PREFIX2FROM.items():
            if code.upper().startswith(k.upper()):
                return v
        return ""

    # ------------------------------------------------------------ 登录态接口
    def userStatus(self):
        return {
            "logged_in": bool(self.access_token), "user": self.user,
            "has_refresh": bool(self.refresh_token), "login_failed": self._login_failed,
            "random_register": self.random_register, "pool_size": len(self._pool),
            "has_sec_token": bool(self._sec_token),
            "last_register_msg": getattr(self, "_last_reg_msg", ""),
        }

    def action(self, action):
        """login/logout/status/register/randomreg(换号重注册)/random。"""
        try:
            if isinstance(action, str):
                try:
                    obj = json.loads(action)
                except Exception:
                    obj = {"action": action}
            else:
                obj = action or {}
            if not isinstance(obj, dict):
                obj = {"action": str(obj)}
            act = str(obj.get("action") or obj.get("cmd") or obj.get("do") or "").lower()

            if act in ("register", "randomreg", "随机注册", "换号", "注册"):
                self.access_token = ""
                self.refresh_token = ""
                self._tried.clear()
                ok = self._bootstrap()
                return {"register": ok, "logged_in": bool(self.access_token),
                        "user": self.user, "msg": "已随机注册新号" if ok else "注册失败(可能被风控,请稍后重试)"}

            if act in ("random", "换号登录"):
                self.access_token = ""
                self._tried.clear()
                if self.random_account:
                    random.shuffle(self._pool)
                ok = self._login_next() or self._bootstrap()
                return {"login": ok, "logged_in": bool(self.access_token),
                        "user": self.user, "msg": "已换号" if ok else "换号失败"}

            if (obj.get("user") or obj.get("username") or obj.get("phone")) and \
               (obj.get("pass") or obj.get("password") or obj.get("pwd")):
                u = str(obj.get("user") or obj.get("username") or obj.get("phone"))
                p = str(obj.get("pass") or obj.get("password") or obj.get("pwd"))
                ok = self._login(u, p)
                return {"login": ok, "logged_in": bool(self.access_token),
                        "msg": "登录成功" if ok else "登录失败"}

            if act in ("login", "relogin", "重新登录", "登录"):
                if obj.get("host"):
                    self.hosts.insert(0, str(obj["host"]).rstrip("/"))
                ok = self._bootstrap() or self._login_next()
                return {"login": ok, "logged_in": bool(self.access_token),
                        "msg": "登录成功" if ok else "登录失败"}

            if act in ("logout", "退出", "退出登录"):
                self.access_token = ""
                self.refresh_token = ""
                self.token_expire = 0
                return {"logout": True, "msg": "已退出登录"}

            if act in ("status", "状态", ""):
                return self.userStatus()
        except Exception as e:
            return {"error": str(e)}
        return {}

    def localProxy(self, param):
        return None

    def destroy(self):
        pass
