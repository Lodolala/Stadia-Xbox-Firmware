#!/usr/bin/env python3
"""Stadia 手柄 SDP 状态检测 / 自动等待脚本。

只读检测，不会写设备、不会换驱动、不会刷固件。

常用：
    python sdp_watch.py                       # 检测一次
    python sdp_watch.py --wait                # 一直等到进入 SDP
    python sdp_watch.py --wait --open-images  # 先弹按键示意图，再等
    python sdp_watch.py --wait --json         # 给 AI / 脚本读的 JSON 输出

退出码：
    --once：0 = 找到已知设备（正常 / SDP / Flashloader / Xbox）；1 = 没找到
    --wait：0 = 已进入 SDP，或已经越过 SDP 进入 Flashloader；1 = 超时
    2  参数或环境错误
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
WINAPI_ENUMERATED = 0
DEBUG = False

# VID:PID -> (基础状态, 说明)
KNOWN = {
    (0x18D1, 0x9400): ("normal", "Stadia 正常模式（还没进 SDP）"),
    (0x18D1, 0x946B): ("stadia_boot", "Stadia bootloader"),
    (0x1FC9, 0x0135): ("sdp", "NXP SDP 串行下载模式"),
    (0x15A2, 0x0073): ("flashloader", "NXP Flashloader 已在运行"),
    (0x045E, 0x028E): ("xbox", "Xbox 360 手柄（刷写完成）"),
    (0x045E, 0x02FF): ("xbox", "Xbox 360 手柄（音频版 · 刷写完成）"),
    (0x045E, 0x02F0): ("xbox", "Xbox 360 手柄（音频版 · 刷写完成）"),
    (0x045E, 0x0B13): ("xbox_bt", "Xbox 无线控制器（蓝牙已连接）"),
}

PRIORITY = {
    "sdp_fused": 50,
    "sdp_unfused": 40,
    "sdp_unknown": 30,
    "flashloader": 20,
    "xbox": 10,
    "xbox_bt": 10,
    "stadia_boot": 5,
    "normal": 1,
    "none": 0,
}

HINTS = {
    "normal": [
        "还没进入 SDP。请按顺序操作：",
        "  1. 按住菜单键（···）不松手，把 USB 线插上电脑。",
        "  2. 松开菜单键，然后同时按一下：菜单键 + 助理键 + A + Y。",
        "  3. 按完保持插线，脚本会自动刷新状态。",
    ],
    "sdp_unfused": [
        "已进入 SDP，熔丝还没烧。",
        "下一步：先运行 nxp-sdp-overrun/main.py --permanent。",
    ],
    "sdp_fused": [
        "已进入 SDP，熔丝已烧。",
        "下一步：直接运行 stadiatool.py flashloader。",
    ],
    "sdp_unknown": [
        "已进入 SDP，但没读到产品名。",
        "如果之前烧过熔丝，通常可以直接 flashloader；否则先跑 nxp-sdp-overrun。",
    ],
    "flashloader": [
        "已经越过 SDP，Flashloader 正在运行。",
        "下一步：直接刷固件，不要拔线、不要断电。",
    ],
    "xbox": [
        "当前是 Xbox 360 手柄模式（刷写完成）。",
        "如果要重新刷写，仍需按住菜单键插线进入 SDP。",
    ],
    "xbox_bt": [
        "蓝牙已连接，Windows 识别为 Xbox 无线控制器。",
        "设备名可能仍叫 StadiaCBGB-xxxx，名字没变不代表刷写失败。",
    ],
    "stadia_boot": [
        "当前是 Stadia bootloader，不是 SDP。",
        "请断电后重新按菜单键插线。",
    ],
    "none": [
        "没有找到 Stadia / NXP 设备。",
        "请确认：数据线不是充电线、插在电脑本体 USB 口、手柄有电。",
    ],
}

IMAGES = [
    ("第一步：按住菜单键插线", ("img/sdp-menu-plug.png", "assets/sdp-step1.jpg")),
    ("第二步：松开菜单键，四键同时按", ("img/sdp-keys-labeled.png", "assets/sdp-step2.jpg")),
]


@dataclass
class Device:
    vid: int
    pid: int
    product: str = ""
    serial: str = ""
    source: str = ""
    status: str = ""
    instance_id: str = ""

    @property
    def key(self) -> str:
        return f"{self.vid:04x}:{self.pid:04x}"


@dataclass
class Probe:
    state: str = "none"
    label: str = "没有找到设备"
    devices: list[Device] = field(default_factory=list)
    backend: str = ""
    error: str = ""


def classify(dev: Device) -> tuple[str, str]:
    base = KNOWN.get((dev.vid, dev.pid))
    if not base:
        return "none", "未知设备"
    state, label = base
    if state == "sdp":
        name = f"{dev.product} {dev.instance_id}".upper()
        if "FR BLANK" in name:
            return "sdp_fused", "已进入 SDP（熔丝已烧，可直接 flashloader）"
        if "SP BLANK" in name:
            return "sdp_unfused", "已进入 SDP（熔丝未烧，需要先跑 nxp-sdp-overrun）"
        return "sdp_unknown", "已进入 SDP（产品名未读到）"
    return state, label


def ps_run(script: str, timeout: float = 10.0) -> str:
    """运行一段 PowerShell，返回 UTF-8 文本。失败时返回空串。"""
    if os.name != "nt":
        return ""
    cmd = [
        "powershell",
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-Command",
        script,
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        return ""
    raw = proc.stdout or b""
    for enc in ("utf-8-sig", "utf-8", "mbcs"):
        try:
            return raw.decode(enc).strip()
        except Exception:
            continue
    return raw.decode("utf-8", errors="replace").strip()


def parse_ids(text: str) -> tuple[int, int] | None:
    """兼容 USB 的 VID_xxxx&PID_xxxx 和蓝牙的 VID&02xxxx_PID&xxxx。

    蓝牙 LE 的 hardware ID 形如
        BTHLEDEVICE\\{...}_DEV_VID&02045E_PID&0B13_REV&0100_...
    `VID&02` 是 Bluetooth SIG 前缀，紧跟的 4 位才是真实 VID（02045E -> 0x045E）。
    """
    m = re.search(r"VID_([0-9A-Fa-f]{4})&PID_([0-9A-Fa-f]{4})", text)
    if m:
        return int(m.group(1), 16), int(m.group(2), 16)
    m = re.search(r"VID&[0-9A-Fa-f]{2}([0-9A-Fa-f]{4})_PID&([0-9A-Fa-f]{4})", text)
    if m:
        return int(m.group(1), 16), int(m.group(2), 16)
    return None


def probe_winapi() -> tuple[list[Device], str]:
    """用 Windows SetupAPI 直接枚举，不依赖 pyusb / PowerShell / 驱动。"""
    global WINAPI_ENUMERATED

    if os.name != "nt":
        return [], "SetupAPI 仅 Windows 可用"

    import ctypes
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class SP_DEVINFO_DATA(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("ClassGuid", GUID),
            ("DevInst", wintypes.DWORD),
            ("Reserved", ctypes.c_void_p),
        ]

    setupapi = ctypes.WinDLL("setupapi", use_last_error=True)

    get_class_devs = setupapi.SetupDiGetClassDevsW
    get_class_devs.argtypes = [
        ctypes.c_void_p,
        wintypes.LPCWSTR,
        wintypes.HWND,
        wintypes.DWORD,
    ]
    get_class_devs.restype = ctypes.c_void_p

    enum_info = setupapi.SetupDiEnumDeviceInfo
    enum_info.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(SP_DEVINFO_DATA),
    ]
    enum_info.restype = wintypes.BOOL

    get_instance = setupapi.SetupDiGetDeviceInstanceIdW
    get_instance.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(SP_DEVINFO_DATA),
        wintypes.LPWSTR,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    get_instance.restype = wintypes.BOOL

    get_property = setupapi.SetupDiGetDeviceRegistryPropertyW
    get_property.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(SP_DEVINFO_DATA),
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    get_property.restype = wintypes.BOOL

    destroy = setupapi.SetupDiDestroyDeviceInfoList
    destroy.argtypes = [ctypes.c_void_p]
    destroy.restype = wintypes.BOOL

    DIGCF_PRESENT = 0x02
    DIGCF_ALLCLASSES = 0x04
    SPDRP_DEVICEDESC = 0x00
    ERROR_NO_MORE_ITEMS = 259

    handle = get_class_devs(None, None, None, DIGCF_PRESENT | DIGCF_ALLCLASSES)
    if not handle or handle == ctypes.c_void_p(-1).value:
        return [], f"SetupAPI 打开设备列表失败 (error {ctypes.get_last_error()})"

    devices: list[Device] = []
    WINAPI_ENUMERATED = 0
    try:
        index = 0
        while True:
            info = SP_DEVINFO_DATA()
            info.cbSize = ctypes.sizeof(info)
            if not enum_info(handle, index, ctypes.byref(info)):
                if ctypes.get_last_error() == ERROR_NO_MORE_ITEMS:
                    break
                break
            index += 1
            WINAPI_ENUMERATED = index

            required = wintypes.DWORD()
            inst_buf = ctypes.create_unicode_buffer(1024)
            if not get_instance(
                handle, ctypes.byref(info), inst_buf, len(inst_buf), ctypes.byref(required)
            ):
                continue
            instance_id = inst_buf.value
            ids = parse_ids(instance_id)
            if not ids:
                continue
            vid, pid = ids
            if (vid, pid) not in KNOWN:
                continue

            def read_property(prop_id: int) -> str:
                buf = ctypes.create_unicode_buffer(512)
                prop_type = wintypes.DWORD()
                ok = get_property(
                    handle,
                    ctypes.byref(info),
                    prop_id,
                    ctypes.byref(prop_type),
                    ctypes.cast(buf, ctypes.c_void_p),
                    ctypes.sizeof(buf),
                    ctypes.byref(required),
                )
                return buf.value if ok else ""

            # 设备描述有时是 "USB Input Device"，友好名里才有 "SP/FR Blank RT Family"。
            names: list[str] = []
            for prop_id in (SPDRP_DEVICEDESC, 0x0C):  # 0x0C = SPDRP_FRIENDLYNAME
                value = read_property(prop_id)
                if value and value not in names:
                    names.append(value)

            devices.append(
                Device(
                    vid=vid,
                    pid=pid,
                    product=" / ".join(names),
                    source="winapi",
                    instance_id=instance_id,
                )
            )
    finally:
        destroy(handle)

    return devices, ""


def probe_pnp() -> tuple[list[Device], str]:
    script = r"""
