# -*- coding: utf-8 -*-
# 微光影视 OK影视爬虫插件（带筛选分类）
# 基于 APK 静态逆向分析编写，未运行 APK、未实测服务端响应。
#
# 静态确认的接口（全部 GET，无签名、无登录，请求头仅 UA + Accept）：
#   基础地址: https://v.wgapi.cn/api_proxy?do={action}&...
#   分类: do=classes                      -> 裸数组 [{type_id,type_name,type_pid,type_sort,type_img}]
#   列表: do=list&tid={id}&page={n}       -> {list:[Vod], total, pagecount}
#   推荐: do=section&tid={id}&limit={n}   -> 裸数组 [Vod]
#   详情: do=detail&id={vod_id}           -> Vod 对象本身
#   搜索: do=search&wd={关键词}&page={n}  -> {list,total,pagecount}
#
# 筛选说明：App 唯一的筛选是子分类标签（type_pid 指向顶级分类），
# 没有地区/年份/排序/语言筛选参数。本插件把子分类映射为 OK影视
# homeContent 的 filters，选中后以子类 id 作为 tid 请求列表，
# “全部”即父分类 id 本身。
#
# 待实测确认：do=classes 的实际分类树、列表每页条数、
# vod_pic 与剧集 url 是否均为直链。

import re

import requests
from requests.adapters import HTTPAdapter
from requests.packages.urllib3.util.retry import Retry

requests.packages.urllib3.disable_warnings()

from base.spider import Spider


