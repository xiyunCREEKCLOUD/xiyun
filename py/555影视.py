# coding=utf-8
"""
目标站: 555电影 (555dy3.com)
站点: https://555dy3.com/
海洋CMS架构 - 修复数据抓取与播放解析
"""
import re
import sys
import json
import urllib.parse
from html import unescape
from bs4 import BeautifulSoup

sys.path.append('..')
from base.spider import Spider

class Spider(Spider):
    def init(self, extend=""):
        self.site_url = "https://555dy3.com"
        self.headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Referer': self.site_url,
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
            'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8'
        }
        self.categories = self._fetch_categories()

    def _fetch_categories(self):
        try:
            resp = self.fetch(self.site_url, headers=self.headers)
            if not resp:
                return self._default_categories()
            soup = BeautifulSoup(resp.text, 'html.parser')
            nav_links = soup.select('.navbar-items .navbar-item a.links, .navbar-items a.links')
            categories = []
            seen = set()
            exclude = ['首页', 'Netflix', '追剧周表', '今日更新', '专题列表', '排行榜', '回家地址', '午夜蓝光', '留言求片', 'APP']
            for a in nav_links:
                href = a.get('href', '')
                match = re.search(r'/vodtype/(\d+)\.html', href)
                if not match:
                    continue
                tid = match.group(1)
                name = a.get_text(strip=True)
                if not name or tid in seen or name in exclude:
                    continue
                seen.add(tid)
                categories.append({"type_id": tid, "type_name": name})
            if categories:
                return categories
        except Exception as e:
            print(f"[555电影] 获取分类失败: {e}")
        return self._default_categories()

    def _default_categories(self):
        return [
            {"type_id": "1", "type_name": "电影"},
            {"type_id": "2", "type_name": "连续剧"},
            {"type_id": "126", "type_name": "擦边短剧"},
            {"type_id": "4", "type_name": "动漫"},
            {"type_id": "3", "type_name": "综艺纪录"},
        ]

    def _fix_url(self, url):
        if not url:
            return ""
        url = unescape(str(url)).strip()
        if url.startswith("//"):
            return "https:" + url
        if not url.startswith("http"):
            return urllib.parse.urljoin(self.site_url + "/", url)
        return url

    def _parse_video_list(self, html):
        """兼容首页轮播(.banner[data-bg])、分类海报(.module-poster-item)、搜索卡片(.module-card-item)三种结构。"""
        if not html:
            return []
        soup = BeautifulSoup(html, 'html.parser')
        results = []
        seen = set()
        for a in soup.select('a[href*="/voddetail/"]'):
            href = a.get('href', '')
            vod_id = re.search(r'/voddetail/(\d+)\.html', href)
            if not vod_id:
                continue
            vid = vod_id.group(1)
            if vid in seen:
                continue
            seen.add(vid)

            classes = a.get('class', [])
            title = (a.get('title') or '').strip()
            pic = ''
            remark = ''

            # 首页轮播：<a class="banner lazyload-bg" data-bg="...">，标题在父级 .mobile-v-info
            if 'banner' in classes or a.get('data-bg'):
                pic = a.get('data-bg') or ''
                parent = a.parent
                if parent:
                    t = parent.select_one('.v-title')
                    if t and not title:
                        title = t.get_text(strip=True)
                    ins = parent.select_one('.v-ins')
                    if ins:
                        p = ins.select_one('p')
                        remark = p.get_text(strip=True) if p else ins.get_text(' ', strip=True)

            # 搜索卡片：<a class="module-card-item-poster">，标题在父级 .module-card-item-title
            elif 'module-card-item-poster' in classes:
                img = a.select_one('img')
                if img:
                    pic = img.get('data-original') or img.get('src') or ''
                note = a.select_one('.module-item-note')
                if note:
                    remark = note.get_text(strip=True)
                parent = a.parent
                if parent:
                    t = parent.select_one('.module-card-item-title')
                    if t and not title:
                        title = t.get_text(strip=True)
                    info = parent.select_one('.module-info-item-content')
                    if info and not remark:
                        remark = info.get_text(' ', strip=True)

            # 分类海报：<a class="module-poster-item" title="...">
            elif 'module-poster-item' in classes:
                img = a.select_one('img')
                if img:
                    pic = img.get('data-original') or img.get('src') or ''
                t = a.select_one('.module-poster-item-title')
                if t and not title:
                    title = t.get_text(strip=True)
                note = a.select_one('.module-item-note')
                if note:
                    remark = note.get_text(strip=True)

            # 通用兜底
            if not title:
                title = a.get_text(strip=True)
            if not pic:
                img = a.select_one('img')
                if img:
                    pic = img.get('data-original') or img.get('src') or ''
            if not pic:
                bg = re.search(r'url\(([^)]+)\)', a.get('style', ''))
                if bg:
                    pic = bg.group(1).strip('"').strip("'")
            if not pic:
                parent = a.parent
                for _ in range(3):
                    if not parent:
                        break
                    img = parent.select_one('img')
                    if img and (img.get('data-original') or img.get('src')):
                        pic = img.get('data-original') or img.get('src')
                        break
                    parent = parent.parent
            if not remark:
                parent = a.parent
                for _ in range(3):
                    if not parent:
                        break
                    note = parent.select_one('.module-item-note, .remarks, .pic-text, .desc')
                    if note:
                        remark = note.get_text(strip=True)
                        break
                    parent = parent.parent

            # 去掉搜索高亮标签残留
            title = re.sub(r'<[^>]+>', '', unescape(title)).strip()
            if not title or title == '播放':
                continue
            results.append({
                "vod_id": vid,
                "vod_name": title,
                "vod_pic": self._fix_url(pic),
                "vod_remarks": remark.strip()
            })
        return results

    def homeContent(self, filter):
        url = self.site_url + "/"
        resp = self.fetch(url, headers=self.headers)
        video_list = []
        if resp:
            video_list = self._parse_video_list(resp.text)
            video_list = video_list[:30]
        return {"class": self.categories, "list": video_list, "filters": {}}

    def homeVideoContent(self):
        return self.homeContent(False)

    def categoryContent(self, tid, pg, filter, extend):
        page = int(pg) if pg else 1
        tid = str(tid)
        # 海洋CMS 分类分页：/vodshow/{tid}-----------.html；第 n 页页码在第 8 段（索引8）
        def make_url(p):
            segs = [''] * 12
            segs[0] = tid
            if p > 1:
                segs[8] = str(p)
            return f"{self.site_url}/vodshow/{'-'.join(segs)}.html"

        url = make_url(page)
        resp = self.fetch(url, headers=self.headers)
        if not resp:
            return {"list": [], "page": page, "pagecount": 1, "limit": 24, "total": 0}
        html_text = resp.text
        video_list = self._parse_video_list(html_text)
        pagecount = page
        soup = BeautifulSoup(html_text, 'html.parser')
        nav = soup.select_one('#page') or soup
        nums = []
        for a in nav.select('a'):
            text = a.get_text(strip=True)
            title = a.get('title', '')
            if text.isdigit():
                nums.append(int(text))
            elif '尾页' in title:
                m = re.search(r'-(\d+)---\.html', a.get('href', ''))
                if m:
                    nums.append(int(m.group(1)))
        if nums:
            pagecount = max(nums)
        return {
            "list": video_list,
            "page": page,
            "pagecount": pagecount,
            "limit": 24,
            "total": pagecount * 24
        }

    def detailContent(self, ids):
        if not ids:
            return {"list": []}
        vod_id = ids[0]
        url = f"{self.site_url}/voddetail/{vod_id}.html"
        resp = self.fetch(url, headers=self.headers)
        if not resp:
            return {"list": []}
        soup = BeautifulSoup(resp.text, 'html.parser')
        title_elem = soup.select_one('h1') or soup.select_one('.vod-title')
        vod_name = title_elem.get_text(strip=True) if title_elem else vod_id

        # 海报
        vod_pic = ''
        img_elem = soup.select_one('.module-info-poster img, .vod-pic img, .detail-pic img, .cover img')
        if img_elem:
            vod_pic = img_elem.get('data-original') or img_elem.get('src') or ''
            vod_pic = self._fix_url(vod_pic)

        # 导演 / 主演 / 简介
        vod_actor = ''
        vod_director = ''
        vod_content = ''
        vod_area = ''
        vod_year = ''
        for item in soup.select('.module-info-item'):
            key_elem = item.select_one('.module-info-item-title')
            val_elem = item.select_one('.module-info-item-content')
            key = key_elem.get_text(strip=True).rstrip(':： ') if key_elem else ''
            value = val_elem.get_text(' ', strip=True).replace(' / ', ',').strip(' ,') if val_elem else ''
            if key == '导演' and not vod_director:
                vod_director = value
            elif key in ('主演', '演员') and not vod_actor:
                vod_actor = value
            elif key == '地区' and not vod_area:
                vod_area = value
            elif not key and len(value) > 30 and not vod_content:
                vod_content = value
        # 年份 / 地区标签
        tag_box = soup.select_one('.module-info-tag')
        if tag_box:
            for a in tag_box.select('a'):
                t = a.get_text(strip=True)
                if re.fullmatch(r'(19|20)\d{2}', t) and not vod_year:
                    vod_year = t
                elif t in ('大陆', '香港', '台湾', '美国', '日本', '韩国', '英国', '法国') and not vod_area:
                    vod_area = t
        if not vod_content:
            content_elem = soup.select_one('.vod-content, .detail-content, .desc')
            if content_elem:
                vod_content = content_elem.get_text(' ', strip=True)

        # 播放列表：线路名(.module-tab-item[data-dropdown-value]) 与 .module-play-list 按 DOM 顺序对应
        tabs = [x.get('data-dropdown-value') for x in soup.select('.module-tab-item[data-dropdown-value]')]
        play_blocks = soup.select('.module-play-list')
        play_from_list = []
        play_url_list = []
        for idx, block in enumerate(play_blocks):
            episodes = []
            for a in block.select('a[href*="/vodplay/"]'):
                href = a.get('href', '')
                ep_name = a.get_text(strip=True) or '播放'
                ep_name = re.sub(r'[\r\n#$]+', ' ', ep_name).strip()
                full_url = self._fix_url(href)
                episodes.append(f"{ep_name}${full_url}")
            if episodes:
                line_name = tabs[idx] if idx < len(tabs) else f"线路{idx+1}"
                if line_name in play_from_list:
                    line_name = f"{line_name} ({idx+1})"
                play_from_list.append(line_name)
                play_url_list.append('#'.join(episodes))
        if not play_url_list:
            all_links = soup.select('a[href*="/vodplay/"]')
            if all_links:
                episodes = []
                for a in all_links:
                    href = a.get('href', '')
                    ep_name = a.get_text(strip=True) or f"第{len(episodes)+1}集"
                    episodes.append(f"{ep_name}${self._fix_url(href)}")
                if episodes:
                    play_from_list.append('默认线路')
                    play_url_list.append('#'.join(episodes))
        vod_play_from = '$$$'.join(play_from_list) if play_from_list else '默认源'
        vod_play_url = '$$$'.join(play_url_list) if play_url_list else f"播放${vod_id}"
        return {"list": [{
            "vod_id": vod_id,
            "vod_name": vod_name,
            "vod_pic": vod_pic,
            "vod_content": vod_content,
            "vod_actor": vod_actor,
            "vod_director": vod_director,
            "vod_area": vod_area,
            "vod_year": vod_year,
            "vod_play_from": vod_play_from,
            "vod_play_url": vod_play_url
        }]}

    def searchContent(self, key, quick, pg="1"):
        page = int(pg) if pg else 1
        encoded_key = urllib.parse.quote(str(key))
        url = f"{self.site_url}/vodsearch/{encoded_key}{'-' * 13}.html"
        if page > 1:
            url = url[:-5] + f"{page}{'-' * 3}.html"
        resp = self.fetch(url, headers=self.headers)
        if not resp:
            return {"list": [], "page": page, "pagecount": 1, "limit": 24, "total": 0}
        video_list = self._parse_video_list(resp.text)
        return {"list": video_list, "page": page, "pagecount": 1, "limit": 24, "total": len(video_list)}

    # ================= 增强播放解析 =================
    def playerContent(self, flag, id, vipFlags):
        """
        递归解析播放地址，支持：
        - player_aaaa.link 跳转
        - iframe 深度递归
        - video / source 标签提取
        - 直接匹配 m3u8 / mp4
        - 最大递归深度 8
        """
        play_url = self._fix_url(id)

        if re.search(r'\.(m3u8|mp4|flv)(\?|$)', play_url, re.I):
            return {"parse": 0, "url": play_url, "header": self.headers}

        headers = dict(self.headers)
        headers['Referer'] = self.site_url + '/'
        max_depth = 8

        def _extract(url, depth):
            if depth > max_depth:
                return None
            if re.search(r'\.(m3u8|mp4|flv)(\?|$)', url, re.I):
                return url

            resp = self.fetch(url, headers=headers)
            if not resp:
                return None
            html = resp.text

            # 1. 提取 player_aaaa={...}（本站无 var、无分号，用 raw_decode 解析）
            m = re.search(r'player_[a-zA-Z0-9_]+\s*=\s*', html)
            if m:
                try:
                    data, _ = json.JSONDecoder().raw_decode(html[m.end():])
                    url_val = str(data.get('url') or '').replace('\\/', '/')
                    encrypt = str(data.get('encrypt') or '0')
                    if encrypt == '1':
                        url_val = urllib.parse.unquote(url_val)
                    elif encrypt == '2':
                        import base64
                        url_val = urllib.parse.unquote(base64.b64decode(url_val).decode('utf-8'))
                    if url_val:
                        if re.search(r'\.(m3u8|mp4|flv)(\?|$)', url_val, re.I):
                            return url_val
                        next_url = self._fix_url(url_val)
                        if next_url and next_url != url:
                            return _extract(next_url, depth + 1)
                    link = str(data.get('link') or '')
                    if link:
                        next_url = self._fix_url(link)
                        if next_url and next_url != url:
                            return _extract(next_url, depth + 1)
                except Exception as e:
                    print(f"[555电影] 解析 player_aaaa 失败: {e}")

            # 2. 查找 iframe（递归）
            iframe = re.search(r'<iframe[^>]+src="([^"]+)"', html)
            if iframe:
                iframe_url = self._fix_url(iframe.group(1))
                if iframe_url and iframe_url != url:
                    return _extract(iframe_url, depth + 1)

            # 3. 查找 video / source 标签
            video_src = re.search(r'<video[^>]+src="([^"]+)"', html)
            if video_src:
                return video_src.group(1)
            source_src = re.search(r'<source[^>]+src="([^"]+)"', html)
            if source_src:
                return source_src.group(1)

            # 4. 直接匹配 m3u8
            m3u8 = re.search(r'(https?://[^\s"\']+\.m3u8[^\s"\']*)', html)
            if m3u8:
                return m3u8.group(1)

            # 5. 其他常见播放变量
            var_patterns = [
                r'var\s+playurl\s*=\s*["\']([^"\']+)["\']',
                r'var\s+url\s*=\s*["\']([^"\']+)["\']',
                r'var\s+video\s*=\s*["\']([^"\']+)["\']',
                r'var\s+src\s*=\s*["\']([^"\']+)["\']',
            ]
            for pat in var_patterns:
                match = re.search(pat, html, re.I)
                if match:
                    p = match.group(1)
                    if re.search(r'\.(m3u8|mp4|flv)', p, re.I):
                        return p

            # 6. 页面中还有 <a> 指向 /vodplay/，尝试递归
            next_links = re.findall(r'<a[^>]+href="([^"]*\/vodplay\/[^"]+)"', html)
            for nl in next_links:
                next_url = self._fix_url(nl)
                if next_url and next_url != url:
                    result = _extract(next_url, depth + 1)
                    if result:
                        return result

            return None

        final_url = _extract(play_url, 0)

        if final_url:
            final_url = self._fix_url(final_url)
            if re.search(r'\.(m3u8|mp4|flv)', final_url, re.I):
                return {"parse": 0, "url": final_url, "header": headers}
            else:
                return self.playerContent(flag, final_url, vipFlags)

        return {"parse": 1, "url": play_url, "header": headers}
