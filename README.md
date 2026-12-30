# PocketOSC 扩展索引

[简体中文维护指南](README.zh-CN.md) · [提交扩展](docs/submission.zh-CN.md) · [PocketOSC](https://github.com/ccc007ccc/PocketOSC) · [扩展源码](https://github.com/ccc007ccc/PocketOSC-extensions)

在 PocketOSC 0.6.8 或更高版本打开 **扩展中心 → 目录**，点一次即可安装，配置与删除都在应用内完成。以下默认地址也可手动添加。

```text
https://raw.githubusercontent.com/ccc007ccc/PocketOSC-extension-index/main/index.json
```

| 频道 | 用途 |
| --- | --- |
| [稳定](channels/stable.json) | 已通过维护者审查和设备验证的正式版本 |
| [试用](channels/experimental.json) | 兼容性或稳定性仍需进一步验证的版本 |
| [归档](channels/archived.json) | 停止维护或不再建议安装的历史记录 |

稳定频道收录微信输入法普通话离线识别与 Vosk 离线识别。手机可以把当前选定的模型共享给局域网中的头显，头显只需要运行 PocketOSC。Android 验收使用合成语音和同机独立会话，未把模拟窗口记为头显实测。

百度智能云与 DeepL 还需真实账号核实，暂不收录。请在安装前查看作者、许可、实测平台、数据去向与费用说明。

[提交检查](https://github.com/ccc007ccc/PocketOSC-extension-index/actions/workflows/validate.yml)会核对清单、长度、SHA-256 和引擎配置。[每周检查](https://github.com/ccc007ccc/PocketOSC-extension-index/actions/workflows/health-check.yml)会列出需要复核的下载。检查不运行扩展，无法替代真机测试。
