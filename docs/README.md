# Xbox 模式耳机孔 + 免驱固件

本目录是本 fork 新增的固件变体说明：

- `镜像说明-四变体.md` —— 四个镜像的对照表（死区形状 × 按键映射）、SHA-256、刷写与构建方法
- `AGENT-FLASH.md` —— 逐步刷写手册（SDP → flashloader → 刷入 → 验证 → 回滚）

镜像位于仓库根目录的 `data/`，源码在 `src-dz-circle/`（圆形死区）和 `src-dz-square/`（方形死区）。

## 一句话说明

在 Xbox 模式下保留手柄的 **3.5mm 耳机孔和麦克风**，并让 Windows **免驱自动识别**：
复合 USB 描述符 + Microsoft OS 1.0 描述符 + `VID/PID 045E:02FF`。

## 四个变体

| 镜像 | 死区 | 助理 / 截图 |
|---|---|---|
| `data/bruce_pvt_xbox_audio_circle_stock…bin` | 圆形 | 原厂（蓝牙下截图 → Share） |
| `data/bruce_pvt_xbox_audio_circle_l3r3…bin` | 圆形 | 助理 → L3、截图 → R3 |
| `data/bruce_pvt_xbox_audio_square_stock…bin` | 方形 | 原厂（蓝牙下截图 → Share） |
| `data/bruce_pvt_xbox_audio_square_l3r3…bin` | 方形 | 助理 → L3、截图 → R3 |

详细差异、哈希与刷写命令见 `镜像说明-四变体.md`。

## 声明

镜像由 Google 原厂 PVT 量产固件打补丁生成，**包含 Google 原厂固件片段**，仅供个人研究、刷机与回滚使用，**不得商业分发**。
HAB 签名已失效，只能在已烧掉 `FIELD_RETURN` eFuse 的手柄上启动。
