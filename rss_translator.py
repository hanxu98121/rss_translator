#!/usr/bin/env python3
"""
RSS Feed Translator - Fetches RSS feeds and translates titles/descriptions
to Chinese using OpenAI-compatible API with fallback support.

Usage:
    python rss_translator.py [--url RSS_URL | --file FILE] [--batch-size N] [--output xml|markdown]
"""

import argparse
import json
import os
import sys
import threading
import time
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET
from typing import Optional

# Thread-local feed tag for prefixed logging in parallel runs
_feed_ctx = threading.local()


def set_feed_tag(tag: str) -> None:
    """Set a feed tag for the current thread. All _log() calls will be prefixed with it."""
    _feed_ctx.tag = tag


def get_feed_tag() -> str:
    """Get the current thread's feed tag, or empty string if not set."""
    return getattr(_feed_ctx, "tag", "")


def _log(msg: str) -> None:
    """Print to stderr, prefixed with feed tag if set."""
    tag = get_feed_tag()
    if tag:
        print(f"[{tag}] {msg}", file=sys.stderr)
    else:
        print(msg, file=sys.stderr)


# Default configuration
DEFAULT_RSS_URL = "https://feeds.bbci.co.uk/news/rss.xml"
DEFAULT_API_BASE = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-3.5-turbo"
CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")


def load_config() -> dict:
    """Load configuration from config.json file."""
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def get_api_key() -> Optional[str]:
    """Get API key from environment variable or config file."""
    api_key = os.environ.get("OPENAI_API_KEY")
    if api_key:
        return api_key
    config = load_config()
    return config.get("api_key")


def fetch_rss(url: str) -> str:
    """Fetch RSS feed content from URL."""
    try:
        req = urllib.request.Request(
            url, headers={"User-Agent": "Mozilla/5.0 (RSS Translator)"}
        )
        with urllib.request.urlopen(req, timeout=30) as response:
            return response.read().decode("utf-8")
    except urllib.error.URLError as e:
        print(f"Error fetching RSS feed: {e}", file=sys.stderr)
        sys.exit(1)


def read_xml_file(filepath: str) -> str:
    """Read XML content from a local file."""
    if not os.path.exists(filepath):
        print(f"Error: File not found: {filepath}", file=sys.stderr)
        sys.exit(1)
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            return f.read()
    except Exception as e:
        print(f"Error reading file: {e}", file=sys.stderr)
        sys.exit(1)


def parse_rss(xml_content: str) -> list:
    """Parse RSS XML and extract items with title and description."""
    items = []
    try:
        root = ET.fromstring(xml_content)
        for item in root.findall(".//item"):
            title = item.find("title")
            description = item.find("description")
            link = item.find("link")
            items.append(
                {
                    "title": title.text if title is not None and title.text else "",
                    "description": description.text
                    if description is not None and description.text
                    else "",
                    "link": link.text if link is not None and link.text else "",
                }
            )
    except ET.ParseError as e:
        print(f"Error parsing RSS XML: {e}", file=sys.stderr)
        sys.exit(1)
    return items


def is_english(text: str) -> bool:
    """Simple heuristic: if >80% of alphabetic chars are ASCII, assume English."""
    if not text:
        return False
    alpha_chars = [c for c in text if c.isalpha()]
    if not alpha_chars:
        return False
    ascii_count = sum(1 for c in alpha_chars if ord(c) < 128)
    return (ascii_count / len(alpha_chars)) > 0.8


def make_api_call(
    api_base: str,
    api_key: str,
    model: str,
    system_prompt: str,
    user_content: str,
    max_retries: int = 3,
    max_tokens: int = 600,
) -> str:
    """Make a single API call with retry logic (exponential backoff).

    Retries up to max_retries times with delays: 1s, 2s, 4s...
    """
    url = f"{api_base}/chat/completions"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "temperature": 0.3,
        "max_tokens": max_tokens,
    }
    data = json.dumps(payload).encode("utf-8")

    last_error = None
    for attempt in range(max_retries + 1):
        try:
            req = urllib.request.Request(
                url,
                data=data,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {api_key}",
                },
            )
            with urllib.request.urlopen(req, timeout=120) as response:
                result = json.loads(response.read().decode("utf-8"))
                return result["choices"][0]["message"]["content"].strip()
        except Exception as e:
            last_error = e
            if attempt < max_retries:
                delay = 2**attempt  # 1s, 2s, 4s
                _log(
                    f"    API call failed (attempt {attempt + 1}/{max_retries + 1}), retrying in {delay}s..."
                )
                time.sleep(delay)
            else:
                raise last_error


