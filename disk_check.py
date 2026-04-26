#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from typing import Dict, List, Optional, Tuple


def run(cmd: List[str], timeout: int = 20) -> Dict:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return {
            "cmd": " ".join(shlex.quote(x) for x in cmd),
            "returncode": proc.returncode,
            "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip(),
        }
    except FileNotFoundError:
        return {
            "cmd": " ".join(shlex.quote(x) for x in cmd),
            "returncode": 127,
            "stdout": "",
            "stderr": f"命令不存在: {cmd[0]}",
        }
    except subprocess.TimeoutExpired:
        return {
            "cmd": " ".join(shlex.quote(x) for x in cmd),
            "returncode": 124,
            "stdout": "",
            "stderr": "命令执行超时",
        }


def path_exists(dev: str) -> bool:
    return os.path.exists(dev)


def parent_disk(partition: str) -> Optional[str]:
    """
    根据 /dev/sda1 -> /dev/sda
         /dev/nvme0n1p3 -> /dev/nvme0n1
    """
    base = os.path.basename(partition)
    sys_path = f"/sys/class/block/{base}"
    if not os.path.exists(sys_path):
        return None

    real = os.path.realpath(sys_path)
    # 例如 .../block/sda/sda1
    # 或 .../block/nvme0n1/nvme0n1p3
    parts = real.split(os.sep)
    if "block" in parts:
        idx = parts.index("block")
        if idx + 1 < len(parts):
            return f"/dev/{parts[idx + 1]}"
    return None


def get_lsblk_json(dev: str) -> Dict:
    return run([
        "lsblk", "-J", "-O",
        dev
    ])


def get_blkid_probe(dev: str) -> Dict:
    return run(["blkid", "-p", "-o", "export", dev])


def get_wipefs(dev: str) -> Dict:
    # -n: no-act，只扫描签名
    return run(["wipefs", "-n", dev])


def get_file_sig(dev: str) -> Dict:
    return run(["file", "-s", dev])


def get_fdisk(disk: str) -> Dict:
    return run(["fdisk", "-l", disk], timeout=30)


def get_parted(disk: str) -> Dict:
    return run(["parted", "-s", disk, "print"], timeout=30)


def get_dmesg(dev: str, disk: Optional[str]) -> Dict:
    out = run(["dmesg", "-T"], timeout=30)
    if out["returncode"] != 0:
        return out

    text = out["stdout"]
    keys = [os.path.basename(dev)]
    if disk:
        keys.append(os.path.basename(disk))

    patterns = [
        "I/O error",
        "Buffer I/O error",
        "NTFS-fs",
        "exFAT-fs",
        "FAT-fs",
        "EXT4-fs",
        "XFS",
        "BTRFS",
        "failed",
        "error",
        "bad superblock",
        "wrong fs type",
        "missing codepage",
        "helper program",
        "recovering journal",
        "write-protected",
        "reset SuperSpeed USB device",
        "uas",
        "usb",
        "Sense Key",
        "Medium Error",
        "hardware error",
        "timed out",
        "blk_update_request",
    ]

    filtered = []
    for line in text.splitlines():
        low = line.lower()
        if any(k.lower() in low for k in keys) or any(p.lower() in low for p in patterns):
            filtered.append(line)

    # 只保留最后 200 行相关日志
    filtered = filtered[-200:]

    return {
        "cmd": "dmesg -T [filtered]",
        "returncode": 0,
        "stdout": "\n".join(filtered),
        "stderr": "",
    }


def get_smartctl(disk: Optional[str]) -> Dict:
    if not disk:
        return {
            "cmd": "smartctl",
            "returncode": 1,
            "stdout": "",
            "stderr": "无法推断父磁盘设备，跳过 SMART 检查",
        }

    # -x 为只读综合报告；某些 USB 桥接器需要 -d sat，但这里先自动尝试
    first = run(["smartctl", "-x", disk], timeout=60)
    if first["returncode"] == 0 or first["stdout"]:
        return first

    # 再尝试常见 USB-SATA 桥接
    second = run(["smartctl", "-d", "sat", "-x", disk], timeout=60)
    return second


