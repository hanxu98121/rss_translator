#!/usr/bin/env python3
"""
Translate RSS feeds from feeds.toml, save locally, and upload to Cloudflare R2.

Local structure: {date}/{feed_source}/original.xml + translated.xml

Progressive mode (default):
    Stores translated items in JSON database (archive/{feed_key}/translated.json).
    Only translates NEW items on each run by comparing link+title.

Usage:
    python translate_and_upload.py [--limit N] [--only FEED_KEYS] [--workers N]
    python translate_and_upload.py --full  # Force full re-translation
"""

import argparse
import json
import os
import sys
import tomllib
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

import boto3
from botocore.client import Config

# Import functions from rss_translator
import rss_translator as translator
from rss_translator import set_feed_tag
import scraper
import postprocess

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_FEEDS_FILE = os.path.join(SCRIPT_DIR, "feeds.toml")
ARCHIVE_DIR = os.path.join(SCRIPT_DIR, "archive")
LOGS_DIR = os.path.join(ARCHIVE_DIR, "logs")


def write_feed_log(
    date: str,
    feed_key: str,
    feed_name: str,
    source: str,
    status: str,
    fetched: int,
    new_items: int,
    existing: int,
    elapsed: float,
    error: str = "",
) -> None:
    """Write a per-feed log entry to archive/logs/{date}/{feed_key}/log.txt."""
    log_dir = os.path.join(LOGS_DIR, date, feed_key)
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, "log.txt")

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    line = (
        f"[{ts}] feed={feed_key} source={source} status={status} "
        f"fetched={fetched} new={new_items} existing={existing} "
        f"elapsed={elapsed:.1f}s"
    )
    if error:
        line += f' error="{error}"'
    line += "\n"

    with open(log_path, "a", encoding="utf-8") as f:
        f.write(line)


def write_summary_log(date: str, feed_results: list) -> None:
    """Write a summary log to archive/logs/{date}/summary.log."""
    log_dir = os.path.join(LOGS_DIR, date)
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, "summary.log")

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    success = sum(1 for r in feed_results if r["status"] == "success")
    failed = sum(1 for r in feed_results if r["status"] == "failed")
    skipped = sum(1 for r in feed_results if r["status"] == "skipped")
    total_new = sum(r.get("new_items", 0) for r in feed_results)
    total_elapsed = sum(r.get("elapsed", 0) for r in feed_results)

    lines = [
        f"=== Run Summary: {ts} ===\n",
        f"Feeds: {len(feed_results)} total, {success} success, {failed} failed, {skipped} skipped\n",
        f"New items translated: {total_new}\n",
        f"Total time: {total_elapsed:.1f}s\n",
        "\n",
        f"{'Feed':<25} {'Source':<10} {'Status':<10} {'Fetched':<8} {'New':<6} {'Existing':<9} {'Time':<8}\n",
        f"{'-' * 25} {'-' * 10} {'-' * 10} {'-' * 8} {'-' * 6} {'-' * 9} {'-' * 8}\n",
    ]
    for r in feed_results:
        lines.append(
            f"{r['feed_key']:<25} {r.get('source', 'rss'):<10} {r['status']:<10} "
            f"{r.get('fetched', 0):<8} {r.get('new_items', 0):<6} "
            f"{r.get('existing', 0):<9} {r.get('elapsed', 0):<8.1f}\n"
        )
    lines.append("\n")

    with open(log_path, "a", encoding="utf-8") as f:
        f.writelines(lines)


