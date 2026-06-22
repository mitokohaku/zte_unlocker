#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
从 dd 出来的 parameter 分区中扫描 paramtag 记录块（魔数 85 19 02 E0），
解压其中的 zlib 数据，按 TLV (tag2B+flag2B+len2B+len2B+value) 格式解析，
提取 tag == 0x2007 (长度0x20=32) 的密钥字段，原样以 bytes 形式输出
（因为里面可能含有 \\x00，所以不能用 print 字符串的方式，要直接写 stdout.buffer）。

用法:
    python3 extract_paramtag_key.py parameter.bin
"""

import sys
import struct
import zlib
import re

MAGIC = b"\x85\x19\x02\xe0"
KEY_TAG = 0x0720          # 密钥字段的 tag (从样本逆向: 字节序列 20 07 -> LE uint16 = 0x0720)
KEY_LEN = 0x20            # 密钥长度 32 字节


def iter_entries(data: bytes):
    """遍历所有以 MAGIC 开头的记录块，返回 (offset, idx2, typ, payload)"""
    for m in re.finditer(re.escape(MAGIC), data):
        p = m.start()
        if p + 20 > len(data):
            continue
        magic, length, crc, idx2, typ = struct.unpack_from("<IIIII", data, p)
        if p + length > len(data) or length < 20:
            continue
        payload = data[p + 20 : p + length]
        yield p, idx2, typ, payload


def decompress_payload(payload: bytes):
    """payload 前面有若干字节小头部，后面跟 zlib 流(78 9c / 78 5e / 78 01 等)"""
    zidx = payload.find(b"\x78\x5e")
    if zidx == -1:
        zidx = payload.find(b"\x78\x9c")
    if zidx == -1:
        zidx = payload.find(b"\x78\x01")
    if zidx == -1:
        return None
    try:
        return zlib.decompress(payload[zidx:])
    except zlib.error:
        return None


def parse_tlv_fields(buf: bytes):
    """
    解析形如:
        flag(2B LE) tag(2B LE) len(2B LE) len(2B LE, 重复) value(len bytes)
    的 TLV 字段流，遇到解析不出的位置就跳过 1 字节继续找。
    返回 [(tag, value_bytes), ...]
    """
    fields = []
    i = 0
    n = len(buf)
    while i + 8 <= n:
        tag = struct.unpack_from("<H", buf, i + 2)[0]
        l1 = struct.unpack_from("<H", buf, i + 4)[0]
        l2 = struct.unpack_from("<H", buf, i + 6)[0]
        if l1 == l2 and 0 < l1 <= 256 and i + 8 + l1 <= n:
            value = buf[i + 8 : i + 8 + l1]
            fields.append((tag, value))
            i += 8 + l1
        else:
            i += 1
    return fields


def find_keys(file_path: str):
    with open(file_path, "rb") as f:
        data = f.read()

    found = []
    for offset, idx2, typ, payload in iter_entries(data):
        dec = decompress_payload(payload)
        if not dec:
            continue
        for tag, value in parse_tlv_fields(dec):
            if tag == KEY_TAG and len(value) == KEY_LEN:
                found.append((offset, value))
    return found


def main():
    if len(sys.argv) < 2:
        print("用法: python3 extract_paramtag_key.py <parameter.bin>", file=sys.stderr)
        sys.exit(1)

    file_path = sys.argv[1]
    results = find_keys(file_path)

    if not results:
        print("未找到密钥字段", file=sys.stderr)
        sys.exit(2)

    # 去重，保留最后一次出现（一般 paramtag 区是环形日志，最后写入的最新）
    seen = {}
    for offset, value in results:
        seen[value] = offset

    for value, offset in seen.items():
        sys.stderr.write(f"[offset=0x{offset:x}] key bytes -> ")
        sys.stderr.flush()
        sys.stdout.buffer.write(value)
        sys.stdout.buffer.write(b"\n")
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