def parse_kv_export(text: str) -> Dict[str, str]:
    result = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            result[k.strip()] = v.strip()
    return result


def parse_lsblk_fstype(lsblk_json_text: str, target_dev: str) -> Dict[str, str]:
    try:
        data = json.loads(lsblk_json_text)
    except Exception:
        return {}

    target = os.path.basename(target_dev)
    found = {}

    def walk(items):
        nonlocal found
        for item in items:
            if item.get("name") == target:
                found = item
                return
            for child in item.get("children", []) or []:
                walk([child])

    walk(data.get("blockdevices", []))
    return found


def analyze(
    dev: str,
    disk: Optional[str],
    blkid_info: Dict[str, str],
    lsblk_info: Dict[str, str],
    dmesg_text: str,
    smart_text: str,
    wipefs_text: str,
    file_sig_text: str,
    fdisk_text: str,
    parted_text: str,
) -> Tuple[List[Dict], List[Dict]]:
    findings = []
    probable_causes = []

    fstype = blkid_info.get("TYPE") or lsblk_info.get("fstype") or ""
    label = blkid_info.get("LABEL") or lsblk_info.get("label") or ""
    uuid = blkid_info.get("UUID") or lsblk_info.get("uuid") or ""
    ro = str(lsblk_info.get("ro", ""))
    mountpoint = lsblk_info.get("mountpoint") or ""

    findings.append({
        "item": "目标设备",
        "detail": dev
    })
    if disk:
        findings.append({
            "item": "父磁盘",
            "detail": disk
        })
    findings.append({
        "item": "文件系统类型",
        "detail": fstype or "未识别"
    })
    findings.append({
        "item": "卷标",
        "detail": label or "无"
    })
    findings.append({
        "item": "UUID",
        "detail": uuid or "无"
    })
    findings.append({
        "item": "只读标记",
        "detail": ro if ro != "" else "未知"
    })
    findings.append({
        "item": "当前挂载点",
        "detail": mountpoint or "未挂载"
    })

    dlow = dmesg_text.lower()
    slow = smart_text.lower()
    plow = (fdisk_text + "\n" + parted_text).lower()
    wlow = wipefs_text.lower()
    flow = file_sig_text.lower()

    # 1) 设备层 I/O / 连接异常
    io_patterns = [
        "i/o error",
        "buffer i/o error",
        "blk_update_request",
        "timed out",
        "reset superspeed usb device",
        "medium error",
        "sense key",
        "hardware error",
    ]
    if any(p in dlow for p in io_patterns):
        probable_causes.append({
            "cause": "底层 I/O 读写异常或 USB 连接/供电问题",
            "confidence": "高",
            "evidence": "dmesg 中出现 I/O error、Buffer I/O error、USB reset、timed out 或 Sense Key 等关键词",
            "advice": "优先更换 USB 口、数据线、硬盘盒；避免前置口；机械盘确认供电；先只做数据备份，不要修复写盘。"
        })

    # 2) NTFS 特有问题
    if fstype.lower() == "ntfs" or "ntfs" in dlow or "ntfs" in flow:
        if any(k in dlow for k in [
            "unsafe state",
            "hibernated",
            "windows is hibernated",
            "metadata kept in windows cache",
            "volume is dirty",
        ]):
            probable_causes.append({
                "cause": "NTFS 分区处于脏状态、Windows 休眠或快速启动未完全关闭",
                "confidence": "高",
                "evidence": "检测到 NTFS 相关日志，并出现 unsafe state / hibernated / dirty volume 等关键词",
                "advice": "在 Windows 上执行 chkdsk /f，关闭快速启动并彻底关机后再接回 Ubuntu。"
            })
        elif any(k in dlow for k in ["ntfs-fs error", "failed to read", "corrupt"]):
            probable_causes.append({
                "cause": "NTFS 文件系统元数据损坏",
                "confidence": "中到高",
                "evidence": "dmesg 中出现 NTFS-fs error、failed to read 或 corrupt 等错误",
                "advice": "先做镜像或备份，再在 Windows 上执行 chkdsk；不要先格式化。"
            })

    # 3) bad superblock / wrong fs type / helper
    if "bad superblock" in dlow or "bad superblock" in plow:
        probable_causes.append({
            "cause": "文件系统超级块损坏或文件系统元数据损坏",
            "confidence": "高",
            "evidence": "日志中直接出现 bad superblock",
            "advice": "先只读取证和备份；确认分区真实文件系统后，再用对应 fsck 工具离线检查。"
        })

    if "wrong fs type" in dlow or "wrong fs type" in plow:
        probable_causes.append({
            "cause": "内核/用户态识别到的文件系统类型与实际不匹配，或签名已损坏",
            "confidence": "中",
            "evidence": "日志中出现 wrong fs type",
            "advice": "对照 blkid、wipefs、file -s 的结果，看是否存在混乱签名或分区类型与实际文件系统不一致。"
        })

    if "missing codepage" in dlow or "helper program" in dlow:
        probable_causes.append({
            "cause": "系统缺少对应文件系统挂载支持，或调用挂载 helper 失败",
            "confidence": "中",
            "evidence": "日志中出现 missing codepage 或 helper program",
            "advice": "确认已安装相应支持包，例如 ntfs3/ntfs-3g、exfatprogs。"
        })

    # 4) 分区表问题
    if any(k in plow for k in [
        "doesn't contain a valid partition table",
        "unrecognised disk label",
        "unknown partition table",
        "corrupt",
    ]):
        probable_causes.append({
            "cause": "磁盘分区表损坏或不可识别",
            "confidence": "高",
            "evidence": "fdisk/parted 输出提示分区表无效或不可识别",
            "advice": "暂停任何写入操作，优先备份或做镜像，再考虑 testdisk/gdisk 等恢复方案。"
        })

    # 5) 文件系统未识别
    if not fstype:
        probable_causes.append({
            "cause": "系统无法可靠识别该分区文件系统",
            "confidence": "中到高",
            "evidence": "blkid/lsblk 未识别出 TYPE；可能是文件系统严重损坏、签名异常或本机缺少支持",
            "advice": "查看 wipefs 与 file -s 的结果，确认是否还能识别到签名。"
        })

    # 6) SMART 健康异常
    smart_bad = any(k in slow for k in [
        "smart overall-health self-assessment test result: failed",
        "overall-health self-assessment test result: failed",
        "prefail",
        "critical warning",
        "percentage used",
        "media and data integrity errors",
        "reallocated_sector_ct",
        "current_pending_sector",
        "offline_uncorrectable",
    ])
    if smart_bad:
        probable_causes.append({
            "cause": "硬盘健康状态异常，可能存在坏道或介质劣化",
            "confidence": "中到高",
            "evidence": "SMART 输出中出现 failed、reallocated/pending/offline uncorrectable 或 integrity error 等信息",
            "advice": "立即优先备份重要数据；后续再做表面扫描和更换硬盘。"
        })

    # 7) 设备只读
    if ro == "1" or "write-protected" in dlow:
        probable_causes.append({
            "cause": "设备处于只读/写保护状态",
            "confidence": "中",
            "evidence": "lsblk 显示 RO=1 或 dmesg 出现 write-protected",
            "advice": "可能是介质错误触发保护，或硬件开关、桥接器问题。"
        })

    # 8) 签名冲突 / 残留
    wipefs_lines = [x.strip() for x in wipefs_text.splitlines() if x.strip()]
    if len(wipefs_lines) > 2 and not fstype:
        probable_causes.append({
            "cause": "可能存在多重残留签名或文件系统签名冲突",
            "confidence": "中",
            "evidence": "wipefs 扫描发现签名信息，但 blkid 未稳定识别出文件系统类型",
            "advice": "不要执行 wipefs --all；先保留现场并进一步人工检查。"
        })

    if not probable_causes:
        probable_causes.append({
            "cause": "未发现单一明确根因，需结合完整日志进一步判断",
            "confidence": "低",
            "evidence": "现有信息不足以唯一定位问题",
            "advice": "重点补充完整 dmesg、smartctl 与 blkid/wipefs 输出，并确认是否在其他机器上也复现。"
        })

    return findings, probable_causes


