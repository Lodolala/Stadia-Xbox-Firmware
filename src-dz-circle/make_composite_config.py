"""生成「Xbox 360 + 原厂 UAC 音频」复合配置描述符。

输入：官方镜像里的原厂配置（287 字节，含 AC + 两个音频流）
输出：composite_config.bin（拼好的复合描述符）+ 控制台布局报告

用法：python make_composite_config.py
"""
from pathlib import Path

HERE = Path(__file__).resolve().parent
IMAGE = HERE.parent / "StadiaController-main" / "stadiatool" / "data" / "bruce_pvt_a_prod_signed.bin"

# 原厂 287 字节配置在镜像里的位置（含 5 个接口：厂商 / HID / AC / AS / AS）
STOCK_CONFIG_OFFSET = 0x0DE59E
STOCK_CONFIG_LEN = 287

# True：音频接口保持原厂编号 2/3/4（接口 1 空缺），猜固件按编号找接口
# False：重编号成 1/2/3，符合 USB 规范
KEEP_STOCK_NUMBERS = True

# 现在 Xbox 固件里的接口 0 块（接口描述符 + HID 描述符 + 两个中断端点）
import os

XUSB_BLOCK = bytes([
    9, 4, 0, 0, 2, 0xFF, 0x5D, 1, 0,
    17, 0x21, 0, 1, 1, 0x25, 0x83, 20, 0, 0, 0, 0, 0x13, 0x03, 8, 0, 0,
    7, 5, 0x83, 3, 32, 0, 6,
    7, 5, 0x03, 3, 32, 0, 6,
])
assert len(XUSB_BLOCK) == 40

# 去掉 Xbox 接口里的 HID 描述符（17 字节）：
# 这样 Windows 不会再为同一只手柄额外创建一个 HID 手柄节点，
# 一些工具就不会报「检测到多个手柄」。XInput 走 xusb22，不依赖它。
if os.environ.get("STADIA_HID_TYPE_VENDOR") == "1":
    # 保留 HID 描述符的 17 字节（布局/偏移不变），只把类型 0x21 改成 0x22，
    # 让 Windows 不再把它当 HID 设备，从而不生成 IG_xx 集合、不注册第二个 XInput。
    XUSB_BLOCK = XUSB_BLOCK[:10] + bytes([0x22]) + XUSB_BLOCK[11:]
    assert len(XUSB_BLOCK) == 40

if os.environ.get("STADIA_NO_HID_DESC") == "1":
    XUSB_BLOCK = XUSB_BLOCK[:9] + XUSB_BLOCK[9 + 17:]
    assert len(XUSB_BLOCK) == 23


def walk(data: bytes, start: int, total: int):
    """按 bLength 遍历描述符，返回 [(offset, length, type, raw)]"""
    out, p, end = [], start, start + total
    while p < end:
        bl = data[p]
        if bl < 2 or p + bl > end:
            raise ValueError(f"descriptor overrun at {p:#x}")
        out.append((p, bl, data[p + 1], bytes(data[p:p + bl])))
        p += bl
    if p != end:
        raise ValueError(f"length mismatch: walked to {p:#x}, expected {end:#x}")
    return out