def load_feeds(toml_path: str, only_keys: list = None) -> list:
    """Load RSS feeds from TOML config file.

    If only_keys is provided, only return feeds matching those keys.

    Each feed dict may include:
        - key: Feed identifier
        - url: RSS URL
        - name: Display name
        - prompt: Custom translation prompt (optional)
        - target_lang: Target language (optional, default: Chinese (Simplified))
    """
    with open(toml_path, "rb") as f:
        data = tomllib.load(f)

    feeds = []
    for key, feed in data.get("feeds", {}).items():
        if feed.get("enabled", True):
            if only_keys is None or key in only_keys:
                feed_dict = {
                    "key": key,
                    "url": feed.get("url", ""),
                    "name": feed.get("name", key),
                    "prompt": feed.get("prompt", None),
                    "target_lang": feed.get("target_lang", "Chinese (Simplified)"),
                    "source": feed.get("source", "rss"),
                    "sitemap_url": feed.get("sitemap_url", ""),
                    "site_profile": feed.get("site_profile", ""),
                    "engine": feed.get("engine", "bs4"),
                    "mode": feed.get("mode", "both"),
                    "postprocess": feed.get("postprocess", []),
                }
                feeds.append(feed_dict)
    return feeds


def get_r2_client(config: dict):
    """Create boto3 S3 client configured for Cloudflare R2. Returns None if config incomplete."""
    r2 = config.get("r2", {})
    if not r2.get("endpoint") or not r2.get("access_key") or not r2.get("secret_key"):
        return None
    try:
        return boto3.client(
            "s3",
            endpoint_url=r2["endpoint"],
            aws_access_key_id=r2["access_key"],
            aws_secret_access_key=r2["secret_key"],
            config=Config(signature_version="s3v4"),
            region_name="auto",
        )
    except Exception as e:
        print(f"Warning: R2 client setup failed: {e}", file=sys.stderr)
        return None


def get_json_path(feed_key: str) -> str:
    """Get the path to the JSON database file for a feed."""
    return os.path.join(ARCHIVE_DIR, feed_key, "translated.json")


def load_translated_db(feed_key: str) -> dict:
    """Load the translated items database for a feed.

    Returns dict with structure:
    {
        "feed_key": "...",
        "last_fetched": "ISO timestamp",
        "items": [
            {"link": "...", "title": "...", "description": "...",
             "title_zh": "...", "description_zh": "...", "translated_at": "..."},
            ...
        ]
    }
    """
    json_path = get_json_path(feed_key)
    if os.path.exists(json_path):
        try:
            with open(json_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError) as e:
            print(f"    Warning: Could not load {json_path}: {e}", file=sys.stderr)
    return {"feed_key": feed_key, "last_fetched": None, "items": []}


def save_translated_db(feed_key: str, db: dict) -> None:
    """Save the translated items database for a feed."""
    json_path = get_json_path(feed_key)
    os.makedirs(os.path.dirname(json_path), exist_ok=True)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)


def item_key(item: dict) -> tuple:
    """Generate a unique key for an item based on link and title."""
    return (item.get("link", "").strip(), item.get("title", "").strip())


def find_new_items(fetched_items: list, existing_items: list) -> list:
    """Find items in fetched_items that are not in existing_items.

    Uses both link and title for matching.
    Returns list of new items.
    """
    existing_keys = {item_key(item) for item in existing_items}
    new_items = []
    for item in fetched_items:
        if item_key(item) not in existing_keys:
            new_items.append(item)
    return new_items


def merge_items(
    existing_items: list, new_translated_items: list, max_items: int = 100
) -> list:
    """Merge new translated items with existing items.

    New items are prepended (most recent first).
    max_items=0 means keep all items (no limit).
    """
    # Remove duplicates from existing that are in new (shouldn't happen but safety)
    new_keys = {item_key(item) for item in new_translated_items}
    filtered_existing = [
        item for item in existing_items if item_key(item) not in new_keys
    ]

    # New items first (most recent), then existing
    merged = new_translated_items + filtered_existing

    # Trim to max_items (0 = no limit)
    if max_items > 0 and len(merged) > max_items:
        merged = merged[:max_items]

    return merged


