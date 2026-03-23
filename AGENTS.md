# AGENTS.md

## Project Overview

Python CLI tool that fetches RSS feeds and translates titles/descriptions to Chinese using OpenAI-compatible APIs with fallback support. Supports batch translation, progressive incremental mode, and Cloudflare R2 upload.

## Files

- `rss_translator.py` — Core library: RSS fetch/parse, API translation, XML output
- `translate_and_upload.py` — Batch processor: reads `feeds.toml`, translates, saves locally, uploads to R2
- `cleanup_db.py` — Database cleanup utility for JSON translation databases
- `scraper.py` — Web scraper → RSS generator: sitemap parsing + HTML scraping with BS4
- `config.json` — API keys and R2 credentials (not committed)
- `feeds.toml` — RSS feed definitions (8 RSS + 2 scraper feeds)
- `archive/sites/` — Site profiles (CSS selectors, sitemap URLs) for scraper feeds

## Build / Run / Test Commands

```bash
# No build step — pure Python scripts

# Run the main translator (single feed)
python rss_translator.py --url https://feeds.bbci.co.uk/news/rss.xml --limit 5

# Run batch translator (all feeds from feeds.toml)
python translate_and_upload.py --limit 5 --workers 4

# Run for specific feeds only
python translate_and_upload.py --only bbc_tech,smh_latest --limit 3

# Full re-translation (ignores existing DB)
python translate_and_upload.py --full --limit 5

# Database cleanup
python cleanup_db.py --threshold 150 --dry-run

# Scraper: generate RSS from a website without RSS
python scraper.py --feed-key reuters_news --limit 5 --scrape-only
python scraper.py --feed-key cnn_world --limit 5 --scrape-only

# Scraper: re-analyze site structure (--inspect)
python scraper.py --feed-key cnn_world --inspect

# Batch translator with scraper feeds (--inspect to re-check site structures)
python translate_and_upload.py --only reuters_news,cnn_world --limit 3 --inspect

# Tests (pytest is installed but NO test files exist yet)
# When adding tests, create test_*.py files and run:
python -m pytest test_file.py -v                          # single file
python -m pytest test_file.py::TestClass::test_method -v  # single test
python -m pytest -v                                       # all tests
```

## Code Style

### General

- Python 3.11+ (uses `tomllib` from stdlib)
- No `pyproject.toml` or `requirements.txt`; dependencies: `boto3`, `beautifulsoup4`, `lxml` (third-party), rest is stdlib
- Flat project structure — all scripts in root directory, no packages

### Imports

- Group order: stdlib → third-party → local
- Stdlib: alphabetical within group (`argparse`, `json`, `os`, `sys`, `time`, `tomllib`)
- Third-party: `boto3`, `from botocore.client import Config`, `from bs4 import BeautifulSoup`
- Local: `import rss_translator as translator`
- Use `from typing import Optional` for type annotations

### Naming

- Functions/variables: `snake_case` (`fetch_rss`, `load_config`, `api_key`)
- Constants: `UPPER_SNAKE_CASE` (`DEFAULT_RSS_URL`, `CONFIG_FILE`, `ARCHIVE_DIR`)
- Files: `snake_case.py`

### Type Hints

- Return types always annotated: `-> str`, `-> dict`, `-> list`, `-> None`, `-> tuple`, `-> Optional[str]`
- Parameter types annotated on public functions; defaults used where type is obvious
- Use `dict` and `list` (not `Dict`, `List`) — Python 3.9+ style

### Docstrings

- Triple-quoted on all public functions
- Top-of-file docstring with usage examples
- Use `Args:` section for functions with multiple parameters
- Imperative mood: `"""Load configuration from config.json file."""`

### Error Handling

- Specific exceptions first: `urllib.error.URLError`, `ET.ParseError`, `json.JSONDecodeError`, `IOError`
- Generic `except Exception as e` only as fallback
- All errors to `sys.stderr`: `print(f"Error: {e}", file=sys.stderr)`
- Fatal errors: `sys.exit(1)`. Recoverable: return fallback value or `None`
- Retry with exponential backoff in `make_api_call()` (1s, 2s, 4s)

### CLI Patterns

- All scripts use `argparse.ArgumentParser`
- Entry point: `if __name__ == "__main__": main()`
- Mutually exclusive groups for conflicting options (`--url` vs `--file`)

### Configuration

- JSON config loaded at runtime via `load_config()`
- TOML parsed with stdlib `tomllib`
- Env var fallback: `OPENAI_API_KEY` checked before config file

### Output

- Translated XML preserves original RSS structure and namespaces
- Use `xml.etree.ElementTree` with `ET.register_namespace()` to avoid `ns0:` prefixes
- Use `ET.indent(root, space="  ")` for pretty-printing

### Concurrency

- `concurrent.futures.ThreadPoolExecutor` for parallel feed processing
- Stagger worker starts (2s delay) to avoid API rate limits
- Thread-local feed tagging: parallel output is prefixed with feed key for readability
  - Example: `[wsj_world] Translating batch 1 (10 items)...`

### Data Persistence

- JSON files as database (`archive/{feed_key}/translated.json`)
- Items keyed by `(link, title)` tuple for deduplication
- Progressive mode: only translate new items by comparing with existing DB
- Site profiles stored as JSON (`archive/sites/{name}.json`) for scraper feeds
