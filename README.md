# UniXNU-marble

Redmi Note 12 Turbo / POCO F5 · SM7475 · Adreno 725

本仓构建 iOS 27.3.1（24C101）的 Fastboot 启动镜像。内核采用 24B119 的 ABI 和 16 KiB 页面。镜像用于配套的 UFS 系统卷和 Data 卷。板级上游为 [UniXNU-fuxi](https://github.com/UniXNU/UniXNU-fuxi)。

## 构建

使用 Apple Silicon Mac 和 Xcode 27.2。按 [构建指南](docs/build.md) 准备工具链与[本机输入](proprietary-files.txt)。在设备仓根目录执行下列命令。

```sh
git clone --depth 1 --branch os27 --recurse-submodules https://github.com/UniXNU/UniXNU-marble.git
cd UniXNU-marble
export MARBLE_INPUTS=/absolute/path/to/inputs
./marble doctor
./marble build
```

独立检出的输出目录为 `out/development/`，其中 `marble.img` 是启动镜像，`kernel.macho` 用于符号解析，`image.json` 记录设备打包信息，`build.json` 记录源码和依赖版本。运行 `./marble verify` 复核产物。CI 入口是 [scripts/package.sh](scripts/package.sh)。

| 目录 | 内容 |
| --- | --- |
| [drivers](drivers) | NativeMetal、基带子模块与板级适配驱动 |
| [kits/UniXNU](kits/UniXNU) | 设备构建使用的 UniXNU 工具 |
| [package](package)、[hal](hal) | 板级内核代码与运行服务 |
| [dts](dts)、[socs](socs)、[profiles](profiles) | 设备树、SoC、系统卷与 ABI |
| [firmware](firmware) | 引导打包、板级覆盖文件与固件来源 |
| [patches](patches) | 按组件和目标版本组织的补丁 |

## 蜂窝数据与信号诊断

[IPA、数据聚合、带宽投票和收发队列对照](docs/ipa-wan.md)列出了原厂设备树、Android 参考驱动和 fuxi 的差异。

SM7475 使用 IPA 5.1。原厂设备树的 GSI 中断为 SPI 432，GIC ID 为 464。收发事件环 2、3 共用该中断。启动初期的内核日志 `MarbleWAN` 记录中断、空中断、收发完成、无效帧和错误计数。中断挂接失败或反复空触发时，驱动改用轮询。

设备上运行 `/usr/libexec/marble-cellular --radio` 可查看 CoreTelephony 当前制式。关闭 Wi-Fi 后可手动运行同一程序的 `--download-test-cn` 或 `--download-test`，分别向阿里云 Ubuntu 镜像请求 6 MB 范围或向 Cloudflare 请求 6 MB 测试数据。测试会使用蜂窝流量，耗时包含建连。用 `/usr/sbin/netstat -ibn` 核对 `pdp_ip0` 和 `en0` 字节增量。后台服务不会自动测速。

排查零格时，对照 CommCenter 的 `reg.qmi`、`sig` 和 `reg.mdl`。只有当前卡的 IMS 语音可用且对应制式支持 VoPS，才在交给 CommCenter 的副本中适配语音域。切换制式后从当前 PLMN 重新查询运营商名。主机运行 `python3 -m unittest discover -s scripts -p 'test_marble_nas.py'` 和 `python3 -m unittest discover -s scripts -p 'test_marble_wan.py'` 可验证这些路径。

## 通过局域网连接 SSH

构建时，`inputs/ssh` 下的 `id_ed25519.pub`、`dropbear.tar.bz2` 和 `dash.tar.gz` 用于安装 SSH 服务。未提供公钥时跳过安装。私钥留在主机上。

主机和设备在同一局域网时，在设备仓根目录执行以下命令。将 `<设备 IP>` 换成设备当前的 Wi-Fi 地址。首次连接时核对主机密钥。

```sh
ssh -i "${MARBLE_INPUTS:-out/inputs}/ssh/id_ed25519" -p 2222 root@"<设备 IP>"
```

SSH 直连无需 USB 转发。查看系统日志可用 `./marble debug`。开发工具在请求进入引导加载器前会检查 RootStage2 握手。

## 熄屏传感器与功耗

熄屏后保留接近传感器，停用陀螺仪和环境光。SLPI 接受 `pickup` 订阅后才停用加速度计。若传感器缺失或订阅失败，继续用 250 ms 批量加速度数据判断抬起。亮屏后恢复旋转与光感。构建后可在设备仓运行 `python3 scripts/tests/check_marble_sensors.py`。

用 `ioreg -r -c MarbleBattery -l -w0` 比较同一启动会话的两次快照。下列字段均按小端序读取。

- `MarblePickup` 的 8 个 32 位值依次表示发现、订阅确认、暂停加速度、事件数、抬起数、错误数、状态变更数和亮屏状态。
- `MarbleCpuIdle` 的 34 个 64 位值依次为物理计时器、亮屏状态、8 核累计空闲时间、8 核最近一次忙碌千分比、8 核定时器中断和 8 核核间中断。前两组核心数据按物理编号排列，后两组按逻辑编号排列。空闲时间包含采样时仍在进行的空闲区间。
- 仅在 `MarblePowerValid` 有效时，用 USB 输入功率减去电池净充入功率，估算含转换损耗的整机消耗。记录电量、温度和屏幕状态，避开启动和交互窗口。

## 启动与刷写

`./marble bootloader` 通过 RootStage2 协议发送 `reboot-bootloader`，识别匹配的引导加载器 Fastboot 后输出序列号。设备处于引导加载器 Fastboot 时可执行 `./marble boot` 临时启动。

八核 Apple USB 模式下，只连接已配对的目标手机，安装 libimobiledevice 后运行 `./marble bootloader --from-apple`。工具核对设备身份与内核会话，发送一次重启请求，在同一 USB 端口等待 RootStage2 返回固件，检查返回计数后再进入引导加载器。运行 `./marble boot --from-apple` 可接着临时启动当前开发版镜像。若系统或配对服务失去响应，这条路径无法触发重启。

持久启动使用 B 槽。以下命令覆盖 `boot_b` 并激活 B 槽，要求设备已安装配套系统卷与 Data 卷。请在设备仓根目录执行，使用引导加载器显示的硬件序列号。

```sh
./marble bootloader
serial=$(fastboot devices | awk '$2 == "fastboot" {print $1}')
fastboot -s "$serial" flash boot_b "${MARBLE_OUTPUT:-out}/development/marble.img" &&
fastboot -s "$serial" set_active b &&
fastboot -s "$serial" reboot
```

### 进入 OrangeFox

在 Android 位于 A 槽、UniXNU 位于 B 槽的双启动配置下，OrangeFox R12.0 的两个 Recovery 镜像都只包含 ramdisk，需要从同槽的 `boot` 读取 Android 内核。保留 `boot_a`，从 A 槽进入 Recovery。Android 下直接执行 `adb reboot recovery`。

在引导加载器 Fastboot 下先执行 `fastboot getvar product` 和 `fastboot getvar current-slot`，确认设备为 marble。若当前为 B 槽且确定需要切回 Android，执行 `fastboot set_active a`。该选择重启后仍然有效。确认当前槽为 A 后执行 `fastboot reboot recovery`。Platform Tools 37.0.1 不接受 `rec` 简写。

退出 OrangeFox 时选择「重启 → 系统」，或在已进入 OrangeFox 的 ADB 环境里执行 `adb shell twrp reboot system`。直接重启到引导加载器可能保留 `misc` 里的 `boot-recovery` 请求，导致下一次普通重启又回到 Recovery。

## 设备配置

[board.toml](board.toml) 定义设备树、启动参数和分区容量。[系统清单](profiles/system.json) 定义运行系统版本及磁盘资源，[内核配置](profiles/os/kernel/profile.toml) 定义内核 ABI、工具链部署目标及预链接输入。[存储配置](profiles/storage.json) 记录已安装 Data 卷的身份与容量。

[构建入口](scripts/build_device.py) 编译板级驱动、音频和基带绑定、IOKit 服务、NativeMetal 及界面库，组装系统服务与壁纸。打包器写入 RootStage、内核、设备树、ADSP、SLPI、运行资源和系统卷映射。内核 SDK 与运行系统分别按各自的配置读取。

| 子系统 | 开发版配置 |
| --- | --- |
| 显示与图形 | 1080 × 2400 面板、120 Hz、DPU、BGRA、UBWC、NativeMetal、系统 AIR 预编译缓存 |
| 音频与触感 | AudioReach、AW88263 扬声器、麦克风、通话链路和触感服务 |
| 网络 | WCN6855 Wi-Fi、认证服务、基带、IPA、蜂窝数据及语音 |
| 传感器与电源 | SLPI、传感器注册表、HID、自动亮度、充电和休眠 |
| 系统界面 | 屏幕几何、灵动岛、横屏合成、壁纸扩展、动态模板与本地化资源 |
| 蓝牙 | 启动开关见 `board.toml` 中的 `bluetooth` 参数，用户态组件由 QcaBluetooth 提供 |

### 有线充电与电量统计

`mi-pps=1` 开启小米墙充认证。`mi-pps=0` 仅观察认证状态。协议移植自 [fuxi 45cac2ea](https://github.com/UniXNU/UniXNU-fuxi/tree/45cac2ea60b625ccc46ab4f3b1a4caed70987cf6/package)，数据角色切换参考 [QcomDwc3 a24abde6](https://github.com/UniXNU/QcomDwc3/tree/a24abde6436f8b52e749e7f5e376a2aa61b8fa12)。marble 使用本机原厂 `qti_battery_charger_main.ko` 的属性编号。更换 ADSP 固件后应先核对编号。只有确认处于 PD 受电模式、没有电脑数据连接且电池读数有效时才尝试认证。PPS 合约、充电泵、限流及温控由原厂固件管理。

通过 SSH 执行 `/usr/sbin/ioreg -r -c MarbleBattery -l -w0`。查看 `MarbleChargeStatus` 的 `gauge`、`pd_verified`、`fast` 和 `icl_ua`。前三项分别表示电池认证、适配器认证和电量计快充模式，最后一项是输入限流。协议状态不能用来推算实际瓦数。`MarblePowerValid` 为真时，`MarbleUSBInputMilliwatts` 为输入功率，`MarbleBatteryMilliwatts` 为电池净功率，正值表示充入。若 ioreg 将负数显示成无符号数，按 64 位有符号数解读。`CurrentCapacity` 是系统显示电量，`MarbleGaugeRSOC` 是电量计读数，`MaximumCapacityPercent` 使用电量计的健康度。

原厂模块 `qti_battery_charger_main.ko` 的 `notify_blankstate_changed_work` 通过 XM SET 属性 `0x5a` 上报屏幕状态，亮屏为 0，熄屏为 1。`xm_batt_update_work` 通过 XM GET 属性 `0x59` 读取温度。开发版在亮灭屏、通道重连时同步状态，复用现有 15 秒刷新定时器读取温度，保留 PMIC 主动通知。休眠期间定时器可能暂停，亮屏时主动刷新一轮电量并重新计时。面板状态与温度请求共用电池工作队列，失败时不在应答回调内循环重试。主电量采用原厂 `battery_psy_get_prop` 的整数除法。系统电池温度和充电保护继续使用原有接口。CPU、GPU 与性能浮窗共用 `MarbleThermalCentiC`（百分之一摄氏度），取标准温度与最近 30 秒内成功读取的小米温度中较高者。小米读数失效或超时时沿用标准温度。

对比两版时，将同一启动会话的 IORegistry 快照分别保存在本地，在设备仓运行 `python3 scripts/marble_battery_trace.py 路径/快照* > discharge.csv`。工具按启动和更新时间去重。确认 `MarblePanelBlankAck` 随屏幕切换，2 表示尚未确认。`MarbleMonitorUpdates` 统计成功读取次数。检查持续放电时 `MarbleGaugeRemainingUAh`、`MarbleGaugeFullUAh`、`MarbleGaugeRSOC` 和 `MarbleCapacityCentiPct` 的变化，区分电量计缓存、固件显示算法与系统界面延迟。原厂调试日志中的 raw_soc 取自剩余容量和满充容量的比值。marble 的 XM 属性 `0x33` 在电池有电时也会返回零，工具按同轮有效的容量读数计算 `ratio_pct`。读请求成功不能保证底层测量已更新。比较电量时保留满充容量、设计容量与电量计健康度各自的含义。

常驻 USB 内核保留最近 256 次刷新。墙充后接回电脑，在设备仓用构建环境的 Python 执行 `scripts/capture_marble_charge.py --kernel <本次启动的kernel.macho>`，标准输出为 CSV。每次重启会清空记录，拔插瞬间的读数可能跨越两个供电状态。比较持续功率时应选协议和电压稳定后的区间。主机回归测试为 `scripts/check_charging.py`、`scripts/test_apple_usb_cable.py` 和 `scripts/tests/check_marble_charge_source.py`。

### 图形驱动

显示合成采用 [GopFramebuffer 94af491](https://github.com/UniXNU/GopFramebuffer/commit/94af491) 的图层校验与帧同步逻辑。SM7475 使用 VIG0 至 VIG3、LM0、视频模式垂直同步中断和十二个 32 MiB 映射槽。四层合成支持 BGRA、UBWC4 BGRA、l10r 与 RGhA。视频 YUV 转换交给 Metal。

图层提交时复用物理地址，读取压缩布局，检查行跨度和分配长度。画面切换由硬件中断计数和 CTL_FLUSH 确认。NativeMetal 旋转写入时通过 UBW0 清理旧配对，局部绘制继承原画面。着色器编译和渲染管线使用持久缓存。主机预编译器与设备驱动使用同一份 AIR 源码、编译器标识和第 13 版缓存格式，系统着色器包随编译器版本重建。

A725 使用 2 MiB GMEM，分块按 64 × 32 对齐。渲染器根据 GPU 计时选择系统内存或 GMEM 路径。显示驱动确认支持 UBWC 后，客户端可通过方法 22 和 23 只读映射和释放共享画面的压缩缓冲区。连接关闭时内核回收剩余映射。

## 维护

外部驱动版本由 [Git 子模块](.gitmodules) 固定。板级组件来源见 [source_origins.json](source_origins.json)，IMS 导入清单见 [UPSTREAM.json](package/xigua/UPSTREAM.json)。更新源码与刷新补丁的步骤见[构建指南](docs/build.md#依赖维护)。
