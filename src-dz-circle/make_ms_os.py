"""生成 Microsoft OS 1.0 描述符（放在固件镜像的零填充区）。

产物 ms_os.bin = 18 字节握手字符串 + 40 字节兼容 ID 表 + 10 字节空属性表

  0x6013ef4a  18 B  GET_DESCRIPTOR(STRING, 0xEE)  -> "MSFT100" + 厂商码 2
  0x6013ef5c  40 B  兼容 ID 表：接口 0 = XUSB10  -> Windows 生成 USB\\MS_COMP_XUSB10
  0x6013ef84  10 B  空属性表（Windows 会来问，回空的即可）
"""
from pathlib import Path

HERE = Path(__file__).resolve().parent

VENDOR_CODE = 0x02   # 同时是 GET_MS_DESCRIPTOR 的 bRequest（固件里按这个拦）

# 1) "MSFT100" 字符串描述符
name = "MSFT100".encode("utf-16-le")
string_desc = bytes([2 + len(name) + 2, 0x03]) + name + bytes([VENDOR_CODE, 0x00])
assert len(string_desc) == 18

# 2) Extended Compat ID 描述符：接口 0 的兼容 ID 为 "XUSB10"
compat = (
    bytes([40, 0, 0, 0])          # dwLength
    + bytes([0x00, 0x01])         # bcdVersion 1.00
    + bytes([0x04, 0x00])         # wIndex = 4（兼容 ID 表）
    + bytes([0x01])               # bCount = 1
    + bytes(7)                    # reserved
    + bytes([0x00])               # bFirstInterfaceNumber = 接口 0
    + bytes([0x01])               # reserved1
    + b"XUSB10\x00\x00"           # compatibleID（8 字节）
    + bytes(8)                    # subCompatibleID
    + bytes(6)                    # reserved2
)
assert len(compat) == 40

# 3) 空属性表
props = bytes([10, 0, 0, 0]) + bytes([0x00, 0x01]) + bytes([0x05, 0x00]) + bytes([0x00, 0x00])
assert len(props) == 10

blob = string_desc + compat   # props 没有用到，不写入

# 4) 设备描述符（VID 045E / PID 02FF：避开 xusb22 的父设备匹配，改由 MS OS 兼容 ID 绑定）
device_desc = bytes([
    18, 1, 0x00, 0x02, 0x00, 0x00, 0x00, 64,
    0x5e, 0x04, 0xff, 0x02, 0x14, 0x01, 1, 2, 3, 1,
])
assert len(device_desc) == 18

blob += device_desc

# 5) 蓝牙设备名的设置键与值（由固件在启动时写进设置存储）
ble_key = b"BleName\x00"
ble_value = b"Xbox Wireless Controller\x00"
assert len(ble_key) == 8 and len(ble_value) == 25
blob += ble_key + ble_value

(HERE / "ms_os.bin").write_bytes(blob)

print(f"string {len(string_desc)} B @0x6013ef4a")
print(f"compat {len(compat)} B @0x6013ef5c")
print(f"device {len(device_desc)} B @0x6013ef84")
print(f"blekey {len(ble_key)} B @0x6013ef96")
print(f"blename {len(ble_value)} B @0x6013ef9e")
print(f"total  {len(blob)} B")
