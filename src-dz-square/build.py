#!/usr/bin/env python3
"""Build bruce_pvt_xbox (XInput + BLE + 1000 Hz + rumble fix) from the official image.

The only input is the unmodified PVT retail image
``bruce_pvt_a_prod_signed.bin``; everything else is compiled from the five files
next to this script.

    pip install -r requirements.txt
    python3 build.py bruce_pvt_a_prod_signed.bin [output.bin]

Result must be exactly 1,050,984 bytes with SHA-256
    e2d681121fd9248c2c34e7948f93a96b48249fa1e744552a4885272a04a82c72
"""
from __future__ import annotations

import hashlib
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUTPUT = HERE / "bruce_pvt_xbox.EXPERIMENTAL-INVALID-SIGNATURE.bin"

# ----------------------------------------------------------------- image layout
PRODUCTION_SHA256 = "466ddd2dbcd8d1a66e2826f25849a6e5e45d9bb7e696e3fe0d500af56a5507a3"
RUMBLE_SHA256 = "a665b6c68d2535bebd4bd33e80141811675e1773f371cabd8c10246c036293d9"
STOCK_HEADSET_SHA256 = "00b03a6f9b82b9e05bb4a142299357072f9c560b16e216dad37802ce7fb23872"

FLASH_BASE = 0x60040000
PAYLOAD_ADDRESS = 0x6013D5A8
PAYLOAD_LIMIT = 0x840
METADATA_OFFSET = 0xFF000          # IVT + CSF + signature, must stay untouched
SERIES_MAP_ADDRESS = 0x6011E59E
COMPOSITE_CONFIG_ADDRESS = 0x6013EE4A   # 元数据区前的零填充，见 make_composite_config.py
COMPOSITE_CONFIG = HERE / "composite_config.bin"
NOAUDIO_CONFIG = HERE / "composite_config_noaudio.bin"
NOAUDIO_CONFIG_ADDRESS = 0x6013EBFC   # 音频配置前的零填充，见 make_composite_config.py
MS_OS_ADDRESS = 0x6013EF4A              # 复合配置之后，见 make_ms_os.py
EXTRA2_CODE_ADDRESS = 0x6013CCDA      # 另一处零填充，放 usb_receive
EXTRA_CODE_ADDRESS = 0x6013EFB8         # 零填充区里剩下的空间，放不占 payload 的代码

# 产品字符串：设备管理器 / 蓝牙名显示用。长度必须和原厂一致（24 字符）。
PRODUCT_NAME_ADDRESS = 0x601234D0
PRODUCT_NAME_OLD = b"Stadia Controller rev. A\x00"
PRODUCT_NAME_NEW = b"Stadia Controller rev. A\x00"   # 有线名保持原厂
MS_OS = HERE / "ms_os.bin"
RUMBLE_PROPERTY_OFFSET = 0xCB28C   # step 1: GATT Write-Without-Response bit

ENTRY_TABLE = struct.Struct("<8I")

# ----------------------------------------------------------------- step 1
def apply_rumble_fix(image: bytes) -> bytes:
    """Advertise Write Without Response on the HID output characteristic (0x2A4D)."""
    if hashlib.sha256(image).hexdigest() != PRODUCTION_SHA256:
        raise ValueError("Not the official PVT image (SHA-256 mismatch)")
    if image[RUMBLE_PROPERTY_OFFSET] != 0x0A:
        raise ValueError("Expected properties byte 0x0A at 0xCB28C")
    fixed = bytearray(image)
    fixed[RUMBLE_PROPERTY_OFFSET] = 0x0E   # Read | Write | WriteWithoutResponse
    fixed = bytes(fixed)
    changed = [i for i, (a, b) in enumerate(zip(image, fixed)) if a != b]
    if changed != [RUMBLE_PROPERTY_OFFSET]:
        raise AssertionError("Rumble fix touched more than one byte")
    return fixed