def translate_feed(feed: dict, config: dict, limit: int = 0, mode_override: str = None) -> tuple:
    """Translate a single RSS feed and return (original_xml, translated_xml).

    If limit > 0, only that many items are included in output.
    If limit == 0, all items are translated and included.
    """
    url = feed["url"]
    name = feed["name"]
    custom_prompt = feed.get("prompt")
    target_lang = feed.get("target_lang", "Chinese (Simplified)")
    mode = mode_override or feed.get("mode", "both")

    print(f"\n--- Translating: {name} ---", file=sys.stderr)
    print(f"    URL: {url}", file=sys.stderr)
    if custom_prompt:
        print(f"    Custom prompt: {custom_prompt[:50]}...", file=sys.stderr)
    if target_lang != "Chinese (Simplified)":
        print(f"    Target language: {target_lang}", file=sys.stderr)
    if mode != "both":
        print(f"    Mode: {mode}", file=sys.stderr)

    # Fetch content (RSS or scraper)
    source = feed.get("source", "rss")

    if source == "rss":
        xml_content = translator.fetch_rss(url)
        items = translator.parse_rss(xml_content)
    else:
        items = scraper.scrape_feed(feed, limit=0)
        xml_content = scraper.build_rss_xml(items, name)

    if not items:
        print(f"    No items found, skipping.", file=sys.stderr)
        return None, None

    # Apply limit to items for translation
    if limit > 0:
        items = items[:limit]
    print(f"    Found {len(items)} items", file=sys.stderr)

    # Translate
    translated_items = translator.translate_items(
        items,
        config,
        batch_size=0,
        model=None,
        custom_prompt=custom_prompt,
        target_lang=target_lang,
        mode=mode,
    )

    # Format as XML (preserving original structure)
    # Pass limit so format_xml_preserved only keeps that many items
    translated_xml = translator.format_xml_preserved(
        xml_content, items, translated_items, limit=limit
    )

    # Post-processing (e.g. copy description to itunes:summary)
    post_steps = feed.get("postprocess", [])
    if post_steps:
        translated_xml = postprocess.run_postprocess(translated_xml, post_steps, feed["key"])

    return xml_content, translated_xml


