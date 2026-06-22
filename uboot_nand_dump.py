#!/usr/bin/env python3
"""
U-Boot NAND dump 工具

用法:
    python3 uboot_nand_dump.py <串口设备> <NAND偏移> <长度> <输出文件名> [--load-addr 0xADDR]

例如:
    python3 uboot_nand_dump.py /dev/ttyUSB0 0x500000 0x200000 parameter_tags.bin
    python3 uboot_nand_dump.py COM3 0x700000 0x200000 wlan.bin
    python3 uboot_nand_dump.py /dev/ttyUSB0 0x900000 0x800000 usercfg.bin --load-addr 0x44000000

流程:
    1. 打开串口，发送 Enter 确认进入 U-Boot 提示符
    2. 发送 `nand read <load_addr> <offset> <length>`，等待 "OK" 完成
    3. 分块发送 `md.b <load_addr>+i <chunk>`，解析返回的 hex dump 文本
    4. 拼接所有 bytes，写入输出文件
"""

import sys
import re
import time
import argparse

try:
    import serial
except ImportError:
    print("缺少 pyserial，请先安装: pip install pyserial --break-system-packages")
    sys.exit(1)

# 默认加载地址，可通过命令行 --load-addr 覆盖
DEFAULT_LOAD_ADDR = 0x88000000

# md 命令一次最多显示多少字节 (每行 16 bytes, 一次读取建议 4096 bytes = 256 行，足够快且不易卡顿)
MD_CHUNK_BYTES = 0x1000  # 4096 bytes per md call

# 串口参数
BAUDRATE = 115200
TIMEOUT = 2  # 单次 read 超时(秒)
PROMPT = b"=> "


def open_serial(port):
    ser = serial.Serial(
        port=port,
        baudrate=BAUDRATE,
        bytesize=serial.EIGHTBITS,
        parity=serial.PARITY_NONE,
        stopbits=serial.STOPBITS_ONE,
        timeout=TIMEOUT,
    )
    return ser


def send_cmd(ser, cmd, wait_prompt=True, extra_timeout=None, expect_substr=None):
    """
    发送一条命令，读取直到出现 U-Boot 提示符 '=> ' 或超时。
    返回收到的全部文本(已解码)。
    """
    ser.reset_input_buffer()
    ser.write((cmd + "\r\n").encode())
    ser.flush()

    deadline = time.time() + (extra_timeout if extra_timeout else 15)
    buf = b""
    while time.time() < deadline:
        chunk = ser.read(4096)
        if chunk:
            buf += chunk
            if expect_substr and expect_substr.encode() in buf:
                # 再多读一点，确保拿到完整的尾部 prompt
                time.sleep(0.05)
                buf += ser.read(ser.in_waiting or 1)
                break
            if wait_prompt and buf.rstrip().endswith(PROMPT.rstrip()):
                break
        else:
            # 没有新数据，如果已经看到 prompt 就提前结束
            if wait_prompt and PROMPT in buf:
                break
    return buf.decode(errors="replace")


def nand_read(ser, offset, length, load_addr):
    cmd = f"nand read 0x{load_addr:x} 0x{offset:x} 0x{length:x}"
    print(f"[*] 发送: {cmd}")
    out = send_cmd(ser, cmd, extra_timeout=60, expect_substr="OK")
    print(out.strip())
    if "OK" not in out:
        raise RuntimeError("NAND read 似乎没有成功完成，请检查上面输出")


MD_LINE_RE = re.compile(
    r"^[0-9a-fA-F]{8}:\s+((?:[0-9a-fA-F]{2}\s+){1,16})", re.MULTILINE
)


def parse_md_output(text):
    """
    解析 U-Boot `md.b` 输出，例如:
    88000000: 99 99 99 99 44 44 44 44 ...    ....DDDD...
    返回 bytes
    """
    data = bytearray()
    for line in text.splitlines():
        line = line.strip()
        m = re.match(r"^[0-9a-fA-F]{7,9}:\s+((?:[0-9a-fA-F]{2}\s*){1,16})", line)
        if not m:
            continue
        hex_part = m.group(1)
        hexbytes = hex_part.split()
        for hb in hexbytes:
            if len(hb) == 2:
                data.append(int(hb, 16))
    return bytes(data)


def md_dump(ser, addr, length):
    """
    用 md.b 读出指定地址、长度的数据，返回 bytes。
    """
    cmd = f"md.b 0x{addr:x} 0x{length:x}"
    out = send_cmd(ser, cmd, extra_timeout=15)
    data = parse_md_output(out)
    return data


def dump_memory(ser, addr, total_len, chunk=MD_CHUNK_BYTES):
    """
    分块 md.b 读取，拼接成完整 bytes，并打印进度。
    """
    result = bytearray()
    offset = 0
    while offset < total_len:
        this_len = min(chunk, total_len - offset)
        data = md_dump(ser, addr + offset, this_len)
        if len(data) != this_len:
            print(
                f"[!] 警告: 在 offset 0x{offset:x} 处期望读到 {this_len} bytes，"
                f"实际解析出 {len(data)} bytes (可能是串口丢字符或缓冲区问题，建议重跑这段)"
            )
        result.extend(data)
        offset += this_len
        pct = offset * 100 // total_len
        print(f"\r[*] 读取进度: {offset}/{total_len} bytes ({pct}%)", end="", flush=True)
    print()
    return bytes(result)


def main():
    parser = argparse.ArgumentParser(description="U-Boot NAND dump via serial console")
    parser.add_argument("port", help="串口设备, 例如 /dev/ttyUSB0 或 COM3")
    parser.add_argument("offset", help="NAND 起始偏移, 例如 0x500000")
    parser.add_argument("length", help="读取长度, 例如 0x200000")
    parser.add_argument("output", help="输出 bin 文件名")
    parser.add_argument(
        "--load-addr",
        dest="load_addr",
        default=hex(DEFAULT_LOAD_ADDR),
        help=f"内存加载地址 (默认 0x{DEFAULT_LOAD_ADDR:x})，例如 --load-addr 0x44000000",
    )
    args = parser.parse_args()

    offset = int(args.offset, 16) if args.offset.lower().startswith("0x") else int(args.offset)
    length = int(args.length, 16) if args.length.lower().startswith("0x") else int(args.length)
    load_addr = (
        int(args.load_addr, 16)
        if args.load_addr.lower().startswith("0x")
        else int(args.load_addr)
    )

    print(f"[*] 打开串口 {args.port} @ {BAUDRATE}")
    print(f"[*] 使用加载地址: 0x{load_addr:x}")
    ser = open_serial(args.port)

    try:
        # 先按一次 Enter，确认能拿到 U-Boot 提示符
        print("[*] 发送 Enter 确认提示符...")
        out = send_cmd(ser, "", extra_timeout=5)
        if "=>" not in out:
            print("[!] 没有检测到 '=> ' 提示符，请确认设备已经停在 U-Boot 命令行")
            print("收到的内容:", repr(out))
            # 不直接退出，给用户机会继续(可能是 prompt 格式不同)

        # Step 1: nand read 到内存
        nand_read(ser, offset, length, load_addr)

        # Step 2: md.b 分块读出并解析
        print(f"[*] 开始从内存 0x{load_addr:x} 读取 {length} (0x{length:x}) bytes ...")
        data = dump_memory(ser, load_addr, length)

        # Step 3: 写入文件
        with open(args.output, "wb") as f:
            f.write(data)

        print(f"[+] 完成，已写入 {len(data)} bytes 到 {args.output}")

    finally:
        ser.close()


if __name__ == "__main__":
    main()
