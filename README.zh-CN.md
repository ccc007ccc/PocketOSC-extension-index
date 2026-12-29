# PocketOSC 扩展索引

这是 PocketOSC 官方维护的独立扩展目录。应用可添加以下索引根地址。

```text
https://raw.githubusercontent.com/ccc007ccc/PocketOSC-extension-index/main/index.json
```

扩展 APK、模型权重和源代码由各自项目托管，本仓库只保存清单与可校验的下载信息。

## 目录结构

```text
index.json
channels/stable.json
channels/experimental.json
channels/archived.json
schema/
scripts/validate_index.py
scripts/apk_checks.py
tests/test_validate_index.py
docs/submission.zh-CN.md
```

`index.json` 指向三个固定频道文件。每个频道文件的 `entries` 保存清单、HTTPS 下载地址、包体字节数、SHA-256、签名证书摘要、验证日期和实测设备。一个扩展 ID 只能出现在一个频道中，变更频道时应在同一 Pull Request 中移除旧条目并添加新条目。

## 本地验证

结构检查和单测只使用 Python 标准库。完整检查另需 jsonschema 和 Android SDK Build-Tools 35 以上，设置 `ANDROID_HOME`。详见[提交说明](docs/submission.zh-CN.md)。

```sh
python3 -m unittest discover -s tests -v
python3 scripts/validate_index.py
python3 -m pip install jsonschema==4.25.1
python3 scripts/validate_index.py --schemas --verify-downloads
```

`validate.yml` 在提交和 Pull Request 时校验本地 Schema、三个频道、下载文件及签名 APK。外层包最大 128 MiB，APK 最大 120 MiB。校验器使用 SDK 的 apksigner、aapt2 和 zipalign 核对签名、包名、版本、服务绑定声明和对齐，另查 ARM64 ELF LOAD 段的 16 KiB 兼容性。不会运行下载的扩展。

`health-check.yml` 每周一或手动检查有效频道，网络失败最多尝试三次，在工作流附件中列出需要复核的 ID。所有工作流只申请读取仓库内容的权限。维护者手动决定是否修订或归档条目。

## 频道约定

- `stable` 表示已完成维护者审查和明确设备验证的扩展。
- `experimental` 表示可供试用但兼容性或稳定性仍在验证的扩展。
- `archived` 表示停止维护或不建议新安装的扩展。保留条目用于解释旧安装和历史版本。

索引条目中的兼容声明由提交者负责。自动检查只能确认文件与格式，不能证明模型质量、隐私实践或 Quest/Pico 设备兼容性。
