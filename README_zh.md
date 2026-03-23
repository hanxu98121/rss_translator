# RSS 订阅源翻译器 | [English](README.md)

## 关于

RSS 本身不提供内置翻译功能。市面上有一些第三方翻译服务，但大多是"替换式"翻译：只保留译文，原文会被覆盖。

这个项目的目标不是"为了翻译而翻译"，而是为了更快地获取信息。对非母语读者来说，中文可以先快速扫读，原文可以在需要时核对语义和术语。输出采用双语并列：中文在前，原文在后。

- 主要面向中文阅读场景优化
- 也支持在 `feeds.toml` 中通过 `target_lang` 配置其他目标语言
- 支持 OpenAI 兼容 API（例如 OpenAI、DeepSeek，或任意 OpenAI 兼容网关/服务）

获取 RSS 订阅源，将标题和描述翻译成中文，本地存档，并上传到 Cloudflare R2。

## 主要特性

- **多源支持**: 标准 RSS 订阅 + 自定义网页抓取（站点地图/HTML 解析）
- **翻译模式**: 支持翻译标题+描述、仅翻译标题、或将描述简写为 50 字中文摘要
- **渐进式翻译**: 通过对比现有数据库仅翻译新增条目
- **并行处理**: 同时翻译多个订阅源，启动延迟避免 API 限流
- **线程标签日志**: 并行输出前添加订阅源标识，方便阅读（例如 `[wsj_world] 正在翻译批次 1...`）
- **API 降级**: 主翻译 API 失败时自动切换到备用 API
- **Cloudflare R2 集成**: 翻译后的订阅源自动上传到对象存储
- **完整 RSS 结构保留**: 输出保留原始 XML 结构和命名空间

## 项目结构

```
translator/
  rss_translator.py       # 单个订阅源翻译
  translate_and_upload.py # 批量翻译 + 上传 R2
  cleanup_db.py           # 清理 JSON 数据库（删除最早的条目）
  config.example.json     # 公开仓库配置模板（建议提交）
  config.json             # API 密钥和 R2 凭据
  feeds.toml              # RSS 订阅源列表
  archive/
    {日期}/
      {订阅源}/
        original.xml      # 原始 RSS
        translated.xml    # 翻译后 RSS
    {订阅源}/
      translated.json     # JSON 数据库（渐进式模式）
```

## 快速开始

```bash
# 1. 安装依赖
pip install boto3 beautifulsoup4 lxml

# 2. 公开仓库建议只提交 config.example.json
#    本地复制为 config.json 再填写真实密钥
cp config.example.json config.json

# 3. 编辑 config.json，填入 API 密钥
# 4. 编辑 feeds.toml，添加 RSS 订阅源
# 5. 运行批量翻译
python translate_and_upload.py

# 或翻译单个订阅源
python rss_translator.py --url https://feeds.bbci.co.uk/news/rss.xml
```

## 配置

### config.example.json（公开仓库推荐）

```json
{
  "api_key": "your-api-key",
  "api_base": "https://api.openai.com/v1",
  "model": "gpt-4o-mini",
  "fallback": {
    "api_key": "",
    "api_base": "",
    "model": ""
  },
  "r2": {
    "endpoint": "https://xxx.r2.cloudflarestorage.com",
    "access_key": "your-access-key",
    "secret_key": "your-secret-key",
    "bucket": "rss"
  }
}
```

- **api_key / api_base / model**: 主翻译 API（兼容 OpenAI）
- **fallback**: 主 API 失败时使用的备用 API
- **r2**: Cloudflare R2 存储凭据

本地运行时，将 `config.example.json` 复制为 `config.json` 并填写真实凭据。不要把包含密钥的 `config.json` 提交到仓库。

### feeds.toml

```toml
[feeds.bbc_world]
url = "http://feeds.bbci.co.uk/news/world/rss.xml"
name = "BBC World"
enabled = true

[feeds.bbc_tech]
url = "http://feeds.bbci.co.uk/news/technology/rss.xml"
name = "BBC Technology"
enabled = true
prompt = "翻译时保留英文技术术语（如 AI、GPU、API 等）和公司名称"
# target_lang = "Japanese"  # 可选：翻译成其他语言
# mode = "title"            # 可选：仅翻译标题
```

| 字段 | 说明 | 默认值 |
|------|------|--------|
| `url` | RSS 订阅源 URL | 必填 |
| `name` | 显示名称 | 使用 feed key |
| `enabled` | 是否处理此订阅源 | `true` |
| `prompt` | 自定义翻译指令 | 无 |
| `target_lang` | 目标语言 | `Chinese (Simplified)` |
| `mode` | 翻译模式：`both`、`title`、`summary` | `both` |
| `postprocess` | 后处理步骤列表 | `[]` |

设置 `enabled = false` 可跳过某个订阅源。设置 `prompt` 可自定义翻译风格（如保留技术术语）。设置 `target_lang` 可翻译成其他语言，如 `Japanese`、`Korean` 等。

**翻译模式：**

| 模式 | 说明 |
|------|------|
| `both` | 翻译标题和描述（默认） |
| `title` | 仅翻译标题，保留原始描述 |
| `summary` | 翻译标题，将描述简写为约 50 字中文摘要 |

**后处理器：**

后处理步骤在翻译完成后、保存最终 XML 之前运行。用于处理特殊的 feed 格式（例如播客类 feed 的 `itunes:summary` 字段）。

