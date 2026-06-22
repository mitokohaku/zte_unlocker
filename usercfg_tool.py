#!/usr/bin/env python3
"""
ZTE G7615V2 usercfg分区 解包/打包工具
分区: mtd5, 8MB, jffs2 little-endian
jffs2起始offset不固定 (不同设备/不同时间dump出来的前缀0xFF长度不一样),
工具会按eraseblock自动扫描第一个非0xFF的block作为jffs2起点。
eraseblock: 128KB (0x20000)

依赖: pip install jefferson && apt install mtd-utils

用法:
  解包: python3 usercfg_tool.py extract usercfg.bin [输出目录]
  打包: python3 usercfg_tool.py pack 输入目录 [输出文件] [--offset=0xNNNNNN]
        (--offset 一般不用手动给, extract时会自动写到输出目录里的
         .jffs2_offset 文件, pack时自动读回; 只有输入目录不是extract
         产出的、或者丢失了该文件时才需要手动指定)
"""

import sys
import os
import stat
import subprocess
import shutil

PARTITION_SIZE = 0x800000   # 8MB
ERASE_BLOCK    = 0x20000    # 128KB eraseblock
OFFSET_INFO_FILE = '.jffs2_offset'  # extract时写入output_dir, pack时读回, 保证round-trip offset一致


def _detect_jffs2_offset(data):
    """
    按eraseblock扫描,找到第一个不是全0xFF的block,作为jffs2起始offset。
    不能硬编码固定offset: 不同设备/同一设备不同时间dump出来的前缀填充
    长度可能不一样(取决于usercfg分区里实际写了多少数据)。
    """
    n = len(data)
    for off in range(0, n, ERASE_BLOCK):
        block = data[off:off + ERASE_BLOCK]
        if any(b != 0xFF for b in block):
            return off
    return None  # 整个分区都是0xFF, 没有jffs2数据


def _find_jefferson_cmd():
    """
    直接用 'jefferson' 命令名依赖 PATH 查找, 在 root/普通用户之间
    PATH 不一致时容易找错版本或找不到 (例如 pip install --user 装在
    ~/.local/bin, 该目录通常不在 root 的 PATH 里, sudo 默认也会清空
    大部分用户环境变量)。
    优先用 `python3 -m jefferson.cli` (同一个 python 解释器, 同一套已
    安装的包, 不依赖 PATH), 找不到再回退到裸命令名让报错信息更明确。
    """
    try:
        import jefferson  # noqa: F401
        return [sys.executable, '-m', 'jefferson.cli']
    except ImportError:
        jefferson_path = shutil.which('jefferson')
        if jefferson_path:
            return [jefferson_path]
        return ['jefferson']  # 最后兜底, 让后面报错信息更明确


def extract(bin_file, output_dir):
    print(f"[*] 读取 {bin_file}")
    with open(bin_file, 'rb') as f:
        data = f.read()

    if len(data) != PARTITION_SIZE:
        print(f"[!] 警告: 文件大小 {len(data)} != {PARTITION_SIZE}")

    # 自动探测jffs2起始offset (按eraseblock扫描第一个非0xFF的block)
    jffs2_offset = _detect_jffs2_offset(data)
    if jffs2_offset is None:
        print(f"[!] 错误: 整个分区都是0xFF, 没有找到jffs2数据")
        sys.exit(1)
    print(f"[*] 探测到jffs2起始offset: 0x{jffs2_offset:x} (前 {jffs2_offset//1024}KB 是0xFF填充)")

    # 验证jffs2 magic
    jffs2_data = data[jffs2_offset:]
    if jffs2_data[:2] != b'\x85\x19':
        print(f"[!] 错误: jffs2 magic不对: {jffs2_data[:4].hex()}")
        sys.exit(1)
    print(f"[*] jffs2 magic验证 ✓ (little-endian)")

    # 写临时文件
    tmp = '/tmp/_usercfg_jffs2.bin'
    with open(tmp, 'wb') as f:
        f.write(jffs2_data)

    # 解包
    if os.path.exists(output_dir):
        shutil.rmtree(output_dir)

    print(f"[*] 用jefferson解包到 {output_dir} ...")
    jefferson_cmd = _find_jefferson_cmd()
    result = subprocess.run(
        jefferson_cmd + [tmp, '-d', output_dir],
        capture_output=False  # 让jefferson直接输出到终端
    )
    os.unlink(tmp)

    if not os.path.exists(output_dir):
        print(f"[!] 解包失败")
        sys.exit(1)

    # 把探测到的offset记下来, pack时读回, 保证打包出来的镜像跟原始
    # 分区布局(0xFF前缀长度)一致, 而不是回退到某个写死的默认值。
    with open(os.path.join(output_dir, OFFSET_INFO_FILE), 'w') as f:
        f.write(str(jffs2_offset))

    # 统计
    files = []
    for root, dirs, filenames in os.walk(output_dir):
        for fname in filenames:
            fpath = os.path.join(root, fname)
            relpath = os.path.relpath(fpath, output_dir)
            files.append((relpath, os.path.getsize(fpath)))

    print(f"\n[✓] 解包完成，{len(files)} 个文件:")
    for name, size in sorted(files):
        print(f"    {size:8d}  {name}")


