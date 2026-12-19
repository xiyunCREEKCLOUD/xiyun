import { Crypto, load, _ } from 'assets://js/lib/cat.js';

let siteUrl = 'https://www.aizj.pro';
let siteKey = '';
let siteType = 0;
let UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36';
let headers = {
    'User-Agent': UA,
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
    'Accept-Language': 'zh-CN,zh;q=0.9,zh-TW;q=0.8',
    'Referer': siteUrl + '/',
};

async function getHtml(reqUrl) {
    try {
        let res = await req(reqUrl, { method: 'get', headers: headers });
        return res && res.content ? res.content : '';
    } catch (e) {
        //print('req err ' + e);
        return '';
    }
}

async function postJson(reqUrl, payload) {
    try {
        let h = {};
        for (let k in headers) h[k] = headers[k];
        h['Content-Type'] = 'application/json';
        h['X-Requested-With'] = 'XMLHttpRequest';
        let res = await req(reqUrl, {
            method: 'post',
            headers: h,
            body: JSON.stringify(payload),
            data: payload,
            postType: 'json',
        });
        return res && res.content ? res.content : '';
    } catch (e) {
        //print('post err ' + e);
        return '';
    }
}

async function init(cfg) {
    siteKey = cfg.skey;
    siteType = cfg.stype;
}

async function home(filter) {
    let classes = [{
        type_id: '1',
        type_name: '电影',
    }, {
        type_id: '2',
        type_name: '连续剧',
    }, {
        type_id: '3',
        type_name: '综艺',
    }, {
        type_id: '4',
        type_name: '动漫',
    }];

    return JSON.stringify({
        class: classes,
        filters: genFilterObj(),
    });
}

async function homeVod() {
    let html = await getHtml(siteUrl + '/');
    let videos = parseVideos(html);
    let seen = {};
    let list = [];
    for (let i = 0; i < videos.length; i++) {
        let v = videos[i];
        if (!v.vod_id || seen[v.vod_id]) continue;
        seen[v.vod_id] = 1;
        list.push(v);
        if (list.length >= 30) break;
    }
    return JSON.stringify({ list: list });
}

async function category(tid, pg, filter, extend) {
    let e = extend || {};
    let fields = ['', '', '', '', '', '', '', '', '', '', '', ''];
    fields[0] = tid;
    fields[1] = e['area'] || '';
    fields[2] = e['by'] || '';
    fields[3] = e['class'] || '';
    fields[4] = e['lang'] || '';
    if (pg && pg > 1) fields[8] = pg;
    fields[11] = e['year'] || '';

    let url = siteUrl + '/show/' + fields.join('-') + '.html';
    let html = await getHtml(url);
    return JSON.stringify({ list: parseVideos(html) });
}

async function detail(id) {
    try {
        let html = await getHtml(id.indexOf('http') === 0 ? id : siteUrl + id);
        if (!html) return null;
        const $ = load(html);

        let title = $('h1.ivdy-detail-title').text().trim();
        let poster = $('div.ivdy-detail-poster');
        let pic = poster.attr('data-original') || '';
        if (!pic) {
            let style = poster.attr('style') || '';
            let mm = style.match(/url\('([^']+)'\)/);
            if (mm) pic = mm[1];
        }

        let director = '';
        let actor = '';
        _.forEach($('div.ivdy-detail-meta-line'), (n) => {
            let t = $(n).text().replace(/\s+/g, ' ').trim();
            if (t.indexOf('导演') === 0) {
                director = t.replace(/^导演[:：]\s*/, '').trim();
            } else if (t.indexOf('主演') === 0) {
                actor = t.replace(/^主演[:：]\s*/, '').trim();
            }
        });

        let content = $('div.ivdy-play-desc').text().replace(/^\s*简介[:：]\s*/, '').trim();

        let stats = {};
        _.forEach($('div.ivdy-stat-col'), (n) => {
            let val = $(n).find('span.ivdy-stat-val').text().trim();
            let lbl = $(n).find('span.ivdy-stat-lbl').text().trim();
            if (lbl) stats[lbl] = val;
        });
        let pubdate = stats['上映时间'] || '';
        let year = pubdate ? pubdate.split('-')[0] : '';
        let remarks = stats['状态'] || '';

        // 播放源与剧集
        let froms = [];
        _.forEach($('span.ivdy-source-tab'), (n) => {
            froms.push($(n).text().trim());
        });

        let playFrom = [];
        let playUrl = [];
        let panels = $('div.ivdy-ep-panel');
        _.forEach(panels, (p, idx) => {
            let eps = [];
            _.forEach($(p).find('a.ivdy-ep-item'), (a) => {
                let href = $(a).attr('href') || '';
                if (!href) return;
                let name = $(a).attr('title') || $(a).text().trim();
                eps.push(name + '$' + href);
            });
            if (eps.length > 0) {
                playFrom.push(froms[idx] || ('线路' + (idx + 1)));
                playUrl.push(eps.join('#'));
            }
        });

        if (playFrom.length === 0) {
            let eps = [];
            _.forEach($('a.ivdy-ep-item'), (a) => {
                let href = $(a).attr('href') || '';
                if (!href) return;
                eps.push(($(a).attr('title') || $(a).text().trim()) + '$' + href);
            });
            if (eps.length > 0) {
                playFrom.push('aizj');
                playUrl.push(eps.join('#'));
            }
        }

        let video = {
            vod_id: id,
            vod_name: title,
            vod_pic: pic,
            vod_year: year,
            vod_pubdate: pubdate,
            vod_actor: actor,
            vod_director: director,
            vod_content: content,
            vod_remarks: remarks,
            vod_play_from: playFrom.join('$$$'),
            vod_play_url: playUrl.join('$$$'),
        };

        return JSON.stringify({ list: [video] });
    } catch (e) {
        //print('detail err ' + e);
    }
    return null;
}