$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$items = Get-CimInstance Win32_PnPEntity |
    Where-Object { $_.PNPDeviceID -match 'VID_(1FC9&PID_0135|18D1&PID_9400|18D1&PID_946B|15A2&PID_0073|045E&PID_028E|045E&PID_02FF)|VID&02[0-9A-F]{4}_PID&0B13' } |
    Select-Object Name, PNPDeviceID, Status, ConfigManagerErrorCode
$items | ConvertTo-Json -Compress
"""
    out = ps_run(script)
    if not out:
        return [], "PowerShell PnP 枚举不可用"
    try:
        data = json.loads(out)
    except Exception as exc:
        return [], f"PnP JSON 解析失败: {exc}"
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        return [], "PnP 返回格式异常"

    devices: list[Device] = []
    for item in data:
        pnp = str(item.get("PNPDeviceID") or "")
        ids = parse_ids(pnp)
        if not ids:
            continue
        vid, pid = ids
        if (vid, pid) not in KNOWN:
            continue
        devices.append(
            Device(
                vid=vid,
                pid=pid,
                product=str(item.get("Name") or ""),
                source="pnp",
                status=str(item.get("Status") or ""),
                instance_id=pnp,
            )
        )
    return devices, ""


def probe_pyusb() -> tuple[list[Device], str]:
    try:
        import usb.core  # type: ignore
    except Exception as exc:
        return [], f"pyusb 不可用: {exc}"

    backend = None
    try:
        import libusb_package  # type: ignore

        backend = libusb_package.get_libusb1_backend()
    except Exception:
        pass

    try:
        kwargs: dict[str, Any] = {"find_all": True}
        if backend is not None:
            kwargs["backend"] = backend
        raw = list(usb.core.find(**kwargs))
    except Exception as exc:
        return [], f"pyusb 枚举失败: {type(exc).__name__}: {exc}"

    devices: list[Device] = []
    for dev in raw:
        key = (dev.idVendor, dev.idProduct)
        if key not in KNOWN:
            continue
        product = serial = ""
        try:
            product = dev.product or ""
        except Exception:
            pass
        try:
            serial = dev.serial_number or ""
        except Exception:
            pass
        devices.append(
            Device(
                vid=dev.idVendor,
                pid=dev.idProduct,
                product=product,
                serial=serial,
                source="pyusb",
            )
        )
    return devices, ""


def probe() -> Probe:
    errors: list[str] = []
    primary: list[Device] = []
    primary_name = ""
    primary_ok = False

    if os.name == "nt":
        primary, err = probe_winapi()
        primary_name = "winapi"
        if err:
            errors.append(err)
        else:
            primary_ok = True
        if not primary_ok:
            pnp_devices, err = probe_pnp()
            if err:
                errors.append(err)
            if pnp_devices:
                primary, primary_name = pnp_devices, "pnp"
                primary_ok = True

    usb_devices, err = probe_pyusb()
    if err:
        errors.append(err)

    # Windows 的 SetupAPI 不依赖驱动，优先用它；pyusb 只补产品名 / 序列号。
    devices = primary or usb_devices
    if primary and usb_devices:
        by_key = {(d.vid, d.pid): d for d in primary}
        for d in usb_devices:
            target = by_key.get((d.vid, d.pid))
            if target:
                # USB 字符串描述符是设备当前真实上报的名字；Windows 的
                # DEVICEDESC 可能是旧缓存（例如烧过熔丝后仍显示 SP Blank）。
                if d.product:
                    target.product = d.product
                if not target.serial:
                    target.serial = d.serial

    if DEBUG:
        print(
            f"[debug] SetupAPI 枚举 {WINAPI_ENUMERATED} 个设备，匹配 {len(primary)} 个；pyusb 匹配 {len(usb_devices)} 个",
            file=sys.stderr,
        )

    if not devices:
        if primary_ok:
            backend = primary_name
        else:
            backend = "none" if not errors else "; ".join(errors)
        return Probe(state="none", label="没有找到设备", backend=backend, error=backend)

    for d in devices:
        d.state, _ = classify(d)
    best = max(devices, key=lambda d: PRIORITY.get(d.state, 0))
    state, label = classify(best)
    if primary and usb_devices:
        backend = f"{primary_name}+pyusb"
    elif primary:
        backend = primary_name
    else:
        backend = "pyusb"
    return Probe(state=state, label=label, devices=devices, backend=backend)


def format_device(dev: Device) -> str:
    bits = [f"{dev.key}", dev.product or "（无产品名）"]
    if dev.serial:
        bits.append(f"SN={dev.serial}")
    if dev.status and dev.status.lower() != "ok":
        bits.append(f"状态={dev.status}")
    return "  ".join(bits)


def print_probe(p: Probe, show_hints: bool = True) -> None:
    print("=" * 64)
    print(" Stadia SDP 状态")
    print("=" * 64)
    print(f"[{'OK' if p.state.startswith('sdp') or p.state == 'flashloader' else '..'}] {p.label}")
    if p.devices:
        for dev in p.devices:
            print(f"    - {format_device(dev)}")
    else:
        print(f"    - 枚举后端: {p.backend or '无'}")
    if p.state.startswith("sdp") and p.backend == "winapi":
        print("    [!] 未安装 pyusb：SP/FR 取自 Windows 缓存，可能过期；建议用 .venv 运行。")
    if show_hints:
        for line in HINTS.get(p.state, []):
            print(("    " if line.startswith("  ") else "  ") + line)
    print()


def open_images() -> None:
    opened: list[Path] = []
    for title, candidates in IMAGES:
        for rel in candidates:
            path = HERE / rel
            if not path.exists():
                continue
            try:
                if os.name == "nt":
                    os.startfile(str(path))  # type: ignore[attr-defined]
                elif sys.platform == "darwin":
                    subprocess.Popen(["open", str(path)])
                else:
                    subprocess.Popen(["xdg-open", str(path)])
                opened.append(path)
            except Exception:
                pass
            break
        else:
            print(f"[!] 找不到示意图: {candidates[0]}", file=sys.stderr)
    if opened:
        print("[i] 已弹出按键示意图：")
        for path in opened:
            print(f"    {path}")


def av_warning() -> None:
    names: list[str] = []
    defender_on: bool | None = None
    if os.name == "nt":
        script = r"""