def _fix_unreadable_perms(input_dir):
    """
    解包出来的目录里可能含有 0000 等权限的文件（固件原始mode就是这样,
    jefferson会原样还原）。mkfs.jffs2 是用 open(O_RDONLY) 去读每个文件
    内容打包的, 0000 权限连 owner 自己都读不了 (除非有 CAP_DAC_OVERRIDE),
    所以必须先临时放宽权限才能让 mkfs.jffs2 读到内容。

    返回 [(path, original_mode), ...] 用于打包完成后还原, 让镜像里写入
    的 mode 位仍然是原始值 (mkfs.jffs2 按当时的 stat mode 写入 jffs2 节点,
    所以这里要"先放宽 -> 打包前一刻是宽松的" 不会影响内容本身, 但会影响
    写入镜像的 mode 字段; 因此正确做法是: 放宽权限 -> 打包 -> 还原权限,
    并且在打包命令里如果 mkfs.jffs2 支持按 mode 还原, 否则需要用
    --squash-uids 等参数, 这里采用更稳妥的方式: 打包前record原mode,
    放宽为 0644/0755 以便读取, 打包完成后把目录恢复原mode (不影响已经
    生成的镜像文件, 只是让原始解包目录保持干净可复用)。
    """
    saved = []
    for root, dirs, files in os.walk(input_dir):
        for name in files + dirs:
            path = os.path.join(root, name)
            try:
                st = os.lstat(path)
            except OSError:
                continue
            if not os.path.isfile(path) and not os.path.isdir(path):
                continue  # 跳过符号链接/设备节点, 不动它们的mode
            mode = stat.S_IMODE(st.st_mode)
            saved.append((path, mode))
            try:
                if os.path.isdir(path):
                    os.chmod(path, 0o755)
                else:
                    os.chmod(path, 0o644)
            except OSError as e:
                print(f"[!] chmod失败 {path}: {e}")
    return saved


def _restore_perms(saved):
    for path, mode in saved:
        try:
            os.chmod(path, mode)
        except OSError as e:
            print(f"[!] 还原权限失败 {path}: {e}")