async function play(flag, id, flags) {
    try {
        let html = await getHtml(id.indexOf('http') === 0 ? id : siteUrl + id);
        if (!html) return null;

        let info = null;
        let m = html.match(/player_aaaa=(\{[\s\S]*?\})\s*<\/script>/);
        if (m) {
            try {
                info = JSON.parse(m[1]);
            } catch (e) {
                info = null;
            }
        }
        if (!info) {
            // 兜底：直接从播放容器取地址
            let pm = html.match(/data-play-url="([^"]*)"/);
            if (!pm) return null;
            info = { url: pm[1], from: '', encrypt: 0, id: '', sid: 1, nid: 1 };
            let fm = html.match(/data-from="([^"]*)"/);
            if (fm) info.from = fm[1];
            let vm = html.match(/data-vod-id="([^"]*)"/);
            if (vm) info.id = vm[1];
        }

        let playUrl = decodePlayUrl(info.url || '', info.encrypt);
        if (!playUrl) return null;

        // 直链（自建/采集 m3u8 源）直接返回
        if (/\.(m3u8|mp4|flv|mkv|avi|ts)(\?|#|$)/i.test(playUrl)) {
            return JSON.stringify({
                parse: 0,
                url: playUrl,
                header: { 'User-Agent': UA },
            });
        }

        // 站外源（youku/qq/iQiyi/mgtv 等）走站点签名解析接口
        let parsed = await requestSecureParse(html, info, playUrl);
        if (parsed) {
            return JSON.stringify({
                parse: 0,
                url: parsed,
                header: { 'User-Agent': UA, 'Referer': siteUrl + '/' },
            });
        }

        return JSON.stringify({
            parse: 1,
            url: playUrl,
            header: { 'User-Agent': UA, 'Referer': siteUrl + '/' },
        });
    } catch (e) {
        //print('play err ' + e);
    }
    return null;
}

async function search(wd, quick, pg) {
    let url = siteUrl + '/search/-------------.html?wd=' + encodeURIComponent(wd);
    if (pg && pg > 1) url = url + '&page=' + pg;
    let html = await getHtml(url);
    return JSON.stringify({ list: parseVideos(html) });
}

/* ---------------- 页面解析 ---------------- */

function parseVideos(html) {
    if (!html) return [];
    const $ = load(html);
    let videos = [];
    _.forEach($('div.ivdy-vod-card'), (n) => {
        let bar = $(n).find('a.ivdy-vod-bar');
        let poster = $(n).find('a.ivdy-vod-poster');
        let id = bar.attr('href') || poster.attr('href') || '';
        if (!id || id.indexOf('/detail/') < 0) return;
        let name = $(n).find('span.ivdy-vod-name').text().trim() || bar.attr('title') || '';
        let pic = poster.attr('data-original') || poster.attr('data-bg') || '';
        let remark = $(n).find('span.ivdy-vod-rem').text().replace(/[()（）]/g, '').trim();
        videos.push({
            vod_id: id,
            vod_name: name,
            vod_pic: pic,
            vod_remarks: remark,
        });
    });
    return videos;
}