def translate_with_fallback(
    text: str,
    config: dict,
    model: str = None,
    custom_prompt: str = None,
    target_lang: str = "Chinese (Simplified)",
    mode: str = "both",
) -> str:
    """Translate text with fallback to secondary provider on any failure.

    Args:
        custom_prompt: Optional custom translation instructions
        target_lang: Target language (default: Chinese (Simplified))
        mode: Translation mode - "both", "title", or "summary"
    """
    if not text or not text.strip():
        return ""

    if mode == "summary":
        if custom_prompt:
            system_prompt = f"You are a professional summarizer. {custom_prompt} Summarize the following text into approximately 50 characters in Chinese."
        else:
            system_prompt = (
                f"Summarize the following text into approximately 50 characters in {target_lang}. "
                "Provide only the summary, no explanations."
            )
    elif custom_prompt:
        system_prompt = f"You are a professional translator. {custom_prompt}"
    else:
        system_prompt = (
            f"You are a professional translator. Translate the following text to {target_lang}. "
            "Provide only the translation, no explanations."
        )

    # Primary API
    api_base = config.get("api_base", DEFAULT_API_BASE)
    api_key = config.get("api_key", "")
    use_model = model or config.get("model", DEFAULT_MODEL)

    try:
        return make_api_call(api_base, api_key, use_model, system_prompt, text)
    except Exception as e:
        _log(f"  Primary API failed ({e}), trying fallback...")

    # Fallback API
    fallback = config.get("fallback")
    if not fallback:
        _log("  No fallback configured, returning original text.")
        return f"[Translation failed: {text}]"

    fb_base = fallback.get("api_base", "")
    fb_key = fallback.get("api_key", "")
    fb_model = fallback.get("model", "")

    if not fb_base or not fb_key or not fb_model:
        _log("  Fallback config incomplete, returning original text.")
        return f"[Translation failed: {text}]"

    try:
        return make_api_call(fb_base, fb_key, fb_model, system_prompt, text)
    except Exception as e:
        _log(f"  Fallback API also failed ({e}), returning original text.")
        return f"[Translation failed: {text}]"


def translate_batch(
    items: list,
    config: dict,
    model: str = None,
    custom_prompt: str = None,
    target_lang: str = "Chinese (Simplified)",
    mode: str = "both",
) -> list:
    """Translate all items in a single API call.

    Args:
        mode: Translation mode - "both", "title", or "summary"
    """
    if not items:
        return items

    if mode == "title":
        base_prompt = (
            f"You are a professional translator. Translate ONLY the titles to {target_lang}. "
            'For each item, add a "title_zh" field. Keep "description_zh" as empty string. '
            "Return ONLY a valid JSON array, no markdown fences, no explanations."
        )
    elif mode == "summary":
        base_prompt = (
            f"You are a professional summarizer. Translate titles to {target_lang} and "
            "summarize descriptions into approximately 50 characters in Chinese. "
            'For each item, add "title_zh" and "description_zh" fields. '
            "Return ONLY a valid JSON array, no markdown fences, no explanations."
        )
    else:
        base_prompt = (
            f"You are a professional translator. Translate the following JSON array of RSS items to {target_lang}. "
            'For each item, add "title_zh" and "description_zh" fields with translations. '
            "Return ONLY a valid JSON array, no markdown fences, no explanations."
        )

    if custom_prompt:
        system_prompt = f"{custom_prompt}\n{base_prompt}"
    else:
        system_prompt = base_prompt
    user_content = json.dumps(items, ensure_ascii=False)

    api_base = config.get("api_base", DEFAULT_API_BASE)
    api_key = config.get("api_key", "")
    use_model = model or config.get("model", DEFAULT_MODEL)

    # Estimate max_tokens: ~600 per item for title+description translation
    batch_max_tokens = len(items) * 600

    # Try primary
    try:
        response_text = make_api_call(
            api_base,
            api_key,
            use_model,
            system_prompt,
            user_content,
            max_tokens=batch_max_tokens,
        )
        translated = json.loads(response_text)
        if isinstance(translated, list) and len(translated) == len(items):
            return translated
        _log("  Batch response mismatch, falling back to sequential.")
    except Exception as e:
        _log(f"  Batch primary failed ({e}), trying fallback...")

    # Try fallback
    fallback = config.get("fallback")
    if (
        fallback
        and fallback.get("api_base")
        and fallback.get("api_key")
        and fallback.get("model")
    ):
        try:
            response_text = make_api_call(
                fallback["api_base"],
                fallback["api_key"],
                fallback["model"],
                system_prompt,
                user_content,
                max_tokens=batch_max_tokens,
            )
            translated = json.loads(response_text)
            if isinstance(translated, list) and len(translated) == len(items):
                return translated
            _log("  Fallback batch response mismatch, falling back to sequential.")
        except Exception as e:
            _log(f"  Batch fallback also failed ({e}), using sequential.")

    # Sequential fallback
    return None


