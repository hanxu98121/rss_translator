# RSS Feed Translator | [中文](README_zh.md)

## About

RSS itself does not provide built-in translation. Some third-party services can translate feeds, but most use a replacement approach: translated text replaces the source text, and the original is lost.

This project is designed for faster information intake, not translation for its own sake. For non-native readers, Chinese helps you scan quickly, while the original language helps you verify nuance and terminology. Output is bilingual: Chinese first, original text second.

- Primarily optimized for Chinese reading workflows
- Can target other languages via `feeds.toml` (`target_lang`)
- Uses OpenAI-compatible APIs (for example OpenAI, DeepSeek, or any OpenAI-compatible gateway/service)

Fetch RSS feeds, translate titles and descriptions to Chinese, archive locally, and upload to Cloudflare R2.

## Key Features

- **Multi-source support**: Standard RSS feeds + custom web scraper (sitemap/HTML parsing)
- **Translation modes**: Translate title+description, title only, or summarize descriptions to 50-char Chinese
- **Progressive translation**: Only translate new items by comparing with existing database
- **Parallel processing**: Multiple feeds translated simultaneously with staggered starts to avoid rate limits
- **Thread-tagged logging**: Parallel output prefixed with feed key for clarity (e.g. `[wsj_world] Translating batch 1...`)
- **API fallback**: Automatic failover to secondary translation API on primary failure
- **Cloudflare R2 integration**: Translated feeds automatically uploaded to object storage
- **Full RSS structure preservation**: Original XML structure and namespaces retained in output

## Project Structure

```
translator/
  rss_translator.py       # Core: RSS fetch/parse, API translation, XML output
  translate_and_upload.py # Batch translate from feeds.toml + upload to R2
  postprocess.py          # Post-processing plugins (e.g. copy fields for podcast feeds)
  scraper.py              # Web scraper → RSS: sitemap + HTML scraping
  cleanup_db.py           # Clean up JSON database (remove oldest items)
  config.example.json     # Public-safe config template (commit this)
  config.json             # API keys and R2 credentials
  feeds.toml              # Feed list (RSS + scraper sources)
  archive/
    {date}/
      {feed_key}/
        original.xml      # Original RSS
        translated.xml    # Translated RSS
    {feed_key}/
      translated.json     # JSON database (progressive mode)
    sites/
      {name}.json         # Site profiles for scraper feeds
    logs/
      {date}/
        {feed_key}/
          log.txt         # Per-feed log
        summary.log       # Run summary
```

## Quick Start

```bash
# 1. Install dependencies
pip install boto3 beautifulsoup4 lxml

# 2. For public repos, keep only config.example.json in git
#    then copy it locally as config.json
cp config.example.json config.json

# 3. Edit config.json with your API keys
# 4. Edit feeds.toml with your RSS feeds
# 5. Run batch translate
python translate_and_upload.py

# Or translate a single feed
python rss_translator.py --url https://feeds.bbci.co.uk/news/rss.xml
```

## Configuration

### config.example.json (recommended for public repositories)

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

- **api_key / api_base / model**: Primary translation API (OpenAI-compatible)
- **fallback**: Backup API used when primary fails
- **r2**: Cloudflare R2 storage credentials

