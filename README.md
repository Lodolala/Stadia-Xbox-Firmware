# Stadia 手柄 → Xbox 模式固件（带耳机孔 · 免驱 · 改名）

> 本仓库是 [TommyLiu06/Stadia-Xbox-Firmware](https://github.com/TommyLiu06/Stadia-Xbox-Firmware) 的 **fork**。
> 上游提供了「把 Stadia 手柄刷成 Xbox 手柄」的完整方案（含签名绕过与刷写工具）；本 fork 在它基础上修掉 Xbox 模式下丢失的功能，并整理成可直接刷写的成品固件。

## 一句话

刷上这个固件后，手柄表现为 **Xbox 360 手柄 + USB 声卡**，**插上就能用，不用装任何驱动**；蓝牙名显示为 **`Xbox Wireless Controller`**。

## 平台支持

| 连接方式 | Windows | Linux | Android | 鸿蒙 | iOS |
|---|---|---|---|---|---|
| **USB 有线** | ✅ 免驱 | ✅ 免驱 | ✅ 免驱 | ✅ 免驱 | ❌（Xbox 360 协议，iOS 不支持） |
| **蓝牙** | ✅ | ✅ | ✅（偶有不稳定，见下） | ✅ | ✅ |

- **有线**：Xbox 360 协议（XUSB），系统自带驱动直接识别；耳机孔与麦克风也只在有线模式可用
- **蓝牙**：Xbox 无线手柄身份（`045E:0B13`），各平台都能配对，按键 / 摇杆 / 扳机 / 震动正常；蓝牙没有音频通道
- **Android 蓝牙可能不稳定**：表现为配对后偶发断连、或重连时一直停在「正在连接」。这是手柄 BLE 协议栈在 Android 上的固有问题（官方 Stadia 固件同样存在），与刷写无关。
  处理办法：手机蓝牙里**删除该设备的配对**，手柄断电重启（拔线 → 长按 Stadia 5 秒），再重新配对即可。Windows / iOS / 鸿蒙未发现此现象。

---

## 本 fork 改了什么

### 1. 恢复 3.5mm 耳机孔和麦克风

上游的 Xbox 固件把整个 USB 配置替换成一个 49 字节的纯 XInput 描述符，原厂的 UAC 音频接口随之消失，耳机孔和麦克风在 Xbox 模式下完全不能用。

本 fork 换成 **复合 USB 配置**（256 字节）：

```
接口 0   Xbox 360 厂商接口（0xFF/0x5D/0x01）+ 中断端点 0x83/0x03
接口 2   Audio Control        （原厂编号，保持 2）
接口 3   Audio Streaming 播放  （原厂编号，保持 3）
接口 4   Audio Streaming 录音  （原厂编号，保持 4）
IAD      音频功能：从接口 2 起，共 3 个
```

> 接口编号**必须保持原厂的 2/3/4**：固件里的音频任务按编号找接口，改成 1/2/3 会让 Windows 认出设备但驱动启动失败（设备代码 10）。

### 2. 免驱：Microsoft OS 1.0 描述符

`xusb22.inf` 只认裸硬件 ID `USB\VID_045E&PID_028E`，而复合设备的手柄接口是 `...&MI_00`，本来匹配不上，只能手动“从磁盘安装”驱动。

本 fork 让固件声明 **MS OS 1.0 描述符**：

| 请求 | 返回 |
|---|---|
| `GET_DESCRIPTOR(STRING, 0xEE)` | `"MSFT100"` + 厂商码 `2` |
| 厂商请求 `wIndex = 0x0004` | 兼容 ID 表：接口 0 = **`XUSB10`** |

Windows 因此自动给手柄接口加上 `USB\MS_COMP_XUSB10`，系统自带的 `xusb22.inf` 正好匹配这一条 —— **自动绑定，零手动操作**。

### 3. 手柄名字可改（默认 `Xbox Wireless Controller`）

上游固件刷完后，设备名仍然是 `Stadia Controller rev. A`。本 fork 把镜像里的两个名称字段改掉（等长替换，不占 payload）：

| 位置 | 镜像内偏移 | 默认值 | 效果 |
|---|---|---|---|
| USB 产品字符串 | `0x601234D0`（镜像内 `0x0E34D0`） | `Xbox Wireless Controller` | 设备管理器里手柄与音频设备都显示该名字 |
| 蓝牙设备名（`BleName` 设置） | `0x6013EF9E` | `Xbox Wireless Controller` | 配对后显示该名字；广播包受 BLE 31 字节限制，搜索列表显示为截断形式（如 `Xbox Wireless C`） |

两个字段都可以改，规则与手动改法见 [5.5 设备名称可改](#55-设备名称可改不用工具也能改)；图形工具（Stadia-Flasher v2.0.7+）可直接在界面选择 `Stadia-编号` / `Xbox-编号` / 固定名。

> 蓝牙名写入设置存储的 `BleName` 键：固件会**逐字节比较**当前存的值与镜像里的值，不同才写入，相同则跳过，不会反复写 flash。

### 4. 摇杆死区修复（两种包络可选）

原厂手柄在 15 counts（约 12%）死区内**完全没有输出**，刚出死区又有跳变。本 fork 把死区改成径向处理，并提供两种包络：

| 形状 | 行为 | 适合 |
|---|---|---|
| **圆形**（`src-dz-circle`） | 斜推角落只到满量程 0.709 倍，和原厂 Xbox 手柄一致 | 通用 |
| **方形**（`src-dz-square`） | 保留原厂方形包络，斜推更容易打满 | 习惯旧手感 |

### 5. 助理 / 截图键可选映射

Xbox 360 报文里没有这两个键的位置，默认无输出。可选编译开关把它们映射成摇杆按下：

| 版本 | 助理 | 截图 |
|---|---|---|
| `stock` | 无输出 | 有线无输出；蓝牙下 → **Share**（Xbox 原生分享键） |
| `l3r3` | → **L3** | → **R3**（蓝牙下不再额外发 Share） |

### 5.5 设备名称可改（不用工具也能改）

镜像里有两个固定长度的名称字段，各 **25 字节**（ASCII + `\0` 填充），直接改字节即可：

| 字段 | 偏移 | 默认值 |
|---|---|---|
| 蓝牙名（`BleName` 设置值） | `0x6013EF9E` | `Xbox Wireless Controller` |
| USB 产品名 | `0x601234D0` | `Xbox Wireless Controller` |

示例：把蓝牙名改成 `Stadia-SYDK`、USB 名改成 `Stadia Controller rev. A`

```python
from pathlib import Path
img = bytearray(Path("bruce_pvt_xbox_audio_square_l3r3.bin").read_bytes())
BASE = 0x60040000
for addr, text in ((0x6013EF9E, "Stadia-SYDK"), (0x601234D0, "Stadia Controller rev. A")):
    raw = text.encode()[:24]
    img[addr - BASE: addr - BASE + 25] = raw + b"\0" * (25 - len(raw))
Path("patched.bin").write_bytes(img)
```

- 名称按 ASCII 写入，超过 24 字节会截断，不足 25 字节用 `\0` 补齐。
- **v1.0.2 起**固件会逐字节比较完整的 25 字节再决定是否写入设置，所以只改尾部（如 `Stadia-S000 → S001`）也会正常生效。
- 蓝牙名受 BLE 广播包长度限制，系统搜索列表里可能显示为截断形式（如 `XBOX WIRELESS C`），配对后即为完整名称。
- 图形工具（Stadia-Flasher v2.0.7+）可以直接在界面上选，不必手动改字节。

### 6. 其余沿用上游

- 有线走 XUSB（`045E:02F0`），蓝牙走 Xbox Series HID（`045E:0B13`）
- 蓝牙震动修复（`0xCB28C` 由 `0x0A` 改为 `0x0E`）
- 回报率 250 / 500 / 1000 Hz，`Stadia + 方向键上/下` 切换，换档有震动提示，关机后保留

---

## 四个成品镜像

均在 `data/` 下，1,050,984 字节：

| 镜像 | 死区 | 助理 / 截图 | payload | SHA-256 |
|---|---|---|---|---|
| `bruce_pvt_xbox_audio_circle_stock…bin` | 圆形 | 原厂（蓝牙下截图→Share） | 2083 | `af62fdf2ef6f4b85…` |
| `bruce_pvt_xbox_audio_circle_l3r3…bin` | 圆形 | 助理→L3、截图→R3 | 2107 | `5443c61ef3f585bc…` |
| `bruce_pvt_xbox_audio_square_stock…bin` | 方形 | 原厂（蓝牙下截图→Share） | 2099 | `8780aade209f5583…` |
| `bruce_pvt_xbox_audio_square_l3r3…bin` | 方形 | 助理→L3、截图→R3 | 2083 | `3c4bf8466ae991b6…` |

完整哈希与逐项说明见 [docs/镜像说明-四变体.md](docs/镜像说明-四变体.md)。

---

## 刷写

完整步骤见 [docs/AGENT-FLASH.md](docs/AGENT-FLASH.md)（含状态判定、失败处理、回滚）。

**前提**：PVT 量产机，序列号非 `91`–`94` 开头，且已烧掉 `FIELD_RETURN` eFuse（见下文“原理”）。

```powershell
cd StadiaController-main\stadiatool
..\..\.venv\Scripts\python.exe stadiatool.py flashloader
..\..\.venv\Scripts\python.exe stadiatool.py flash_firmware "data\bruce_pvt_xbox_audio_circle_stock.EXPERIMENTAL-INVALID-SIGNATURE.bin"
```

进 SDP：拔线 → 长按 Stadia 5 秒 → 按住菜单键插线 → 松开 → 同时按 **菜单 + 助理 + Y + A**（应先烧熔丝，见下）。

刷完后设备 ID 为 `045E:02F0`，设备管理器应出现：

```
USB Composite Device
 ├─ Xbox 360 手柄（xusb22）        OK
 ├─ 音频（usbaudio）               OK → 耳机 / 麦克风 (Xbox Wireless Controller)
 └─ HID 子节点 ×2                  OK
```

## 回滚

| 目标 | 镜像 |
|---|---|
| 完全回原厂 Stadia | `StadiaController-main/stadiatool/data/bruce_pvt_a_prod_signed.bin` |
| 只修蓝牙震动、其余原厂 | `…/bruce_pvt_stadia_vibration_fix.EXPERIMENTAL-INVALID-SIGNATURE.bin` |
| 原版 Xbox（无耳机孔） | `…/bruce_pvt_xbox.EXPERIMENTAL-INVALID-SIGNATURE.bin` |

## 构建

```powershell
cd src-dz-circle     # 或 src-dz-square
$env:STADIA_SET_BLE_NAME='1'      # 写入蓝牙名
$env:STADIA_CUSTOM_PAD_MAP='0'    # 0=原厂按键, 1=助理→L3/截图→R3
..\..\.venv\Scripts\python.exe make_composite_config.py
..\..\.venv\Scripts\python.exe make_ms_os.py
..\..\.venv\Scripts\python.exe build.py ..\StadiaController-main\stadiatool\data\bruce_pvt_a_prod_signed.bin out.bin
```

`src-dz-square` 在 `STADIA_CUSTOM_PAD_MAP=1` 时需再加 `STADIA_RELOCATE_RECEIVE=1`（payload 超限，把 `usb_receive` 挪到镜像里的零填充区）。

## 已知限制

- **蓝牙没有耳机音频**：BLE 4.2 无 A2DP / LE Audio，原厂也不支持，耳机只在 USB 有线模式生效
- **蓝牙广播名被截断**：`Xbox Wireless Controller` 24 字符，广播包只能放 15 字符，显示为 `Xbox Wireless C`；配对后从 GATT 读到的是完整名
- **设备 ID 变了**：`045E:028E` → `045E:02F0`。XInput 与 Steam 不受影响，极少数按 VID/PID 硬编码识别手柄的软件可能不认
- **只识别一个手柄**：`02FF` 会命中 Windows `xinputhid.inf` 里写死的 `HID\VID_045E&PID_02FF&IG_00`，导致同一只手柄被注册成两个 XInput 设备（且随拔插次序时好时坏）；`02F0` 不与任何 INF 匹配，因此始终只有一个
- payload 上限 2112 字节，后续加功能需要把代码挪到镜像的零填充区

---

## 原理（上游内容，摘要）

### 为什么要烧熔丝

i.MX RT1060 的 HAB 只接受 RSA-4096 签名镜像。SDP 串行下载模式在 HAB 关闭时仍可用，其 USB HID 回调存在缓冲溢出（[tchebb/nxp-sdp-overrun](https://github.com/tchebb/nxp-sdp-overrun)），借此可在 BootROM 退出前执行未签名代码，永久模式直接烧 `FIELD_RETURN` eFuse，芯片进入 field return 状态，可启动任意未签名镜像。

**这一步不可逆。** 烧掉后原厂镜像照常启动，随时可刷回官方固件。

### 怎么换协议层

不重写整机固件：采样、摇杆校准、马达驱动全部保留，只换对外协议层。

- **USB**：公布 Xbox 360 标识，仍用原端点 `0x83` / `0x03`，把 11 字节 HID 报告编码为 20 字节 XUSB 报告；震动命令回译为报告 ID 5
- **蓝牙**：换 Xbox Series 的 283 字节 Report Map 与 PnP ID，输入 16 字节、输出 8 字节，同样回译给原厂马达函数
- **1000Hz**：把输入端点 `bInterval` 调小，同时把输入采样周期改为 2 ms 或 1 ms，两者对齐

---

## 声明

本仓库的固件镜像由 **Google 原厂 PVT 量产固件**打补丁生成，**包含 Google 原厂固件片段**：

- 版权归 Google 所有
- **仅供个人研究、刷机与回滚使用，不得商业分发**
- HAB 签名已失效，只能在已烧掉 `FIELD_RETURN` eFuse 的手柄上启动

上游方案与刷写工具版权归 [TommyLiu06](https://github.com/TommyLiu06/Stadia-Xbox-Firmware) 所有；本 fork 新增部分（音频、免驱、改名、死区变体）见 `src-dz-circle/` 与 `src-dz-square/`。