function decodePlayUrl(url, encrypt) {
    if (!url) return '';
    let s = url;
    if (encrypt == 1) {
        s = unescapeUrl(s);
    } else if (encrypt == 2) {
        s = unescapeUrl(base64Decode(s));
    }
    if (s.indexOf('//') === 0) s = 'https:' + s;
    return s;
}

function unescapeUrl(s) {
    if (!s) return '';
    try {
        return decodeURIComponent(s);
    } catch (e) {
        return s;
    }
}

function base64Decode(text) {
    try {
        return Crypto.enc.Utf8.stringify(Crypto.enc.Base64.parse(text));
    } catch (e) {
        return '';
    }
}

function attrOf(html, name) {
    let m = html.match(new RegExp('data-' + name + '="([^"]*)"'));
    return m ? m[1] : '';
}

/* ---------------- 解析接口签名/加解密 ---------------- */

async function requestSecureParse(html, info, playUrl) {
    let ptk = attrOf(html, 'ptk');
    let pk = attrOf(html, 'pk');
    if (!ptk || !pk) return '';

    let ut = attrOf(html, 'ut');
    let vid = attrOf(html, 'vod-id');
    let sid = attrOf(html, 'sid');
    let nid = attrOf(html, 'nid');
    if (!vid && info) vid = String(info.id || '');
    if (!sid && info) sid = String(info.sid || '1');
    if (!nid && info) nid = String(info.nid || '1');

    let sealed = sealRequest(ptk, pk, siteUrl.replace(/^https?:\/\//, ''), {
        url: String(playUrl),
        from: String((info && info.from) || ''),
        vid: parseInt(vid, 10) || 0,
        sid: parseInt(sid, 10) || 1,
        nid: parseInt(nid, 10) || 1,
        ut: String(ut || ''),
    });
    if (!sealed) return '';

    let text = await postJson(siteUrl + '/danmu/parse.html', sealed.body);
    if (!text) return '';
    let resp = null;
    try {
        resp = JSON.parse(text);
    } catch (e) {
        return '';
    }
    let data = openResponse(resp, sealed.kRes, sealed.rn);
    if (data && data.code === 1 && data.url) return String(data.url);
    return '';
}

function utf8Bytes(str) {
    return hexToBytes(Crypto.enc.Utf8.parse(String(str)).toString(Crypto.enc.Hex));
}

function bytesToHex(bytes) {
    let s = '';
    for (let i = 0; i < bytes.length; i++) {
        let h = bytes[i].toString(16);
        s += h.length < 2 ? '0' + h : h;
    }
    return s;
}

function hexToBytes(hex) {
    let out = [];
    for (let i = 0; i + 1 < hex.length; i += 2) {
        out.push(parseInt(hex.substr(i, 2), 16));
    }
    return out;
}

function sha256Bytes(bytes) {
    let wa = Crypto.SHA256(Crypto.enc.Hex.parse(bytesToHex(bytes)));
    return hexToBytes(wa.toString(Crypto.enc.Hex));
}

function hmacSha256Hex(keyBytes, msg) {
    let key = Crypto.enc.Hex.parse(bytesToHex(keyBytes));
    let wa = Crypto.HmacSHA256(Crypto.enc.Utf8.parse(String(msg)), key);
    return wa.toString(Crypto.enc.Hex).substr(0, 32);
}