$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$d = Get-MpComputerStatus -ErrorAction SilentlyContinue
if ($null -ne $d) { 'DEFENDER=' + $d.RealTimeProtectionEnabled }
$av = Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct -ErrorAction SilentlyContinue
foreach ($a in $av) { 'AV=' + $a.displayName }
"""
        out = ps_run(script, timeout=8)
        for line in out.splitlines():
            line = line.strip()
            if line.startswith("DEFENDER="):
                defender_on = line.split("=", 1)[1].strip().lower() == "true"
            elif line.startswith("AV="):
                name = line.split("=", 1)[1].strip()
                if name and name not in names:
                    names.append(name)

    print("[!] 刷写前请先关闭杀毒软件 / Windows Defender 实时保护。", file=sys.stderr)
    if defender_on is True:
        print("    检测到 Windows Defender 实时保护仍开启。", file=sys.stderr)
    if names:
        print("    检测到安全软件：" + "、".join(names), file=sys.stderr)
    print("    Zadig 换 WinUSB、libusb 打开 1FC9:0135、写 flashloader 都可能被拦截；", file=sys.stderr)
    print("    刷写完成后再重新开启即可。", file=sys.stderr)


def beep_success() -> None:
    if os.name != "nt":
        return
    try:
        import winsound  # type: ignore

        winsound.Beep(880, 120)
        winsound.Beep(1320, 160)
    except Exception:
        pass


def emit_json(p: Probe, elapsed: float) -> None:
    payload = {
        "state": p.state,
        "label": p.label,
        "backend": p.backend,
        "elapsed_s": round(elapsed, 1),
        "devices": [
            {
                "vid": f"{d.vid:04x}",
                "pid": f"{d.pid:04x}",
                "product": d.product,
                "serial": d.serial,
                "status": d.status,
                "source": d.source,
            }
            for d in p.devices
        ],
    }
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="检测 Stadia 手柄是否进入 SDP 模式（只读）")
    parser.add_argument("--wait", action="store_true", help="持续轮询，直到进入 SDP 或 Flashloader")
    parser.add_argument("--once", action="store_true", help="只检测一次（默认行为）")
    parser.add_argument("--timeout", type=float, default=180.0, help="等待秒数，默认 180")
    parser.add_argument("--interval", type=float, default=1.0, help="轮询间隔秒数，默认 1.0")
    parser.add_argument("--json", action="store_true", help="输出 JSON（每行一个对象）")
    parser.add_argument("--open-images", action="store_true", help="先弹出两张按键示意图")
    parser.add_argument("--no-av-warning", action="store_true", help="不显示杀毒软件提醒")
    parser.add_argument("--no-beep", action="store_true", help="成功后不响提示音")
    parser.add_argument("--quiet", action="store_true", help="只输出状态行，不输出提示")
    parser.add_argument("--debug", action="store_true", help="输出枚举诊断信息")
    args = parser.parse_args()

    global DEBUG
    DEBUG = args.debug

    if args.once and args.wait:
        parser.error("--once 和 --wait 不能同时使用")

    if args.timeout <= 0 or args.interval <= 0:
        print("--timeout 和 --interval 必须大于 0", file=sys.stderr)
        return 2

    if not args.no_av_warning and not args.json:
        av_warning()
        print(file=sys.stderr)

    if args.open_images:
        open_images()
        print()

    start = time.monotonic()

    if not args.wait:
        p = probe()
        if args.json:
            emit_json(p, time.monotonic() - start)
        else:
            print_probe(p, show_hints=not args.quiet)
        return 0 if p.devices else 1

    last_state: str | None = None
    last_hint = 0.0
    while True:
        p = probe()
        elapsed = time.monotonic() - start
        if p.state != last_state:
            if args.json:
                emit_json(p, elapsed)
            else:
                print_probe(p, show_hints=not args.quiet)
            last_state = p.state
            last_hint = time.monotonic()

        if p.state in ("sdp_unfused", "sdp_fused", "sdp_unknown", "flashloader"):
            if not args.no_beep:
                beep_success()
            if not args.json and not args.quiet:
                print(f"[OK] 目标状态已达成，用时 {elapsed:.1f} 秒。")
            return 0

        if elapsed >= args.timeout:
            if args.json:
                emit_json(p, elapsed)
            else:
                print(f"[!!] 等待超时（{args.timeout:.0f} 秒），当前仍未进入 SDP。")
                print("     拔线，按住菜单键重新插线；不要按完四键就松手前拔线。")
            return 1

        if not args.json and not args.quiet and time.monotonic() - last_hint >= 15:
            print(f"[..] 仍在等待... {elapsed:.0f}s / {args.timeout:.0f}s")
            last_hint = time.monotonic()

        time.sleep(args.interval)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n[..] 已取消。", file=sys.stderr)
        sys.exit(130)
