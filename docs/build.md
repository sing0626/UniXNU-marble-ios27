# 从独立检出构建 marble

## 环境

验证环境为 Apple Silicon、Xcode 27.2（27B52）、iPhoneOS 27.2 SDK、Python 3.15、Git 2.54、Rust 1.98.0。Python 最低版本为 3.11。Homebrew 安装在 `/opt/homebrew`。选择完整的 Xcode，并确认许可与平台组件可用。

```sh
brew install git python llvm lld dtc mtools rustup
export PATH="/opt/homebrew/opt/rustup/bin:$HOME/.cargo/bin:$PATH"
rustup toolchain install 1.98.0 --component rust-src
xcrun --sdk iphoneos --show-sdk-version
git submodule update --init --recursive
```

Wi-Fi 的源码下载脚本使用 Git 的 `clone --revision`，使用 Git 2.49 或以上。首次构建需要访问 GitHub、kernel.org、FreeBSD 源码仓和 w1.fi。三个组件各自校验锁定的源码，见 [Ath12kWifi](../drivers/Ath12kWifi/tools/source-lock.json)、[QcomIris](../drivers/QcomIris/tools/source-lock.json) 和 [QcaBluetooth](../drivers/QcaBluetooth/tools/source-lock.json)。

主机测试和 USB 调试使用独立的 Python 环境。设备调试工具另需 libusb、libimobiledevice 和 Android Platform Tools。

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m unittest discover -s scripts
```

## 资源目录

`MARBLE_INPUTS` 是资源根目录，支持挂载卷和目录链接。打包需要配套的 SDK、XNU 构建树、运行资源和设备安装信息。单个 IPSW 包含其中的系统资源。完整路径见 [proprietary-files.txt](../proprietary-files.txt)。清单中的目录需保留内部结构、隐藏文件和有效链接。跨机器复制时一并迁移链接目标。

| 相对路径 | 资源来源和要求 |
| --- | --- |
| `sdk/` | 24B119 的 marble 板级 SDK。包含 `marble-{boot,gpu,storage}/obj/*.command.json`、生成的存储源码、传感器注册表、内核集合、导出表，以及带 `.cache/fakeroot`、编译库、脚本和预链接参考的 `tree/`。 |
| `xnu-16k/` | 同一 ABI 的完整 16 KiB XNU `source/` 与 `obj/`，含命令记录、LTO 对象、文件列表和链接参数。构建时在输出目录重新编译网络和调度补丁。 |
| `kernel/` | 与编译记录匹配的五个初始静态库。 |
| `system/ipsw/` | 从对应恢复镜像取得的 OS、SystemOS 磁盘、设备树和信任缓存。文件名和 SHA-256 取自 [系统配置](../profiles/system.json)。 |
| `system/os`、`system/libraries.json` | 挂载的 24C101 OS 卷根目录及其 Metal 库索引，索引的 build 与卷 UUID 必须匹配。 |
| `runtime/` | 同一套运行资源的 `runtime.gpuaddon`、`owner.trustcache`、`report.json`。 |
| `mesa-source/`、`mesa-build/`、`mesa-host/` | Mesa 85fda3b3 源码、iOS 和 macOS 编译目录。两份编译目录均需保留生成头文件和静态库。设备库构建见 [build_marble_mesa.py](../scripts/build_marble_mesa.py)。 |
| `firmware/uefi/` | marble 的 `SILICIUM_UEFI.fd`、`UniXNU.efi`、`DarwinBoot.efi`、`MarbleBootstrap.efi`。 |
| `firmware/` | 原厂 ADSP、SLPI 镜像，`qca/` 中的[蓝牙文件](../firmware/bluetooth/manifest.json)及 [WCN6855 配套固件](../scripts/prepare_marble_m16t_wifi_fw.py)。 |
| `voice/` | 原厂音频校准 `vendor_acdb/Forte_acdb_cal.acdb` 和 `packs/{single,dual,rve}.pack`。生成方法见 [prepare_marble_voice.py](../scripts/prepare_marble_voice.py)。 |
| `board.json`、`identity.adt` | 目标设备安装记录和设备身份。Data 卷布局由 [storage.json](../profiles/storage.json) 校验。 |
| `ssh/`（可选） | 提供 `id_ed25519.pub`、Dropbear 2025.89 的 `dropbear.tar.bz2` 和 dash 0.5.12 的 `dash.tar.gz` 即可打包开发 SSH。CI 资源只需公钥，私钥由开发者单独保管。 |

## 打包

```sh
export MARBLE_INPUTS=/absolute/path/to/inputs
export MARBLE_OUTPUT="$PWD/out"
./marble doctor --full
./marble build
./marble verify
```

`doctor` 汇总缺失工具、资源和子模块。加 `--full` 可核对系统磁盘、信任缓存、内核集合、音频和蓝牙文件的哈希，并检查工作树、子模块及环境覆盖。开发构建自动执行普通检查和产物验证。

CI 在干净的 macOS 检出中设置上述两个绝对路径，运行 `scripts/package.sh`。该入口执行完整检查、编译、打包和校验。各任务独占输出目录。成品位于 `$MARBLE_OUTPUT/development/`。分发范围应与设备授权一致，`image.json` 包含本机路径和安装信息。用 `build.json` 核对来源、工具版本、SSH 选项、输入摘要和镜像哈希。校验需要保留同一任务的 `build/`。

独立检出默认使用 `out/inputs`、`out/build`、`out/development`。原有工作区通过指向设备仓的 `./marble` 启动时沿用 `outputs/UniXNU_marble/`。迁移旧工作区时，补齐 `inputs/xnu-16k`、`inputs/voice`、`inputs/firmware/qca` 和 `inputs/firmware/uefi/SILICIUM_UEFI.fd`。资源目录必须独立于可清理的构建缓存。

## 核对两次出包

保存参考任务的 `build.json`。在同一提交的另一份干净检出中完成打包，执行 `./marble verify --reference /path/to/reference/build.json`。命令校验本次镜像和签名，核对两个任务的 Git 提交、子模块、系统与内核版本、Xcode、清单中的输入摘要、启动配置和着色器键集合。配置或键集合发生变化时返回非零退出码。相同键的 AIR 二进制差异会单独报告。

设备树在打包时使用系统随机源生成 `random-seed`。镜像 SHA-256 用于校验该次产物的传输和存储完整性。跨任务复现范围是构建配置和资源覆盖，编译器输出、签名和镜像字节可能变化。

## 依赖维护

- `git submodule status --recursive` 显示当前驱动。升级时在对应子模块检出目标提交，确认远程可取，提交设备仓的 gitlink。NativeMetal 主机编译器和设备插件取自同一检出。
- `feeds.toml` 声明本地组件，`unixnu.lock` 记录 UniXNU 参考源码。板级适配保留在 `drivers/`，基线见 `source_origins.json`。暂存源码后运行 `python3 scripts/export_component_patches.py --write`，检查并提交 `patches/components/`。
- 运行 `scripts/update_upstream.sh --fetch-only` 可生成 `build/upstream/latest.json`。省略该选项会尝试合并驱动源码，适合在独立维护分支操作。
- 打包使用预编译的 UEFI。另行开发 EDK II 时，`scripts/prepare_firmware.py` 按 `firmware/source_origins.json` 提取各工程，叠加 `firmware/source/`。用 `MARBLE_EDK_TOOLS` 指定含 `bin/` 和 `venv/` 的 EDK II 工具目录。
