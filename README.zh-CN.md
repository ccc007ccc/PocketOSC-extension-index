# PocketOSC 扩展索引

PocketOSC 从 `index.json` 读取三个频道，再根据目录记录下载对应的 `.pocketoscx` 数据包。目录、[扩展源码和数据包](https://github.com/ccc007ccc/PocketOSC-extensions)与[主程序](https://github.com/ccc007ccc/PocketOSC)分开维护。使用扩展中心需要 PocketOSC 0.6.8 或更高版本。

| 频道 | 收录标准 |
| --- | --- |
| [稳定](channels/stable.json) | 正式版本，已在列出的平台完成核心功能验收 |
| [试用](channels/experimental.json) | 有明确验证范围的扩展，限制见扩展说明 |
| [归档](channels/archived.json) | 保留历史信息，停止下载安装 |

## 使用

进入「设置 → 扩展中心 → 目录」，点「下载并安装」。使用第三方目录时，添加可公开读取的 HTTPS `index.json` 地址。扩展包只含配置、词典或经过核对的无权重计算图。模型、运行库和云服务账号由主应用管理。云端服务的计费和数据处理规则由服务商决定。

## 维护

按[提交要求](docs/submission.zh-CN.md)添加记录。已有 GitHub Actions 会在提交、拉取请求和定期复查时检查索引与实际下载。下载失败会生成待核查清单，维护者复核后再修复或移至归档。工作流不会修改频道或自动上架。

使用 Python 3.11 或更高版本在本仓库根目录运行以下检查。最后一条命令会下载所有在架数据包，不会执行扩展或下载模型。

```sh
python3 -m pip install jsonschema==4.25.1
python3 -m unittest discover -s tests -v
python3 scripts/validate_index.py --schemas --verify-downloads --attempts 3 --report health-report.json
```