def pack(input_dir, output_file, jffs2_offset=None):
    if not os.path.exists(input_dir):
        print(f"[!] 目录不存在: {input_dir}")
        sys.exit(1)

    # 优先用extract时探测并保存下来的offset, 保证打包出来的镜像跟
    # 原始分区的0xFF前缀长度一致 (不同设备/不同dump这个值不一样,
    # 不能写死)。命令行显式传入的offset优先级更高。
    info_path = os.path.join(input_dir, OFFSET_INFO_FILE)
    if jffs2_offset is None:
        if os.path.exists(info_path):
            with open(info_path) as f:
                jffs2_offset = int(f.read().strip())
            print(f"[*] 使用extract时记录的jffs2 offset: 0x{jffs2_offset:x}")
        else:
            print(f"[!] 错误: {input_dir} 下找不到 {OFFSET_INFO_FILE}, "
                  f"且未通过参数指定offset。请用 --offset=0xNNNNNN 显式指定 "
                  f"(应该和原始extract时打印的'探测到jffs2起始offset'一致)。")
            sys.exit(1)

    jffs2_size = PARTITION_SIZE - jffs2_offset

    tmp = '/tmp/_usercfg_jffs2_new.bin'

    print(f"[*] 临时放宽权限以便 mkfs.jffs2 能读取所有文件 ...")
    saved_perms = _fix_unreadable_perms(input_dir)

    # OFFSET_INFO_FILE 是这个工具自己写的元数据, 不属于原固件文件系统,
    # 不能被 mkfs.jffs2 打包进镜像里。注意: 必须挪到 input_dir 之外
    # (比如 /tmp), 只是在同目录下改名成 .bak 是没用的 —— mkfs.jffs2
    # 会扫描 --root 目录下的所有文件, 改名后的 .bak 文件照样会被
    # 当成普通文件打包进去。
    info_moved = False
    info_backup = '/tmp/_usercfg_offset_info.bak'
    if os.path.exists(info_path):
        shutil.move(info_path, info_backup)
        info_moved = True

    try:
        print(f"[*] 打包 {input_dir} -> jffs2 (offset=0x{jffs2_offset:x}, size={jffs2_size//1024}KB) ...")
        result = subprocess.run([
            'mkfs.jffs2',
            '--little-endian',
            f'--eraseblock={ERASE_BLOCK}',
            '--pagesize=4096',
            f'--root={input_dir}',
            f'--output={tmp}',
            f'--pad={jffs2_size}',
            '--no-cleanmarkers',
        ], capture_output=True, text=True)
    finally:
        if info_moved:
            shutil.move(info_backup, info_path)
        print(f"[*] 还原原始文件权限 ...")
        _restore_perms(saved_perms)

    if result.returncode != 0:
        print(f"[!] mkfs.jffs2失败:\n{result.stderr}")
        sys.exit(1)

    jffs2_data = open(tmp, 'rb').read()
    print(f"[*] jffs2大小: {len(jffs2_data)//1024}KB / {jffs2_size//1024}KB")

    if len(jffs2_data) > jffs2_size:
        print(f"[!] 错误: jffs2数据超出分区空间!")
        os.unlink(tmp)
        sys.exit(1)

    # 组装完整8MB镜像
    image = (b'\xFF' * jffs2_offset) + jffs2_data
    # 补齐到8MB
    if len(image) < PARTITION_SIZE:
        image += b'\xFF' * (PARTITION_SIZE - len(image))

    assert len(image) == PARTITION_SIZE, f"大小错误: {len(image)}"

    with open(output_file, 'wb') as f:
        f.write(image)

    os.unlink(tmp)
    print(f"\n[✓] 打包完成: {output_file} ({PARTITION_SIZE//1024}KB)")
    print()
    print("UBoot刷入命令 (usercfg = mtd5, offset 0x900000):")
    print(f"  tftpboot 0x88000000 {os.path.basename(output_file)}")
    print(f"  nand erase 0x900000 0x800000")
    print(f"  nand write 0x88000000 0x900000 0x800000")
    print(f"  reset")


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)

    cmd = sys.argv[1]

    if cmd == 'extract':
        bin_file = sys.argv[2]
        out_dir  = sys.argv[3] if len(sys.argv) > 3 else 'usercfg_files'
        extract(bin_file, out_dir)

    elif cmd == 'pack':
        in_dir   = sys.argv[2]
        rest = sys.argv[3:]
        offset = None
        out_file = 'usercfg_new.bin'
        for arg in rest:
            if arg.startswith('--offset='):
                offset = int(arg.split('=', 1)[1], 16) if arg.split('=', 1)[1].lower().startswith('0x') else int(arg.split('=', 1)[1])
            else:
                out_file = arg
        pack(in_dir, out_file, jffs2_offset=offset)

    else:
        print(f"[!] 未知命令: {cmd}，用 extract 或 pack")
        sys.exit(1)


if __name__ == '__main__':
    main()