def translate_feed_progressive(
    feed: dict, config: dict, limit: int = 0, max_db_items: int = 100, mode_override: str = None
) -> tuple:
    """Translate a single RSS feed with progressive/incremental mode.

    Only translates NEW items by comparing with existing JSON database.
    Returns (original_xml, translated_xml, stats_dict).

    stats_dict contains: {"new_items": int, "total_items": int}
    """
    feed_key = feed["key"]
    feed_name = feed["name"]
    feed_url = feed["url"]
    custom_prompt = feed.get("prompt")
    target_lang = feed.get("target_lang", "Chinese (Simplified)")
    mode = mode_override or feed.get("mode", "both")

    print(f"\n--- Progressive Translate: {feed_name} ---", file=sys.stderr)
    print(f"    URL: {feed_url}", file=sys.stderr)
    if custom_prompt:
        print(f"    Custom prompt: {custom_prompt[:50]}...", file=sys.stderr)
    if target_lang != "Chinese (Simplified)":
        print(f"    Target language: {target_lang}", file=sys.stderr)
    if mode != "both":
        print(f"    Mode: {mode}", file=sys.stderr)

    # Load existing database
    db = load_translated_db(feed_key)
    existing_items = db.get("items", [])
    print(f"    Existing items in DB: {len(existing_items)}", file=sys.stderr)

    # Fetch content (RSS or scraper)
    source = feed.get("source", "rss")

    if source == "rss":
        try:
            xml_content = translator.fetch_rss(feed_url)
        except Exception as e:
            print(f"    ERROR fetching RSS: {e}", file=sys.stderr)
            return None, None, {"new_items": 0, "total_items": len(existing_items)}
        fetched_items = translator.parse_rss(xml_content)
    else:
        # Scraper source (sitemap or html)
        try:
            fetched_items = scraper.scrape_feed(feed, limit=0)
        except Exception as e:
            print(f"    ERROR scraping: {e}", file=sys.stderr)
            return None, None, {"new_items": 0, "total_items": len(existing_items)}
        # Build RSS XML from scraped items for downstream use
        xml_content = scraper.build_rss_xml(fetched_items, feed_name)

    if not fetched_items:
        print(f"    No items found, skipping.", file=sys.stderr)
        return None, None, {"new_items": 0, "total_items": len(existing_items)}

    print(f"    Fetched items: {len(fetched_items)}", file=sys.stderr)

    # Apply limit to fetched items
    if limit > 0:
        fetched_items = fetched_items[:limit]

    # Find new items
    new_items = find_new_items(fetched_items, existing_items)
    print(f"    New items to translate: {len(new_items)}", file=sys.stderr)

    # Translate new items
    new_translated = []
    if new_items:
        now = datetime.now(timezone.utc).isoformat()
        new_translated = translator.translate_items(
            new_items,
            config,
            batch_size=0,
            model=None,
            custom_prompt=custom_prompt,
            target_lang=target_lang,
            mode=mode,
        )

        # Add timestamp to each translated item
        for item in new_translated:
            item["translated_at"] = now

        print(f"    Translated {len(new_translated)} new items", file=sys.stderr)
    else:
        print(f"    No new items to translate", file=sys.stderr)

    # Merge items (new items first, then existing)
    merged_items = merge_items(existing_items, new_translated, max_items=max_db_items)
    print(f"    Total items after merge: {len(merged_items)}", file=sys.stderr)

    # Update database
    db["items"] = merged_items
    db["last_fetched"] = datetime.now(timezone.utc).isoformat()
    save_translated_db(feed_key, db)

    # Build translated_items list for format_xml_preserved
    # We need to map merged items back to original structure
    # The merged_items contain both original fields and translation fields
    translated_items = []
    for item in merged_items[:limit] if limit > 0 else merged_items:
        translated_items.append(
            {
                "title": item.get("title", ""),
                "description": item.get("description", ""),
                "title_zh": item.get("title_zh", ""),
                "description_zh": item.get("description_zh", ""),
            }
        )

    # Format as XML
    translated_xml = translator.format_xml_preserved(
        xml_content,
        [
            {"title": i["title"], "description": i["description"]}
            for i in translated_items
        ],
        translated_items,
        limit=limit,
    )

    # Post-processing (e.g. copy description to itunes:summary)
    post_steps = feed.get("postprocess", [])
    if post_steps:
        translated_xml = postprocess.run_postprocess(translated_xml, post_steps, feed_key)

    stats = {
        "new_items": len(new_translated),
        "total_items": len(merged_items),
        "fetched": len(fetched_items),
        "existing": len(existing_items),
    }

    return xml_content, translated_xml, stats


def save_local(base_dir: str, date: str, feed_key: str, original: str, translated: str):
    """Save original and translated RSS to local directory."""
    feed_dir = os.path.join(base_dir, "archive", date, feed_key)
    os.makedirs(feed_dir, exist_ok=True)

    original_path = os.path.join(feed_dir, "original.xml")
    translated_path = os.path.join(feed_dir, "translated.xml")

    with open(original_path, "w", encoding="utf-8") as f:
        f.write(original)

    with open(translated_path, "w", encoding="utf-8") as f:
        f.write(translated)

    print(f"    Saved to: {feed_dir}", file=sys.stderr)


def upload_to_r2(s3_client, content: str, key: str, config: dict):
    """Upload content to R2 bucket."""
    bucket = config.get("r2", {}).get("bucket", "rss")
    s3_client.put_object(
        Bucket=bucket,
        Key=key,
        Body=content.encode("utf-8"),
        ContentType="application/rss+xml; charset=utf-8",
    )
    print(f"    Uploaded: {key}", file=sys.stderr)