class Spider(Spider):
    def getName(self):
        return "微光影视"

    def init(self, extend=""):
        super().init(extend)
        self.base_url = "https://v.wgapi.cn/api_proxy"
        if extend and str(extend).strip().startswith(("http://", "https://")):
            self.base_url = str(extend).strip().rstrip("/")
        # 与 App 一致的请求头；App 无签名/登录拦截器
        self.headers = {
            "User-Agent": "WGTV/1.0 (Android TV)",
            "Accept": "application/json",
        }
        self.play_headers = {
            "User-Agent": (
                "Mozilla/5.0 (Linux; U; Android; WGMobile) AppleWebKit/537 "
                "(KHTML, like Gecko) Chrome/75 Safari/537"
            ),
            "Accept": "*/*",
        }
        self.sess = requests.Session()
        retry = Retry(total=3, backoff_factor=1, status_forcelist=[500, 502, 503, 504])
        self.sess.mount("https://", HTTPAdapter(max_retries=retry))
        self.sess.mount("http://", HTTPAdapter(max_retries=retry))
        # App 硬编码的顶级分类（do=classes 拉取失败时兜底）
        self.fallback_classes = [
            {"type_name": "电影", "type_id": "1"},
            {"type_name": "剧集", "type_id": "2"},
            {"type_name": "综艺", "type_id": "3"},
            {"type_name": "动漫", "type_id": "4"},
        ]

    # ---------------- 接口请求 ----------------
    def api(self, action, params=None, timeout=15):
        """GET 请求，返回解析后的 JSON；失败返回 None 并打印诊断日志。"""
        query = {"do": action}
        if params:
            query.update(params)
        try:
            res = self.sess.get(
                self.base_url,
                params=query,
                headers=self.headers,
                timeout=timeout,
                verify=False,  # App 使用宽松证书校验，服务端证书可能有兼容问题
            )
            try:
                data = res.json()
            except Exception:
                print(
                    f"[微光影视] do={action} -> HTTP {res.status_code}, "
                    f"非JSON响应: {res.text[:120]!r}"
                )
                return None
            if isinstance(data, dict):
                shape = f"dict keys={list(data.keys())[:8]}"
            elif isinstance(data, list):
                shape = f"list len={len(data)}"
            else:
                shape = type(data).__name__
            print(f"[微光影视] do={action} -> HTTP {res.status_code}, {shape}")
            return data
        except Exception as e:
            print(f"[微光影视] do={action} -> 请求异常: {type(e).__name__}: {e}")
            return None

    @staticmethod
    def safe_int(value, default=0):
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def actor_text(item):
        actor = item.get("vod_actor", "")
        if isinstance(actor, list):
            return ",".join(str(a) for a in actor if a)
        return str(actor or "")

    def to_vod(self, item):
        # 注意：不要返回 style 字典，OK影视/TVBox 的 Vod.style 为字符串类型，
        # 返回 JSON 对象会导致反序列化失败，首页列表为空。
        return {
            "vod_id": str(item.get("vod_id", "") or ""),
            "vod_name": str(item.get("vod_name", "") or ""),
            "vod_pic": str(item.get("vod_pic", "") or ""),
            "vod_remarks": str(item.get("vod_remarks", "") or ""),
            "vod_year": str(item.get("vod_year", "") or ""),
            "vod_area": str(item.get("vod_area", "") or ""),
            "vod_actor": self.actor_text(item),
            "type_name": str(item.get("type_name", "") or ""),
        }

    @staticmethod
    def as_list(data):
        """兼容裸数组与 {list:[...]} / {data:[...]} 包装两种响应。"""
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            for key in ("list", "data", "items"):
                if isinstance(data.get(key), list):
                    return data[key]
            if data.get("vod_id"):
                return [data]
        return []

    @staticmethod
    def sort_key(cls):
        try:
            return (0, float(cls.get("type_sort")))
        except (TypeError, ValueError):
            return (1, str(cls.get("type_sort", "")))

    # ---------------- 首页与筛选分类 ----------------
    def homeContent(self, filter):
        data = self.as_list(self.api("classes"))
        classes, filters = [], {}
        if data:
            tops = [
                c for c in data
                if self.safe_int(c.get("type_pid", 0), 0) == 0
            ]
            tops.sort(key=self.sort_key)
            for top in tops:
                top_id = str(top.get("type_id", "") or "")
                if not top_id or not top.get("type_name"):
                    continue
                classes.append(
                    {"type_name": str(top["type_name"]), "type_id": top_id}
                )
                children = [
                    c
                    for c in data
                    if str(c.get("type_pid", "") or "") == top_id
                    and c.get("type_name")
                ]
                children.sort(key=self.sort_key)
                if children:
                    values = [{"n": "全部", "v": top_id}]
                    values += [
                        {"n": str(c["type_name"]), "v": str(c.get("type_id", "") or "")}
                        for c in children
                    ]
                    filters[top_id] = [
                        {"key": "tid", "name": "分类", "value": values}
                    ]
        if not classes:
            classes = self.fallback_classes

        result = {
            "class": classes,
            "list": self.homeVideoContent().get("list", []),
        }
        if filters:
            result["filters"] = filters
        return result

    def homeVideoContent(self):
        # 与 App 一致：对顶级分类 1-4 各取 section limit=10 合并去重
        videos, seen = [], set()
        for tid in ("1", "2", "3", "4"):
            data = self.as_list(self.api("section", {"tid": tid, "limit": 10}))
            if data:
                for item in data:
                    vod = self.to_vod(item)
                    if vod["vod_id"] and vod["vod_id"] not in seen:
                        seen.add(vod["vod_id"])
                        videos.append(vod)
        return {"list": videos}

    # ---------------- 分类列表（含筛选） ----------------
    def categoryContent(self, tid, pg, filter, extend):
        pg = int(pg) if str(pg).isdigit() else 1
        # 筛选选中子分类时，extend["tid"] 为子类 id，覆盖父分类
        real_tid = str((extend or {}).get("tid") or tid)
        data = self.api("list", {"tid": real_tid, "page": pg})
        return self.list_result(data, pg)

    def list_result(self, data, pg):
        video_list, total, pagecount = [], 0, pg
        if isinstance(data, dict):
            video_list = [self.to_vod(i) for i in self.as_list(data)]
            total = self.safe_int(data.get("total", 0), 0)
            pagecount = self.safe_int(data.get("pagecount", pg), pg) or pg
        elif isinstance(data, list):
            video_list = [self.to_vod(i) for i in data]
            total = len(video_list)
        return {
            "list": video_list,
            "page": pg,
            "pagecount": max(pagecount, pg),
            "limit": len(video_list) if video_list else 20,
            "total": total,
        }

    # ---------------- 详情 ----------------
    def detailContent(self, ids):
        vod_id = str(ids[0]).strip() if ids else ""
        if not vod_id:
            return {"list": [{"vod_name": "视频ID为空"}]}
        data = self.api("detail", {"id": vod_id})
        if not isinstance(data, dict) or not data:
            return {"list": [{"vod_id": vod_id, "vod_name": "视频详情获取失败"}]}

        play_url = str(data.get("vod_play_url", "") or "")
        play_from = str(data.get("vod_play_from", "") or "")
        if play_url and not play_from:
            # 线路名为空时按 App 的显示方式补“线路1、线路2…”
            count = len(play_url.split("$$$"))
            play_from = "$$$".join(f"线路{i + 1}" for i in range(count))

        detail = self.to_vod(data)
        detail.update(
            {
                "vod_director": str(data.get("vod_director", "") or ""),
                "vod_content": str(data.get("vod_content", "") or ""),
                "vod_play_from": play_from,
                "vod_play_url": play_url,
            }
        )
        return {"list": [detail]}

    # ---------------- 搜索 ----------------
    def searchContent(self, key, quick, pg=1):
        pg = int(pg) if str(pg).isdigit() else 1
        data = self.api("search", {"wd": str(key).strip(), "page": pg})
        return self.list_result(data, pg)

    # ---------------- 播放解析 ----------------
    def playerContent(self, flag, id, vipFlags):
        play_url = str(id).split("$", 1)[-1].strip()
        if not play_url:
            return {"parse": 0, "url": "", "header": self.play_headers}
        # App 无解析接口，剧集地址直接播放；直链 parse=0，非直链交回网页解析
        is_direct = bool(
            re.search(r"\.(m3u8|mp4|flv|mkv)(\?|$)", play_url, re.I)
        )
        return {
            "parse": 0 if is_direct else 1,
            "url": play_url,
            "header": self.play_headers,
        }