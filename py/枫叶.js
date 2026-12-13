import cheerio from 'assets://js/lib/cheerio.min.js';

/* ============================================================================
 * 枫叶4K影院 —— TVBox / 影视仓 JS 源(修复版)
 *
 * 修复要点
 *  1. 域名池换成官方发布页(vip1949.com)公布的现行域名,去掉已死的 gzwlr.com
 *     → 支持 init(ext) 自定义 / 多域名自动轮换
 *  2. 站点路径前缀(cupfox-list / type / search / label)改为「从首页动态探测」
 *     → 同一套代码适配 cupfox / sts / zp 三套模板
 *  3. 播放链路是本次修复的重点:
 *     a) 站点输出的是 `player_aaaa={...}`(没有 var),原正则 /var\s+player_aaaa/
 *        永远匹配不到 → 播放地址恒为空,必然播放失败
 *     b) 解析站必须带 Referer(播放页),否则返回百度落地页,拿不到 data-te
 *     c) mplayer.php 路径是 .../player/mplayer.php(单斜杠)
 *     d) 解析域名按 player_aaaa.from 查表,不再硬编码
 *     e) 自营线路(from 为 rym3u8/ruyi/1080zy* 等)本身就是 m3u8 直链,不过解析
 *  4. 详情页:线路与集数按容器 1:1 输出(原代码 tab 与 anthology-list-box
 *     数量不一致却按下标配对,导致第 3/4 条线路整体错位);集数正序;多线路全保留
 *  5. 搜索:关键词做 encodeURIComponent(原来直接拼裸中文);多域名轮询;
 *     若站点搜索页被人机验证拦下,自动降级为「专题(label)索引搜索」
 *  6. 分类/专题页被拦时自动换域名;全部被拦时优雅降级,不再返回脏数据
 *
 * 说明:该站对 /type/* 与 /search/* 路由启用了图形验证码(「系统安全验证」)。
 * 本源不做任何验证码绕过,只做「换域名 + 降级」处理。
 * ========================================================================== */

/* ---------------------------------------------------------------- 域名池 */
/* 顺序有讲究:zzztool(官方主,zp 模板)与 cd-zj(cupfox 模板)都带苹果CMS 的
 * MacPlayer(播放页有 player_aaaa),能走通「解析站 → 直链」;
 * cadkssb(sts 模板)是自研播放器(播放页没有 player_aaaa),只能浏览不能直接播,
 * 放在最后兜底,播放时本源会自动换域名重试。 */
const DEFAULT_SITES = [
    'https://www.zzztool.com',   // 官方主域名(zp 模板,可播)
    'https://www.cd-zj.com',     // 历史域名(cupfox 模板,可播)
    'https://www.cadkssb.com'    // 官方备用域名(sts 模板,自研播放器)
];

const appConfig = {
    siteName: "枫叶4k影院",
    sites: DEFAULT_SITES.slice(),
    siteUrl: DEFAULT_SITES[0],
    // label 深度搜索:每个专题最多翻多少页(可由 init(ext) 覆盖)
    deepPages: 20,
    // 单次搜索最多返回多少条
    searchLimit: 60,
    // RSS 索引路: 最多抓多少条详情页取标题
    rssLimit: 60
};

const UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36";

/* ------------------------------------------- 站点解析线路表(playerconfig.js) */
/* key = player_aaaa.from , value = 解析接口前缀 */
const PARSE_API = {
    co: 'https://zsmyyrv.hzqingshan.com/player/',
    BBA: 'https://zsmyyrv.hzqingshan.com/player/',
    vwnet: 'https://zsmyyrv.hzqingshan.com/player/',
    YYNB: 'https://zsmyyrv.hzqingshan.com/player/',
    JD4K: 'https://fgsrg.hzqingshan.com/player/',
    JD2K: 'https://fgsrg.hzqingshan.com/player/',
    qiyi: 'https://zzrs.mfdyvip.com/player/',
    bilibili: 'https://zzrs.mfdyvip.com/player/',
    qq: 'https://zzrs.mfdyvip.com/player/',
    youku: 'https://zzrs.mfdyvip.com/player/'
};

/* 自营线路:本身就是 m3u8 直链,不需要解析 */
const DIRECT_FROM = ['rym3u8', 'ruyi', '1080zy', '1080zyk', 'dyttm3u8'];

/* ==================================================================== 工具 */

function isCaptcha(html) {
    return !!html && html.indexOf('系统安全验证') >= 0;
}

function isDeadPage(html) {
    if (!html) return true;
    return html.indexOf('网站改版升级中') >= 0 || html.indexOf('敬请期待') >= 0;
}

function baseHeaders(ref) {
    return {
        'User-Agent': UA,
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
        'Accept-Language': 'zh-CN,zh;q=0.9',
        'Referer': ref || (appConfig.siteUrl + '/')
    };
}

async function reqText(url, opts) {
    opts = opts || {};
    const headers = baseHeaders(opts.referer);
    const h = opts.headers || {};
    for (const k in h) headers[k] = h[k];
    const arg = { method: opts.method || 'GET', headers: headers };
    if (opts.body) arg.body = opts.body;
    if (opts.data) arg.data = opts.data;
    const r = await req(url, arg);
    return (r && r.content) ? r.content : '';
}

/* POST 表单:影视仓不同版本对 body / data 的处理不一致,两种都试 */
async function postForm(url, fields, referer) {
    const body = Object.keys(fields).map(function (k) {
        return encodeURIComponent(k) + '=' + encodeURIComponent(fields[k]);
    }).join('&');
    let last = '';
    try {
        last = await reqText(url, {
            method: 'POST', referer: referer, body: body,
            headers: { 'Content-Type': 'application/x-www-form-urlencoded' }
        });
        if (last && last.indexOf('"url"') >= 0) return last;
    } catch (e) { last = ''; }
    try {
        const alt = await reqText(url, {
            method: 'POST', referer: referer, data: body,
            headers: { 'Content-Type': 'application/x-www-form-urlencoded' }
        });
        if (alt) return alt;
    } catch (e) { /* ignore */ }
    return last;
}

/* ========================================================== 站点画像探测 */
/* 每个域名缓存一份:搜索前缀 / 分类前缀 / label 专题 / 末页页码 */
const profiles = {};