def translate_sequential(
    items: list,
    config: dict,
    model: str = None,
    custom_prompt: str = None,
    target_lang: str = "Chinese (Simplified)",
    mode: str = "both",
) -> list:
    """Translate items one by one.

    Args:
        mode: Translation mode - "both", "title", or "summary"
    """
    for i, item in enumerate(items, 1):
        _log(f"  Translating item {i}/{len(items)}...")
        item["title_zh"] = translate_with_fallback(
            item["title"], config, model, custom_prompt, target_lang, mode
        )
        if mode == "title":
            item["description_zh"] = ""
        else:
            item["description_zh"] = translate_with_fallback(
                item["description"], config, model, custom_prompt, target_lang, mode
            )
    return items


def translate_items(
    items: list,
    config: dict,
    batch_size: int = 0,
    model: str = None,
    custom_prompt: str = None,
    target_lang: str = "Chinese (Simplified)",
    mode: str = "both",
) -> list:
    """Translate items using batch or sequential mode.

    Args:
        mode: Translation mode - "both", "title", or "summary"
    """
    if batch_size == 0:
        # All at once, but cap at 10 items per batch to avoid timeouts
        batch_size = min(10, len(items))

    if batch_size >= len(items):
        # Single batch
        _log(f"Translating {len(items)} items in batch...")
        result = translate_batch(items, config, model, custom_prompt, target_lang, mode)
        if result is not None:
            return result
        _log("Batch failed, falling back to sequential translation...")
        return translate_sequential(items, config, model, custom_prompt, target_lang, mode)
    else:
        # Chunked batches
        all_results = []
        for start in range(0, len(items), batch_size):
            chunk = items[start : start + batch_size]
            _log(f"Translating batch {start // batch_size + 1} ({len(chunk)} items)...")
            result = translate_batch(chunk, config, model, custom_prompt, target_lang, mode)
            if result is None:
                _log(f"  Batch failed for chunk, using sequential...")
                result = translate_sequential(
                    chunk, config, model, custom_prompt, target_lang, mode
                )
            all_results.extend(result)
        return all_results


def format_output(items: list, format_type: str = "pipe") -> str:
    """Format the translated items for display (pipe or newline)."""
    output_lines = []
    output_lines.append("=" * 80)
    output_lines.append("RSS Feed Translation")
    output_lines.append("=" * 80)
    output_lines.append("")

    for i, item in enumerate(items, 1):
        output_lines.append(f"--- Article {i} ---")
        title_zh = item.get("title_zh", "")
        desc_zh = item.get("description_zh", "")
        en = is_english(item.get("title", ""))

        if format_type == "pipe":
            if en:
                output_lines.append(f"Title: {title_zh} | {item['title']}")
                if desc_zh:
                    output_lines.append(f"Description: {desc_zh} | {item['description']}")
                else:
                    output_lines.append(f"Description: {item['description']}")
            else:
                output_lines.append(f"Title: {title_zh}")
                output_lines.append(f"Description: {desc_zh if desc_zh else item.get('description', '')}")
        else:
            if en:
                output_lines.append(f"Title (Chinese): {title_zh}")
                output_lines.append(f"Title (English): {item['title']}")
                if desc_zh:
                    output_lines.append(f"Description (Chinese): {desc_zh}")
                    output_lines.append(f"Description (English): {item['description']}")
                else:
                    output_lines.append(f"Description: {item['description']}")
            else:
                output_lines.append(f"Title: {title_zh}")
                output_lines.append(f"Description: {desc_zh if desc_zh else item.get('description', '')}")

        if item.get("link"):
            output_lines.append(f"Link: {item['link']}")
        output_lines.append("")

    return "\n".join(output_lines)


