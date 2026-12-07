# AGENT-FLASH.md —— 给 AI / 手动刷写用的执行手册

> 目标：把 `StadiaController-main/stadiatool/data/bruce_pvt_xbox_audio.EXPERIMENTAL-INVALID-SIGNATURE.bin`
> 刷进 Stadia 手柄的 App A，得到「Xbox 360 手柄 + 耳机 + 麦克风，免驱」。
>
> 硬性前提：手柄必须**已经烧过 `FIELD_RETURN` eFuse**（否则镜像的 HAB 签名失效，刷了也启动不了）。

镜像校验：

```
文件   bruce_pvt_xbox_audio.EXPERIMENTAL-INVALID-SIGNATURE.bin
大小   1,050,984 字节
SHA-256 ae603a42f3300d178ee23228e150020e79964d9f85edee44e99a962798a2deba
```

---

## 0. 环境检查

```powershell
cd <仓库根目录>
.\.venv\Scripts\python.exe -c "import usb, libusb_package, hid; print('deps ok')"
```

失败就先建环境：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item -Force ".venv\Lib\site-packages\libusb_package\libusb-1.0.dll" ".venv\Scripts\"
```

其它前置：

- `1FC9:0135`（SDP 模式设备）必须已绑 **WinUSB**（Zadig 只给这一项装，别选到正常手柄）
- 关闭 Windows Defender 实时保护 / 第三方杀软
- 手柄序列号前两位不是 `91`–`94`
- 用能传数据的 USB-C 线，直插电脑本体

---

## 1. 判断当前状态

```powershell
.\.venv\Scripts\python.exe sdp_watch.py --once
```

| 状态 | 含义 | 动作 |
|---|---|---|
| `18D1:9400` | 正常手柄模式 | 走第 2 步进 SDP |
| `1FC9:0135` SP Blank | 熔丝未烧 | **停止**：先烧熔丝 |
| `1FC9:0135` FR Blank | 已烧熔丝，可直接刷 | 走第 3 步 |
| `15A2:0073` | flashloader 已在跑 | 直接跳第 4 步 |
| `045E:02FF` | 已经是本固件 | 无需重刷 |
| `045E:028E` | 旧版 Xbox 固件 | 走第 2 步 |

---

## 2. 进入 SDP

1. 拔线
2. 长按 **Stadia 键** 约 5 秒 → 灯全灭（手柄自带电池，拔线≠断电）
3. **按住菜单键（···）** 插线
4. 松开菜单键，同时按 **菜单 + 助理 + Y + A**
5. 保持插线

等待脚本确认（会弹两张按键示意图）：

```powershell
.\.venv\Scripts\python.exe sdp_watch.py --wait --timeout 180
```

看到 `[OK] 已进入 SDP` 再继续；超时就拔线重来。

---

## 3. 载入 flashloader

```powershell
cd StadiaController-main\stadiatool
..\..\.venv\Scripts\python.exe stadiatool.py flashloader
```

预期（`0x88888888` 是**已知假失败**，不是错）：

```
Found: 1fc9:0135 (... FR Blank RT Family )
flashloader image is 100672 bytes
SDP load result: 0x88888888
```

判据是设备变成 `15A2:0073`：

```powershell
cd <仓库根目录>
.\.venv\Scripts\python.exe sdp_watch.py --once
```

---

## 4. 扫描布局（必做）

```powershell
cd StadiaController-main\stadiatool
..\..\.venv\Scripts\python.exe map_flash.py
```

确认 `0x840000`（App B）**不是** `ffffffff ffffffff`——它是原厂固件，回滚靠它。
空的话立刻停止。

---

## 5. 刷入

```powershell
cd StadiaController-main\stadiatool
..\..\.venv\Scripts\python.exe stadiatool.py flash_firmware "data\bruce_pvt_xbox_audio.EXPERIMENTAL-INVALID-SIGNATURE.bin"
```

预期：

```
Found: 15a2:0073 (...)
MCU: 6c0000 (106XA0)
Flash: 17c8 (Giga-16m)
Flashing to Application A at 0x60040000...
Resetting device
Done!
```

**刷写过程中不要拔线、不要断电。**

刷完设备会短暂消失，**短按一下 Stadia 键开机**即可回来。

---

## 6. 验证

```powershell
cd <仓库根目录>
.\.venv\Scripts\python.exe sdp_watch.py --once          # 期望 045E:02FF
.\.venv\Scripts\python.exe xinput_check.py              # 期望槽位 0 已连接
```

设备管理器期望（**不需要装任何驱动**）：

```
USB Composite Device (usbccgp)
 ├─ MI_00  XnaComposite / xusb22     OK  → 支持 Windows 的 XBOX 360 手柄
 ├─ MI_02  MEDIA / usbaudio          OK  → 耳机 + 麦克风
 └─ HID 子节点 ×2                    OK
```

声音设置里应出现「耳机 (Stadia Controller rev. A)」「麦克风 (Stadia Controller rev. A)」。

---

## 7. 失败处理

| 现象 | 处理 |
|---|---|
| 刷完完全不枚举 | 拔线 → 长按关机 → 插线 → 短按开机；仍不行则刷回 `data/bruce_pvt_xbox.EXPERIMENTAL-INVALID-SIGNATURE.bin` |
| `045E:02FF` 出现但 `MI_00` 有黄叹号 | 拔插一次；检查兼容 ID 是否含 `USB\MS_COMP_XUSB10`（没有则重刷） |
| 手柄能用但没耳机 | 拔插一次；在声音设置里手动切到该输出设备 |
| 需要完全回原厂 | 刷 `data/bruce_pvt_a_prod_signed.bin` |

---

## 8. 声明

本镜像由 Google 原厂 PVT 量产固件打补丁生成，**包含 Google 原厂固件片段**：

- 版权归 Google 所有
- **仅供个人研究、刷机与回滚使用，不得商业分发**
- HAB 签名已失效，只能在已烧掉 `FIELD_RETURN` eFuse 的手柄上启动
