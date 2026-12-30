# 扩展索引提交说明

## 新增或更新

1. 核对扩展作者、许可证、源码、发布页和实际的数据流向。先在扩展自己的仓库发布签名的正式构建。索引仓库不保存安装包、模型文件或密钥。
2. 将 `.pocketoscx` 内的 `manifest.json` 复制到条目的 `manifest`。必须填写 Android 包名、完整服务类名、作者、许可证、源码 HTTPS 地址和最低 PocketOSC 版本。扩展 ID 和包名都需全目录唯一。更新必须保持 ID、包名及签名证书，增加 SemVer 和 Android versionCode。稳定频道只接收正式版本。
3. 填写 `downloadUrl`、`sizeBytes` 和 `sha256`。使用无需登录、没有查询参数、片段或凭据的公开 HTTPS 下载地址。长度和摘要针对整个外层包。用 `apksigner verify --print-certs extension.apk` 取得签名证书的 SHA-256，去掉冒号后填写 `signerSha256`。当前只支持单一签名者。扩展包和 APK 内的 ZIP 条目只支持未加密的存储或 Deflate 压缩。下载服务器应直接返回原始包体，保持相同的长度和摘要。
4. 按实际结果填写 `verifiedAt` 和 `verifiedDevices`。日期格式为 YYYY-MM-DD，至少有一项设备记录。可用值为 `android`、`quest`、`pico`。没有测试过的平台不填。在 PR 说明中附机型、系统和宿主版本、测试步骤、授权、离线模型来源和所需空间。设备标签只表明在相应平台实际复验过。
5. 选择 `stable`、`experimental` 或 `archived`。改变频道时在同一提交中移除旧记录并添加新记录。
6. 在仓库根目录执行以下命令。完整校验需要 Python 3.11 以上、jsonschema 及 Android SDK Build-Tools 35 以上，设置 `ANDROID_HOME`。

```sh
python3 -m pip install jsonschema==4.25.1
python3 -m unittest discover -s tests -v
python3 scripts/validate_index.py --schemas --verify-downloads
```

提交前确认没有 APK、模型、凭据或个人数据，检查目录里实际生效的下载与来源，完成宿主导入、启动和路由复验。PR 自动检查不会安装或执行下载到的扩展。

## 故障和归档

每周检查在超时、响应中断或服务器提前关闭连接时最多尝试三次。声明的长度、格式、签名或内容不符会直接报错。工作流附件 `extension-health/health-report.json` 的 `reviewRequired` 列出需要人工复核的 ID。单次失败不自动下架或删除条目。确认停止维护后再移入归档，保留历史版本和摘要。归档记录继续检查格式，不要求过期链接仍可下载。