# ----------------------------------------------------------------- toolchain
def compile_payload() -> tuple[bytes, bytes]:
    """Cross-compile for the Cortex-M7 and return (.payload, .series_map)."""
    with tempfile.TemporaryDirectory(prefix="bruce-") as tmp:
        env = dict(os.environ)
        env.update(TMP=tmp, TEMP=tmp, TMPDIR=tmp,
                   ZIG_LOCAL_CACHE_DIR=str(HERE / ".build" / "cache-local"),
                   ZIG_GLOBAL_CACHE_DIR=str(HERE / ".build" / "cache"))
        (HERE / ".build").mkdir(exist_ok=True)

        elf = Path(tmp) / "bruce.elf"
        raw = Path(tmp) / "section.bin"

        # 端点描述符在复合配置里的位置（随是否包含 HID 描述符而变化），
        # 扫描生成好的 composite_config.bin 得到，避免在 C 里硬编码偏移。
        blob = (HERE / "composite_config.bin").read_bytes()
        in_off = blob.find(bytes([7, 5, 0x83]))
        out_off = blob.find(bytes([7, 5, 0x03]))
        if in_off < 0 or out_off < 0:
            raise ValueError("endpoint descriptors not found in composite config")
        extra = [f"-DSTADIA_EP_IN_OFFSET={in_off}", f"-DSTADIA_EP_OUT_OFFSET={out_off}"]
        if os.environ.get("STADIA_CUSTOM_PAD_MAP") == "1":
            extra.append("-DSTADIA_CUSTOM_PAD_MAP")
        if os.environ.get("STADIA_SET_BLE_NAME") == "1":
            extra.append("-DSTADIA_SET_BLE_NAME")
        if os.environ.get("STADIA_ERASE_BLENAME") == "1":
            extra.append("-DSTADIA_ERASE_BLENAME")
        if os.environ.get("STADIA_RELOCATE_RECEIVE") == "1":
            extra.append("-DSTADIA_RELOCATE_RECEIVE")
        if os.environ.get("STADIA_NO_RATE_FEEDBACK") == "1":
            extra.append("-DSTADIA_NO_RATE_FEEDBACK")

        subprocess.run([
            sys.executable, "-m", "ziglang", "cc",
            "-target", "thumb-freestanding-eabi", "-mcpu=cortex_m7",
            "-Oz", "-ffreestanding",
            "-fno-unwind-tables", "-fno-asynchronous-unwind-tables",
            "-Wall", "-Wextra", "-Werror", "-nostdlib",
            "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections",
            "-Wl,-e,bruce_direct_usb_send",
            f"-Wl,-T,{HERE / 'bruce_direct.ld'}",
            f"-I{HERE}",
            *extra,
            str(HERE / "stadia_xinput.c"),
            str(HERE / "bruce_direct.c"),
            "-o", str(elf),
        ], cwd=HERE, env=env, check=True)

        def section(name: str, optional: bool = False) -> bytes:
            result = subprocess.run(
                [sys.executable, "-m", "ziglang", "objcopy",
                 "-O", "binary", "-j", name, str(elf), str(raw)],
                cwd=HERE, env=env, check=False,
            )
            if result.returncode != 0:
                if optional:
                    return b""
                raise RuntimeError(f"objcopy failed for section {name}")
            return raw.read_bytes()

        return (section(".payload"), section(".series_map"),
                section(".extra", optional=True), section(".extra2", optional=True))


# ----------------------------------------------------------------- step 2
def thumb_bl(address: int, target: int) -> int:
    offset = (target & ~1) - (address + 4)
    if offset & 1 or not -(1 << 24) <= offset < (1 << 24):
        raise ValueError("Target out of range for a Thumb BL")
    sign = (offset >> 24) & 1
    j1 = 1 ^ ((offset >> 23) & 1) ^ sign
    j2 = 1 ^ ((offset >> 22) & 1) ^ sign
    upper = 0xF000 | (sign << 10) | ((offset >> 12) & 0x3FF)
    lower = 0xD000 | (j1 << 13) | (j2 << 11) | ((offset >> 1) & 0x7FF)
    return upper | (lower << 16)


