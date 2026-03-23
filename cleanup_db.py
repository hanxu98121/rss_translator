#!/usr/bin/env python3
"""
Clean up translated JSON databases by removing oldest items when count exceeds threshold.

Usage:
    python cleanup_db.py [--threshold N] [--only FEED_KEYS] [--dry-run]
"""

import argparse
import json
import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ARCHIVE_DIR = os.path.join(SCRIPT_DIR, "archive")


def get_all_feed_keys() -> list:
    """Get all feed keys from archive directory."""
    feeds = []
    if not os.path.exists(ARCHIVE_DIR):
        return feeds
    for entry in os.listdir(ARCHIVE_DIR):
        json_path = os.path.join(ARCHIVE_DIR, entry, "translated.json")
        if os.path.isfile(json_path):
            feeds.append(entry)
    return sorted(feeds)


def cleanup_feed(feed_key: str, threshold: int, dry_run: bool = False) -> dict:
    """Clean up a single feed's JSON database.

    Returns dict with {"feed_key", "before", "after", "removed"}.
    """
    json_path = os.path.join(ARCHIVE_DIR, feed_key, "translated.json")
    if not os.path.exists(json_path):
        return {"feed_key": feed_key, "before": 0, "after": 0, "removed": 0}

    try:
        with open(json_path, "r", encoding="utf-8") as f:
            db = json.load(f)
    except (json.JSONDecodeError, IOError) as e:
        print(f"  Error reading {json_path}: {e}", file=sys.stderr)
        return {"feed_key": feed_key, "before": 0, "after": 0, "removed": 0}

    items = db.get("items", [])
    before = len(items)

    if before <= threshold:
        return {"feed_key": feed_key, "before": before, "after": before, "removed": 0}

    # Keep only the most recent items
    db["items"] = items[:threshold]
    after = len(db["items"])
    removed = before - after

    if not dry_run:
        try:
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(db, f, ensure_ascii=False, indent=2)
        except IOError as e:
            print(f"  Error writing {json_path}: {e}", file=sys.stderr)
            return {
                "feed_key": feed_key,
                "before": before,
                "after": before,
                "removed": 0,
            }

    return {"feed_key": feed_key, "before": before, "after": after, "removed": removed}


def main():
    parser = argparse.ArgumentParser(description="Clean up translated JSON databases")
    parser.add_argument(
        "--threshold",
        type=int,
        default=150,
        help="Max items to keep per feed (default: 150)",
    )
    parser.add_argument(
        "--only",
        type=str,
        default=None,
        help="Comma-separated feed keys to clean (default: all feeds)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be removed without making changes",
    )
    args = parser.parse_args()

    # Parse only keys
    only_keys = None
    if args.only:
        only_keys = [k.strip() for k in args.only.split(",") if k.strip()]

    # Get feeds to clean
    if only_keys:
        feeds = only_keys
    else:
        feeds = get_all_feed_keys()

    if not feeds:
        print("No feeds found in archive.", file=sys.stderr)
        sys.exit(1)

    print(
        f"Processing {len(feeds)} feeds (threshold: {args.threshold})", file=sys.stderr
    )
    if args.dry_run:
        print("DRY RUN - no changes will be made\n", file=sys.stderr)

    # Process feeds
    total_before = 0
    total_after = 0
    total_removed = 0

    for feed_key in feeds:
        result = cleanup_feed(feed_key, args.threshold, args.dry_run)
        before = result["before"]
        after = result["after"]
        removed = result["removed"]

        total_before += before
        total_after += after
        total_removed += removed

        if removed > 0:
            status = "would remove" if args.dry_run else "removed"
            print(
                f"  {feed_key}: {before} -> {after} ({status} {removed} oldest items)",
                file=sys.stderr,
            )
        else:
            print(f"  {feed_key}: {before} items (no cleanup needed)", file=sys.stderr)

    # Summary
    print(f"\nSummary:", file=sys.stderr)
    print(f"  Total items before: {total_before}", file=sys.stderr)
    print(f"  Total items after:  {total_after}", file=sys.stderr)
    action = "Would remove" if args.dry_run else "Removed"
    print(f"  {action}: {total_removed} oldest items", file=sys.stderr)


if __name__ == "__main__":
    main()
