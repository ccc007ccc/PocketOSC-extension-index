# 扩展索引提交说明

## 新增或更新条目

1. 确认扩展作者、许可证、源码地址和发布页可核实。索引维护者不会替扩展作者重新托管 APK。
2. 使用已发布的 `.pocketoscx` 文件，复制其 `manifest.json` 到对应频道条目的 `manifest` 字段。
3. 填入该文件的 HTTPS 下载地址、准确字节数和小写 SHA-256。`verifiedAt` 使用 ISO 8601 日期或时间。
4. 选择 `stable`、`experimental` 或 `archived`，并更新对应 `channels/*.json`。
5. 运行单测和索引检查。网络可用时运行下载复核。

```sh
python3 -m unittest discover -s tests -v
python3 scripts/validate_index.py
python3 scripts/validate_index.py --verify-downloads
```

6. 检查变更中没有 APK、模型权重、凭据或个人数据，再提交 Pull Request。

## 兼容性陈述

`stable` 需要维护者能够说明验证设备、系统版本、PocketOSC 版本和验证日期。没有 Pico 实机时必须明确写为“未验证”，不能推断 Quest 通过就代表 Pico 通过。离线模型的许可证、下载来源和所需存储空间也要写清楚。

## 下架与失效

下载失败、单次超时或维护者暂时无法联系作者时，先复核并标记待处理。确认不再维护后才把条目移入 `archived`。归档条目保留已有地址和摘要，除非存在明确安全风险。
