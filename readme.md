# Ubuntu磁盘修复助手

本工具用于USB移动硬盘在Windows系统下使用后，无法在Ubuntu系统正确挂载的问题。工具分为两部分，disk_chesk.py用于问题排查，disk_fix.py用于修复NTFS元数据并重新挂载。

## 依赖安装

```bash
sudo apt update
sudo apt install -y ntfs-3g util-linux
```

## 程序运行

```bash
sudo $(which python) ./disk_check.py
sudo $(which python) ./disk_fix.py
```