For local runtime, copy `config.example.json` to `config.json` and fill in real credentials. Do not commit secrets in `config.json`.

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
# target_lang = "Japanese"  # Optional: translate to other languages
# mode = "title"            # Optional: title only
```

| Field | Description | Default |
|-------|-------------|---------|
| `url` | RSS feed URL | Required |
| `name` | Display name | Feed key |
| `enabled` | Whether to process this feed | `true` |
| `prompt` | Custom translation instructions | None |
| `target_lang` | Target language | `Chinese (Simplified)` |
| `mode` | Translation mode: `both`, `title`, `summary` | `both` |
| `postprocess` | List of post-processing steps | `[]` |

Set `enabled = false` to skip a feed. Set `prompt` to customize translation style (e.g., keep tech terms). Set `target_lang` to translate to other languages like `Japanese`, `Korean`, etc.

**Translation modes:**

| Mode | Description |
|------|-------------|
| `both` | Translate both title and description (default) |
| `title` | Translate title only, keep original description |
| `summary` | Translate title, summarize description to ~50 characters in Chinese |

**Post-processors:**

Post-processing steps run after translation, before the final XML is saved. Use them to handle special feed formats (e.g., podcast feeds with `itunes:summary`).

```toml
[feeds.reuters_world_rss]
url = "https://feeds.megaphone.fm/reutersworldnews"
name = "Reuters World News"
enabled = true
postprocess = ["copy_desc_to_itunes", "copy_desc_to_content_encoded"]
```

| Processor | Description |
|-----------|-------------|
| `copy_desc_to_itunes` | Copy translated `<description>` to `<itunes:summary>` |
| `copy_desc_to_content_encoded` | Copy translated `<description>` to `<content:encoded>` |

To add a custom processor, create a function in `postprocess.py` with the `@register("name")` decorator. See the file for examples.

### Retry Mechanism

API calls automatically retry up to **3 times** with exponential backoff (1s, 2s, 4s) on transient failures. No configuration needed.

## Commands

### translate_and_upload.py

Batch translate feeds, save to `archive/{date}/{feed_key}/`, and upload to R2.

**Progressive mode (default)**: Only translates NEW items by comparing with a JSON database stored in `archive/{feed_key}/translated.json`.

```bash
python translate_and_upload.py                      # Progressive: only translate new items
python translate_and_upload.py --limit 10           # Limit 10 items per feed
python translate_and_upload.py --only bbc_asia       # Process only bbc_asia
python translate_and_upload.py --only bbc_asia,smh_world  # Process multiple feeds
python translate_and_upload.py --workers 6          # Use 6 parallel workers
python translate_and_upload.py --full               # Force full re-translation
python translate_and_upload.py --max-db-items 200   # Keep 200 items in DB per feed
python translate_and_upload.py --feed-type rss       # Only standard RSS feeds
python translate_and_upload.py --feed-type scraper   # Only scraper feeds
python translate_and_upload.py --only reuters_news,cnn_world --inspect  # Re-check site structures
python translate_and_upload.py --mode title          # Override: translate titles only
python translate_and_upload.py --mode summary        # Override: summarize descriptions to 50 chars
```

| Argument | Description | Default |
|----------|-------------|---------|
| `--limit` | Max items per feed (`0`=all) | `0` |
| `--only` | Comma-separated feed keys to process | All enabled |
| `--workers` | Number of parallel workers | `4` |
| `--full` | Force full re-translation (ignore existing DB) | `false` |
| `--max-db-items` | Max items in JSON database per feed | `100` |
| `--feed-type` | Filter: `all`, `rss`, `scraper` | `all` |
| `--inspect` | Re-analyze scraper feed site structures | `false` |
| `--mode` | Override translation mode: `both`, `title`, `summary` | Per-feed config |

Note: Workers start with ~2 second delay between each to avoid rate limits.

### cleanup_db.py

Remove oldest items from JSON databases when count exceeds threshold.

```bash
python cleanup_db.py                    # Clean all feeds (threshold: 150)
python cleanup_db.py --threshold 100    # Custom threshold
python cleanup_db.py --only bbc_world   # Specific feeds
python cleanup_db.py --dry-run          # Preview changes
```

| Argument | Description | Default |
|----------|-------------|---------|
| `--threshold` | Max items to keep per feed | `150` |
| `--only` | Comma-separated feed keys | All feeds |
| `--dry-run` | Show what would be removed | `false` |

### rss_translator.py

Translate a single feed and save to current directory.

```bash
python rss_translator.py --url <URL>
python rss_translator.py --file local.xml
python rss_translator.py --url <URL> --output xml|text|markdown
python rss_translator.py --url <URL> --limit 5
python rss_translator.py --url <URL> --target-lang Japanese
python rss_translator.py --url <URL> --prompt "保留技术术语原文"
python rss_translator.py --url <URL> --mode title        # Title only
python rss_translator.py --url <URL> --mode summary      # Summarize descriptions
python rss_translator.py --url <URL> --postprocess copy_desc_to_itunes copy_desc_to_content_encoded
```

| Argument | Description | Default |
|----------|-------------|---------|
| `--url` | RSS feed URL | BBC News |
| `--file` | Local XML file | - |
| `--output` | Format: `xml`, `text`, `markdown` | `xml` |
| `--limit` | Max items | `10` |
| `--batch-size` | Items per API call (`0`=all) | `0` |
| `--model` | Override model | From config |
| `--target-lang` | Target language | `Chinese (Simplified)` |
| `--prompt` | Custom translation prompt | None |
| `--mode` | Translation mode: `both`, `title`, `summary` | `both` |
| `--postprocess` | Post-processing steps (space-separated) | None |

### scraper.py

Generate RSS from websites that don't offer RSS feeds. Supports two strategies:

- **sitemap**: Parse XML news-sitemaps (e.g., Reuters)
- **html**: Scrape HTML with CSS selectors via BeautifulSoup (e.g., CNN)

```bash
python scraper.py --feed-key reuters_news --limit 10 --scrape-only   # Generate RSS without translating
python scraper.py --feed-key cnn_world --limit 5 --scrape-only
python scraper.py --feed-key cnn_world --inspect  # Re-analyze site structure
```

Site profiles are auto-saved to `archive/sites/{name}.json`. Use `--inspect` to re-check if a site's DOM structure has changed.

#### feeds.toml — Scraper Entries

```toml
[feeds.reuters_news]
name = "Reuters Top News"
enabled = true
source = "sitemap"
sitemap_url = "https://www.reuters.com/arc/outboundfeeds/news-sitemap/?outputType=xml"
site_profile = "reuters"
prompt = "专业新闻翻译，保留英文人名、地名和机构名称"
mode = "summary"  # Summarize long descriptions

