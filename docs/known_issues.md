# 已知问题记录

记录日期：2026-12-30

## 蓝牙实时收听 / HFP SCO 断连

- **现象**：开启实时收听或触发 HFP CVSD 8 kHz（H4 type `0x03`，每包 4 字节包头 + 120 字节载荷 = 124 字节）后，音频链路停滞并断连；经典 A2DP 播放（ACL type `0x02`）正常（实测超过 2.2 MB 传输无停滞）。
- **已验证数据（v4 / v6 实机采集）**：
  - `bluetoothd` 日志：`Sco data source selected for HCI`、`RegisterScoChannel codecID: CSVD`、`Creating HF SendThread: HCI 120 length, OTA interval 0 us, 0 bytes, and bt clk 0x0 numScoBuffers 4`。
  - v6 实测在发出 5 包（`sco tx=620`，`rx=0`）时触发 GENI UART TX FIFO 停滞：`G_STATUS (0x40) = 0x00041041`、`G_TX_FIFO_STATUS (0x800) = 0x2000000d`（TX FIFO 留存 13 个 word）、`G_DMA_STATUS (0xe40) = 0x00000333`、`G_TX_CFG (0x25c) = 0x0`（CTS 流控开启）。v4 故障记录同样停在 `0x2000000d`。
  - 实时收听期间收到约 270–288 Hz `WAKE_IND (0xfd)`。
- **已保留修复**：
  - `drivers/QcaBluetooth/src/qbt_core.c`：连续重复 `WAKE_ACK (0xfc)` 合并，`malformed` 由 4127 降至 0；`WAKE_ACK` 队首在 `QBT_AWAKE` 且存在待发 HCI/SCO 时交替让出发送槽位。
  - `drivers/QcaBluetooth/src/qbt_geni.c`：`qbt_geni_drained()` 对 `G_TX_FIFO_STATUS` 按 `0x0fffffffu` 掩码读取 `TX_FIFO_WC`。
  - `package/MarbleBluetooth.cpp`：`stopEngine()` 屏蔽 CTS 并强制排空孤立 TX FIFO，消除断连后永久 `-ETIMEDOUT`（`60`）锁死；保留 `txStallSinceNs` / `txStallDeadlineNs` 定时复位保护。
- **待排查根因**：
  - WCN6855（`BTFW.HSP.2.1.0-00570-PATCHZ-1` / `hpnv21.bin`）在接收 124 字节 H4 SCO TX 包后未回传 SCO RX（`rx=0`）并触发 CTS 反压停滞。后续需核查 `hpnv21` NVM 的 SCO 传输路由（HCI 对比 PCM/SLIMbus）以及 `0x1005`（Read Buffer Size）、`0x0c2f`（Write Synchronous Flow Control Enable）、`0x0428`/`0x043d`（Setup Synchronous Connection）与 `0x13`（Number of Completed Packets）对 SCO 句柄的响应。

## 其他已记录项

- `backboardd` 触控刷新期间 `IOMFB: SwapSetGainMap: map is NULL` 仍按约 15.5 次/秒输出（`sel69` 已移至 `IOUserClient2022` slot `186`，`accessibility matrix` 报错已清零）。
- Wi-Fi 设置扫描缓存改动已完整回退（`package/MarbleWifiNet.cpp` 与 `HEAD` 一致），扫描列表正常更新。
- 功耗相关的 `package/MarbleModem.cpp` 与 `package/MarbleSsc.c` 改动保留于工作区，尚未提交。