```toml
[feeds.reuters_world_rss]
url = "https://feeds.megaphone.fm/reutersworldnews"
name = "Reuters World News"
enabled = true
postprocess = ["copy_desc_to_itunes", "copy_desc_to_content_encoded"]
```

| 处理器 | 说明 |
|--------|------|
| `copy_desc_to_itunes` | 将翻译后的 `<description>` 复制到 `<itunes:summary>` |
| `copy_desc_to_content_encoded` | 将翻译后的 `<description>` 复制到 `<content:encoded>` |

如需添加自定义处理器，在 `postprocess.py` 中使用 `@register("name")` 装饰器创建函数即可。详见文件中的示例。

### 重试机制

API 调用在遇到临时性失败时会自动重试最多 **3 次**，采用指数退避（1s, 2s, 4s）。无需配置。

## 命令

### translate_and_upload.py

批量翻译订阅源，保存到 `archive/{日期}/{订阅源}/`，并上传到 R2。

**渐进式模式（默认）**：只翻译新增条目，通过对比 JSON 数据库（存储在 `archive/{订阅源}/translated.json`）。

```bash
python translate_and_upload.py                      # 渐进式：只翻译新条目
python translate_and_upload.py --limit 10           # 每个源限制 10 条
python translate_and_upload.py --only bbc_asia       # 只处理 bbc_asia
python translate_and_upload.py --only bbc_asia,smh_world  # 处理多个订阅源
python translate_and_upload.py --workers 6          # 使用 6 个并行工作线程
python translate_and_upload.py --full               # 强制全量重新翻译
python translate_and_upload.py --max-db-items 200   # 每个源保留 200 条数据
python translate_and_upload.py --mode title          # 覆盖：仅翻译标题
python translate_and_upload.py --mode summary        # 覆盖：将描述简写为 50 字
```

| 参数 | 说明 | 默认值 |
|------|------|--------|
| `--limit` | 每个源最大条目数（`0`=全部） | `0` |
| `--only` | 逗号分隔的要处理的订阅源 key | 全部启用 |
| `--workers` | 并行工作线程数 | `4` |
| `--full` | 强制全量重新翻译（忽略现有数据库） | `false` |
| `--max-db-items` | JSON 数据库每个源最大保留条目数 | `100` |
| `--mode` | 覆盖翻译模式：`both`、`title`、`summary` | 使用订阅源配置 |

注意：工作线程之间有约 2 秒的启动间隔，避免 API 限流。

### cleanup_db.py

当 JSON 数据库条目数超过阈值时，删除最早的条目。

```bash
python cleanup_db.py                    # 清理所有源（阈值：150）
python cleanup_db.py --threshold 100    # 自定义阈值
python cleanup_db.py --only bbc_world   # 指定订阅源
python cleanup_db.py --dry-run          # 预览变更
```

| 参数 | 说明 | 默认值 |
|------|------|--------|
| `--threshold` | 每个源最大保留条目数 | `150` |
| `--only` | 逗号分隔的订阅源 key | 全部 |
| `--dry-run` | 只显示会删除的内容，不实际执行 | `false` |

### rss_translator.py

翻译单个订阅源，保存到当前目录。

```bash
python rss_translator.py --url <URL>
python rss_translator.py --file local.xml
python rss_translator.py --url <URL> --output xml|text|markdown
python rss_translator.py --url <URL> --limit 5
python rss_translator.py --url <URL> --target-lang Japanese
python rss_translator.py --url <URL> --prompt "保留技术术语原文"
python rss_translator.py --url <URL> --mode title        # 仅翻译标题
python rss_translator.py --url <URL> --mode summary      # 简写描述为 50 字
python rss_translator.py --url <URL> --postprocess copy_desc_to_itunes copy_desc_to_content_encoded
```

| 参数 | 说明 | 默认值 |
|------|------|--------|
| `--url` | RSS 订阅源 URL | BBC 新闻 |
| `--file` | 本地 XML 文件 | - |
| `--output` | 格式：`xml`、`text`、`markdown` | `xml` |
| `--limit` | 最大条目数 | `10` |
| `--batch-size` | 每次 API 调用处理数（`0`=全部） | `0` |
| `--model` | 覆盖模型 | 从配置读取 |
| `--target-lang` | 目标语言 | `Chinese (Simplified)` |
| `--prompt` | 自定义翻译提示词 | 无 |
| `--mode` | 翻译模式：`both`、`title`、`summary` | `both` |
| `--postprocess` | 后处理步骤（空格分隔） | 无 |

## 输出

英文源使用双语格式：

```xml
<title>欧洲能源危机 | How Europe sleepwalked into another energy crisis</title>
<description>这不是第一次了 | It is not the first time...</description>
```

使用 `--mode title` 时，描述保持原文。使用 `--mode summary` 时，描述会被简写为约 50 字中文摘要。

保留原始 RSS 的完整结构（命名空间、channel 元数据、item 链接、缩略图等）。

## 本地存档

```
archive/
  2026-03-19/              # 基于日期的快照（全量模式）
    bbc_world/
      original.xml
      translated.xml
  bbc_world/               # 渐进式模式数据库
    translated.json        # 存储翻译条目（link+title 作为唯一标识）
  bbc_world/
    output.xml             # 最新翻译后的 RSS 输出
```

## 依赖

- Python 3.11+
- boto3（R2 上传）：`pip install boto3`