def format_markdown(items: list) -> str:
    """Format items as a Markdown document (simple list)."""
    lines = []
    lines.append("# RSS Feed Translation\n")

    for i, item in enumerate(items, 1):
        title_zh = item.get("title_zh", "")
        desc_zh = item.get("description_zh", "")
        en = is_english(item.get("title", ""))

        lines.append(f"## {i}. {title_zh}")
        if en:
            lines.append(f"**{item['title']}**\n")
            if desc_zh:
                lines.append(f"{desc_zh}")
                lines.append(f"{item['description']}\n")
            else:
                lines.append(f"{item.get('description', '')}\n")
        else:
            lines.append(f"{desc_zh if desc_zh else item.get('description', '')}\n")

        if item.get("link"):
            lines.append(f"[Link]({item['link']})\n")

    return "\n".join(lines)


def get_output_filename(source: str, output_format: str) -> str:
    """Generate output filename with _cn suffix.

    Examples:
        https://feeds.bbci.co.uk/news/rss.xml -> rss_cn.xml
        feed.xml -> feed_cn.xml
        feed.xml (markdown) -> feed_cn.md
    """
    if source.startswith("http://") or source.startswith("https://"):
        filename = source.rstrip("/").split("/")[-1]
    else:
        filename = os.path.basename(source)

    name, ext = os.path.splitext(filename)
    ext = ext.lstrip(".")

    if output_format == "markdown":
        ext = "md"
    elif output_format == "text":
        ext = "txt"
    elif output_format == "xml":
        ext = "xml"

    return f"{name}_cn.{ext}"


def save_output(content: str, filename: str) -> None:
    """Save content to file in current working directory."""
    try:
        filepath = os.path.join(os.getcwd(), filename)
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(content)
        print(f"Saved to: {filepath}", file=sys.stderr)
    except Exception as e:
        print(f"Error saving file: {e}", file=sys.stderr)


def format_xml_output(items: list) -> str:
    """Format items as a valid RSS XML file with translated content."""
    root = ET.Element("rss", version="2.0")
    channel = ET.SubElement(root, "channel")
    ET.SubElement(channel, "title").text = "Translated RSS Feed"
    ET.SubElement(channel, "description").text = "RSS feed with translated content"

    for item in items:
        item_elem = ET.SubElement(channel, "item")
        title_zh = item.get("title_zh", "")
        desc_zh = item.get("description_zh", "")
        en = is_english(item.get("title", ""))

        if en:
            ET.SubElement(item_elem, "title").text = f"{title_zh} | {item['title']}"
            if desc_zh:
                ET.SubElement(item_elem, "description").text = f"{desc_zh} | {item['description']}"
            else:
                ET.SubElement(item_elem, "description").text = item.get("description", "")
        else:
            ET.SubElement(item_elem, "title").text = title_zh
            ET.SubElement(item_elem, "description").text = desc_zh if desc_zh else item.get("description", "")

        if item.get("link"):
            ET.SubElement(item_elem, "link").text = item["link"]

    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="unicode", xml_declaration=True)


def format_xml_preserved(
    original_xml: str, items: list, translated_items: list, limit: int = 0
) -> str:
    """Translate the original RSS XML in-place, preserving structure and namespaces.

    Args:
        original_xml: The original RSS XML string.
        items: The parsed items list (used to match original titles).
        translated_items: The translated items list (with title_zh, description_zh).
        limit: If > 0, only keep that many items in output. 0 = keep all.
    """
    # Register all namespaces to avoid ns0: prefixes
    ns_map = {
        "dc": "http://purl.org/dc/elements/1.1/",
        "content": "http://purl.org/rss/1.0/modules/content/",
        "atom": "http://www.w3.org/2005/Atom",
        "media": "http://search.yahoo.com/mrss/",
        "itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd",
        "googleplay": "http://www.google.com/schemas/play-podcasts/1.0",
    }
    for prefix, uri in ns_map.items():
        ET.register_namespace(prefix, uri)

    root = ET.fromstring(original_xml)
    channel = root.find("channel")

    # Build a lookup from translated items by original title
    translated_lookup = {}
    for trans in translated_items:
        orig_title = trans.get("title", "")
        translated_lookup[orig_title] = trans

    # Collect all item elements, then remove extras if limit is set
    all_items = channel.findall("item")

    for i, item_elem in enumerate(all_items):
        title_elem = item_elem.find("title")
        desc_elem = item_elem.find("description")

        if title_elem is None:
            continue

        title_text = title_elem.text or ""
        desc_text = desc_elem.text if desc_elem is not None else ""

        trans = translated_lookup.get(title_text)
        if not trans:
            continue

        title_zh = trans.get("title_zh", "")
        desc_zh = trans.get("description_zh", "")

        if is_english(title_text):
            if title_zh:
                title_elem.text = f"{title_zh} | {title_text}"
            if desc_zh and desc_elem is not None:
                desc_elem.text = f"{desc_zh} | {desc_text}"
        else:
            if title_zh:
                title_elem.text = title_zh
            if desc_zh and desc_elem is not None:
                desc_elem.text = desc_zh

    # Remove items beyond limit
    if limit > 0 and len(all_items) > limit:
        for item_elem in all_items[limit:]:
            channel.remove(item_elem)

    ET.indent(root, space="    ")
    return ET.tostring(root, encoding="unicode", xml_declaration=True)