function b64uEncode(bytes) {
    let b64 = Crypto.enc.Base64.stringify(Crypto.enc.Hex.parse(bytesToHex(bytes)));
    return b64.replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function b64uDecode(str) {
    let s = String(str || '').trim().replace(/-/g, '+').replace(/_/g, '/');
    while (s.length % 4) s += '=';
    try {
        return hexToBytes(Crypto.enc.Base64.parse(s).toString(Crypto.enc.Hex));
    } catch (e) {
        return [];
    }
}

// 站点自研对称算法：RC4 KSA/PRGA 变种 + 位循环 + 前字节反馈
function arxCrypt(bytes, keyBytes, isDecrypt) {
    let len = bytes.length;
    let klen = keyBytes.length;
    if (!len || !klen) return [];
    let S = [];
    for (let i = 0; i < 256; i++) S[i] = i;
    let j = 0;
    for (let i = 0; i < 256; i++) {
        j = (j + S[i] + keyBytes[i % klen]) & 0xff;
        let t = S[i];
        S[i] = S[j];
        S[j] = t;
    }
    let a = 0;
    let b = 0;
    for (let w = 0; w < 256; w++) {
        a = (a + 1) & 0xff;
        b = (b + S[a]) & 0xff;
        let t = S[a];
        S[a] = S[b];
        S[b] = t;
    }
    let prev = keyBytes[0] ^ 0xa5;
    let out = [];
    for (let idx = 0; idx < len; idx++) {
        a = (a + 1) & 0xff;
        b = (b + S[a]) & 0xff;
        let t = S[a];
        S[a] = S[b];
        S[b] = t;
        let ks = S[(S[a] + S[b]) & 0xff];
        let mix = (prev ^ ((idx * 131) & 0xff)) & 0xff;
        let by = bytes[idx];
        if (isDecrypt) {
            let rot = ((by >>> 3) | (by << 5)) & 0xff;
            out[idx] = (((rot - mix) & 0xff) ^ ks) & 0xff;
            prev = by;
        } else {
            let rot2 = ((by ^ ks) + mix) & 0xff;
            let c = ((rot2 << 3) | (rot2 >>> 5)) & 0xff;
            prev = c;
            out[idx] = c;
        }
    }
    return out;
}

function randomHex(len) {
    let s = '';
    let chars = '0123456789abcdef';
    for (let i = 0; i < len; i++) {
        s += chars.charAt(Math.floor(Math.random() * 16));
    }
    return s;
}

// pk 为会话密钥与掩码异或后的产物：mask = sha256(n | host | IVDY_9X7K_2026)
function unmaskSessKeyHex(ptk, pk, host) {
    try {
        let tObj = JSON.parse(bytesToUtf8(b64uDecode(ptk)));
        if (!tObj || !tObj.n) return '';
        let hostNorm = String(host || '').toLowerCase().replace(/:\d+$/, '').trim();
        let mask = sha256Bytes(utf8Bytes(String(tObj.n) + '|' + hostNorm + '|IVDY_9X7K_2026'));
        let pkBytes = b64uDecode(pk);
        if (!pkBytes.length || pkBytes.length !== mask.length) return '';
        let ks = [];
        for (let i = 0; i < pkBytes.length; i++) ks.push(pkBytes[i] ^ mask[i]);
        return bytesToHex(ks);
    } catch (e) {
        return '';
    }
}

function bytesToUtf8(bytes) {
    return Crypto.enc.Utf8.stringify(Crypto.enc.Hex.parse(bytesToHex(bytes)));
}

function sealRequest(ptk, pk, host, payloadObj) {
    let kSessHex = unmaskSessKeyHex(ptk, pk, host);
    if (!kSessHex) return null;
    let rn = randomHex(24);
    let ts = Math.floor(Date.now() / 1000);
    let kReq = sha256Bytes(utf8Bytes(kSessHex + '|' + rn + '|' + ts + '|req'));
    let kRes = sha256Bytes(utf8Bytes(kSessHex + '|' + rn + '|' + ts + '|res'));
    let plain = utf8Bytes(JSON.stringify(payloadObj));
    let d = b64uEncode(arxCrypt(plain, kReq, false));
    let m = hmacSha256Hex(kReq, rn + '|' + ts + '|' + d);
    return {
        body: { v: 1, t: ptk, n: rn, ts: ts, d: d, m: m },
        kRes: kRes,
        rn: rn,
    };
}

function openResponse(resp, kRes, rn) {
    if (!resp || typeof resp !== 'object') return null;
    if (resp.v === 1 && resp.d && resp.n && resp.m && kRes) {
        let kFinal = sha256Bytes(concatBytes(kRes, utf8Bytes('|' + String(resp.n))));
        let mac = hmacSha256Hex(kFinal, rn + '|' + String(resp.n) + '|' + String(resp.d));
        if (mac !== String(resp.m).toLowerCase()) return null;
        try {
            let plainStr = bytesToUtf8(arxCrypt(b64uDecode(resp.d), kFinal, true));
            return JSON.parse(plainStr);
        } catch (e) {
            return null;
        }
    }
    return resp;
}

function concatBytes(a, b) {
    let out = [];
    for (let i = 0; i < a.length; i++) out.push(a[i]);
    for (let i = 0; i < b.length; i++) out.push(b[i]);
    return out;
}

/* ---------------- 筛选 ---------------- */

function optList(arr) {
    let list = [{ n: '全部', v: '' }];
    for (let i = 0; i < arr.length; i++) list.push({ n: arr[i], v: arr[i] });
    return list;
}

function yearList() {
    let arr = [];
    for (let y = 2027; y >= 2010; y--) arr.push(String(y));
    return optList(arr);
}

function sortList() {
    return [{
        n: '默认',
        v: '',
    }, {
        n: '上映时间',
        v: 'time',
    }, {
        n: '人气高低',
        v: 'hits',
    }, {
        n: '评分高低',
        v: 'score',
    }];
}

function genFilterObj() {
    return {
        '1': [{
            key: 'class',
            name: '剧情',
            value: optList(['喜剧', '爱情', '恐怖', '动作', '科幻', '剧情', '战争', '警匪', '犯罪', '动画', '奇幻', '武侠', '冒险', '枪战', '悬疑', '惊悚', '经典', '青春', '文艺', '微电影', '古装', '历史', '运动', '农村', '儿童', '网络电影']),
        }, {
            key: 'area',
            name: '地区',
            value: optList(['大陆', '香港', '台湾', '美国', '法国', '英国', '日本', '韩国', '德国', '泰国', '印度', '意大利', '西班牙', '加拿大', '其他']),
        }, {
            key: 'year',
            name: '年份',
            value: yearList(),
        }, {
            key: 'lang',
            name: '语言',
            value: optList(['国语', '英语', '粤语', '闽南语', '韩语', '日语', '法语', '德语', '其它']),
        }, {
            key: 'by',
            name: '排序',
            value: sortList(),
        }],
        '2': [{
            key: 'class',
            name: '剧情',
            value: optList(['古装', '战争', '青春偶像', '喜剧', '家庭', '犯罪', '动作', '奇幻', '剧情', '历史', '经典', '乡村', '情景', '商战', '网剧', '其他']),
        }, {
            key: 'area',
            name: '地区',
            value: optList(['内地', '韩国', '香港', '台湾', '日本', '美国', '泰国', '英国', '新加坡', '其他']),
        }, {
            key: 'year',
            name: '年份',
            value: yearList(),
        }, {
            key: 'lang',
            name: '语言',
            value: optList(['国语', '英语', '粤语', '闽南语', '韩语', '日语', '其它']),
        }, {
            key: 'by',
            name: '排序',
            value: sortList(),
        }],
        '3': [{
            key: 'class',
            name: '类型',
            value: optList(['选秀', '情感', '访谈', '播报', '旅游', '音乐', '美食', '纪实', '曲艺', '生活', '游戏互动', '财经', '求职']),
        }, {
            key: 'area',
            name: '地区',
            value: optList(['内地', '港台', '日韩', '欧美']),
        }, {
            key: 'year',
            name: '年份',
            value: yearList(),
        }, {
            key: 'lang',
            name: '语言',
            value: optList(['国语', '英语', '粤语', '闽南语', '韩语', '日语', '其它']),
        }, {
            key: 'by',
            name: '排序',
            value: sortList(),
        }],
        '4': [{
            key: 'class',
            name: '剧情',
            value: optList(['情感', '科幻', '热血', '推理', '搞笑', '冒险', '萝莉', '校园', '动作', '机战', '运动', '战争', '少年', '少女', '社会', '原创', '亲子', '益智', '励志', '其他']),
        }, {
            key: 'area',
            name: '地区',
            value: optList(['国产', '日本', '欧美', '其他']),
        }, {
            key: 'year',
            name: '年份',
            value: yearList(),
        }, {
            key: 'lang',
            name: '语言',
            value: optList(['国语', '英语', '粤语', '闽南语', '韩语', '日语', '其它']),
        }, {
            key: 'by',
            name: '排序',
            value: sortList(),
        }],
    };
}

export function __jsEvalReturn() {
    return {
        init: init,
        home: home,
        homeVod: homeVod,
        category: category,
        detail: detail,
        play: play,
        search: search,
    };
}