[feeds.cnn_world]
name = "CNN World"
enabled = true
source = "html"
url = "https://edition.cnn.com/"
site_profile = "cnn"
mode = "summary"  # Summarize long descriptions
```

| Field | Description | Default |
|-------|-------------|---------|
| `source` | Data source: `rss`, `sitemap`, `html` | `rss` |
| `sitemap_url` | URL to XML sitemap (for `sitemap` source) | - |
| `site_profile` | Site profile name (for `html` source) | - |
| `engine` | Scraper engine: `bs4` | `bs4` |

## Output

Translated items use bilingual format for English sources:

```xml
<title>欧洲能源危机 | How Europe sleepwalked into another energy crisis</title>
<description>这不是第一次了 | It is not the first time...</description>
```

With `--mode title`, descriptions remain in original language. With `--mode summary`, descriptions are condensed to ~50 characters in Chinese.

All original RSS structure (namespaces, channel metadata, item links, thumbnails, etc.) is preserved.

## Local Archive

```
archive/
  2026-03-19/              # Date-based snapshots
    bbc_world/
      original.xml
      translated.xml
    reuters_news/          # Scraper feeds save here too
      original.xml
      translated.xml
  bbc_world/               # Progressive mode database
    translated.json        # Stores translated items (link+title as unique key)
  sites/                   # Site profiles for scraper feeds
    cnn.json               # CSS selectors, exclude rules
    reuters.json           # Sitemap URL
  logs/
    2026-03-19/
      reuters_news/
        log.txt            # Per-feed run log
      summary.log          # Overall run summary
```

## Dependencies

- Python 3.11+
- `boto3` (R2 upload): `pip install boto3`
- `beautifulsoup4` (HTML scraping): `pip install beautifulsoup4`
- `lxml` (HTML parsing): `pip install lxml`

# rss_translator