def print_section(title: str):
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def print_cmd_result(title: str, result: Dict, max_chars: int = 7000):
    print_section(title)
    print(f"$ {result.get('cmd', '')}")
    print(f"[exit={result.get('returncode')}]")
    out = result.get("stdout", "")
    err = result.get("stderr", "")
    if out:
        print("\n[stdout]")
        print(out[:max_chars])
        if len(out) > max_chars:
            print("\n... [输出已截断] ...")
    if err:
        print("\n[stderr]")
        print(err[:max_chars])
        if len(err) > max_chars:
            print("\n... [输出已截断] ...")


def main():

    dev = "/dev/sda1"

    if os.geteuid() != 0:
        print("建议使用 sudo 运行，否则 dmesg / smartctl 可能拿不到完整信息。", file=sys.stderr)

    if not path_exists(dev):
        print(f"错误：设备不存在: {dev}", file=sys.stderr)
        sys.exit(2)

    disk = parent_disk(dev)
    if disk is None and re.match(r"^/dev/(sd[a-z]+|nvme\d+n\d+|vd[a-z]+)$", dev):
        disk = dev

    lsblk_res = get_lsblk_json(dev)
    blkid_res = get_blkid_probe(dev)
    wipefs_res = get_wipefs(dev)
    file_res = get_file_sig(dev)
    fdisk_res = get_fdisk(disk) if disk else {"cmd": "", "returncode": 1, "stdout": "", "stderr": "无父磁盘，跳过 fdisk"}
    parted_res = get_parted(disk) if disk else {"cmd": "", "returncode": 1, "stdout": "", "stderr": "无父磁盘，跳过 parted"}
    dmesg_res = get_dmesg(dev, disk)
    smart_res = get_smartctl(disk)

    blkid_info = parse_kv_export(blkid_res.get("stdout", ""))
    lsblk_info = parse_lsblk_fstype(lsblk_res.get("stdout", ""), dev)

    findings, probable_causes = analyze(
        dev=dev,
        disk=disk,
        blkid_info=blkid_info,
        lsblk_info=lsblk_info,
        dmesg_text=dmesg_res.get("stdout", ""),
        smart_text=smart_res.get("stdout", "") + "\n" + smart_res.get("stderr", ""),
        wipefs_text=wipefs_res.get("stdout", "") + "\n" + wipefs_res.get("stderr", ""),
        file_sig_text=file_res.get("stdout", "") + "\n" + file_res.get("stderr", ""),
        fdisk_text=fdisk_res.get("stdout", "") + "\n" + fdisk_res.get("stderr", ""),
        parted_text=parted_res.get("stdout", "") + "\n" + parted_res.get("stderr", ""),
    )

    print_section("诊断摘要")
    for item in findings:
        print(f"- {item['item']}: {item['detail']}")

    print_section("推断出的可能原因（按命中规则输出）")
    for i, cause in enumerate(probable_causes, 1):
        print(f"{i}. 原因: {cause['cause']}")
        print(f"   置信度: {cause['confidence']}")
        print(f"   依据: {cause['evidence']}")
        print(f"   建议: {cause['advice']}")

    print_cmd_result("lsblk 详情", lsblk_res)
    print_cmd_result("blkid 探测", blkid_res)
    print_cmd_result("wipefs 签名扫描（只读）", wipefs_res)
    print_cmd_result("file -s 文件系统签名", file_res)
    print_cmd_result("fdisk 分区表检查", fdisk_res)
    print_cmd_result("parted 分区表检查", parted_res)
    print_cmd_result("dmesg 相关内核日志", dmesg_res)
    print_cmd_result("SMART 健康信息", smart_res)

    print_section("安全说明")
    print("本脚本只调用只读查询命令：lsblk / blkid -p / wipefs -n / file -s / fdisk -l / parted print / dmesg / smartctl")
    print("不会执行 mount、fsck 修复、ntfsfix 修复、写入签名、修改分区表等操作。")


if __name__ == "__main__":
    main()