def process_feed(
    feed: dict,
    config: dict,
    limit: int,
    s3_client,
    base_dir: str,
    date: str,
    full_mode: bool = False,
    max_db_items: int = 100,
    mode_override: str = None,
):
    """Process a single feed: translate, save, and upload.

    If full_mode=False (default), uses progressive/incremental translation.
    Returns dict with: feed_key, source, status, fetched, new_items, existing, elapsed, error.
    """
    feed_key = feed["key"]
    # Set thread-local feed tag for prefixed logging
    set_feed_tag(feed_key)
    source = feed.get("source", "rss")
    start = time.time()

    try:
        if full_mode:
            original, translated = translate_feed(feed, config, limit, mode_override)
            elapsed = time.time() - start
            if translated:
                save_local(base_dir, date, feed_key, original, translated)
                if s3_client:
                    upload_to_r2(s3_client, translated, f"{feed_key}.xml", config)
                write_feed_log(
                    date, feed_key, feed["name"], source, "success", 0, 0, 0, elapsed
                )
                return {
                    "feed_key": feed_key,
                    "source": source,
                    "status": "success",
                    "fetched": 0,
                    "new_items": 0,
                    "existing": 0,
                    "elapsed": elapsed,
                }
            write_feed_log(
                date, feed_key, feed["name"], source, "skipped", 0, 0, 0, elapsed
            )
            return {
                "feed_key": feed_key,
                "source": source,
                "status": "skipped",
                "fetched": 0,
                "new_items": 0,
                "existing": 0,
                "elapsed": elapsed,
            }
        else:
            original, translated, stats = translate_feed_progressive(
                feed, config, limit, max_db_items, mode_override
            )
            elapsed = time.time() - start
            if translated:
                save_local(base_dir, date, feed_key, original, translated)
                if s3_client:
                    upload_to_r2(s3_client, translated, f"{feed_key}.xml", config)
                write_feed_log(
                    date,
                    feed_key,
                    feed["name"],
                    source,
                    "success",
                    stats.get("fetched", 0),
                    stats.get("new_items", 0),
                    stats.get("existing", 0),
                    elapsed,
                )
                return {
                    "feed_key": feed_key,
                    "source": source,
                    "status": "success",
                    "fetched": stats.get("fetched", 0),
                    "new_items": stats.get("new_items", 0),
                    "existing": stats.get("existing", 0),
                    "elapsed": elapsed,
                }
            write_feed_log(
                date,
                feed_key,
                feed["name"],
                source,
                "skipped",
                0,
                0,
                stats.get("total_items", 0),
                elapsed,
            )
            return {
                "feed_key": feed_key,
                "source": source,
                "status": "skipped",
                "fetched": 0,
                "new_items": 0,
                "existing": stats.get("total_items", 0),
                "elapsed": elapsed,
            }
    except Exception as e:
        elapsed = time.time() - start
        write_feed_log(
            date, feed_key, feed["name"], source, "failed", 0, 0, 0, elapsed, str(e)
        )
        return {
            "feed_key": feed_key,
            "source": source,
            "status": "failed",
            "fetched": 0,
            "new_items": 0,
            "existing": 0,
            "elapsed": elapsed,
            "error": str(e),
        }


