"""
多多剧 - OK影视 / CatVod py 源
数据源: 多多剧 App (com.duoduojuto.vod v13.0) 接口, 纯 Python 复刻 App 协议。

  接口域: http://156.225.27.16:8762/apptov5/
  请求头: User-Agent: Dart/2.19 (dart:io)
          appto-local-uuid: 3d2fd33d-9e46-4dc7-8c84-54d49969415c
          (sign 与 uuid 绑定; 同一路径的 sign 可复用, 不校验 query)

  响应: {"ENCRYPTION":1,"data":"##d..."}
        1) data[3:] 前面拼 "H4sIAAAAAAAA" 后 base64 解码 -> gzip -> 得到 base64 文本 mid
        2) base64 解码 mid -> 密文, AES-256-CBC/PKCS7 解密
        key/iv = sha256("izhF5vBE26" + "com.duoduojuto.vod") 的 hexdigest
                 key = hex[:32] 的 ASCII 字节(32 字节), iv = hex[32:48] 的 ASCII 字节
        (算法取自 APK libapp.so 的响应拦截器, 已实测)

  接口:
    配置: /v1/config/get?p=android           -> get_type(分类+筛选) / get_parsing(解析)
    首页: /v1/home/data?id=1&mold=1          -> sections[].items
    分类: /v1/vod/lists?type_id&page&pageSize&area&lang&year&order
    搜索: /v1/search/lists?wd&page&type
    详情: /v1/vod/getVod?id                   -> vod_play_list[]
    播放: POST /v2/parsing/proxy (multipart: play_url,label,use_label,key) -> url
          已是 m3u8/mp4 的源直接返回, 网页源(qiyi/qq 等)走解析
"""
import base64
import json
import re
import ssl
import sys
import urllib.parse
import urllib.request
import zlib

try:
    sys.path.append('..')
    from base.spider import Spider as _Base
except Exception:
    class _Base(object):
        def init(self, extend=""):
            pass

# 自建图片中继（Node/Jimp，部署于 37nfyzfa41slhpp7fmu.traesite.cn）
#   GET /thumb?u=<原图>&w=300 -> 等比缩放 JPEG，内存缓存，失败 302 回原图
IMG_RELAY = "https://37nfyzfa41slhpp7fmu.traesite.cn"
IMG_HOST = "imgvod.s3.ap-east-1.amazonaws.com"

# ---------------- 纯 Python AES-CBC 解密（查表实现） ----------------
_SBOX = [
0x63,0x7c,0x77,0x7b,0xf2,0x6b,0x6f,0xc5,0x30,0x01,0x67,0x2b,0xfe,0xd7,0xab,0x76,
0xca,0x82,0xc9,0x7d,0xfa,0x59,0x47,0xf0,0xad,0xd4,0xa2,0xaf,0x9c,0xa4,0x72,0xc0,
0xb7,0xfd,0x93,0x26,0x36,0x3f,0xf7,0xcc,0x34,0xa5,0xe5,0xf1,0x71,0xd8,0x31,0x15,
0x04,0xc7,0x23,0xc3,0x18,0x96,0x05,0x9a,0x07,0x12,0x80,0xe2,0xeb,0x27,0xb2,0x75,
0x09,0x83,0x2c,0x1a,0x1b,0x6e,0x5a,0xa0,0x52,0x3b,0xd6,0xb3,0x29,0xe3,0x2f,0x84,
0x53,0xd1,0x00,0xed,0x20,0xfc,0xb1,0x5b,0x6a,0xcb,0xbe,0x39,0x4a,0x4c,0x58,0xcf,
0xd0,0xef,0xaa,0xfb,0x43,0x4d,0x33,0x85,0x45,0xf9,0x02,0x7f,0x50,0x3c,0x9f,0xa8,
0x51,0xa3,0x40,0x8f,0x92,0x9d,0x38,0xf5,0xbc,0xb6,0xda,0x21,0x10,0xff,0xf3,0xd2,
0xcd,0x0c,0x13,0xec,0x5f,0x97,0x44,0x17,0xc4,0xa7,0x7e,0x3d,0x64,0x5d,0x19,0x73,
0x60,0x81,0x4f,0xdc,0x22,0x2a,0x90,0x88,0x46,0xee,0xb8,0x14,0xde,0x5e,0x0b,0xdb,
0xe0,0x32,0x3a,0x0a,0x49,0x06,0x24,0x5c,0xc2,0xd3,0xac,0x62,0x91,0x95,0xe4,0x79,
0xe7,0xc8,0x37,0x6d,0x8d,0xd5,0x4e,0xa9,0x6c,0x56,0xf4,0xea,0x65,0x7a,0xae,0x08,
0xba,0x78,0x25,0x2e,0x1c,0xa6,0xb4,0xc6,0xe8,0xdd,0x74,0x1f,0x4b,0xbd,0x8b,0x8a,
0x70,0x3e,0xb5,0x66,0x48,0x03,0xf6,0x0e,0x61,0x35,0x57,0xb9,0x86,0xc1,0x1d,0x9e,
0xe1,0xf8,0x98,0x11,0x69,0xd9,0x8e,0x94,0x9b,0x1e,0x87,0xe9,0xce,0x55,0x28,0xdf,
0x8c,0xa1,0x89,0x0d,0xbf,0xe6,0x42,0x68,0x41,0x99,0x2d,0x0f,0xb0,0x54,0xbb,0x16]
_INV_SBOX = [0] * 256
for _i, _v in enumerate(_SBOX):
    _INV_SBOX[_v] = _i