def main():
    parser = argparse.ArgumentParser(
        description="Translate RSS feed titles and descriptions"
    )

    input_group = parser.add_mutually_exclusive_group()
    input_group.add_argument("--url", default=None, help="RSS feed URL")
    input_group.add_argument("--file", default=None, help="Local XML file path")

    parser.add_argument(
        "--format",
        choices=["pipe", "newline"],
        default="pipe",
        help='Display format: "pipe" for Chinese|English, "newline" for separate lines (legacy, use --output)',
    )
    parser.add_argument(
        "--output",
        choices=["text", "xml", "markdown"],
        default="xml",
        help="Output format: xml (default), text, or markdown",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=0,
        help="Items per API call. 0 = all at once (default). N = chunked batches of N.",
    )
    parser.add_argument(
        "--api-base", default=None, help="OpenAI-compatible API base URL"
    )
    parser.add_argument(
        "--model", default=None, help="Model name to use for translation"
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=10,
        help="Maximum number of items to translate (default: 10)",
    )
    parser.add_argument(
        "--target-lang",
        default="Chinese (Simplified)",
        help="Target language for translation (default: Chinese (Simplified))",
    )
    parser.add_argument(
        "--prompt",
        default=None,
        help="Custom translation prompt/instructions",
    )
    parser.add_argument(
        "--mode",
        choices=["both", "title", "summary"],
        default="both",
        help='Translation mode: "both" = title+description (default), "title" = title only, "summary" = title + 50-char Chinese summary',
    )
    parser.add_argument(
        "--postprocess",
        nargs="*",
        default=None,
        help='Post-processing steps to run after translation (e.g. copy_desc_to_itunes copy_desc_to_content_encoded)',
    )

    args = parser.parse_args()

    # Load config
    config = load_config()

    # Get API key
    api_key = get_api_key()
    if not api_key:
        print("Error: API key not found!", file=sys.stderr)
        print(
            "Please set OPENAI_API_KEY environment variable or add it to config.json",
            file=sys.stderr,
        )
        sys.exit(1)

    # Fetch and parse XML
    if args.file:
        print(f"Reading XML file: {args.file}", file=sys.stderr)
        xml_content = read_xml_file(args.file)
    else:
        url = args.url or DEFAULT_RSS_URL
        print(f"Fetching RSS feed from: {url}", file=sys.stderr)
        xml_content = fetch_rss(url)

    items = parse_rss(xml_content)
    if not items:
        print("No items found in RSS feed.", file=sys.stderr)
        sys.exit(1)

    # Limit items
    items = items[: args.limit]
    print(f"Found {len(items)} items to translate", file=sys.stderr)

    # Translate
    model = args.model
    items = translate_items(
        items, config, args.batch_size, model, args.prompt, args.target_lang, args.mode
    )

    # Format output
    if args.output == "markdown":
        output_content = format_markdown(items)
    elif args.output == "xml":
        output_content = format_xml_output(items)
    else:
        output_content = format_output(items, args.format)

    # Post-processing (e.g. copy description to itunes:summary for podcast feeds)
    if args.postprocess and args.output == "xml":
        import postprocess
        output_content = postprocess.run_postprocess(output_content, args.postprocess)

    # Save to file
    source = args.file if args.file else (args.url or DEFAULT_RSS_URL)
    output_filename = get_output_filename(source, args.output)
    save_output(output_content, output_filename)

    # Print to stdout
    print(output_content)


if __name__ == "__main__":
    main()