def main():
    parser = argparse.ArgumentParser(description="Translate RSS feeds and upload to R2")
    parser.add_argument(
        "--feeds",
        default=DEFAULT_FEEDS_FILE,
        help=f"Path to feeds TOML file (default: {DEFAULT_FEEDS_FILE})",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Max items per feed (0=all, default: 0)",
    )
    parser.add_argument(
        "--only",
        type=str,
        default=None,
        help="Comma-separated feed keys to process (e.g., bbc_asia,smh_world)",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=4,
        help="Number of parallel workers (default: 4)",
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="Force full re-translation (ignore existing DB, translate all items)",
    )
    parser.add_argument(
        "--max-db-items",
        type=int,
        default=100,
        help="Max items to keep in JSON database per feed (default: 100, 0=unlimited)",
    )
    parser.add_argument(
        "--inspect",
        action="store_true",
        help="Re-analyze scraper feed site structures and update profiles",
    )
    parser.add_argument(
        "--feed-type",
        choices=["all", "rss", "scraper"],
        default="all",
        help="Filter feeds by type: all (default), rss (standard RSS only), scraper (sitemap+html only)",
    )
    parser.add_argument(
        "--mode",
        choices=["both", "title", "summary"],
        default=None,
        help='Translation mode override: "both" = title+description, "title" = title only, "summary" = 50-char Chinese summary. Default: use per-feed setting from feeds.toml, fallback to "both".',
    )
    args = parser.parse_args()

    # Parse only keys
    only_keys = None
    if args.only:
        only_keys = [k.strip() for k in args.only.split(",") if k.strip()]

    # Load config and feeds
    config = translator.load_config()
    feeds = load_feeds(args.feeds, only_keys)

    # Filter by feed type
    if args.feed_type == "rss":
        feeds = [f for f in feeds if f.get("source", "rss") == "rss"]
    elif args.feed_type == "scraper":
        feeds = [f for f in feeds if f.get("source", "rss") in ("sitemap", "html")]

    if not feeds:
        print("No feeds found to process.", file=sys.stderr)
        sys.exit(1)
    print(
        f"Loaded {len(feeds)} feeds to process (type={args.feed_type})", file=sys.stderr
    )

    # Handle --inspect: re-analyze scraper feed site structures
    if args.inspect:
        for feed in feeds:
            if feed.get("source") in ("sitemap", "html"):
                url = feed.get("url", feed.get("sitemap_url", ""))
                site_name = feed.get("site_profile", feed["key"])
                print(f"\nInspecting: {feed['name']} ({url})", file=sys.stderr)
                profile = scraper.inspect_site(url)
                scraper.save_site_profile(site_name, profile)
        print("\nInspection complete.", file=sys.stderr)
        return

    # Setup R2 client and local directory
    s3_client = get_r2_client(config)
    if s3_client:
        print("R2 client configured", file=sys.stderr)
    else:
        print("R2 client not configured (skipping uploads)", file=sys.stderr)

    date = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    # Process feeds
    feed_results = []

    if len(feeds) == 1:
        # Single feed: process directly
        result = process_feed(
            feeds[0],
            config,
            args.limit,
            s3_client,
            SCRIPT_DIR,
            date,
            full_mode=args.full,
            max_db_items=args.max_db_items,
            mode_override=args.mode,
        )
        feed_results.append(result)
    else:
        # Multiple feeds: process in parallel with delay
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            futures = []
            for i, feed in enumerate(feeds):
                if i > 0:
                    time.sleep(2)  # Delay between starts
                future = executor.submit(
                    process_feed,
                    feed,
                    config,
                    args.limit,
                    s3_client,
                    SCRIPT_DIR,
                    date,
                    full_mode=args.full,
                    max_db_items=args.max_db_items,
                    mode_override=args.mode,
                )
                futures.append(future)

            for future in as_completed(futures):
                feed_results.append(future.result())

    # Write summary log
    write_summary_log(date, feed_results)

    # Summary
    success = sum(1 for r in feed_results if r["status"] == "success")
    failed = sum(1 for r in feed_results if r["status"] == "failed")
    skipped = sum(1 for r in feed_results if r["status"] == "skipped")
    total_new_items = sum(r.get("new_items", 0) for r in feed_results)
    elapsed = sum(r.get("elapsed", 0) for r in feed_results)
    print(
        f"\nDone: {success} succeeded, {failed} failed, {skipped} skipped",
        file=sys.stderr,
    )
    if not args.full:
        print(f"New items translated: {total_new_items}", file=sys.stderr)
    print(f"Time: {elapsed:.1f}s", file=sys.stderr)
    print(f"Logs: archive/logs/{date}/", file=sys.stderr)


if __name__ == "__main__":
    main()