async function getProfile(site) {
    if (profiles[site]) return profiles[site];
    const p = { searchPrefix: null, typePrefix: null, labels: [], maxPage: 1, ok: false };
    let html = '';
    try {
        html = await reqText(site + '/', { referer: site + '/' });
    } catch (e) {
        return p;
    }
    if (!html || isCaptcha(html) || isDeadPage(html)) return p;

    const $ = cheerio.load(html);

    /* 搜索前缀:从搜索表单的 action 里取,如 /search/-------------.html -> /search */
    $('form').each(function (i, el) {
        const action = $(el).attr('action') || '';
        const m = action.match(/^(\/[^\/?#]*)\/-+-*\.html/);
        if (m && p.searchPrefix === null) {
            const hasWd = $(el).find('input[name="wd"]').length > 0 ||
                $(el).find('input[name="keyword"]').length > 0;
            if (hasWd || action.indexOf('-') >= 0) p.searchPrefix = m[1];
        }
    });
    if (!p.searchPrefix) {
        const m = html.match(/action="(\/[^\/?#"]+)\/-+-*\.html"/);
        if (m) p.searchPrefix = m[1];
    }
    if (!p.searchPrefix) p.searchPrefix = '/search';

    /* 分类前缀:优先 /type/{id}.html,其次模板自己的 list 前缀 */
    if (/\/type\/\d+\.html/.test(html)) p.typePrefix = '/type';
    else {
        const m = html.match(/\/(cupfox-list|sts-list|list)\//);
        if (m) p.typePrefix = '/' + m[1];
    }

    /* label 专题 */
    const tags = [];
    const re = /\/label\/([A-Za-z0-9_\-]+)\.html/g;
    let mm;
    while ((mm = re.exec(html)) !== null) {
        if (tags.indexOf(mm[1]) < 0) tags.push(mm[1]);
    }
    p.labels = tags;

    /* 末页页码:分页条里一般直接带最后一页 */
    let maxPage = 1;
    const re2 = /\/label\/[A-Za-z0-9_\-]+\/page\/(\d+)\.html/g;
    while ((mm = re2.exec(html)) !== null) {
        const n = parseInt(mm[1], 10);
        if (n > maxPage) maxPage = n;
    }
    p.maxPage = maxPage;
    p.ok = true;
    profiles[site] = p;
    return p;
}

/* 按域名顺序尝试,自动跳过被验证码 / 已下线的域名 */
async function fetchFirst(paths, opts) {
    opts = opts || {};
    for (let i = 0; i < appConfig.sites.length; i++) {
        const site = appConfig.sites[i];
        for (let j = 0; j < paths.length; j++) {
            const raw = paths[j];
            const url = raw.indexOf('http') === 0 ? raw : site + raw;
            try {
                const html = await reqText(url, {
                    referer: site + '/',
                    method: opts.method,
                    headers: opts.headers,
                    body: opts.body,
                    data: opts.data
                });
                if (!html) continue;
                if (isCaptcha(html)) {
                    console.warn('[枫叶] 命中人机验证,跳过:', url);
                    continue;
                }
                if (isDeadPage(html)) {
                    console.warn('[枫叶] 域名已下线,跳过:', url);
                    continue;
                }
                return { html: html, url: url, site: site };
            } catch (e) {
                console.warn('[枫叶] 请求失败:', url, e && e.message);
            }
        }
    }
    return null;
}

/* ============================================================ 列表页解析 */
/* 同时兼容 cupfox/sts(a.public-list-exp) 与 zp(.module-card-item) 两套模板 */
function parseCards(html, site) {
    const $ = cheerio.load(html);
    const out = [];
    const seen = {};

    /* --- cupfox / sts --- */
    $('a.public-list-exp').each(function (i, el) {
        const a = $(el);
        const href = a.attr('href') || '';
        const name = (a.attr('title') || a.find('img').attr('alt') || '').trim();
        if (!href || !name) return;
        const box = a.closest('div');
        let pic = a.find('img').attr('data-src') || a.find('img').attr('src') || '';
        if (pic && pic.indexOf('data:image') === 0) pic = '';
        const tag = box.find('.public-prt-g').first().text().trim();
        const upd = box.find('.ft2').first().text().trim();
        let remark = [tag, upd].filter(function (x) { return !!x; }).join(' ').trim();
        const key = href + '|' + name;
        if (seen[key]) return;
        seen[key] = 1;
        out.push({
            vod_id: href,
            vod_name: name,
            vod_pic: pic,
            vod_remarks: remark
        });
    });

    /* --- zp --- */
    if (out.length === 0) {
        $('.module-card-item').each(function (i, el) {
            const box = $(el);
            const a = box.find('a.module-card-item-poster').first();
            const href = a.attr('href') || box.find('a[href*="/detail/"]').first().attr('href') || '';
            const titleEl = box.find('.module-card-item-title').first();
            let name = titleEl.text().trim();
            if (!name) name = (a.find('img').attr('alt') || '').trim();
            if (!href || !name) return;
            let pic = box.find('img').attr('data-src') || box.find('img').attr('src') || '';
            if (pic && pic.indexOf('data:image') === 0) pic = '';
            const cls = box.find('.module-card-item-class').first().text().trim();
            const note = box.find('.module-item-note').first().text().trim();
            const ver = box.find('.module-item-version-left').first().text().trim();
            const remark = [ver, cls, note].filter(function (x) { return !!x; }).join(' ').trim();
            const key = href + '|' + name;
            if (seen[key]) return;
            seen[key] = 1;
            out.push({
                vod_id: href,
                vod_name: name,
                vod_pic: pic,
                vod_remarks: remark
            });
        });
    }
    return out;
}

/* 从分页条里推总页数 */
function guessPageCount(html) {
    let maxPage = 1;
    let mm;
    const re = /\/page\/(\d+)\.html/g;
    while ((mm = re.exec(html)) !== null) {
        const n = parseInt(mm[1], 10);
        if (n > maxPage) maxPage = n;
    }
    const re2 = /[?&]page=(\d+)/g;
    while ((mm = re2.exec(html)) !== null) {
        const n = parseInt(mm[1], 10);
        if (n > maxPage) maxPage = n;
    }
    const tip = html.match(/(\d+)\s*\/\s*(\d+)\s*页/);
    if (tip) {
        const n = parseInt(tip[2], 10);
        if (n > maxPage) maxPage = n;
    }
    return maxPage;
}

/* ============================================================ 详情页解析 */
/* 三套模板通用:
 *   cupfox(cd-zj)  .slide-info-title / .slide-info 的 "主演：" 文本 / .detail-pic img
 *   sts(cadkssb)    <li><em>片名：</em><span>…</span></li>
 *   zp(zzztool)     h1 / .module-info-item-title + .module-info-item-content
 */
function parseDetail(html) {
    const $ = cheerio.load(html);
    const kv = {};

    /* --- zp:标题-内容 对 --- */
    $('.module-info-item').each(function (i, el) {
        const k = $(el).find('.module-info-item-title').first().text().replace(/[:：]\s*$/, '').trim();
        const v = $(el).find('.module-info-item-content').first().text().trim();
        if (k && v && kv[k] === undefined) kv[k] = v;
    });

    /* --- cupfox: .slide-info 里的 "主演：…" --- */
    $('.slide-info').each(function (i, el) {
        const t = $(el).text();
        const m = t.match(/^\s*(导演|主演|更新|连载|状态|片名)\s*[:：]\s*([\s\S]*)$/);
        if (m && kv[m[1]] === undefined) kv[m[1]] = m[2].trim();
    });

    /* --- sts: <li><em>片名：</em>藏海传</li>(值可能是裸文本,不一定在 span 里) --- */
    $('li').each(function (i, el) {
        const em = $(el).find('em').first();
        if (!em.length) return;
        const k = em.text().replace(/[:：]\s*$/, '').trim();
        /* 去掉所有子元素后剩下的文本 = em 之外的裸文本 */
        const v = $(el).clone().children().remove().end().text().trim();
        if (k && v && kv[k] === undefined) kv[k] = v;
    });

    /* --- 剧名 --- */
    let vod_name = '';
    const h1 = $('h1').first().text().trim();
    if (h1) vod_name = h1;
    if (!vod_name) vod_name = $('.slide-info-title').first().text().trim();
    if (!vod_name && kv['片名']) vod_name = kv['片名'];
    if (!vod_name) {
        const t = ($('title').text() || '').match(/《(.+?)》/);
        vod_name = t ? t[1] : ($('title').text() || '').trim();
    }

    /* --- 封面 --- */
    let imgSrc = $('.detail-pic img').attr('data-src') || $('.detail-pic img').attr('src') || '';
    if (!imgSrc) imgSrc = $('.module-info-poster img').attr('data-src') || $('.module-info-poster img').attr('src') || '';
    if (!imgSrc) imgSrc = $('.module-item-cover img').attr('data-src') || $('.module-item-cover img').attr('src') || '';
    if (!imgSrc) {
        const f = $('img[data-src]').first();
        if (f.length) imgSrc = f.attr('data-src') || '';
    }
    if (imgSrc && imgSrc.indexOf('data:image') === 0) imgSrc = '';

    /* --- 主演 / 备注 / 简介 --- */
    let vod_actor = kv['主演'] || '';
    if (!vod_actor) {
        const m = html.match(/主演\s*[:：][\s\S]{0,10}?<span[^>]*>([\s\S]{0,160}?)<\/span>/);
        if (m) vod_actor = m[1].replace(/<[^>]+>/g, '').trim();
    }
    let vod_remarks = kv['连载'] || kv['状态'] || kv['更新'] || '';
    let vod_content = $('.card-text').first().text().trim();
    if (!vod_content) vod_content = $('#height_limit').text().trim();
    if (!vod_content) vod_content = $('.module-info-item-introduction').first().text().trim();
    if (!vod_content) vod_content = $('.module-info-item-content').last().text().trim();

    /* ---- 线路名(tab) ---- */
    const tabs = [];
    $('.anthology-tab .swiper-slide').each(function (i, el) {
        const t = $(el).text().replace(/\s+/g, ' ').trim();
        if (t) tabs.push(t.replace(/\s*[（(]?\d+[)）]?\s*$/, '').trim());
    });
    if (tabs.length === 0) {
        $('.mx-anthology-tab-label').each(function (i, el) {
            const t = $(el).text().trim();
            if (t) tabs.push(t);
        });
    }

    /* ---- 集数组 ---- */
    const groups = [];
    $('.anthology-list-box').each(function (i, el) {
        const eps = [];
        $(el).find('a[href*="/play/"]').each(function (j, ep) {
            const href = $(ep).attr('href') || '';
            const nm = ($(ep).text() || '').trim() || ($(ep).attr('title') || '').trim();
            if (href) eps.push({ name: nm, href: href });
        });
        groups.push(eps);
    });
    if (groups.length === 0) {
        $('.mx-anthology-panel').each(function (i, el) {
            const eps = [];
            $(el).find('a[href*="/play/"]').each(function (j, ep) {
                const href = $(ep).attr('href') || '';
                const nm = ($(ep).text() || '').trim() || ($(ep).attr('title') || '').trim();
                if (href) eps.push({ name: nm, href: href });
            });
            groups.push(eps);
        });
    }

    /* 只保留有内容的线路,并把线路名按顺序配对 */
    const lines = [];
    const plays = [];
    for (let i = 0; i < groups.length; i++) {
        if (!groups[i].length) continue;
        let nm = (tabs[i] || '').trim();
        if (!nm) {
            /* 名字对不上就从播放链接里取 sid 兜底 */
            const m = (groups[i][0].href || '').match(/-(\d+)-\d+\.html/);
            nm = m ? ('线路' + m[1]) : ('线路' + (i + 1));
        }
        lines.push(nm);
        plays.push(groups[i]);
    }

    /* 集数倒序 → 正序(站点就是倒序排的) */
    for (let i = 0; i < plays.length; i++) plays[i].reverse();

    return {
        vod_name: vod_name,
        vod_pic: imgSrc,
        vod_actor: vod_actor,
        vod_remarks: vod_remarks,
        vod_content: vod_content,
        lines: lines,
        plays: plays
    };
}

/* ============================================================ 播放链路 */

/* 站点输出形如:player_aaaa={"flag":"play",...,"vod_data":{...},"url":"co_xxx","from":"co",...}
 * 注意 vod_data 是嵌套对象,正则非贪婪会在第一个 } 处截断 → 这里做括号配对扫描 */
function parsePlayerData(html) {
    if (!html) return null;
    const idx = html.indexOf('player_aaaa');
    if (idx < 0) return null;
    const eq = html.indexOf('=', idx);
    if (eq < 0) return null;
    let i = eq + 1;
    while (i < html.length && /\s/.test(html.charAt(i))) i++;
    if (html.charAt(i) !== '{') return null;

    let depth = 0, inStr = false, esc = false, end = -1;
    for (let k = i; k < html.length; k++) {
        const c = html.charAt(k);
        if (inStr) {
            if (esc) esc = false;
            else if (c === '\\') esc = true;
            else if (c === '"') inStr = false;
            continue;
        }
        if (c === '"') { inStr = true; continue; }
        if (c === '{') depth++;
        else if (c === '}') {
            depth--;
            if (depth === 0) { end = k; break; }
        }
    }
    if (end < 0) return null;
    try {
        const d = JSON.parse(html.slice(i, end + 1));
        return {
            url: String(d.url || ''),
            from: String(d.from || ''),
            sid: d.sid,
            nid: d.nid,
            encrypt: d.encrypt
        };
    } catch (e) {
        console.warn('[枫叶] player_aaaa 解析失败:', e && e.message);
        return null;
    }
}

/* 用解析站换直链:必须带 Referer(播放页),否则会被降级成百度落地页 */
const parseCache = {};   /* token → {t, url} 解析结果缓存(直链带 auth_key, 短 TTL) */

async function resolveByParse(apiBase, tokenUrl, referer) {
    const ck = parseCache[apiBase + '|' + tokenUrl];
    if (ck && (Date.now() - ck.t) < 60000) return ck.url;
    let html = '';
    try {
        html = await reqText(apiBase + '?url=' + encodeURIComponent(tokenUrl), { referer: referer });
    } catch (e) {
        return '';
    }
    if (!html || html.indexOf('player-data') < 0) {
        console.warn('[枫叶] 解析页未返回 player-data,可能被降级到落地页');
        return '';
    }
    const $ = cheerio.load(html);
    const te = $('#player-data').attr('data-te');
    if (!te) return '';
    const raw = await postForm(apiBase + 'mplayer.php', { url: tokenUrl, token: te }, referer);
    if (!raw) return '';
    let out = '';
    try {
        const j = JSON.parse(raw);
        if (j && j.code === 200 && j.url) out = j.url;
        else if (j && j.url) out = j.url;
    } catch (e) { /* ignore */ }
    if (!out) {
        const m = raw.match(/"url"\s*:\s*"([^"]+)"/);
        if (m) out = m[1];
    }
    if (out) parseCache[apiBase + '|' + tokenUrl] = { t: Date.now(), url: out };
    return out;
}

/* 解析域名轮询:按 from 查表优先, 失败依次换其它解析域名 */
const PARSE_POOL = ['https://zsmyyrv.hzqingshan.com/player/',
    'https://fgsrg.hzqingshan.com/player/',
    'https://zzrs.mfdyvip.com/player/'];

async function resolveStream(info, flag, referer) {
    const pool = [];
    const primary = PARSE_API[info.from] || '';
    if (primary) pool.push(primary);
    const f = String(flag || '').toLowerCase();
    if (f.indexOf('4k') >= 0) {
        if (PARSE_API.JD4K) pool.push(PARSE_API.JD4K);
        if (PARSE_API.co) pool.push(PARSE_API.co);
    } else if (f.indexOf('2k') >= 0) {
        if (PARSE_API.JD2K) pool.push(PARSE_API.JD2K);
        if (PARSE_API.co) pool.push(PARSE_API.co);
    }
    for (let i = 0; i < PARSE_POOL.length; i++) pool.push(PARSE_POOL[i]);
    const seen = {};
    const uniq = [];
    for (let i = 0; i < pool.length; i++) {
        if (!pool[i] || seen[pool[i]]) continue;
        seen[pool[i]] = 1;
        uniq.push(pool[i]);
    }
    for (let i = 0; i < uniq.length; i++) {
        const u = await resolveByParse(uniq[i], info.url, referer);
        if (u) {
            if (i > 0) console.warn('[枫叶] 解析域名降级到:', uniq[i]);
            return u;
        }
    }
    return '';
}

/* ================================================================== 接口 */

async function init(ext) {
    if (ext) {
        let cfg = null;
        try { cfg = JSON.parse(ext); } catch (e) { cfg = null; }
        if (cfg && typeof cfg === 'object') {
            if (cfg.site) appConfig.sites = [].concat(cfg.site);
            if (cfg.sites) appConfig.sites = [].concat(cfg.sites);
            if (cfg.deepPages !== undefined && cfg.deepPages !== null) {
                const d = parseInt(cfg.deepPages, 10);
                if (!isNaN(d) && d > 0) appConfig.deepPages = d;
            }
            if (cfg.searchLimit !== undefined && cfg.searchLimit !== null) {
                const s = parseInt(cfg.searchLimit, 10);
                if (!isNaN(s) && s > 0) appConfig.searchLimit = s;
            }
        } else {
            const list = String(ext).split(/[,\s;|]+/).filter(function (x) { return !!x; });
            if (list.length) {
                appConfig.sites = list.map(function (s) {
                    return s.indexOf('http') === 0 ? s.replace(/\/+$/, '') : 'https://' + s.replace(/\/+$/, '');
                });
            }
        }
    }
    appConfig.siteUrl = appConfig.sites[0];
    console.log('[枫叶] 生效域名:', appConfig.sites.join(' , '));
}

/* ------------------------------------------------------------------ 主页 */
async function home(filter) {
    const classes = [
        { type_id: '/label/qq', type_name: '腾讯SVIP' },
        { type_id: '/label/bli', type_name: 'B站SVIP' },
        { type_id: '/label/youku', type_name: '优酷SVIP' },
        { type_id: '/label/duanju', type_name: '红果短剧' },
        { type_id: '2', type_name: '电视剧' },
        { type_id: '1', type_name: '电影' },
        { type_id: '4', type_name: '动漫' },
        { type_id: '3', type_name: '综艺' },
        { type_id: '5', type_name: '热门短剧' }
    ];
    return JSON.stringify({
        class: classes,
        filters: buildFilters()
    });
}

function buildFilters() {
    return {
        "2": [{
            key: "type", "name": "类型",
            value: [
                { "n": "全部", "v": "2" }, { "n": "国产剧", "v": "13" },
                { "n": "日韩剧", "v": "15" }, { "n": "海外剧", "v": "16" }
            ]
        }, {
            key: "class", "name": "剧情",
            value: [
                { "n": "全部", "v": "" }, { "n": "古装", "v": "古装" }, { "n": "战争", "v": "战争" },
                { "n": "青春偶像", "v": "青春偶像" }, { "n": "喜剧", "v": "喜剧" }, { "n": "家庭", "v": "家庭" },
                { "n": "犯罪", "v": "犯罪" }, { "n": "动作", "v": "动作" }, { "n": "奇幻", "v": "奇幻" },
                { "n": "剧情", "v": "剧情" }, { "n": "历史", "v": "历史" }, { "n": "经典", "v": "经典" },
                { "n": "乡村", "v": "乡村" }, { "n": "情景", "v": "情景" }, { "n": "商战", "v": "商战" },
                { "n": "网剧", "v": "网剧" }, { "n": "其他", "v": "其他" }
            ]
        }].concat(commonFilters()),
        "1": [{
            key: "type", "name": "类型",
            value: [
                { "n": "全部", "v": "1" }, { "n": "动作片", "v": "6" }, { "n": "喜剧片", "v": "7" },
                { "n": "恐怖片", "v": "8" }, { "n": "科幻片", "v": "9" }, { "n": "爱情片", "v": "10" },
                { "n": "剧情片", "v": "11" }
            ]
        }, {
            key: "class", "name": "剧情",
            value: [
                { "n": "全部", "v": "" }, { "n": "喜剧", "v": "喜剧" }, { "n": "爱情", "v": "爱情" },
                { "n": "恐怖", "v": "恐怖" }, { "n": "动作", "v": "动作" }, { "n": "科幻", "v": "科幻" },
                { "n": "剧情", "v": "剧情" }, { "n": "战争", "v": "战争" }, { "n": "警匪", "v": "警匪" },
                { "n": "犯罪", "v": "犯罪" }, { "n": "动画", "v": "动画" }, { "n": "奇幻", "v": "奇幻" },
                { "n": "武侠", "v": "武侠" }, { "n": "冒险", "v": "冒险" }, { "n": "枪战", "v": "枪战" },
                { "n": "悬疑", "v": "悬疑" }, { "n": "惊悚", "v": "惊悚" }, { "n": "经典", "v": "经典" },
                { "n": "青春", "v": "青春" }, { "n": "文艺", "v": "文艺" }, { "n": "微电影", "v": "微电影" },
                { "n": "古装", "v": "古装" }, { "n": "历史", "v": "历史" }, { "n": "运动", "v": "运动" },
                { "n": "农村", "v": "农村" }, { "n": "儿童", "v": "儿童" }, { "n": "网络电影", "v": "网络电影" }
            ]
        }].concat(commonFilters()),
        "4": [{
            key: "type", "name": "类型",
            value: [
                { "n": "全部", "v": "4" }, { "n": "国产动漫", "v": "25" }, { "n": "日韩动漫", "v": "26" }
            ]
        }, {
            key: "class", "name": "剧情",
            value: [
                { "n": "全部", "v": "" }, { "n": "情感", "v": "情感" }, { "n": "科幻", "v": "科幻" },
                { "n": "热血", "v": "热血" }, { "n": "推理", "v": "推理" }, { "n": "搞笑", "v": "搞笑" },
                { "n": "冒险", "v": "冒险" }, { "n": "萝莉", "v": "萝莉" }, { "n": "校园", "v": "校园" },
                { "n": "动作", "v": "动作" }, { "n": "机战", "v": "机战" }, { "n": "运动", "v": "运动" },
                { "n": "战争", "v": "战争" }, { "n": "少年", "v": "少年" }, { "n": "少女", "v": "少女" },
                { "n": "社会", "v": "社会" }, { "n": "原创", "v": "原创" }, { "n": "亲子", "v": "亲子" },
                { "n": "益智", "v": "益智" }, { "n": "励志", "v": "励志" }, { "n": "其他", "v": "其他" }
            ]
        }].concat(commonFilters()),
        "3": [{
            key: "type", "name": "类型",
            value: [
                { "n": "全部", "v": "3" }, { "n": "大陆综艺", "v": "21" }, { "n": "日韩综艺", "v": "22" }
            ]
        }, {
            key: "class", "name": "剧情",
            value: [
                { "n": "全部", "v": "" }, { "n": "选秀", "v": "选秀" }, { "n": "情感", "v": "情感" },
                { "n": "访谈", "v": "访谈" }, { "n": "播报", "v": "播报" }, { "n": "旅游", "v": "旅游" },
                { "n": "音乐", "v": "音乐" }, { "n": "美食", "v": "美食" }, { "n": "纪实", "v": "纪实" },
                { "n": "曲艺", "v": "曲艺" }, { "n": "生活", "v": "生活" }, { "n": "游戏互动", "v": "游戏互动" },
                { "n": "财经", "v": "财经" }, { "n": "求职", "v": "求职" }
            ]
        }].concat(commonFilters()),
        "5": [yearFilter(), letterFilter()]
    };
}

function commonFilters() {
    return [
        {
            key: "area", "name": "地区",
            value: [
                { "n": "全部", "v": "" }, { "n": "大陆", "v": "大陆" }, { "n": "香港", "v": "香港" },
                { "n": "台湾", "v": "台湾" }, { "n": "美国", "v": "美国" }, { "n": "韩国", "v": "韩国" },
                { "n": "日本", "v": "日本" }, { "n": "泰国", "v": "泰国" }, { "n": "新加坡", "v": "新加坡" },
                { "n": "马来西亚", "v": "马来西亚" }, { "n": "印度", "v": "印度" }, { "n": "英国", "v": "英国" },
                { "n": "法国", "v": "法国" }, { "n": "加拿大", "v": "加拿大" }, { "n": "西班牙", "v": "西班牙" },
                { "n": "俄罗斯", "v": "俄罗斯" }, { "n": "其它", "v": "其它" }
            ]
        },
        yearFilter(),
        {
            key: "lang", "name": "语言",
            value: [
                { "n": "全部", "v": "" }, { "n": "国语", "v": "国语" }, { "n": "英语", "v": "英语" },
                { "n": "粤语", "v": "粤语" }, { "n": "闽南语", "v": "闽南语" }, { "n": "韩语", "v": "韩语" },
                { "n": "日语", "v": "日语" }, { "n": "其它", "v": "其它" }
            ]
        },
        letterFilter()
    ];
}

function yearFilter() {
    const years = [{ "n": "全部", "v": "" }];
    const cur = new Date().getFullYear();
    for (let y = cur; y >= cur - 22; y--) years.push({ "n": String(y), "v": String(y) });
    return { "key": "year", "name": "年份", "value": years };
}

function letterFilter() {
    const value = [{ "n": "全部", "v": "" }];
    const letters = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'.split('');
    for (let i = 0; i < letters.length; i++) value.push({ "n": letters[i], "v": letters[i] });
    value.push({ "n": "0-9", "v": "0-9" });
    return { "key": "letter", "name": "字母", "value": value };
}

/* ------------------------------------------------------------------ 分类 */
async function category(tid, pg, filter, extend) {
    pg = parseInt(pg, 10) || 1;
    extend = extend || {};
    try {
        const isLabel = String(tid).indexOf('/label') === 0;
        const paths = [];

        if (isLabel) {
            paths.push(tid + '/page/' + pg + '.html');
            paths.push(tid + '.html');
        } else {
            const type = extend.type || tid;
            const area = extend.area || '';
            const cls = extend.class || '';
            const lang = extend.lang || '';
            const letter = extend.letter || '';
            const order = extend.orderBy || '';
            const year = extend.year || '';
            /* 苹果CMS 12 段筛选串 */
            const seg = [type, area, '', cls, lang, letter, order, '', String(pg), '', '', year].join('-');
            paths.push('/type/' + type + '.html');
            paths.push('/cupfox-list/' + seg + '.html');
            paths.push('/list/' + seg + '.html');
        }

        const r = await fetchFirst(paths);
        if (!r) {
            console.warn('[枫叶] 分类页全部被拦截或不可达:', tid);
            return JSON.stringify({ list: [], pagecount: 1 });
        }
        const list = parseCards(r.html, r.site);
        const pagecount = guessPageCount(r.html);
        return JSON.stringify({ list: list, pagecount: pagecount });
    } catch (e) {
        console.error('[枫叶] category 异常:', e && e.message);
        return JSON.stringify({ list: [], pagecount: 1 });
    }
}

/* ------------------------------------------------------------------ 搜索 */
const searchCache = {};   /* 关键词 → {t, list} */
let searchStop = false;   /* 命中完全同名 → 各路索引提前停止 */

async function search(wd, quick, page) {
    page = parseInt(page, 10) || 1;
    if (page >= 2) return JSON.stringify({ list: [], pagecount: 1 });
    const kw0 = String(wd || '').trim();
    if (!kw0) return JSON.stringify({ list: [], pagecount: 1 });
    try {
        const ck = searchCache[kw0];
        if (ck && (Date.now() - ck.t) < 120000) {
            console.log('[枫叶] 搜索命中缓存:', kw0, ck.list.length, '条');
            return JSON.stringify({ list: ck.list, pagecount: 1 });
        }
        const kw = encodeURIComponent(kw0);

        /* --- 主路径:站点自带搜索(关键词已编码) --- */
        for (let i = 0; i < appConfig.sites.length; i++) {
            const site = appConfig.sites[i];
            const prof = await getProfile(site);
            if (!prof.ok) continue;
            const prefix = prof.searchPrefix || '/search';
            try {
                const html = await reqText(site + prefix + '/-------------.html?wd=' + kw, { referer: site + '/' });
                if (!html || isCaptcha(html)) {
                    if (isCaptcha(html)) console.warn('[枫叶] 搜索页命中人机验证:', site);
                    continue;
                }
                if (isDeadPage(html)) continue;
                const list = parseCards(html, site);
                if (list.length) {
                    const sorted = sortByRelevance(list, kw0);
                    searchCache[kw0] = { t: Date.now(), list: sorted };
                    return JSON.stringify({ list: sorted, pagecount: 1 });
                }
            } catch (e) {
                console.warn('[枫叶] 搜索请求失败:', site, e && e.message);
            }
        }

        /* --- 降级:专题(label)索引 + RSS 索引 两路并行 --- */
        searchStop = false;
        let site0 = '';
        for (let i = 0; i < appConfig.sites.length; i++) {
            const prof = await getProfile(appConfig.sites[i]);
            if (prof.ok) { site0 = appConfig.sites[i]; break; }
        }
        /* 专题路先跑: 它标题直出、最快。RSS 路要抓详情页, 只有专题路
         * 一条没命中时才补跑, 避免每次搜索都白白多花几十个请求。 */
        let listA = await searchViaLabels(kw0);
        let listB = [];
        if (!listA.length) listB = await searchViaRss(kw0, site0);
        const both = [listA, listB];
        const uniq = [];
        const seenId = {};
        for (let i = 0; i < both.length; i++) {
            for (let j = 0; j < both[i].length; j++) {
                const it = both[i][j];
                if (!it || seenId[it.vod_id]) continue;
                seenId[it.vod_id] = 1;
                uniq.push(it);
            }
        }
        const sorted = sortByRelevance(uniq, kw0);
        searchCache[kw0] = { t: Date.now(), list: sorted };
        return JSON.stringify({ list: sorted, pagecount: 1 });
    } catch (e) {
        console.error('[枫叶] search 异常:', e && e.message);
        return JSON.stringify({ list: [], pagecount: 1 });
    }
}

/* 相关度排序: 完全匹配 > 前缀匹配 > 包含匹配 > 去标点后包含 */
function sortByRelevance(list, kw) {
    if (!list || !list.length) return list || [];
    const key = String(kw || '').toLowerCase();
    const norm = function (s) {
        return String(s || '').toLowerCase()
            .replace(/[\s·•・\-—_:：、,，.。!！?？()（）\[\]【】\/\\|~'"“”‘]/g, '');
    };
    const nk = norm(key);
    const scored = list.map(function (it) {
        const n = String(it.vod_name || '').toLowerCase();
        let s = 0;
        if (n === key) s = 100;
        else if (n.indexOf(key) === 0) s = 60;
        else if (n.indexOf(key) > 0) s = 30;
        else if (nk && norm(n).indexOf(nk) >= 0) s = 15;
        else s = 1;
        return { it: it, s: s };
    });
    scored.sort(function (a, b) { return b.s - a.s; });
    const out = [];
    for (let i = 0; i < scored.length; i++) out.push(scored[i].it);
    return out;
}

/* 用 label 专题页建索引做本地匹配(该站的 /search 被图形验证码保护时的兜底)
 * label 分页是开放的,专题量很大(红果短剧 270+ 页),这里并发翻页后按标题匹配 */
async function searchViaLabels(kw) {
    if (!kw) return [];
    const out = [];
    const seen = {};
    const key = kw.toLowerCase();
    let stopExact = false;

    /* 1) 收集所有可用域名的专题(实测三个域名专题不同:
     *    zzztool=qq/youku/bli/duanju, cd-zj=qq/youku/bli,
     *    cadkssb=qq/yk/bli —— 合并后 5 个专题, 比单域名多 25% 覆盖) */
    const site = appConfig.sites[0];
    const plans = [];
    const tagSet = {};
    for (let i = 0; i < appConfig.sites.length; i++) {
        const s = appConfig.sites[i];
        const prof = await getProfile(s);
        if (!prof.ok || !prof.labels.length) continue;
        for (let t = 0; t < prof.labels.length; t++) {
            const tag = prof.labels[t];
            const k = s + '|' + tag;
            if (tagSet[k]) continue;
            tagSet[k] = 1;
            plans.push({ site: s, tag: tag });
        }
    }
    if (!plans.length) return [];

    function collect(cards) {
        for (let c = 0; c < cards.length; c++) {
            const card = cards[c];
            if (!card.vod_name) continue;
            if (card.vod_name.toLowerCase().indexOf(key) >= 0) {
                const k = card.vod_id;
                if (!seen[k]) {
                    seen[k] = 1;
                    out.push(card);
                    /* 命中完全同名 → 立刻停止继续翻页(红果短剧有 270+ 页,
                     * 找到目标就不必扫完, 首次搜索从 6s 降到 1~2s) */
                    if (card.vod_name.toLowerCase() === key) {
                        stopExact = true;
                        searchStop = true;
                    } else if (out.length >= 3) {
                        /* 已凑够 3 条匹配: 不必再翻完所有专题页
                         * (实测扫 84 页要 7~11s, 命中 3 条即可返回) */
                        stopExact = true;
                        searchStop = true;
                    }
                }
            }
        }
    }

    /* 1.5) 各域名首页推荐区也纳入索引(覆盖最新入库的内容) */
    for (let i = 0; i < appConfig.sites.length; i++) {
        const s = appConfig.sites[i];
        try {
            const home = await reqText(s + '/', { referer: s + '/' });
            if (home && !isCaptcha(home) && !isDeadPage(home)) collect(parseCards(home, s));
        } catch (e) { /* ignore */ }
    }

    /* 2) 先并发抓每个专题的第 1 页,顺便读出该专题的总页数 */
    const CONC = 10;
    const tagInfo = [];
    async function firstWorker(i) {
        const plan = plans[i];
        try {
            const html = await reqText(plan.site + '/label/' + plan.tag + '.html', { referer: plan.site + '/' });
            if (!html || isCaptcha(html) || isDeadPage(html)) return;
            const cards = parseCards(html, plan.site);
            collect(cards);
            let maxPage = 1;
            const re = new RegExp('/label/' + plan.tag + '/page/(\\d+)\\.html', 'g');
            let mm;
            while ((mm = re.exec(html)) !== null) {
                const n = parseInt(mm[1], 10);
                if (n > maxPage) maxPage = n;
            }
            tagInfo.push({ site: plan.site, tag: plan.tag, maxPage: maxPage });
        } catch (e) { /* ignore */ }
    }
    let ci = 0;
    async function firstPool() {
        while (ci < plans.length) {
            if (stopExact) return;
            const i = ci++;
            await firstWorker(i);
        }
    }
    const fw = [];
    for (let w = 0; w < CONC; w++) fw.push(firstPool());
    await Promise.all(fw);
    if (out.length >= appConfig.searchLimit) return out.slice(0, appConfig.searchLimit);
    if (stopExact) {
        console.log('[枫叶] 专题索引搜索命中(完全同名,提前停止):', out.length);
        return out;
    }

    /* 3) 并发翻剩余页 */
    const jobs = [];
    for (let i = 0; i < tagInfo.length; i++) {
        const pages = Math.min(appConfig.deepPages, tagInfo[i].maxPage);
        for (let p = 2; p <= pages; p++) {
            jobs.push({ site: tagInfo[i].site, tag: tagInfo[i].tag, page: p });
        }
    }
    let ji = 0;
    async function worker() {
        while (ji < jobs.length) {
            if (out.length >= appConfig.searchLimit) return;
            if (stopExact || searchStop) return;
            const job = jobs[ji++];
            try {
                const html = await reqText(job.site + '/label/' + job.tag + '/page/' + job.page + '.html', { referer: job.site + '/' });
                if (!html || isCaptcha(html) || isDeadPage(html)) continue;
                collect(parseCards(html, site));
            } catch (e) { /* ignore */ }
        }
    }
    const ws = [];
    for (let w = 0; w < CONC; w++) ws.push(worker());
    await Promise.all(ws);

    console.log('[枫叶] 专题索引搜索命中:', out.length, '(共扫', jobs.length + plans.length, '页)');
    return out.slice(0, appConfig.searchLimit);
}

/* 路2: RSS 索引 —— /rss/baidu.xml 给出最近更新的详情 URL, 抓详情页取剧名。
 * 覆盖"最近更新"的内容(老剧仍需站方解封原生搜索); 命中完全同名即停。 */
async function searchViaRss(kw, site) {
    if (!kw || !site) return [];
    const out = [];
    const seen = {};
    const key = kw.toLowerCase();
    let rss = '';
    try {
        rss = await reqText(site + '/rss/baidu.xml', { referer: site + '/' });
    } catch (e) { return []; }
    if (!rss || rss.indexOf('<loc>') < 0) return [];
    const urls = [];
    const re = /<loc>([^<]+)<\/loc>/g;
    let mm;
    while ((mm = re.exec(rss)) !== null) {
        urls.push(mm[1]);
        if (urls.length >= appConfig.rssLimit) break;
    }
    if (!urls.length) return [];

    const CONC = 10;
    let idx = 0;
    async function w() {
        while (idx < urls.length) {
            if (searchStop) return;
            const u = urls[idx++];
            let html = '';
            try {
                html = await reqText(u, { referer: site + '/' });
            } catch (e) { continue; }
            if (!html || isCaptcha(html)) continue;
            const m = html.match(/<title>([^<]*)<\/title>/);
            if (!m) continue;
            const t = m[1];
            const nm = (t.match(/《(.+?)》/) || [])[1] ||
                t.replace(/[_\-]*高清资源.*$/, '').trim();
            if (!nm || nm.toLowerCase().indexOf(key) < 0) continue;
            if (seen[u]) continue;
            seen[u] = 1;
            const og = (html.match(/<meta[^>]+property="og:image"[^>]+content="([^"]+)"/) || [])[1] || '';
            out.push({
                vod_id: u.replace(site, ''),
                vod_name: nm,
                vod_pic: og,
                vod_remarks: ''
            });
            if (nm.toLowerCase() === key) searchStop = true;
        }
    }
    const ws = [];
    for (let k = 0; k < CONC; k++) ws.push(w());
    await Promise.all(ws);
    console.log('[枫叶] RSS 索引命中:', out.length, '(扫', urls.length, '条)');
    return out;
}

/* ------------------------------------------------------------------ 详情 */
async function detail(id) {
    try {
        const r = await fetchFirst([String(id)]);
        if (!r) {
            console.warn('[枫叶] 详情页不可达:', id);
            return JSON.stringify({ list: [] });
        }
        const d = parseDetail(r.html);
        if (!d.vod_name) {
            console.warn('[枫叶] 详情页解析失败:', id);
            return JSON.stringify({ list: [] });
        }

        let pic = d.vod_pic || '';
        if (pic && pic.indexOf('http') !== 0) pic = r.site + pic;

        const fromList = [];
        const urlList = [];
        for (let i = 0; i < d.lines.length; i++) {
            fromList.push(d.lines[i]);
            const eps = [];
            for (let j = 0; j < d.plays[i].length; j++) {
                const ep = d.plays[i][j];
                let nm = ep.name;
                if (!nm) nm = '第' + (j + 1) + '集';
                let href = ep.href;
                if (href.indexOf('http') !== 0) href = r.site + href;
                eps.push(nm + '$' + href);
            }
            urlList.push(eps.join('#'));
        }

        const vod = {
            vod_id: id,
            vod_name: d.vod_name,
            vod_pic: pic,
            vod_actor: d.vod_actor,
            vod_remarks: d.vod_remarks,
            vod_content: d.vod_content,
            vod_play_from: fromList.join('$$$'),
            vod_play_url: urlList.join('$$$')
        };
        return JSON.stringify({ list: [vod] });
    } catch (e) {
        console.error('[枫叶] detail 异常:', e && e.message);
        return JSON.stringify({ list: [] });
    }
}

/* ------------------------------------------------------------------ 播放 */
/* 播放页缓存: 用户连点集数/重播同一集时不必反复请求播放页 */
const playCache = {};   /* 播放页 URL → {t, info} */

async function play(flag, id, flags) {
    const out = { parse: 0, url: '', Header: { 'User-Agent': UA } };
    try {
        /* 播放页路径形如 /play/{vodid}-{sid}-{nid}.html,各域名通用。
         * 详情页可能落在没有 MacPlayer 的域名上(如 sts 模板),
         * 这里把同一路径换到其它域名重试,直到找到带 player_aaaa 的。 */
        const raw = String(id);
        const m = raw.match(/(\/play\/[^?#]+)$/);
        const candidates = [];
        if (m) {
            for (let i = 0; i < appConfig.sites.length; i++) {
                candidates.push(appConfig.sites[i] + m[1]);
            }
        }
        candidates.unshift(raw);

        let info = null;
        let pageUrl = '';
        for (let i = 0; i < candidates.length; i++) {
            const u = candidates[i];
            /* 缓存命中直接用 */
            const ck = playCache[u];
            if (ck && (Date.now() - ck.t) < 300000) {
                info = ck.info;
                pageUrl = u;
                break;
            }
            try {
                const html = await reqText(u, { referer: appConfig.sites[0] + '/' });
                if (!html || isCaptcha(html) || isDeadPage(html)) continue;
                const d = parsePlayerData(html);
                if (d && d.url) {
                    info = d;
                    pageUrl = u;
                    playCache[u] = { t: Date.now(), info: d };
                    break;
                }
            } catch (e) {
                console.warn('[枫叶] 播放页请求失败:', u, e && e.message);
            }
        }

        if (!info) {
            console.warn('[枫叶] 所有域名的播放页都取不到 player_aaaa');
            return JSON.stringify(out);
        }

        /* 自营线路本身就是 m3u8 直链 */
        if (info.url.indexOf('http') === 0) {
            out.url = info.url;
            return JSON.stringify(out);
        }

        console.log('[枫叶] 解析线路 from=' + info.from + ' (播放页 ' + pageUrl + ')');
        out.url = await resolveStream(info, flag, pageUrl);
        return JSON.stringify(out);
    } catch (e) {
        console.error('[枫叶] play 异常:', e && e.message);
        return JSON.stringify(out);
    }
}

export default {
    init: init,
    home: home,
    category: category,
    detail: detail,
    search: search,
    play: play
};
