# coding=utf-8
# !/usr/bin/python
import time
import requests
import json
from urllib.parse import quote, unquote, urljoin, urlparse
import re
import base64
import hashlib
import html as html_lib
import threading
from bs4 import BeautifulSoup
from base.spider import Spider


class CctvH5ESession:
    """CCTV H5E 解密会话（2026 新/旧两套 NAL 网格兼容）。

    关键点：type25 控制是否解密及 classic/new-mode 切换；type1/type5
    按 RBSP 网格处理 EPB，并在 NAL 变短后由 TS adaptation field 吸收长度差。
    """

    MASK32 = 0xFFFFFFFF
    TYPE5_BASE = (160, 192, 224, 256, 288, 320)

    def __init__(self):
        self.new_mode = False
        self.should_decrypt = False
        self.type1_start = 64
        self.type1_guard = 17
        self.type1_min_len = 129

    def reset(self):
        self.new_mode = False
        self.should_decrypt = False

    @classmethod
    def tea_decrypt_block(cls, block, key):
        if len(block) < 8 or len(key) < 16:
            return bytes(block)
        v0 = int.from_bytes(block[0:4], 'little')
        v1 = int.from_bytes(block[4:8], 'little')
        k0 = int.from_bytes(key[0:4], 'little')
        k1 = int.from_bytes(key[4:8], 'little')
        k2 = int.from_bytes(key[8:12], 'little')
        k3 = int.from_bytes(key[12:16], 'little')
        delta = 0x9E3779B9
        sm = (delta * 16) & cls.MASK32
        for _ in range(16):
            t1 = ((((v0 << 4) & cls.MASK32) + k2) & cls.MASK32) ^ ((v0 + sm) & cls.MASK32) ^ (((v0 >> 5) + k3) & cls.MASK32)
            v1 = (v1 - t1) & cls.MASK32
            t0 = ((((v1 << 4) & cls.MASK32) + k0) & cls.MASK32) ^ ((v1 + sm) & cls.MASK32) ^ (((v1 >> 5) + k1) & cls.MASK32)
            v0 = (v0 - t0) & cls.MASK32
            sm = (sm - delta) & cls.MASK32
        return v0.to_bytes(4, 'little') + v1.to_bytes(4, 'little')

    @classmethod
    def type5_stride_f5(cls, key6):
        if len(key6) < 6:
            return 0
        le = int.from_bytes(bytes(key6[:4]), 'little')
        idx = le % 6
        return cls.TYPE5_BASE[idx] | key6[idx]

    @classmethod
    def type5_stride_from_nal(cls, nal):
        if len(nal) < 11:
            return 0
        return cls.type5_stride_f5(nal[5:11])

    @classmethod
    def type1_stride_f1(cls, nal):
        if len(nal) < 7:
            return 0
        return cls.type5_stride_f5(nal[1:7])

    @staticmethod
    def _epbs(nal):
        return [i for i in range(max(0, len(nal) - 2)) if nal[i] == 0 and nal[i + 1] == 0 and nal[i + 2] == 3]

    @staticmethod
    def _r2e_full(nal):
        out = []
        i = 0
        n = len(nal)
        while i < n:
            if i + 2 < n and nal[i] == 0 and nal[i + 1] == 0 and nal[i + 2] == 3:
                out.extend((i, i + 1))
                i += 3
            else:
                out.append(i)
                i += 1
        return out

    @staticmethod
    def _drop_epb(nal, epbs):
        for e in reversed(epbs):
            if e + 2 < len(nal) and nal[e] == 0 and nal[e + 1] == 0 and nal[e + 2] == 3:
                del nal[e + 2]
        return nal

    @classmethod
    def decrypt_type5_new(cls, nal, stride):
        if len(nal) < 21 or stride < 8:
            return nal
        key = bytes(nal[5:21])
        epbs = []
        r2e = []
        i = 0
        n = len(nal)
        # 与官方 worker 的 type5 网格一致：末尾不足 3 字节不参与网格索引。
        while i + 2 < n:
            if nal[i] == 0 and nal[i + 1] == 0 and nal[i + 2] == 3:
                epbs.append(i)
                r2e.extend((i, i + 1))
                i += 3
            else:
                r2e.append(i)
                i += 1
        rbsp_len = len(r2e)
        k = 0
        while True:
            o = 64 + k * stride
            if o + 16 > rbsp_len or o + 8 > rbsp_len:
                break
            blk = bytes(nal[r2e[o + b]] for b in range(8))
            dec = cls.tea_decrypt_block(blk, key)
            for b in range(8):
                nal[r2e[o + b]] = dec[b]
            k += 1
        return cls._drop_epb(nal, epbs)

    @staticmethod
    def type1_fbit(w):
        w0 = (w >> 0) & 1
        w8 = (w >> 8) & 1
        w15 = (w >> 15) & 1
        w19 = (w >> 19) & 1
        w25 = (w >> 25) & 1
        w30 = (w >> 30) & 1
        w31 = (w >> 31) & 1
        t = w0 | w8
        return (w31 ^ w15 ^ t ^ (w8 & w19) ^ (w25 & (w0 ^ w19)) ^
                (w0 & (1 ^ w8) & w30) ^ ((1 ^ w0) & w19 & w30) ^
                (w25 & w30 & (w8 ^ w19))) & 1

    @staticmethod
    def type1_is_b_step(step):
        return step in (2, 8, 9, 10)

    @staticmethod
    def type1_flip_mask_from_header(hdr):
        b0, b1, b2 = hdr[0], hdr[1], hdr[2]
        m = 0
        def setb(i):
            nonlocal m
            m |= (1 << i)
        if b0 == 0x01 and b1 == 0xA8:
            if (b2 >> 7) & 1: setb(0)
            if (b2 >> 6) & 1: setb(1)
            if 1 ^ ((b2 >> 5) & 1): setb(2)
            if (b2 >> 4) & 1: setb(3)
            if (b2 >> 3) & 1: setb(4)
            if (b2 >> 1) & 1: setb(6)
            if (b2 >> 0) & 1: setb(7)
            setb(9); setb(12)
            return m
        if b0 == 0x61:
            if (b2 >> 1) & 1: setb(0)
            if (b2 >> 0) & 1: setb(1)
            if 1 ^ ((b2 >> 5) & 1): setb(2)
            if (b2 >> 3) & 1: setb(4)
            if (b2 >> 2) & 1: setb(5)
            if (b2 >> 1) & 1: setb(6)
            if (b2 >> 0) & 1: setb(7)
            if (b2 >> 3) & 1: setb(14)
            if (b2 >> 2) & 1: setb(15)
            return m
        # 2026-09 规则：0x9a/9b 与 0x9c..9f 两个子族分开处理。
        if (b0 & 0x1F) == 1 and (b1 & 0xF0) == 0x90:
            t = (b1 >> 2) & 1
            if (b2 >> 7) & 1: setb(0)
            if (b2 >> 6) & 1: setb(1)
            s2 = ((b0 >> 0) & 1) ^ ((b2 >> 5) & 1)
            if not t:
                s2 = 1 ^ ((b2 >> 5) & 1)
            if s2: setb(2)
            if (b2 >> 4) & 1: setb(3)
            if (b2 >> 3) & 1: setb(4)
            if (b2 >> 2) & 1: setb(5)
            if (b2 >> 1) & 1: setb(6)
            if (b2 >> 0) & 1: setb(7)
            if t:
                if (b0 >> 0) & 1:
                    setb(9); setb(10); setb(11); setb(12); setb(14)
                setb(13)
            else:
                setb(9); setb(10); setb(11); setb(12); setb(14)
            if (b1 >> 0) & 1: setb(15)
            return m
        return m

    @classmethod
    def type1_g_flips(cls, x, y, flip_mask):
        w = (x | (y << 16)) & cls.MASK32
        p1 = 0
        for step in range(16):
            fv = cls.type1_fbit(w) ^ ((flip_mask >> step) & 1)
            b = fv ^ (1 if cls.type1_is_b_step(step) else 0)
            p1 |= (b << (15 - step))
            w = ((w << 1) | b) & cls.MASK32
        return p1 & 0xFFFF

    @classmethod
    def decrypt_type1_new(cls, nal, stride, start=64, guard=17):
        if stride < 4 or len(nal) < 3:
            return nal
        hdr = bytes(nal[:3])
        epbs = cls._epbs(nal)
        r2e = cls._r2e_full(nal)
        rbsp_len = len(r2e)
        flip_mask = cls.type1_flip_mask_from_header(hdr)
        k = 0
        while True:
            o = start + k * stride
            if o + guard > rbsp_len or o + 4 > rbsp_len:
                break
            blk = [nal[r2e[o + j]] for j in range(4)]
            x = blk[0]