def build(base: bytes, payload: bytes, series_map: bytes, extra: bytes = b"",
          extra2: bytes = b"") -> bytes:
    rumble = apply_rumble_fix(base)
    if hashlib.sha256(rumble).hexdigest() != RUMBLE_SHA256:
        raise AssertionError("Unexpected rumble-fixed image")

    size = (len(payload) + 3) & ~3
    if len(payload) <= ENTRY_TABLE.size or size > PAYLOAD_LIMIT:
        raise ValueError(f"Payload is {len(payload)} bytes, limit is {PAYLOAD_LIMIT:#x}")
    (usb_send, usb_receive, usb_event, ble_send, ble_receive,
     ble_report_map, usb_init, poll_period) = ENTRY_TABLE.unpack_from(payload)
    for entry in (usb_send, usb_receive, usb_event, ble_send, ble_receive,
                  ble_report_map, usb_init, poll_period):
        in_payload = (PAYLOAD_ADDRESS + ENTRY_TABLE.size <= entry
                      < PAYLOAD_ADDRESS + len(payload))
        in_extra = (EXTRA_CODE_ADDRESS <= entry < EXTRA_CODE_ADDRESS + 0x48
                    or EXTRA2_CODE_ADDRESS <= entry < EXTRA2_CODE_ADDRESS + 0x80)
        if not (entry & 1 and (in_payload or in_extra)):
            raise ValueError(f"Invalid Thumb callback address {entry:#x}")

    image = bytearray(rumble)

    def write(address: int, data: bytes) -> None:
        offset = address - FLASH_BASE
        end = offset + len(data)
        if offset < 0 or end > len(image):
            raise ValueError(f"Address {address:#x} is outside the image")
        image[offset:end] = data

    def write_word(address: int, before: int, after: int) -> None:
        offset = address - FLASH_BASE
        if struct.unpack_from("<I", image, offset)[0] != before:
            raise ValueError(f"Unexpected source word at {address:#x}")
        struct.pack_into("<I", image, offset, after)

    # Payload goes into a flash hole that the stock image leaves zeroed.
    offset = PAYLOAD_ADDRESS - FLASH_BASE
    if any(image[offset:offset + size]):
        raise ValueError("Payload region is not empty")
    image[offset:offset + len(payload)] = payload

    # Move the zero-initialiser ranges so startup does not wipe the payload.
    write_word(0x600405F4, PAYLOAD_ADDRESS, PAYLOAD_ADDRESS + size)
    write_word(0x600405F8, 0x20002740, 0x20002740 + size)
    write_word(0x60040608, 0x20002740, 0x20002740 + size)
    write_word(0x6004061C, 0x2002A824, 0x2002A828)

    # BLE report map replaces the stock USB headset descriptor.
    map_offset = SERIES_MAP_ADDRESS - FLASH_BASE
    stock = bytes(image[map_offset:map_offset + len(series_map)])
    if hashlib.sha256(stock).hexdigest() != STOCK_HEADSET_SHA256:
        raise ValueError("Unexpected stock descriptor at the report-map address")
    write(SERIES_MAP_ADDRESS, series_map)

    # 产品字符串改名（不占 payload）：Stadia Controller rev. A -> Xbox Wireless Controller
    name_offset = PRODUCT_NAME_ADDRESS - FLASH_BASE
    if image[name_offset:name_offset + len(PRODUCT_NAME_OLD)] != PRODUCT_NAME_OLD:
        raise ValueError("Unexpected product string in base image")
    write(PRODUCT_NAME_ADDRESS, PRODUCT_NAME_NEW)

    print(f"product name -> {PRODUCT_NAME_NEW.decode().rstrip(chr(0))!r}")

    # 复合 USB 配置（Xbox + UAC 音频）放在元数据区前的零填充里，不占 payload。
    # 三档配置模板：9B 无麦克风配置头 + 8B IAD + 59B（AC 接口/头/播放链 + AC 中断端点）
    cfg = COMPOSITE_CONFIG.read_bytes()

    def walk(blob: bytes):
        out, p = [], 0
        while p < len(blob):
            bl = blob[p]
            if bl < 2:
                break
            out.append((p, bl, blob[p + 1]))
            p += bl
        return out

    items = walk(cfg)
    ac_iface_off = next(off for off, bl, t in items
                        if t == 4 and cfg[off + 2] == 2 and cfg[off + 3] == 0)
    ac_hdr_off = ac_iface_off + cfg[ac_iface_off]
    assert cfg[ac_hdr_off + 1] == 0x24 and cfg[ac_hdr_off + 2] == 0x01
    chain_start = ac_hdr_off + cfg[ac_hdr_off]
    cs = [(off, bl) for off, bl, t in walk(cfg) if t == 0x24 and off >= chain_start]
    play_end = cs[3][0] if len(cs) >= 4 else chain_start
    ep_off = next(off for off, bl, t in items if t == 5 and cfg[off + 2] == 0x04)
    head = bytearray(cfg[ac_hdr_off:ac_hdr_off + 8])
    ids = [3]
    head[0] = 8 + len(ids)
    head[7] = len(ids)
    ac_total = len(head) + len(ids) + (play_end - chain_start)
    head[5] = ac_total & 0xFF
    head[6] = (ac_total >> 8) & 0xFF
    ac_block = cfg[ac_iface_off:ac_hdr_off] + bytes(head) + bytes(ids) + cfg[chain_start:play_end]
    ac_block += cfg[ep_off:ep_off + 7]

    tpl = bytearray([9, 2, 173, 0, 3, 1, 0, 0x80, 250])      # 无麦克风配置头
    tpl += bytes([8, 0x0B, 2, 2, 1, 0, 0, 0])                # IAD
    tpl += ac_block
    assert len(tpl) == 76, f"template is {len(tpl)} bytes, expected 76"

    na_offset = NOAUDIO_CONFIG_ADDRESS - FLASH_BASE
    if any(image[na_offset:na_offset + len(tpl)]):
        raise ValueError("Template config region is not empty")
    write(NOAUDIO_CONFIG_ADDRESS, tpl)
    print(f"config templates {len(tpl)} B at {NOAUDIO_CONFIG_ADDRESS:#x}")

    composite = COMPOSITE_CONFIG.read_bytes()
    cfg_offset = COMPOSITE_CONFIG_ADDRESS - FLASH_BASE
    if any(image[cfg_offset:cfg_offset + len(composite)]):
        raise ValueError("Composite config region is not empty")
    write(COMPOSITE_CONFIG_ADDRESS, composite)
    print(f"composite config {len(composite)} B at {COMPOSITE_CONFIG_ADDRESS:#x}")

    # 实验：把 HID 报告描述符的 usage 从 Gamepad 改成厂商自定义，
    # 让 Windows 不再把它注册成第二个 XInput 设备。
    if os.environ.get("STADIA_HID_VENDOR") == "1":
        hid_off = 0x60103BA0 - FLASH_BASE
        if image[hid_off:hid_off + 4] != bytes([0x05, 0x01, 0x09, 0x05]):
            raise ValueError("unexpected HID report descriptor at 0x60103ba0")
        write(0x60103BA0, bytes([0x05, 0x0C, 0x09, 0x01]))  # 等长：改 Consumer 页
        print("HID usage -> consumer 0x0C")

    # 实验：强制 BLE 配对走 Just Works（NoInputNoOutput + 无 MITM）。
    # smp_build_pairing_cmd 里分别用 ldrb.w 读 io_cap(p_cb+0x18e) 与 auth_req(p_cb+0x192)，
    # 改成常量即可让响应包不再要求 Passkey。
    if os.environ.get("STADIA_BLE_JUSTWORKS") == "1":
        io_cap_addr = 0x600C1C6E          # ldrb.w r2,[r2,#0x18e]
        auth_addr = 0x600C1C8A            # ldrb.w r2,[r2,#0x192]
        cur_io = image[io_cap_addr - FLASH_BASE: io_cap_addr - FLASH_BASE + 4]
        cur_auth = image[auth_addr - FLASH_BASE: auth_addr - FLASH_BASE + 4]
        if cur_io != bytes.fromhex("92f88e21") or cur_auth != bytes.fromhex("92f89221"):
            raise ValueError(f"unexpected SMP code: io={cur_io.hex()} auth={cur_auth.hex()}")
        # 可分别指定：STADIA_BLE_IOCAP=3 STADIA_BLE_AUTH=9
        iocap = int(os.environ.get("STADIA_BLE_IOCAP", "3"), 16)
        auth = int(os.environ.get("STADIA_BLE_AUTH", "9"), 16)
        write(io_cap_addr, bytes([iocap, 0x22, 0x00, 0xBF]))   # movs r2,#iocap; nop
        write(auth_addr, bytes([auth, 0x22, 0x00, 0xBF]))      # movs r2,#auth; nop
        print(f"BLE SMP -> io_cap={iocap:#x} auth_req={auth:#x}")

    # Microsoft OS 1.0 描述符（握手字符串 + 兼容 ID 表 + 空属性表）
    msos = MS_OS.read_bytes()
    msos_offset = MS_OS_ADDRESS - FLASH_BASE
    if any(image[msos_offset:msos_offset + len(msos)]):
        raise ValueError("MS OS descriptor region is not empty")
    write(MS_OS_ADDRESS, msos)
    print(f"MS OS descriptors {len(msos)} B at {MS_OS_ADDRESS:#x}")
    # ble name: leave empty -> firmware erases BleName, template regenerates it
    ble_off = 0x6013EF9E - FLASH_BASE
    image[ble_off:ble_off + 25] = bytes(25)
    print("ble name -> (empty, auto-generated)")


    # 零填充区里的代码段（.extra），和描述符共用这块空隙，不占 payload。
    if extra:
        extra_offset = EXTRA_CODE_ADDRESS - FLASH_BASE
        if any(image[extra_offset:extra_offset + len(extra)]):
            raise ValueError("Extra code region is not empty")
        write(EXTRA_CODE_ADDRESS, extra)
        print(f"extra code {len(extra)} B at {EXTRA_CODE_ADDRESS:#x}")

    if extra2:
        o2 = EXTRA2_CODE_ADDRESS - FLASH_BASE
        if any(image[o2:o2 + len(extra2)]):
            raise ValueError("Extra2 code region is not empty")
        write(EXTRA2_CODE_ADDRESS, extra2)
        print(f"extra2 code {len(extra2)} B at {EXTRA2_CODE_ADDRESS:#x}")

    # Redirect the entry points.
    write_word(0x6004C480, 0x600D0E17, usb_send)
    write_word(0x60058C0C, 0x60058B65, usb_receive)
    write_word(0x600741C8, 0x60060D55, usb_event)
    write_word(0x6004C1D8, 0x60081551, ble_send)
    write_word(0x6008144C, 0x600DF4C1, ble_receive)
    write_word(0x60060F90, thumb_bl(0x60060F90, 0x600550E5),
               thumb_bl(0x60060F90, usb_init))
    write_word(0x60076588, thumb_bl(0x60076588, 0x60076439),
               thumb_bl(0x60076588, poll_period))
    # Tail branch keeps the original return address of the Report Map event.
    write(0x600DF4F0, struct.pack("<I", thumb_bl(0x600DF4F0, ble_report_map) & ~0x40000000))

    # Identity and report references.
    write(0x60081574, bytes.fromhex("112c"))          # 16-byte BLE cache + report ID
    write(0x6012639B, bytes.fromhex("03020101"))      # OUT report 3, IN report 1
    write(0x60126561, bytes.fromhex("025e04130b0905"))  # Xbox PnP ID

    if bytes(image[METADATA_OFFSET:]) != base[METADATA_OFFSET:]:
        raise AssertionError("IVT / CSF / signature region changed")
    return bytes(image)


def main() -> int:
    if len(sys.argv) not in (2, 3):
        print(__doc__)
        return 2
    base = Path(sys.argv[1]).read_bytes()
    output = Path(sys.argv[2]) if len(sys.argv) == 3 else OUTPUT
    payload, series_map, extra, extra2 = compile_payload()
    image = build(base, payload, series_map, extra, extra2)
    output.write_bytes(image)
    print(f"payload {len(payload)} B, report map {len(series_map)} B")
    print(f"wrote   {output} ({len(image)} bytes)")
    print(f"sha256  {hashlib.sha256(image).hexdigest()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
