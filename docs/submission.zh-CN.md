# 提交扩展

1. 在自己的源码仓库维护 UTF-8 JSON 文件，扩展名为 `.pocketoscx`，大小为 1 至 524288 字节。包顶层只允许 `format`、`manifest`、`config`，格式号为整数 1。禁止重复键和控制字符。参考[实际数据包](https://github.com/ccc007ccc/PocketOSC-extensions)和[词典示例](#词典示例)。
2. 按[清单](../schema/extension-manifest.schema.json)填写引擎、能力、语言、版本、作者、来源、最低应用版本和许可。每个扩展只能使用下表中的一个引擎，新引擎需先在主程序完成集成。不得附带执行代码、动态库、账号、任意服务地址或模型权重。
3. 在相应设备实际验证导入、配置、使用、删除和失败行为。注明验证过的语言和限制。只有在真实平台通过的范围才可写入 `verifiedDevices`。手机上模拟窗口不能计为 Quest 或 PICO。真实云服务未验证时不得标为稳定。
4. 对发布文件的原始字节计算长度与 SHA-256，提交到固定版本 HTTPS 地址。推荐使用完整提交哈希的 GitHub raw 链接。按[索引记录](../schema/extension-index-entry.schema.json)复制包内清单，填写 `downloadUrl`、`sizeBytes`、`sha256`、`verifiedAt`（YYYY-MM-DD）、`verifiedDevices` 和 `channel`。同一个 ID 只能出现在一个频道。
5. 按[维护说明](../README.zh-CN.md#维护)检查并提交拉取请求。修改已发布内容必须递增版本。不得改变 ID、引擎或删去已有模型。归档不会从用户的设备上删除扩展。

| 引擎 | 能力与运行方式 | 配置 |
| --- | --- | --- |
| `dictionary` | 翻译，offline | `translations` 按目标语言映射原文和译文 |
| `wetype-ctc` | 识别，offline 和 lan | `models` 仅含 `wetype-20260710`，`graph` 为已核准计算图的 zlib 压缩与 Base64 编码 |
| `vosk` | 识别，offline 和 lan | `models` 与语言数组顺序一致，支持 `zh-CN` 和 `en-US` 的小模型 |
| `baidu-asr` | 识别，cloud | 普通话 `zh-CN`，`devPid` 为 1537 |
| `deepl` | 翻译，cloud | `targets` 映射 `zh`、`en`、`ja`、`ko` 到支持的目标语种 |

`capabilities` 中识别写作 `speech_recognition`，翻译写作 `translation`。版本使用语义版本号，稳定频道不接受预发布版本。目录中的摘要用于发现传输或内容变化，选择目录时仍应核实维护者和授权来源。

## 词典示例

将下面的 JSON 保存为 `dictionary.pocketoscx`，在「扩展中心 → 已安装 → 导入扩展包」选择文件。点「用于文字翻译」，目标语言选简体中文，输入 `hello` 应得到「你好」。词典按完整短句匹配，区分大小写。未收录的短句不会发往云端。

```json
{
  "format": 1,
  "manifest": {
    "id": "org.example.phrases",
    "name": "问候短句",
    "version": "1.0.0",
    "engine": "dictionary",
    "apiVersion": 1,
    "capabilities": ["translation"],
    "runtime": ["offline"],
    "languages": ["zh"],
    "minAppVersion": "0.6.8",
    "author": "PocketOSC",
    "license": "MIT",
    "sourceUrl": "https://github.com/ccc007ccc/PocketOSC-extension-index/blob/main/docs/submission.zh-CN.md"
  },
  "config": {"translations": {"zh": {"hello": "你好"}}}
}
```

制作自己的词典时，请替换示例 ID、名称、作者、许可和来源。更新时保持 ID 和引擎不变，递增版本号后再次导入。

## 生成记录

`scripts/entry.py` 会读取本地包、验证内容并生成一条记录。请把示例参数换成实际地址、频道、验证日期和通过的平台。可重复使用 `--device`。工具不会自动提交或发布。

```sh
python3 scripts/entry.py path/to/name.pocketoscx --url https://example.org/v1/name.pocketoscx \
    --channel stable --verified 2026-12-30 --device android
```