def main() -> int:
    image = IMAGE.read_bytes()
    stock = image[STOCK_CONFIG_OFFSET:STOCK_CONFIG_OFFSET + STOCK_CONFIG_LEN]
    items = walk(stock, 0, STOCK_CONFIG_LEN)

    print("原厂配置：")
    for off, bl, typ, raw in items:
        tag = ""
        if typ == 4:
            tag = f"if={raw[2]} alt={raw[3]} class={raw[5]:#04x}/{raw[6]:#04x}/{raw[7]:#04x}"
        elif typ == 5:
            tag = f"ep={raw[2]:#04x} attr={raw[3]:#04x}"
        elif typ == 0x0B:
            tag = f"IAD first={raw[2]} count={raw[3]} class={raw[5]:#04x}"
        elif typ == 0x24:
            tag = f"CS subtype={raw[2]:#04x}"
        print(f"  0x{off:04x} len={bl:2d} type={typ:#04x} {tag}")

    # 取音频部分：从 AC 接口（if=2）到配置结尾
    audio = bytearray()
    audio_start = None
    for off, bl, typ, raw in items:
        if typ == 4 and raw[2] == 2 and audio_start is None:
            audio_start = off
        if audio_start is not None:
            audio.extend(raw)
    print(f"\n音频部分 {len(audio)} 字节（if 2/3/4）")

    # 重新编号 2→1、3→2、4→3，并修正 AC 头部里的接口列表
    # KEEP_STOCK_NUMBERS=True 时保持原厂编号（2/3/4），只把接口 0 换成 Xbox 接口，
    # 让固件里的音频任务还能按编号找到自己的接口。
    p = 0
    ac_iface = False
    if not KEEP_STOCK_NUMBERS:
        while p < len(audio):
            bl, typ = audio[p], audio[p + 1]
            if typ == 4:                       # 接口描述符
                audio[p + 2] -= 1
                ac_iface = audio[p + 5] == 0x01 and audio[p + 6] == 0x01
            elif typ == 0x24 and audio[p + 2] == 0x01 and ac_iface and bl >= 8:
                # AC 头部：len type subtype bcdADC(2) wTotalLength(2) bInCollection baInterfaceNr[]
                n = audio[p + 7]
                if 1 <= n <= 3:
                    for k in range(n):
                        audio[p + 8 + k] -= 1
            p += bl

    if KEEP_STOCK_NUMBERS:
        # 不再放占位接口：接口编号 0/2/3/4，bNumInterfaces 取实际接口数（4）。
        # Windows 的 usbccgp 按描述符遍历接口，不要求编号连续。
        iad = bytes([8, 0x0B, 2, 3, 1, 0, 0, 0])   # 音频功能：从接口 2 起，共 3 个
        body = XUSB_BLOCK + iad + bytes(audio)
        n_ifaces = 4                                # 实际接口数：0、2、3、4
    else:
        iad = bytes([8, 0x0B, 1, 3, 1, 0, 0, 0])
        body = XUSB_BLOCK + iad + bytes(audio)
        n_ifaces = 4
    total = 9 + len(body)

    header = bytes([9, 2, total & 0xFF, total >> 8, n_ifaces, 1, 0, 0x80, 250])
    config = header + body
    assert len(config) == total
    assert total <= 287, "必须能塞进原厂的 287 字节区域"

    print(f"\n复合配置：{total} 字节，{header[4]} 个接口")
    p = 0
    while p < len(config):
        bl, typ = config[p], config[p + 1]
        tag = ""
        if typ == 4:
            tag = f"if={config[p+2]} alt={config[p+3]} ep={config[p+4]} class={config[p+5]:#04x}/{config[p+6]:#04x}/{config[p+7]:#04x}"
        elif typ == 5:
            tag = f"ep={config[p+2]:#04x} attr={config[p+3]:#04x}"
        elif typ == 0x0B:
            tag = f"IAD first={config[p+2]} count={config[p+3]} class={config[p+5]:#04x}"
        elif typ == 0x24:
            tag = f"CS subtype={config[p+2]:#04x}"
        print(f"  0x{p:04x} len={bl:2d} type={typ:#04x} {tag}")
        p += bl

    out = HERE / "composite_config.bin"
    out.write_bytes(config)
    print(f"\n已写入 {out} ({len(config)} 字节)")

    # 无音频版本：只有 Xbox 接口（0），用于"没插耳机"时不让 Windows 看到音频设备
    noaudio_body = XUSB_BLOCK
    noaudio_total = 9 + len(noaudio_body)
    noaudio = bytes([9, 2, noaudio_total & 0xFF, noaudio_total >> 8, 1, 1, 0, 0x80, 250]) + noaudio_body
    assert len(noaudio) == noaudio_total
    out2 = HERE / "composite_config_noaudio.bin"
    out2.write_bytes(noaudio)
    print(f"已写入 {out2} ({len(noaudio)} 字节，无音频)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
