// ===== 自定义解析接口：填你自己的 type=1 JSON 解析地址（留空则由客户端 parses 里的“自定义”解析） =====
var CUSTOM_PARSE = "";

var rule = {
    title: '腾讯视频',
    host: 'https://v.qq.com',
    homeUrl: 'https://v.qq.com/x/qqlist?channel=tv&page=1',
    detailUrl: 'https://node.video.qq.com/x/api/float_vinfo2?cid=fyid',
    searchUrl: '**',
    searchable: 2,
    filterable: 1,
    multi: 1,
    url: 'https://v.qq.com/x/qqlist?channel=fyclass&page=fypage',
    filter: {
        "tv": [{
            "key": "sort",
            "name": "排序",
            "value": [{"n": "最热", "v": "75"}, {"n": "最新上架", "v": "79"}, {"n": "高分好评", "v": "85"}]
        }, {
            "key": "itype",
            "name": "类型",
            "value": [{"n": "全部", "v": "-1"}, {"n": "爱情", "v": "1"}, {"n": "都市", "v": "2"}, {"n": "青春", "v": "3"}, {"n": "奇幻", "v": "4"}, {"n": "武侠", "v": "5"}, {"n": "古装", "v": "6"}, {"n": "科幻", "v": "7"}, {"n": "猎奇", "v": "8"}, {"n": "竞技", "v": "9"}, {"n": "传奇", "v": "10"}, {"n": "逆袭", "v": "19"}, {"n": "军旅", "v": "11"}, {"n": "家庭", "v": "12"}, {"n": "喜剧", "v": "13"}, {"n": "悬疑", "v": "14"}, {"n": "权谋", "v": "15"}, {"n": "革命", "v": "16"}, {"n": "现实", "v": "17"}, {"n": "刑侦", "v": "18"}, {"n": "民国", "v": "20"}, {"n": "IP改编", "v": "21"}]
        }, {
            "key": "iarea",
            "name": "地区",
            "value": [{"n": "全部", "v": "-1"}, {"n": "内地", "v": "0"}, {"n": "中国香港", "v": "14"}, {"n": "中国台湾", "v": "4"}, {"n": "美国", "v": "8"}, {"n": "泰国", "v": "9"}, {"n": "英国", "v": "1"}, {"n": "韩国", "v": "5"}, {"n": "日本", "v": "10"}, {"n": "其他", "v": "9999"}]
        }, {
            "key": "iyear",
            "name": "年份",
            "value": [{"n": "全部", "v": "-1"}, {"n": "即将上线", "v": "1"}, {"n": "2026", "v": "2026"}, {"n": "2025", "v": "2025"}, {"n": "2024", "v": "2"}, {"n": "2023", "v": "3"}, {"n": "2022", "v": "4"}, {"n": "2021", "v": "5"}, {"n": "2020-2016", "v": "6"}, {"n": "2015-2011", "v": "7"}, {"n": "2010-2000", "v": "8"}, {"n": "更早", "v": "9"}]
        }, {
            "key": "ipay",
            "name": "资费",
            "value": [{"n": "全部", "v": "-1"}, {"n": "免费", "v": "1"}, {"n": "限免", "v": "2"}, {"n": "会员", "v": "3"}]
        }],
        "movie": [{
            "key": "sort",
            "name": "排序",
            "value": [{"n": "最热", "v": "75"}, {"n": "最新上架", "v": "79"}, {"n": "高分好评", "v": "85"}]
        }, {
            "key": "itype",
            "name": "类型",
            "value": [{"n": "全部", "v": "-1"}, {"n": "爱情", "v": "1"}, {"n": "都市", "v": "2"}, {"n": "青春", "v": "3"}, {"n": "奇幻", "v": "4"}, {"n": "武侠", "v": "5"}, {"n": "古装", "v": "6"}, {"n": "科幻", "v": "7"}, {"n": "猎奇", "v": "8"}, {"n": "竞技", "v": "9"}, {"n": "传奇", "v": "10"}, {"n": "逆袭", "v": "19"}, {"n": "军旅", "v": "11"}, {"n": "家庭", "v": "12"}, {"n": "喜剧", "v": "13"}, {"n": "悬疑", "v": "14"}, {"n": "权谋", "v": "15"}, {"n": "革命", "v": "16"}, {"n": "现实", "v": "17"}, {"n": "刑侦", "v": "18"}, {"n": "民国", "v": "20"}, {"n": "IP改编", "v": "21"}]
        }, {
            "key": "iarea",
            "name": "地区",
            "value": [{"n": "全部", "v": "-1"}, {"n": "内地", "v": "0"}, {"n": "中国香港", "v": "14"}, {"n": "中国台湾", "v": "4"}, {"n": "美国", "v": "8"}, {"n": "泰国", "v": "9"}, {"n": "英国", "v": "1"}, {"n": "韩国", "v": "5"}, {"n": "日本", "v": "10"}, {"n": "其他", "v": "9999"}]
        }, {
            "key": "iyear",
            "name": "年份",
            "value": [{"n": "全部", "v": "-1"}, {"n": "即将上线", "v": "1"}, {"n": "2026", "v": "2026"}, {"n": "2025", "v": "2025"}, {"n": "2024", "v": "2"}, {"n": "2023", "v": "3"}, {"n": "2022", "v": "4"}, {"n": "2021", "v": "5"}, {"n": "2020-2016", "v": "6"}, {"n": "2015-2011", "v": "7"}, {"n": "2010-2000", "v": "8"}, {"n": "更早", "v": "9"}]
        }, {
            "key": "ipay",
            "name": "资费",
            "value": [{"n": "全部", "v": "-1"}, {"n": "免费", "v": "1"}, {"n": "限免", "v": "2"}, {"n": "会员", "v": "3"}]
        }],
        "variety": [{
            "key": "sort",
            "name": "排序",
            "value": [{"n": "最热", "v": "75"}, {"n": "最新上架", "v": "79"}, {"n": "高分好评", "v": "85"}]
        }, {
            "key": "itype",
            "name": "类型",
            "value": [{"n": "全部", "v": "-1"}, {"n": "爱情", "v": "1"}, {"n": "都市", "v": "2"}, {"n": "青春", "v": "3"}, {"n": "奇幻", "v": "4"}, {"n": "武侠", "v": "5"}, {"n": "古装", "v": "6"}, {"n": "科幻", "v": "7"}, {"n": "猎奇", "v": "8"}, {"n": "竞技", "v": "9"}, {"n": "传奇", "v": "10"}, {"n": "逆袭", "v": "19"}, {"n": "军旅", "v": "11"}, {"n": "家庭", "v": "12"}, {"n": "喜剧", "v": "13"}, {"n": "悬疑", "v": "14"}, {"n": "权谋", "v": "15"}, {"n": "革命", "v": "16"}, {"n": "现实", "v": "17"}, {"n": "刑侦", "v": "18"}, {"n": "民国", "v": "20"}, {"n": "IP改编", "v": "21"}]
        }, {
            "key": "iyear",
            "name": "年份",
            "value": [{"n": "全部", "v": "-1"}, {"n": "即将上线", "v": "1"}, {"n": "2026", "v": "2026"}, {"n": "2025", "v": "2025"}, {"n": "2024", "v": "2"}, {"n": "2023", "v": "3"}, {"n": "2022", "v": "4"}, {"n": "2021", "v": "5"}, {"n": "2020-2016", "v": "6"}, {"n": "2015-2011", "v": "7"}, {"n": "2010-2000", "v": "8"}, {"n": "更早", "v": "9"}]
        }],
        "cartoon": [{
            "key": "sort",
            "name": "排序",
            "value": [{"n": "最热", "v": "75"}, {"n": "最新上架", "v": "79"}, {"n": "高分好评", "v": "85"}]
        }, {
            "key": "itype",
            "name": "类型",
            "value": [{"n": "全部", "v": "-1"}, {"n": "爱情", "v": "1"}, {"n": "都市", "v": "2"}, {"n": "青春", "v": "3"}, {"n": "奇幻", "v": "4"}, {"n": "武侠", "v": "5"}, {"n": "古装", "v": "6"}, {"n": "科幻", "v": "7"}, {"n": "猎奇", "v": "8"}, {"n": "竞技", "v": "9"}, {"n": "传奇", "v": "10"}, {"n": "逆袭", "v": "19"}, {"n": "军旅", "v": "11"}, {"n": "家庭", "v": "12"}, {"n": "喜剧", "v": "13"}, {"n": "悬疑", "v": "14"}, {"n": "权谋", "v": "15"}, {"n": "革命", "v": "16"}, {"n": "现实", "v": "17"}, {"n": "刑侦", "v": "18"}, {"n": "民国", "v": "20"}, {"n": "IP改编", "v": "21"}]
        }, {
            "key": "iarea",
            "name": "地区",
            "value": [{"n": "全部", "v": "-1"}, {"n": "内地", "v": "0"}, {"n": "中国香港", "v": "14"}, {"n": "中国台湾", "v": "4"}, {"n": "美国", "v": "8"}, {"n": "泰国", "v": "9"}, {"n": "英国", "v": "1"}, {"n": "韩国", "v": "5"}, {"n": "日本", "v": "10"}, {"n": "其他", "v": "9999"}]
        }, {
            "key": "iyear",
            "name": "年份",
            "value": [{"n": "全部", "v": "-1"}, {"n": "即将上线", "v": "1"}, {"n": "2026", "v": "2026"}, {"n": "2025", "v": "2025"}, {"n": "2024", "v": "2"}, {"n": "2023", "v": "3"}, {"n": "2022", "v": "4"}, {"n": "2021", "v": "5"}, {"n": "2020-2016", "v": "6"}, {"n": "2015-2011", "v": "7"}, {"n": "2010-2000", "v": "8"}, {"n": "更早", "v": "9"}]
        }],
        "child": [{
            "key": "sort",
            "name": "排序",
            "value": [{"n": "最热", "v": "75"}, {"n": "最新上架", "v": "79"}, {"n": "高分好评", "v": "85"}]
        }, {
            "key": "itype",
            "name": "类型",
            "value": [{"n": "全部", "v": "-1"}, {"n": "爱情", "v": "1"}, {"n": "都市", "v": "2"}, {"n": "青春", "v": "3"}, {"n": "奇幻", "v": "4"}, {"n": "武侠", "v": "5"}, {"n": "古装", "v": "6"}, {"n": "科幻", "v": "7"}, {"n": "猎奇", "v": "8"}, {"n": "竞技", "v": "9"}, {"n": "传奇", "v": "10"}, {"n": "逆袭", "v": "19"}, {"n": "军旅", "v": "11"}, {"n": "家庭", "v": "12"}, {"n": "喜剧", "v": "13"}, {"n": "悬疑", "v": "14"}, {"n": "权谋", "v": "15"}, {"n": "革命", "v": "16"}, {"n": "现实", "v": "17"}, {"n": "刑侦", "v": "18"}, {"n": "民国", "v": "20"}, {"n": "IP改编", "v": "21"}]
        }, {
            "key": "iyear",
            "name": "年份",
            "value": [{"n": "全部", "v": "-1"}, {"n": "即将上线", "v": "1"}, {"n": "2026", "v": "2026"}, {"n": "2025", "v": "2025"}, {"n": "2024", "v": "2"}, {"n": "2023", "v": "3"}, {"n": "2022", "v": "4"}, {"n": "2021", "v": "5"}, {"n": "2020-2016", "v": "6"}, {"n": "2015-2011", "v": "7"}, {"n": "2010-2000", "v": "8"}, {"n": "更早", "v": "9"}]
        }],
        "doco": [{
            "key": "sort",
            "name": "排序",
            "value": [{"n": "最热", "v": "75"}, {"n": "最新上架", "v": "79"}, {"n": "高分好评", "v": "85"}]
        }, {
            "key": "itype",
            "name": "类型",
            "value": [{"n": "全部", "v": "-1"}, {"n": "爱情", "v": "1"}, {"n": "都市", "v": "2"}, {"n": "青春", "v": "3"}, {"n": "奇幻", "v": "4"}, {"n": "武侠", "v": "5"}, {"n": "古装", "v": "6"}, {"n": "科幻", "v": "7"}, {"n": "猎奇", "v": "8"}, {"n": "竞技", "v": "9"}, {"n": "传奇", "v": "10"}, {"n": "逆袭", "v": "19"}, {"n": "军旅", "v": "11"}, {"n": "家庭", "v": "12"}, {"n": "喜剧", "v": "13"}, {"n": "悬疑", "v": "14"}, {"n": "权谋", "v": "15"}, {"n": "革命", "v": "16"}, {"n": "现实", "v": "17"}, {"n": "刑侦", "v": "18"}, {"n": "民国", "v": "20"}, {"n": "IP改编", "v": "21"}]
        }, {
            "key": "iyear",
            "name": "年份",
            "value": [{"n": "全部", "v": "-1"}, {"n": "即将上线", "v": "1"}, {"n": "2026", "v": "2026"}, {"n": "2025", "v": "2025"}, {"n": "2024", "v": "2"}, {"n": "2023", "v": "3"}, {"n": "2022", "v": "4"}, {"n": "2021", "v": "5"}, {"n": "2020-2016", "v": "6"}, {"n": "2015-2011", "v": "7"}, {"n": "2010-2000", "v": "8"}, {"n": "更早", "v": "9"}]
        }]
    },
    headers: {
        'User-Agent': 'PC_UA'
    },
    timeout: 8000,
    cate_exclude: '会员|游戏|全部',
    class_name: '动漫&电影&电视剧&综艺&少儿&纪录片',
    class_url: 'cartoon&movie&tv&variety&child&doco',
    limit: 20,
    play_parse: true,
    lazy: $js.toString(() => {
        let page = input.split("?")[0];
        let dm = 'http://127.0.0.1:9978/proxy?do=danmu&site=js&url=' + page;
        if (!/^https?:\/\//.test(page)) {
            input = { parse: 0, jx: 0, url: input, danmaku: dm };
            return;
        }
        // 1) 配置中心“自定义解析”统一入口（jar 本地端点）
        try {
            let r = JSON.parse(fetch('http://127.0.0.1:9978/proxy?do=jxp&url=' + encodeURIComponent(page), { headers: { 'User-Agent': 'okhttp/3.14.9' } }));
            let u = (r && r.url) || '';
            if (r && r.parse === 0 && u.indexOf('http') === 0) {
                input = { header: { 'User-Agent': '' }, parse: 0, jx: 0, url: u, danmaku: dm };
                return;
            }
        } catch (e) {}
        // 2) 可选：本文件顶部 CUSTOM_PARSE 直连解析
        if (typeof CUSTOM_PARSE !== 'undefined' && CUSTOM_PARSE) {
            try {
                let api = CUSTOM_PARSE.indexOf('{url}') >= 0
                    ? CUSTOM_PARSE.replace('{url}', encodeURIComponent(page))
                    : CUSTOM_PARSE + (CUSTOM_PARSE.indexOf('url=') >= 0 ? '' : (CUSTOM_PARSE.indexOf('?') >= 0 ? '&url=' : '?url=')) + encodeURIComponent(page);
                let j = JSON.parse(fetch(api, { headers: { 'User-Agent': 'okhttp/3.14.9' } }));
                let u = j.url || (j.data && j.data.url) || (j.result && j.result.url) || '';
                if (u && u.indexOf('http') === 0 && u !== page) {
                    input = { header: { 'User-Agent': '' }, parse: 0, jx: 0, url: u, danmaku: dm };
                    return;
                }
            } catch (e) {}
        }
        input = { header: { 'User-Agent': '' }, parse: 1, jx: 1, url: page, danmaku: dm };
    }),
    推荐: '*',
    一级: $js.toString(() => {
        let d = [];
        try {
            let m = input.match(/channel=([^&]+)/);
            let ch = m ? m[1] : 'tv';
            let pg = parseInt((input.match(/page=(\d+)/) || [])[1] || '1', 10);
            let fl = (typeof MY_FL !== 'undefined' && MY_FL) || {};
            let CH = { tv: '100113', movie: '100173', variety: '100109', cartoon: '100119', child: '100150', doco: '100105' };
            let cid = CH[ch] || '100113';
            let fps = [];
            for (let k in fl) {
                let v = fl[k];
                if (v !== undefined && v !== null && String(v) !== '' && String(v) !== '-1') {
                    fps.push(k + '=' + v);
                }
            }
            let ctx = rule.__qq_ctx && rule.__qq_ctx.ch === ch ? rule.__qq_ctx.ctx : null;
            let body = {
                action_params: {
                    query: { page_id: 'channel_list', channel_id: cid, filter_value: '', filter_params: '' }
                },
                page_params: {
                    page_type: 'operation',
                    page_id: 'channel_list',
                    channel_id: cid,
                    filter_params: fps.join('&')
                },
                is_new_mark_label: '0',
                device_info: {}
            };
            if (pg > 1 && ctx) {
                body.page_context = ctx;
            }
            let html = fetch('https://pbaccess.video.qq.com/trpc.multi_vector_layout.mvl_controller.MVLPageHTTPService/getMVLPage?vversion_platform=16', {
                method: 'POST',
                headers: {
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
                    'Content-Type': 'application/json',
                    'Origin': 'https://v.qq.com',
                    'Referer': 'https://v.qq.com/'
                },
                body: JSON.stringify(body)
            });
            let json = JSON.parse(html);
            let data = json.data || {};
            rule.__qq_ctx = { ch: ch, ctx: data.page_context || null };
            let cards = ((data.modules || {}).normal || {}).cards || [];
            let list = [];
            for (let c of cards) {
                let cl = (c.children_list || {}).poster_card;
                if (cl && cl.cards) {
                    list = list.concat(cl.cards);
                }
            }
            for (let it of list) {
                let p = it.params || {};
                if (!p.cid) continue;
                let pic = p.new_pic_vt || p.new_pic_hz || '';
                if (pic && !/^https?:/.test(pic)) {
                    pic = 'https:' + pic;
                }
                d.push({
                    vod_id: p.cid,
                    vod_name: p.title || '',
                    vod_pic: pic,
                    vod_remarks: [p.year || '', p.main_genre || ''].join(' ').trim()
                });
            }
        } catch (e) {
            log('腾讯视频列表解析出错:' + e.message);
        }
        VODS = d;
    }),
    二级: $js.toString(() => {
        VOD = {};
        let d = [];
        let video_list = [];
        let video_lists = [];
        let QZOutputJson;
        let html = fetch(input, fetch_params);
        let sourceId = /get_playsource/.test(input) ? input.match(/id=(\d*?)&/)[1] : input.split("cid=")[1];
        let cid = sourceId;
        let detailUrl = "https://v.qq.com/detail/m/" + cid + ".html";
        try {
            let json = JSON.parse(html);
            VOD = {
                vod_url: input,
                vod_name: json.c.title,
                type_name: json.typ.join(","),
                vod_actor: json.nam.join(","),
                vod_year: json.c.year,
                vod_content: json.c.description,
                vod_remarks: json.rec,
                vod_pic: urljoin2(input, json.c.pic)
            }
        } catch (e) {}
        if (/get_playsource/.test(input)) {
            eval(html);
            let indexList = QZOutputJson.PlaylistItem.indexList;
            indexList.forEach(function(it) {
                let dataUrl = "https://s.video.qq.com/get_playsource?id=" + sourceId + "&plat=2&type=4&data_type=3&range=" + it + "&video_type=10&plname=qq&otype=json";
                eval(fetch(dataUrl, fetch_params));
                let vdata = QZOutputJson.PlaylistItem.videoPlayList;
                vdata.forEach(function(item) {
                    d.push({
                        title: item.title,
                        pic_url: item.pic,
                        desc: item.episode_number + "\t\t\t播放量：" + item.thirdLine,
                        url: item.playUrl
                    })
                });
                video_lists = video_lists.concat(vdata)
            })
        } else {
            let json = JSON.parse(html);
            video_lists = json.c.video_ids;
            let url = "https://v.qq.com/x/cover/" + sourceId + ".html";
            if (video_lists.length === 1) {
                let vid = video_lists[0];
                let o_url = "https://union.video.qq.com/fcgi-bin/data?otype=json&tid=1804&appid=20001238&appkey=6c03bbe9658448a4&union_platform=1&idlist=" + vid;
                let o_html = fetch(o_url, fetch_params);
                eval(o_html);
                if (QZOutputJson.results && QZOutputJson.results.length > 0) {
                    let it1 = QZOutputJson.results[0].fields;
                    url = "https://v.qq.com/x/cover/" + cid + "/" + vid + ".html";
                    d.push({
                        title: it1.title,
                        url: url
                    })
                } else {
                    url = "https://v.qq.com/x/cover/" + cid + "/" + vid + ".html";
                    d.push({
                        title: "正片播放",
                        url: url
                    })
                }
            } else if (video_lists.length > 1) {
                for (let i = 0; i < video_lists.length; i += 30) {
                    video_list.push(video_lists.slice(i, i + 30))
                }
                video_list.forEach(function(it, idex) {
                    let o_url = "https://union.video.qq.com/fcgi-bin/data?otype=json&tid=1804&appid=20001238&appkey=6c03bbe9658448a4&union_platform=1&idlist=" + it.join(",");
                    let o_html = fetch(o_url, fetch_params);
                    eval(o_html);
                    QZOutputJson.results.forEach(function(it1) {
                        it1 = it1.fields;
                        let url = "https://v.qq.com/x/cover/" + cid + "/" + it1.vid + ".html";
                        d.push({
                            title: it1.title,
                            pic_url: it1.pic160x90.replace("/160", ""),
                            desc: it1.video_checkup_time,
                            url: url,
                            type: it1.category_map && it1.category_map.length > 1 ? it1.category_map[1] : ""
                        })
                    })
                })
            }
        }

        let playFrom = [];
        let playUrl = [];

        let ygKeywords = ["预告", "花絮", "片花", "特辑", "幕后", "采访", "制作", "MV", "主题曲"];

        let yg = d.filter(function(it) {
            return it.type && ygKeywords.some(keyword => it.type.includes(keyword));
        });
        let zp = d.filter(function(it) {
            return !(it.type && ygKeywords.some(keyword => it.type.includes(keyword)));
        });

        if (zp.length > 0) {
            playFrom.push("\u0045\u0061\u0073\u0079\u0054\u0056\u002d\u817e\u8baf\u89c6\u9891");
            playUrl.push(zp.map(it => it.title + "$" + it.url).join("#"));
        }

        if (yg.length > 0) {
            let 预告 = yg.filter(it => it.type && it.type.includes("预告"));
            let 花絮片花 = yg.filter(it => it.type && (it.type.includes("花絮") || it.type.includes("片花")));
            let 特辑 = yg.filter(it => it.type && (it.type.includes("特辑") || it.type.includes("幕后")));

            if (预告.length > 0) {
                playFrom.push("\u9884\u544a");
                playUrl.push(预告.map(it => it.title + "$" + it.url).join("#"));
            }
            if (花絮片花.length > 0) {
                playFrom.push("花絮片花");
                playUrl.push(花絮片花.map(it => it.title + "$" + it.url).join("#"));
            }
            if (特辑.length > 0) {
                playFrom.push("\u7279\u8f91");
                playUrl.push(特辑.map(it => it.title + "$" + it.url).join("#"));
            }
        }

        VOD.vod_play_from = playFrom.join("$$$");
        VOD.vod_play_url = playUrl.join("$$$");
    }),
    搜索: $js.toString(() => {
        let d = [],
            keyword = (typeof KEY !== 'undefined' && KEY) || input;
        let seenIds = new Set();

        function vodSearch(keyword, page = 0) {
            return request('https://pbaccess.video.qq.com/trpc.videosearch.mobile_search.MultiTerminalSearch/MbSearch?vplatform=2', {
                body: JSON.stringify({
                    version: "25042201",
                    clientType: 1,
                    filterValue: "",
                    uuid: "B1E50847-D25F-4C4B-BBA0-36F0093487F6",
                    retry: 0,
                    query: keyword,
                    pagenum: page,
                    isPrefetch: true,
                    pagesize: 30,
                    queryFrom: 0,
                    searchDatakey: "",
                    transInfo: "",
                    isneedQc: true,
                    preQid: "",
                    adClientInfo: "",
                    extraInfo: {
                        isNewMarkLabel: "1",
                        multi_terminal_pc: "1",
                        themeType: "1",
                        sugRelatedIds: "{}",
                        appVersion: ""
                    }
                }),
                headers: {
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/98.0.4758.139 Safari/537.36',
                    'Content-Type': 'application/json',
                    'Origin': 'https://v.qq.com',
                    'Referer': 'https://v.qq.com/'
                },
                method: 'POST'
            });
        }

        const nonMainContentKeywords = [
            '：', '#', '特辑', '“', '剪辑', '片花', '独家', '专访', '纯享',
            '制作', '幕后', '宣传', 'MV', '主题曲', '插曲', '彩蛋',
            '精彩', '集锦', '盘点', '回顾', '解说', '评测', '反应', 'reaction'
        ];

        function isMainContent(title) {
            if (!title) return false;
            if (title.includes('<em>') || title.includes('</em>')) return false;
            return !nonMainContentKeywords.some(keyword => title.includes(keyword));
        }

        function isQQPlatform(playSites) {
            if (!playSites || !Array.isArray(playSites)) return true;
            return playSites.some(site => site.enName && site.enName.toLowerCase() === 'qq');
        }

        try {
            let html = vodSearch(keyword, 0);
            let json = JSON.parse(html);

            function processItemList(itemList) {
                if (!itemList) return;

                itemList.forEach(it => {
                    if (it.doc && it.doc.id && it.videoInfo &&
                        isMainContent(it.videoInfo.title) &&
                        isQQPlatform(it.videoInfo.playSites) &&
                        Object.keys(it.videoInfo.episodeSites || {}).length > 0) {

                        const itemId = it.doc.id;
                        if (!seenIds.has(itemId)) {
                            seenIds.add(itemId);
                            d.push({
                                title: it.videoInfo.title,
                                img: it.videoInfo.imgUrl || "",
                                url: itemId,
                                desc: it.videoInfo.secondLine || ""
                            });
                        }
                    }
                });
            }

            if (json.data && json.data.normalList) {
                processItemList(json.data.normalList.itemList);
            }

            if (json.data && json.data.areaBoxList) {
                json.data.areaBoxList.forEach(box => {
                    processItemList(box.itemList);
                });
            }

        } catch (e) {
            log("搜索出错: " + e.message);
        }

        setResult(d);
    })

};
