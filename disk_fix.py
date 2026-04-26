#!/usr/bin/env python3
import os
import shutil
import subprocess
import sys
from pathlib import Path

DEVICE = "/dev/sdc1"
MOUNT_POINT = "/media/tony/Elements/"


def run(cmd, check=True):
    print(f"\n$ {' '.join(cmd)}")
    result = subprocess.run(
        cmd,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    print(result.stdout.strip())
    if check and result.returncode != 0:
        raise RuntimeError(f"命令失败，退出码 {result.returncode}: {' '.join(cmd)}")
    return result


def require_root():
    if os.geteuid() != 0:
        print("请用 sudo 运行此脚本：")
        print(f"sudo python3 {sys.argv[0]}")
        sys.exit(1)


def require_tools():
    required = ["lsblk", "blkid", "findmnt", "umount", "mount", "ntfsfix"]
    missing = [tool for tool in required if shutil.which(tool) is None]
    if missing:
        print("缺少必要工具：", ", ".join(missing))
        print("请先运行：sudo apt install -y ntfs-3g util-linux")
        sys.exit(1)


def verify_device():
    if not Path(DEVICE).exists():
        raise RuntimeError(f"{DEVICE} 不存在。请先用 lsblk 确认硬盘设备名。")

    result = run(["blkid", "-o", "value", "-s", "TYPE", DEVICE], check=False)
    fs_type = result.stdout.strip().lower()

    if fs_type != "ntfs":
        raise RuntimeError(
            f"{DEVICE} 的文件系统类型不是 NTFS，检测到：{fs_type or '未知'}。\n"
            "为避免误操作，脚本已停止。"
        )

    print(f"确认：{DEVICE} 是 NTFS 分区。")


def confirm_user():
    print("\n警告：")
    print(f"即将对 {DEVICE} 执行 NTFS 修复操作。")
    print("这通常是安全的，但任何文件系统修复都存在数据风险。")
    print("如果硬盘有重要数据，建议先做整盘镜像备份。")
    answer = input(f"\n请输入 YES 确认继续修复 {DEVICE}: ").strip()
    if answer != "YES":
        print("用户取消。")
        sys.exit(0)


def unmount_if_needed():
    result = run(["findmnt", "-rn", "-S", DEVICE, "-o", "TARGET"], check=False)
    mount_points = [line.strip() for line in result.stdout.splitlines() if line.strip()]

    if not mount_points:
        print(f"{DEVICE} 当前未挂载。")
        return

    for mp in mount_points:
        print(f"{DEVICE} 当前挂载在 {mp}，准备卸载。")
        run(["umount", DEVICE])


def ntfs_precheck():
    print("\n执行只读预检查，不会写入磁盘。")
    run(["ntfsfix", "-n", DEVICE], check=False)


def repair_ntfs():
    print("\n执行 ntfsfix 修复。")
    print("说明：这不是完整 chkdsk /f，只能修复部分基础 NTFS 问题。")
    run(["ntfsfix", "-d", DEVICE])


def mount_rw():
    Path(MOUNT_POINT).mkdir(parents=True, exist_ok=True)

    uid = str(int(os.environ.get("SUDO_UID", "1000")))
    gid = str(int(os.environ.get("SUDO_GID", "1000")))

    options = f"rw,uid={uid},gid={gid},windows_names,big_writes"

    print(f"\n尝试以读写方式挂载到 {MOUNT_POINT}")
    result = run(
        ["mount", "-t", "ntfs-3g", "-o", options, DEVICE, MOUNT_POINT],
        check=False,
    )

    if result.returncode == 0:
        print("\n挂载成功。")
        print(f"访问路径：{MOUNT_POINT}")
        print("你可以测试写入：")
        print(f"touch {MOUNT_POINT}/ubuntu_write_test.txt")
        return

    print("\n读写挂载失败。")
    print("如果输出中出现 hibernated、unsafe state、fast startup 等字样，")
    print("请回到 Windows 完全关机，并在管理员终端执行：")
    print("powercfg /h off")
    print("然后重新关闭 Windows，再回到 Ubuntu 运行本脚本。")
    raise RuntimeError("无法以读写方式挂载 NTFS 分区。")


def main():
    require_root()
    require_tools()
    verify_device()
    confirm_user()
    unmount_if_needed()
    ntfs_precheck()
    repair_ntfs()
    mount_rw()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"\n错误：{exc}")
        sys.exit(1)