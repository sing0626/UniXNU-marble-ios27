# UniXNU-marble

在设备仓根目录执行命令。目标是 Redmi Note 12 Turbo / POCO F5（SM7475、Adreno 725）。系统版本取自 `profiles/system.json`，内核 ABI 取自 `profiles/os/kernel/profile.toml`。

## 构建与验证

1. 阅读 [构建指南](docs/build.md)。用 `git submodule update --init --recursive` 检出索引固定的版本。已有本地修改时保留工作树，另建检出目录验证。
2. 设置 `MARBLE_INPUTS` 指向配套资源根目录，按 [资源清单](proprietary-files.txt) 和 `./marble doctor` 的报告补齐文件。独立检出默认输出到 `out/`。
3. 开发构建执行 `./marble build`。干净检出执行 `scripts/package.sh`。打包在 macOS 主机完成，产物校验使用 `./marble verify`，无需连接设备。
4. 主机测试执行 `python3 -m unittest discover -s scripts`，依赖见 `requirements-dev.txt`。板级驱动有变动时检查 `scripts/test_marble_sources.py`。组件补丁由 `python3 scripts/export_component_patches.py --write` 从 Git 暂存区生成。

## 维护

外部 Git 依赖在 `.gitmodules`，板级源码与上游基线在 `source_origins.json`。NativeMetal 的提交推送到配套仓库后，在设备仓提交对应 gitlink。采用带 scope 的英文 Conventional Commits 单行提交。设备身份、密钥、系统卷、日志、构建缓存和镜像留在本机。

操作设备遵循用户指定范围。RootStage2 握手成功后使用 `reboot-bootloader`，临时启动使用 `fastboot boot`。持久刷写、切换系统、重建 Data 各需明确指令。操作步骤见 [开发指南](README.md)。