def _gfmul(a, b):
    p = 0
    for _ in range(8):
        if b & 1:
            p ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1B
        b >>= 1
    return p


_MUL9 = [_gfmul(i, 9) for i in range(256)]
_MUL11 = [_gfmul(i, 11) for i in range(256)]
_MUL13 = [_gfmul(i, 13) for i in range(256)]
_MUL14 = [_gfmul(i, 14) for i in range(256)]
_RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36, 0x6C, 0xD8, 0xAB, 0x4D]
_W_CACHE = {}


def _key_expansion(key):
    key = bytes(key)
    if key in _W_CACHE:
        return _W_CACHE[key]
    nk = len(key) // 4
    nr = nk + 6
    w = [list(key[4 * i:4 * i + 4]) for i in range(nk)]
    for i in range(nk, 4 * (nr + 1)):
        t = list(w[i - 1])
        if i % nk == 0:
            t = [_SBOX[b] for b in (t[1:] + t[:1])]
            t[0] ^= _RCON[i // nk - 1]
        elif nk > 6 and i % nk == 4:
            t = [_SBOX[b] for b in t]
        w.append([w[i - nk][j] ^ t[j] for j in range(4)])
    _W_CACHE[key] = (w, nr)
    return w, nr


def _dec_block(w, nr, blk):
    s = [[blk[r + 4 * c] for c in range(4)] for r in range(4)]
    for c in range(4):
        for r in range(4):
            s[r][c] ^= w[nr * 4 + c][r]
    for rnd in range(nr - 1, -1, -1):
        for r in range(1, 4):
            s[r] = s[r][-r:] + s[r][:-r]
        for r in range(4):
            s[r] = [_INV_SBOX[b] for b in s[r]]
        for c in range(4):
            for r in range(4):
                s[r][c] ^= w[rnd * 4 + c][r]
        if rnd != 0:
            for c in range(4):
                a0, a1, a2, a3 = s[0][c], s[1][c], s[2][c], s[3][c]
                s[0][c] = _MUL14[a0] ^ _MUL11[a1] ^ _MUL13[a2] ^ _MUL9[a3]
                s[1][c] = _MUL9[a0] ^ _MUL14[a1] ^ _MUL11[a2] ^ _MUL13[a3]
                s[2][c] = _MUL13[a0] ^ _MUL9[a1] ^ _MUL14[a2] ^ _MUL11[a3]
                s[3][c] = _MUL11[a0] ^ _MUL13[a1] ^ _MUL9[a2] ^ _MUL14[a3]
    return bytes([s[r][c] for c in range(4) for r in range(4)])


def aes_cbc_decrypt(key, iv, data):
    data = bytes(data)
    data = data[:len(data) // 16 * 16]
    if not data:
        return b""
    w, nr = _key_expansion(key)
    out = bytearray()
    prev = bytes(iv)
    for i in range(0, len(data), 16):
        blk = data[i:i + 16]
        d = _dec_block(w, nr, blk)
        out += bytes(bytearray(d[x] ^ prev[x] for x in range(16)))
        prev = blk
    p = out[-1]
    if 1 <= p <= 16 and out[-p:] == bytes([p]) * p:
        del out[-p:]
    return bytes(out)


# ---------------- 协议常量 ----------------
API_HOST = "http://156.225.27.16:8762"
API_PREFIX = "/apptov5"
APP_UUID = "3d2fd33d-9e46-4dc7-8c84-54d49969415c"
APP_UA = "Dart/2.19 (dart:io)"
PLAY_UA = ("Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
           "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36")

API_KEY = b"efed2e031b535ed95a120e4852571bd8"
API_IV = b"ced86f26c354228b"

PAGE_SIZE = 21
REQ_TIMEOUT = 15

# 同一路径的 sign 可复用（服务端只校验 sign 与 uuid，不校验 query 参数）
SIGNS = {
    '/apptov5/v1/config/get': 'ErYL3eRBX4Ib8D6bqO7P6rD0CZq6O2IJb8lj2GWkZnaSOpUAEMCfcsxbQhB8ksgb5SThwRG1bSOda4vt23ssh66yFNnFZ4T9fJoov2HYYc15VkLGZhSExLFmJV6vIxJn4BZdAe/2sApWIPIftSklLFO8Wyf9nnf7Rs++beUdVQgGZQ5wLyZVBNSG/SC4/4aBce4PaVpQjXfs1JUhJCywGshAlGG8AdlIukMUklbDJN45iks9zc73u7P+JeKuOpwvXBMXH2JPyxec1cC57Hg15Nwr+0R0k3BM8xLizaq9H/V7pUzBskSuY8jT+6Yu0cho9n6jrSwDYDnpQ44iwe/W3gdYGeFl8HbqnRfTZWEcJkfjq1FF4zAPNMdqpBcBCxD6coyDyl39EoJ0Gml6QCO6BWK4a8IvQAirY/ruvFUYmE1eM8SzBJUENtKxoaSy/3+klcDujckugWrbIRu1GCbaO/20WNe/kEvdLaiBQQYU2c6iT+ADsyMbIuKz3wa6mkW7rpW0rJEPWtgRQ88Nt282igSuEYFK7953I1bb73voPrXDWgeKQBk9MB6PGrsSf4Ad0h5JFV1BwZ6oZyUCpYSojSeTlHFOAOGFirwQPHC3OYB6gD6+5ZP0Uu1n+UO/LMIURtS5+ellginTbmoifHOxBkXFGzbZdRBRCoI1tTWeFrs=',
    '/apptov5/v1/home/data': 'dF2F4fS+hpKNsfqNVlSlT2gUJEGHcLKU+ALaVO864aBTbjT/MGSOiptVrQnaHIfnrlGOybMBnkdqLAqVMGjSBnCtDx2oyha6Yj1tdsV6j4+AsdzaHyvZJxuuIeqFi2k4mJ6eqG4lOZ1huz2H+uIW8pRSoFQrwh4fWWApiSF3HCV0qw6A+mzBJNmLky1x+fZmxOXWrGEj5tquOU8V41VKmKgoAp2H3jZjCznibW09k+1BImJ8bQdOEsqVsuXB0Cbrc2BG3fXnYLSJwo3gBlLVZX1eaZ1wvG0g190jGUmXloeZBM7o+umhdAj6QdZmeCC4VA0frcxFZ2nVEjLUCuWKSU9gzOsvy8JBB/77opEUfCz9Yyo9kI6wDpUkNY8SMQfPwwmwXH/9SiEPDSg6TH0lKcTir2pSX3IhaC1qBWxDKCfqONCvMmvHeRELkV5h3LlZQamL2AuFA9x6VaZuRq3Q4+LRsoBIo7dFnQhAcux+oS7PhXiszPHW2BVikfGyPNAFri52rCx1O2I8DYGAQ1CejbwU9lvpoX1VM7fdL4L4MhybN2HpOS9659kMT/h067c0Vv04YkmnpT6mB2/KsbO1kL0OwincxajumgkCP8nwt0jWwhk0V5rTvP19Rp0tcXjN5f5Wlkw6G94Z+8A/4rQYIpVAAgQkSFkt90iolWokpWs=',
    '/apptov5/v1/other/upgrade': 'XizYj36iJvFOjeAoD1q2a7FY/Lq1c/Zps54Fx1RDvfhQ6D3tpsSXFjTlVCV+we71TQDPVbIfEnh+dkFcizFo7Ax46KAsSOpSEdhhFeEmH1TF2k19JXgKxp4FmIHsXSoyyfukXUYZB40fqRWEqg7tH35sb3xoVTeDggWBzAJN4uohdz4zQIXGVwKaYBQpfFF3GvoAvVKohl9ERYCxpyLmRDfNg8SUrBPnVP4GZLEuhGEc1pxjOkh1JUlBDsNArooz21uUZZKHnSCK7XGi+G2juzVx94Z0g3I5JNkVHct18vW4xBNNys8dKJ6FJ5sFLBEA6cz9X4q7fop26/PSmkc/dwgD+vesfSRAKFo/UuDi9XBFwlC1AoCuVjubBOyUY1EUqzrTnYvlhcOI+e/uhoQO27waIBYLxGHZBe04yDCarFzNpzvnEbZiiBzZHPn98KylZxqnfmmE5wz5bviQPHyq+rigRQ6L/pbdybDK22NltGJCQeAa1p1oOQOJUEl9ap9LxBQaVTCxGqSDOLpCmEfmm8WP4eodvPZfPkEiWuIcfTusXHVZEZS48lYDQrCuLsTJLFsjrt0B7Fw9CgNvrHy35ZUyX+S82pe6KGsIUNNN2A3gaSwm0q2Qt937XjCYeNuKVCPP4LohUooDMXj7zA+3WsPRKjnh32Kax3xAvh54fWg=',
    '/apptov5/v1/vod/lists': 'OUdOJtLVbVP5Xn2C6s6qJiwPKV1Dkyb72ixB3V6CLK45EIuzo+BO4CIMOs/ECFJQ5QXnwppQ9EFB3LM//ud8/h5DuY4mnvAXM2LKF2/2gNuQAh3OtuLEv2xLaGoqiqE3BCNXymjIhwmxPF42uqg1onHDFe/pZqKVV1QED9ZpEXwFvYD7pdaK+2aUSN+jmiDmKrlZS2HbM8bPIxx6tbTOyGXrWTCoNb+A2nKv4lS+S0OjHLoTEpc4ycEx6c1wuRGUmn4dU06SMlkPDaHmHfhLsbR8YMUGYbj0+SW/4F9mFlR47jSwwE187+MpGEO4obxqKt1zMHFs+KaTQpF6FxPCspP/z06EWj1aEL+maxKKn2Feld+mMMU3O+dsVZmHdP2coP5ndQLXt4MGmexOF4/KP11y3SsIKsw05KhpRMxxbZO/3d3+4zJ2XyQ0hsj2krmqIUylViSy41yT1vtYqVHc7n0iRY9O1jLrN0vX+AzA9XtzSZzZiZ31gF9GtS1K4qD/sklz1+DANE4370vYlSPKMA9s7FpoSkECmwTON/9sPptWAmtc8ic13ckEeM1hlO4ARF2qgqMbWxyQG0OcyOWDT0WBMV/O1FgntpzxugOqW1JTwqCeEgF9m4HAYk8nOoq4ovDEzb/gPnNNENp55OBzhZ6fHYr1Hd4xDqvIq3cuOdw=',
    '/apptov5/v1/search/config': 'h3w4MgiwNLNFANZ70OyOkmDMbJ9McfOph6+TNtphZQW3PM3HWRkBd5QVpDjfz1BmZpRmcuKmAnH/+pgOjqMZYbf5PYDpe3Ff7E53Pz+yAfcYvObGct1bDAKxoJ4u+TQFRpDYUjm/Yk5jmBZ38NgFjC/F/ArPP37PuMynSgE1OA8MPsqNguQwsenpThvmCW3Z1CEDcex/PIbGTjPjv4bvGjG15+jMAwu01a/kM5C1b6YDy+qY80dmFJMSaCeUgHKgKoow/k4JHQlxy8ONPlJdfgCQ/Pwa2d1So7GHTtiVux7AteoA0udGnQJe3gKyryV6tEHl8vzIMf6oROuQXT/JJ4PRYkICmONX7WajiBPc8NE5A4yR7rvqXRD6tz7FyZZEZ+b+jhgX5n0av2M1WW3qPi0q5O2oLQTxugKnGPBD2pytO1yOxE133x5tGh7WtZG9D++8foG0v1/bqIkV1hzq5K4EvHhpYvUS9z74sOE6kn7WuEa1nKeeQpQQcF6TTEIy9D4KmDW0DLGuWLMV4xZ96i73c/pqiZQBL8pjtvJDubKLLiJj+TUCJUu14X9T6UUIVvdt9AwWGK0wLxiJ3kaIS08hGjL0ASkyflmVlikDw4MJnjlPJsALEt3cNej0e9IQRSUkFQaKjWcY3MLMOUxVTru33/Y+TdYy+FlTsktcBtY=',
    '/apptov5/v1/search/lists': 'kFt+e5fIP1oG3e5kwMpeL8sRfKi9eiSHTeok+iibFCk1ms1VornPSH1jo3LRXpH7cd/pu2Bdv1KjCfQp/aG7o8Y+81JXx/aOcvD9SrxfBaCVVTrcabLoQB2NgFMOZE9gHw9gFBJKMDHjnBZv1dmJl6wIGqDssJr2e77BBwicwTvdiMPM6rZFwGkpBlYsfK4C5VtMcIeSr5PK5k5EW5c/c+08VsXp3YJx1KFwFF7mbqmod4G4QLBnDCC79Dt5PFARv5Qi3bg0HtFaH64EgJVK22dK8mKLuvnpLtfdDlQZBYt862yvqQg9Ma4qn6ZifCPdA9IH7XzL6Z1WFkNDftrPkYJkrBxVOgVpX3P5CA3h7TM1Sol5p/MYon4VN7ibs+aCZ45TP3ELTr0PB1pVZNO8+6RZmVPR3pyuqfMbzF7myPHb9Q7LXOfzm2CidFY+8dpr0AS3Mf7AkcWY7L50GdqzdlVIon6u70IogKngW7qBf1+M/cdztYs3HpgwFey83gp92eLL/jPlB5dpuOF+jhfVATuNWqVy6eAA/S6vHFvutZ7TgzZHUjScz4FfdjbxT63Lm+UYVAmE2MNZO5jbuULcr58oZXjNvl6yQGluOLDe0mUXVQdJZodBKBUQpH3Cl1hrAJGbH5LBRMFS+i48iQ0hwUKTnW/QDZyMf4AkY1mwM9k=',
    '/apptov5/v1/vod/getVod': 'M7x6AX8WCkUUWGmDpnPdegW594sGWmKdzcOUpcu4xSqrTUC6NeKJaQ3cusCVarzk3I6Jt0Dcy6VDoghLxcj/TNhk0qKOF3dArGrbjD4tYITGyuAYTcIh9WFXuWzHXGLRo8rzk+cPSR12jLkxOKXkC3GXEVzT3+iM7mZpDuhGlVFkV87b4mLnswbvmMXl3biUdv/z8ioui7T7IwFBJ9hROIM3VGUEAn2jbSj4GbN9ebzcc69I9laBLoel1CzLDgUmRFrhkSrKQELl9mPpb/wHoadpwZKg2M+SAu2gz7lBTUfFn5tExPtGunaUfoMMbs9n7GtDG8eUzHYNkofQpdpK2GSxc3SqxIYKj6zfeAN05CgoQJVd1lV7XZsxA7s50pjbstKuriI1xJKI5dl91rFyZneCifqpevB+Fswj2gy2XknzMGuZLVx8zBrM1hUIik/A3k064Kt2Fl83ubPZ2bkTyIRYxjfnGPc5xJi1CmawNWcwDEiD5ZiHazckcvWf1Nj3Di1bHPfEsyOzLlg30jgIQuS4MJ9Wj/UpJfQfjPhk18KcjYWWas2zTDMW6oXLLnk7yLNsYXTeqt9+tx1xp90gAZ4DrJIOY6ah7Q0zzNvC3n1zlURFRwk1MyPq8okwfX+ttuUBS51ABkCLxKvfVTvfsLWKF/WXXcroeZM65bOusT4=',
    '/apptov5/v2/comment/lists': 'NFDuk+xuAY0JVwtspzR3nGtrq03mi6rLm+UsNUNXpWsWdJuqshPo5Xyhc/suQ9x8V8fb6qWTIeRgVrMge6y+zgPM+YgZ0BzPyAAgDORIJiItmSk2M01zOgIKB61WhqrADoNSXQpkooBwchQXWPIocyjoTlGv0VyoD6QgtbvKAmOKdY8u/YVil7B2RKzyOheV9JQRLxH4P2vakdfjk0c6Mx09kxucTlCtOgNkeBqIG0pFqOq3rIXQzLcW8rhy4qGvaEBZergw7L/lZjA+V7OhHpk2v5Katl1XxEaPHL0fj4/2rWYAua2uZEWx+IicilR8tWMsYmSztQR96cxLhk0jG4nW0YrOCsp+rRTUDGBnh2Ny0r3aunhRwYUVn9ZN/jDAcrcQcO3vuxA2eakwot17kdqiEaCBbI8NfScLq8zs4FM2uBC/nTyKqmV4nl3PcrnXgWFiWkmYlQe00uC4i6K+KQk1rTAxyfrS/bjkjqsIlHXq/Tz1DbEN/u4OzNtR4sh78WM/X3DukBZw+bURoRuh5BsK1s4bWxCPJd5IYdYLkMeglu1+Wqdq+uWWcxCjuE0tqW0GDgh2qt8UZqQfiqO8/2QKFHHteWipaqbPAkOEQcZ8s2uIhNxxE3vwprWuzkKN4hyLqfigwO/oKy0ti7G3PxdqLbFx4Ei1plkNri2zx2M=',
    '/apptov5/v1/vod/getRelVodLists': 'B8kNmqkAZkH+shc39L3kfky7/YbmwkfiVFHkGeDzV1BAgdsVa6oeX1jaOwmt/AONaizEvpugbfY9swvVyiSbORQfqmKe7aliYrCeFLxkyr0sUeCHW70U1DKKISAYR4n2d5UtmndAXfRMsba5514nY7cR2mQBNKT96g+izGN7fiwCW1xROeL1zR7WzgIfxF+hXeBVE+gHw8CvgKg5hF7kIABe1nNGpK9osDr5WNg2i88xMbItFv6w1Sv5U7uqjaU+H7ojlCyU53ixiFNwDUP50/QZHmCe1E9s70fK+NyEciuYcZw/ugMVswL2vEkmpMXRCZGMTLLEp73wxYBZHU6n6zKDDGag8LlkjNvvugqY9FuoFNHHezLWlsAiJrZS6UIau72PesLVYojG18VVYQo1C/kLL4znY/qtynAiaRG5jnwLSgfwKFNB3/b9zb8VHM/qTmzMRZppEepDPxI/BjGdP6gqYGC0Vb9L0sR/rc7QhL/+EtORIy9y2lywQ/V19cpCf7I0WnDJOsxE/4nb+IqVCB/FTYVzmT/nAeFJObYYTEwAHjbWTubrfGWdstHDEY1TOrL0/TJWaeIomV0M/IghX1ua46rPt7QhXmXI+QsPUqRluHJBuTwa4nP9omWLjcMx384JlQQDuNipXez/pbbZE8Nl1RnDmFq9W4BuebjpIsg=',
    '/apptov5/v2/parsing/proxy': 'RjcSZrm3JlSnWhtBJl0wx8BYVUIYyFd9M997HArNYQM+4ly1E3/0FY5hAZ3q0yftmJ8fUEcF+gJkYlERpTaZbWmlbZkm09m3hRdf+c7ZUWDcJT1R/QL5fZkepwN5mhg9ry6v6fxXUBlw79yaRGB7TuP8crcyT+5ctgi0EYlCQbUBFbGGi5ToKRtXDXkLsLzshbRNnQp3RHVfBWnbJxmvzwlMAqXZF7GJjktGuQqTUnxv3NSd4VrboBl+m5yvwVtsiF1uYOstEY6xrnzCODV4vTV2SqOblAR/XcWzVL/E0xUvBgDzvb07Q4CCFH7geiVlcNz63CuM1VZdqYQWrJIqZUmeLx+BuLMiK9YgRI3HAhTwOITIxly0Yd2tP89npDA3aL+e0dreWjDpvyNhfF7cS7ytibdfSuC31URlKlZEDiHdsopko8wAF854dH/MYu6FCBw25QbOX/qj/0k3qO32bwKpdvqEmVv+NYj66pKgH+THRAPyo6H+wVUdMx5g8UOAB7KGek8RQDZChY6ozhJ+269dGS0TKBunCze0vfwbM985W3LXW2xfFYK0u+LPcLl4up1HGkAZzxYv3ALNH59Nk2abSNIarxEdgQl7zwW7yH6uWrTYwAbP3dhj8NkaUzvIIu5WXs6dCT1dRe3/ycXClg0b5XIkKx6jdbvKySxuDsQ=',
}

_CTX = ssl.create_default_context()
_CTX.check_hostname = False
_CTX.verify_mode = ssl.CERT_NONE


def _b64(s):
    s = str(s or "").strip()
    try:
        return base64.b64decode(s + "=" * (-len(s) % 4))
    except Exception:
        return b""


def _inner(data):
    """##d + H4sIAAAAAAAA -> base64 -> gzip -> base64 -> 密文"""
    b = _b64("H4sIAAAAAAAA" + str(data)[3:])
    mid = zlib.decompress(b, 16 + zlib.MAX_WBITS).decode()
    return _b64(mid)


def _decrypt_data(data):
    return aes_cbc_decrypt(API_KEY, API_IV, _inner(data))


def _clean(s, unescape=True):
    s = re.sub(r"<[^>]+>", "", str(s or ""))
    if unescape:
        s = (s.replace("&amp;", "&").replace("&nbsp;", " ").replace("&quot;", '"')
              .replace("&#39;", "'").replace("&lt;", "<").replace("&gt;", ">"))
    return s.replace("$", "").replace("#", "").strip()


def _norm(u):
    try:
        return urllib.parse.quote(str(u), safe=":/?#[]@!$&'()*+,;=%")
    except Exception:
        return str(u)


class Spider(_Base):

    def init(self, extend=""):
        self.debug = False
        # 封面加速: 原图常达 0.7~1.2MB, 经自建图片中继缩放成 300 宽 JPEG(约 40KB)
        # extend 传 {"img_relay": false} 可关闭, 或传自定义中继地址覆盖
        self.img_relay = IMG_RELAY
        if extend:
            try:
                cfg = json.loads(extend) if isinstance(extend, str) else extend
                if isinstance(cfg, dict):
                    self.debug = bool(cfg.get("debug"))
                    if "img_relay" in cfg:
                        v = cfg.get("img_relay")
                        self.img_relay = "" if v in (False, "none", "") else str(v).rstrip("/")
            except Exception:
                pass
        self._config = None
        self._types = []
        self._filters = {}

    def log(self, msg):
        if self.debug:
            print("[ddj] %s" % msg, flush=True)

    # ---------------- 协议层 ----------------
    def _request(self, path, params=None, fields=None):
        path = API_PREFIX + path
        sign = SIGNS.get(path)
        if not sign:
            raise RuntimeError("no sign for " + path)
        pairs = [(str(k), "" if v is None else str(v)) for k, v in (params or {}).items()]
        pairs.append(("__platform", "android"))
        qs = urllib.parse.urlencode(pairs, quote_via=urllib.parse.quote)
        url = API_HOST + path + "?" + qs + "&sign=" + urllib.parse.quote(sign, safe="")
        headers = {"User-Agent": APP_UA, "appto-local-uuid": APP_UUID,
                   "Accept-Encoding": "identity"}
        body = None
        if fields is not None:
            boundary = "--dio-boundary-3769906706"
            dl = "--" + boundary
            parts = []
            for k, v in fields.items():
                parts.append("%s\r\ncontent-disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                             % (dl, k, "" if v is None else v))
            body = ("".join(parts) + dl + "--\r\n").encode("utf-8")
            headers["Content-Type"] = "multipart/form-data; boundary=" + boundary
        req = urllib.request.Request(url, data=body, headers=headers,
                                     method="POST" if body is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=REQ_TIMEOUT, context=_CTX) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            raw = e.read()
        txt = raw.decode("utf-8", "replace")
        j = json.loads(txt)
        data = j.get("data")
        if j.get("ENCRYPTION") == 1 and isinstance(data, str) and data.startswith("##d"):
            try:
                j["data"] = json.loads(_decrypt_data(data).decode("utf-8"))
            except Exception as e:
                self.log("decrypt fail %s: %s" % (path, e))
                j["data"] = None
        return j

    def _ensure_config(self):
        if self._config is not None:
            return
        try:
            cfg = self._request("/v1/config/get", {"p": "android"}).get("data") or {}
        except Exception as e:
            self.log("config fail: %s" % e)
            cfg = {}
        self._config = cfg
        types, filters = [], {}
        for t in (cfg.get("get_type") or []):
            try:
                tid = int(t.get("type_id"))
            except Exception:
                continue
            name = str(t.get("type_name") or "")
            if tid <= 0 or not name:
                continue
            types.append({"type_id": str(tid), "type_name": name})
            ext = t.get("type_extend") or {}
            if isinstance(ext, str):
                try:
                    ext = json.loads(ext)
                except Exception:
                    ext = {}
            groups = []
            for key, label in (("area", "地区"), ("lang", "语言"), ("year", "年份")):
                vals = [x.strip() for x in str(ext.get(key) or "").split(",") if x.strip()]
                if vals:
                    groups.append({"key": key, "name": label,
                                   "value": [{"n": "全部", "v": ""}] +
                                            [{"n": x, "v": x} for x in vals]})
            groups.append({"key": "order", "name": "排序",
                           "value": [{"n": "默认", "v": ""}, {"n": "按时间", "v": "time"},
                                     {"n": "按人气", "v": "hits"}, {"n": "按评分", "v": "score"}]})
            filters[str(tid)] = groups
        if not types:
            types = [{"type_id": str(i), "type_name": n}
                     for i, n in ((1, "电影"), (2, "电视剧"), (3, "动漫"), (4, "综艺"), (5, "纪录片"))]
        self._types, self._filters = types, filters

    # ---------------- 字段归一 ----------------
    def _pic(self, u):
        u = str(u or "")
        if not u or not self.img_relay or not u.startswith("http"):
            return u
        try:
            if urllib.parse.urlparse(u).netloc.lower() != IMG_HOST:
                return u
            return "%s/thumb?u=%s&w=300" % (self.img_relay, urllib.parse.quote(u, safe=""))
        except Exception:
            return u

    def _vod(self, it):
        if not isinstance(it, dict):
            return None
        vid = it.get("vod_id")
        name = _clean(it.get("vod_name") or it.get("title"))
        if not vid or not name:
            return None
        return {
            "vod_id": str(vid),
            "vod_name": name,
            "vod_pic": self._pic(it.get("vod_pic")),
            "vod_remarks": _clean(it.get("vod_remarks") or ""),
            "vod_year": str(it.get("vod_year") or ""),
            "type_name": str(it.get("vod_type_name") or ""),
        }

    def _map(self, items):
        out, seen = [], set()
        for it in items or []:
            v = self._vod(it)
            if v and v["vod_id"] not in seen:
                seen.add(v["vod_id"])
                out.append(v)
        return out

    # ---------------- CatVod 接口 ----------------
    def getName(self):
        return "多多剧"

    def homeContent(self, filter=None, **kw):
        self._ensure_config()
        result = {"class": self._types, "filters": self._filters}
        try:
            d = self._request("/v1/home/data", {"id": 1, "mold": 1}).get("data") or {}
            items = []
            for sec in (d.get("sections") or []):
                items.extend(sec.get("items") or [])
            result["list"] = self._map(items)
        except Exception as e:
            self.log("home fail: %s" % e)
            result["list"] = []
        return result

    def homeVideoContent(self, **kw):
        return {"list": self.homeContent(False).get("list") or []}

    def categoryContent(self, tid=None, pg="1", filter=None, extend=None, **kw):
        self._ensure_config()
        tid = str(tid if tid is not None else "")
        ext = extend if isinstance(extend, dict) else (filter if isinstance(filter, dict) else {})
        if not ext and isinstance(extend, str) and extend.strip().startswith("{"):
            try:
                ext = json.loads(extend)
            except Exception:
                ext = {}
        try:
            page = max(1, int(pg or 1))
        except Exception:
            page = 1
        params = {"type_id": tid, "type_name": "", "page": page, "pageSize": PAGE_SIZE,
                  "area": "", "lang": "", "year": ""}
        for key in ("area", "lang", "year", "order"):
            v = ext.get(key)
            if isinstance(v, (list, tuple)):
                v = v[0] if v else ""
            if v:
                params[key] = str(v)
        try:
            d = self._request("/v1/vod/lists", params).get("data") or {}
            items = self._map(d.get("data") or [])
            total = int(d.get("total") or 0)
            pagecount = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE) if total else (
                page + 1 if len(items) >= PAGE_SIZE else page)
            return {"list": items, "page": page, "pagecount": min(pagecount, 9999),
                    "limit": PAGE_SIZE, "total": total}
        except Exception as e:
            self.log("category fail %s: %s" % (tid, e))
            return {"list": [], "page": page, "pagecount": page, "limit": PAGE_SIZE, "total": 0}

    def searchContent(self, key=None, quick=False, pg="1", **kw):
        self._ensure_config()
        try:
            page = max(1, int(pg or 1))
        except Exception:
            page = 1
        try:
            j = self._request("/v1/search/lists", {"wd": key or "", "page": page, "type": ""})
            d = j.get("data") or {}
            if isinstance(d, list):
                d = {"data": d}
            items = self._map(d.get("data") or d.get("list") or [])
            total = int(d.get("total") or 0)
            if quick:
                return {"list": items}
            return {"list": items, "page": page,
                    "pagecount": max(1, (total + 19) // 20) if total else page,
                    "limit": 20, "total": total}
        except Exception as e:
            self.log("search fail: %s" % e)
            return {"list": []}

    def detailContent(self, ids=None, **kw):
        self._ensure_config()
        vod_id = self._first_id(ids)
        if not vod_id:
            return {"list": []}
        try:
            vod = self._request("/v1/vod/getVod", {"id": vod_id}).get("data") or {}
        except Exception as e:
            self.log("detail fail: %s" % e)
            return {"list": [{"vod_id": str(vod_id)}]}

        # 解析源 label 映射（key -> label）
        label_map = {}
        for lst in ((self._config or {}).get("get_parsing") or {}).get("lists") or []:
            k = str(lst.get("key") or "")
            for c in (lst.get("config") or []):
                if c.get("enabled") and c.get("label"):
                    label_map[k] = str(c.get("label"))
                    break

        play_from, play_url, used = [], [], set()
        for grp in (vod.get("vod_play_list") or []):
            urls = grp.get("urls") or []
            if not urls:
                continue
            info = grp.get("player_info") or {}
            frm = str(info.get("from") or urls[0].get("from") or "line")
            name = str(info.get("show") or frm or "线路")
            base, n = name, 2
            while name in used:
                name = "%s%d" % (base, n)
                n += 1
            used.add(name)
            label = label_map.get(frm) or str(grp.get("label") or "1")
            cells = []
            for ep in urls:
                ep_name = _clean(ep.get("name") or ("正片" if len(urls) == 1 else "线路"))
                ep_url = str(ep.get("url") or "")
                if not ep_url:
                    continue
                cells.append("%s$%s@@@%s@@@%s" % (ep_name, frm, label, ep_url))
            if cells:
                play_from.append(name)
                play_url.append("#".join(cells))

        out = {
            "vod_id": str(vod.get("vod_id") or vod_id),
            "vod_name": _clean(vod.get("vod_name")),
            "vod_pic": self._pic(vod.get("vod_pic")),
            "vod_remarks": _clean(vod.get("vod_remarks") or ""),
            "type_name": str(vod.get("vod_type_name") or ""),
            "vod_year": str(vod.get("vod_year") or ""),
            "vod_area": str(vod.get("vod_area") or ""),
            "vod_lang": str(vod.get("vod_lang") or ""),
            "vod_actor": _clean(vod.get("vod_actor") or ""),
            "vod_director": _clean(vod.get("vod_director") or ""),
            "vod_content": _clean(vod.get("vod_content") or vod.get("vod_blurb") or ""),
            "vod_play_from": "$$$".join(play_from),
            "vod_play_url": "$$$".join(play_url),
        }
        if vod.get("vod_score"):
            out["vod_score"] = str(vod.get("vod_score"))
        return {"list": [out] if out["vod_name"] else []}

    def playerContent(self, flag=None, id=None, vipFlags=None, **kw):
        self._ensure_config()
        token = id if isinstance(id, str) else self._first_id(id)
        token = str(token or "")
        if token.startswith("http"):
            return {"parse": 0, "url": _norm(token), "header": {"User-Agent": PLAY_UA}}
        parts = token.split("@@@")
        if len(parts) < 3:
            return {"parse": 1, "url": token}
        frm, label, raw = parts[0], parts[1], "@@@".join(parts[2:])
        low = raw.lower().split("?")[0]
        if low.endswith((".m3u8", ".mp4", ".flv")):
            return {"parse": 0, "url": _norm(raw), "header": {"User-Agent": PLAY_UA}}
        try:
            d = self._request("/v2/parsing/proxy", {}, {
                "play_url": raw, "label": label or "1", "use_label": "", "key": frm}).get("data") or {}
            u = str(d.get("url") or "")
            if u.startswith("http") and "err.mp4" not in u:
                return {"parse": 0, "url": _norm(u), "header": {"User-Agent": PLAY_UA}}
        except Exception as e:
            self.log("parsing fail: %s" % e)
        if raw.startswith("http"):
            return {"parse": 0, "url": _norm(raw), "header": {"User-Agent": PLAY_UA}}
        return {"parse": 1, "url": token}

    @staticmethod
    def _first_id(ids):
        if isinstance(ids, (list, tuple)):
            return str(ids[0]) if ids else ""
        if isinstance(ids, dict):
            for k in ("url", "vid", "id"):
                if ids.get(k):
                    return str(ids[k])
            return ""
        return str(ids or "")

    def isVideoFormat(self, url="", **kw):
        return False

    def manualVideoCheck(self, **kw):
        return False

    def liveContent(self, live_url="", **kw):
        return ""

    def localProxy(self, param=None, **kw):
        return [200, "video/MP2T", {}, ""]

    def destroy(self, **kw):
        pass


# ---------------- 模块级出口 ----------------
_SP = Spider()
_SP.init("")


def getName():
    return _SP.getName()


def init(extend=""):
    _SP.init(extend)


def homeContent(filter=None, **kw):
    return _SP.homeContent(filter, **kw)


def homeVideoContent(**kw):
    return _SP.homeVideoContent(**kw)


def categoryContent(tid=None, pg="1", filter=None, extend=None, **kw):
    return _SP.categoryContent(tid, pg, filter, extend, **kw)


def detailContent(ids=None, **kw):
    return _SP.detailContent(ids, **kw)


def searchContent(key=None, quick=False, pg="1", **kw):
    return _SP.searchContent(key, quick, pg, **kw)


def playerContent(flag=None, id=None, vipFlags=None, **kw):
    return _SP.playerContent(flag, id, vipFlags, **kw)


def isVideoFormat(url="", **kw):
    return False


def manualVideoCheck(**kw):
    return False