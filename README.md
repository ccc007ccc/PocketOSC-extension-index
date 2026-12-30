# PocketOSC 扩展索引

[简体中文维护指南](README.zh-CN.md) · [提交扩展](docs/submission.zh-CN.md) · [PocketOSC](https://github.com/ccc007ccc/PocketOSC) · [扩展源码](https://github.com/ccc007ccc/PocketOSC-extensions)

在支持扩展中心的 PocketOSC 中打开 **扩展中心 → 目录**，添加以下地址即可查看收录的语音识别和翻译扩展。

```text
https://raw.githubusercontent.com/ccc007ccc/PocketOSC-extension-index/main/index.json
```

| 频道 | 用途 |
| --- | --- |
| [稳定](channels/stable.json) | 已通过维护者审查和设备验证的正式版本 |
| [试用](channels/experimental.json) | 兼容性或稳定性仍需进一步验证的版本 |
| [归档](channels/archived.json) | 停止维护或不再建议安装的历史记录 |

频道为空时表示尚无对应的发布包。源码和模型由各扩展项目维护。请在安装前查看作者、许可、实测平台、数据去向与费用说明。

[提交检查](https://github.com/ccc007ccc/PocketOSC-extension-index/actions/workflows/validate.yml)会核对清单、内容摘要和 APK 签名。[每周检查](https://github.com/ccc007ccc/PocketOSC-extension-index/actions/workflows/health-check.yml)会列出需要复核的下载。检查不运行扩展，无法替代真机测试。
