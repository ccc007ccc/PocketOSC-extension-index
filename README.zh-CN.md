# PocketOSC 扩展索引

这是 PocketOSC 官方维护的独立扩展目录。应用可添加以下索引根地址。

```text
https://raw.githubusercontent.com/ccc007ccc/PocketOSC-extension-index/main/index.json
```

当前 stable、experimental 和 archived 频道均为空，表示目前还没有经审查收录的扩展。扩展 APK、模型权重和源代码由各自项目托管，本仓库只保存清单与可校验的下载信息。

## 目录结构

```text
index.json
channels/stable.json
channels/experimental.json
channels/archived.json
schema/
scripts/validate_index.py
tests/test_validate_index.py
docs/submission.zh-CN.md
```

`index.json` 指向三个固定频道文件。每个频道文件的 `entries` 保存清单、HTTPS 下载地址、包体字节数、SHA-256 和验证日期。一个扩展 ID 只能出现在一个频道中，变更频道时应在同一 Pull Request 中移除旧条目并添加新条目。

## 本地验证

仅使用 Python 3 标准库，无需安装额外依赖。

```sh
python3 -m unittest discover -s tests -v
python3 scripts/validate_index.py
python3 scripts/validate_index.py --verify-downloads
```

默认检查 JSON 结构、字段约束、ID 唯一性、频道一致性和 SemVer。`--verify-downloads` 会通过 HTTPS 下载索引条目，复核长度、SHA-256、扩展包 ZIP 路径、清单一致性、内部 checksums 和 APK 容器 ABI。下载大小上限与 PocketOSC 导入器一致，为 128 MiB。

验证器检查 APK ZIP 结构和 ABI，不解析二进制 AndroidManifest.xml，也不代替 Android 系统的签名、包名、服务声明及安装检查。提交者仍需用 PocketOSC 导入流程复验扩展包。

`validate.yml` 在 Push、Pull Request 和手动触发时运行单测与结构校验。`health-check.yml` 每周一运行下载、长度、SHA-256、ZIP 结构和 APK 容器校验，也可以手动触发。健康检查失败只让工作流失败，不会自动删除、改写或下架索引条目。仓库维护者应根据工作流失败记录人工复核。

提交新条目前请先阅读 [`docs/submission.zh-CN.md`](docs/submission.zh-CN.md)，并通过 Pull Request 提交。只有维护者审查通过后才会进入正式索引。

## 频道约定

- `stable` 表示已完成维护者审查和明确设备验证的扩展。
- `experimental` 表示可供试用但兼容性或稳定性仍在验证的扩展。
- `archived` 表示停止维护或不建议新安装的扩展。保留条目用于解释旧安装和历史版本。

索引条目中的兼容声明由提交者负责。自动检查只能确认文件与格式，不能证明模型质量、隐私实践或 Quest/Pico 设备兼容性。
