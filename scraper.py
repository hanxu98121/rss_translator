#!/usr/bin/env python3
"""
Web Scraper → RSS Feed Generator

Scrapes websites that don't provide RSS feeds and generates RSS XML
compatible with the existing rss_translator pipeline.

Data sources:
    sitemap  — Parse XML news-sitemap (e.g. Reuters)
    html     — Scrape HTML with BeautifulSoup + CSS selectors (e.g. CNN)

Usage:
    python scraper.py --feed-key reuters_news --limit 10
    python scraper.py --feed-key cnn_world --limit 5 --scrape-only
    python scraper.py --feed-key cnn_world --inspect  # Re-analyze site structure
"""

import argparse
import json
import os
import sys
import time
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SITES_DIR = os.path.join(SCRIPT_DIR, "archive", "sites")

# Well-known site profiles (shipped with the tool)
BUILTIN_PROFILES = {
    "reuters": {
        "source": "sitemap",
        "sitemap_url": "https://www.reuters.com/arc/outboundfeeds/news-sitemap/?outputType=xml",
    },
    "cnn": {
        "source": "html",
        "url": "https://edition.cnn.com/",
        "engine": "bs4",
        "item_selector": "li.card, div.card",
        "title_selector": "span.container__headline-text",
        "link_attr": "data-open-link",
        "link_prefix": "https://www.cnn.com",
        "description_selector": "div.container__description",
    },
}


def load_site_profile(name: str) -> Optional[dict]:
    """Load a site profile by name. Checks archive/sites/ first, then built-in profiles."""
    json_path = os.path.join(SITES_DIR, f"{name}.json")
    if os.path.exists(json_path):
        try:
            with open(json_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError) as e:
            print(
                f"Warning: Could not load site profile {json_path}: {e}",
                file=sys.stderr,
            )

    if name in BUILTIN_PROFILES:
        return BUILTIN_PROFILES[name]

    return None


def save_site_profile(name: str, profile: dict) -> None:
    """Save a site profile to archive/sites/."""
    os.makedirs(SITES_DIR, exist_ok=True)
    json_path = os.path.join(SITES_DIR, f"{name}.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(profile, f, indent=2, ensure_ascii=False)
    print(f"  Site profile saved: {json_path}", file=sys.stderr)


def fetch_url(url: str, timeout: int = 30) -> str:
    """Fetch URL content with a browser-like User-Agent."""
    try:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.read().decode("utf-8")
    except urllib.error.URLError as e:
        print(f"Error fetching URL {url}: {e}", file=sys.stderr)
        raise


def parse_sitemap(sitemap_url: str, limit: int = 0) -> list:
    """Parse a Google news-sitemap XML and return item dicts.

    Args:
        sitemap_url: URL to the news-sitemap XML
        limit: Max items to return (0 = all)

    Returns list of dicts with: title, link, pub_date, image_url, description
    """
    print(f"  Fetching sitemap: {sitemap_url}", file=sys.stderr)
    xml_content = fetch_url(sitemap_url, timeout=60)

    ns = {
        "sm": "http://www.sitemaps.org/schemas/sitemap/0.9",
        "news": "http://www.google.com/schemas/sitemap-news/0.9",
        "image": "http://www.google.com/schemas/sitemap-image/1.1",
    }

    try:
        root = ET.fromstring(xml_content)
    except ET.ParseError as e:
        print(f"Error parsing sitemap XML: {e}", file=sys.stderr)
        return []

    items = []
    for url_elem in root.findall("sm:url", ns):
        loc = url_elem.find("sm:loc", ns)
        lastmod = url_elem.find("sm:lastmod", ns)
        news = url_elem.find("news:news", ns)
        image = url_elem.find("image:image", ns)

        title = ""
        pub_date = ""
        if news is not None:
            title_elem = news.find("news:title", ns)
            if title_elem is not None and title_elem.text:
                title = title_elem.text
            date_elem = news.find("news:publication_date", ns)
            if date_elem is not None and date_elem.text:
                pub_date = date_elem.text

        link = loc.text if loc is not None and loc.text else ""
        image_url = ""
        description = ""
        if image is not None:
            image_loc = image.find("image:loc", ns)
            image_caption = image.find("image:caption", ns)
            if image_loc is not None and image_loc.text:
                image_url = image_loc.text
            if image_caption is not None and image_caption.text:
                description = image_caption.text

        if title and link:
            items.append(
                {
                    "title": title,
                    "link": link,
                    "description": description,
                    "pub_date": pub_date
                    or (lastmod.text if lastmod is not None else ""),
                    "image_url": image_url,
                }
            )

    print(f"  Parsed {len(items)} items from sitemap", file=sys.stderr)
    if limit > 0:
        items = items[:limit]
    return items


def scrape_html(url: str, site_profile: dict, limit: int = 0) -> list:
    """Scrape an HTML page using CSS selectors from a site profile.

    Args:
        url: Page URL to scrape
        site_profile: Dict with CSS selectors (item_selector, title_selector, etc.)
        limit: Max items to return (0 = all)

    Returns list of dicts with: title, link, description
    """
    print(f"  Scraping HTML: {url}", file=sys.stderr)
    html_content = fetch_url(url)
    soup = BeautifulSoup(html_content, "lxml")

    item_selector = site_profile.get("item_selector", "article")
    title_selector = site_profile.get("title_selector", "h2")
    link_attr = site_profile.get("link_attr", "href")
    link_prefix = site_profile.get("link_prefix", "")
    description_selector = site_profile.get("description_selector", "")
    exclude_selector = site_profile.get("exclude_selector", "")

    cards = soup.select(item_selector)

    # Exclude items that are inside an excluded parent container
    if exclude_selector:
        exclude_parents = set()
        for ep in soup.select(exclude_selector):
            exclude_parents.add(ep)
            for desc in ep.descendants:
                if hasattr(desc, "get"):
                    exclude_parents.add(desc)
        cards = [c for c in cards if c not in exclude_parents]
    print(
        f"  Found {len(cards)} items with selector '{item_selector}'", file=sys.stderr
    )

    items = []
    seen_links = set()
    for card in cards:
        title_elem = card.select_one(title_selector)
        if not title_elem:
            continue
        title = title_elem.get_text(strip=True)
        if not title:
            continue

        # Extract link
        if link_attr == "href":
            link_tag = card.select_one("a[href]")
            link = link_tag["href"] if link_tag and link_tag.has_attr("href") else ""
        else:
            link = card.get(link_attr, "")

        if link and not link.startswith("http"):
            link = urljoin(link_prefix, link)

        # Deduplicate by link
        if link in seen_links:
            continue
        seen_links.add(link)

        # Extract description (optional)
        description = ""
        if description_selector:
            desc_elem = card.select_one(description_selector)
            if desc_elem:
                description = desc_elem.get_text(strip=True)

        items.append(
            {
                "title": title,
                "link": link,
                "description": description,
            }
        )

    print(f"  Extracted {len(items)} unique items", file=sys.stderr)
    if limit > 0:
        items = items[:limit]
    return items


def inspect_site(url: str) -> dict:
    """Analyze a website's DOM structure and generate a site profile.

    Automatically detects common article patterns and suggests CSS selectors.

    Args:
        url: Page URL to analyze

    Returns dict with suggested site profile
    """
    print(f"  Inspecting site: {url}", file=sys.stderr)
    html_content = fetch_url(url)
    soup = BeautifulSoup(html_content, "lxml")

    profile = {
        "source": "html",
        "url": url,
        "engine": "bs4",
    }

    # Try common article card patterns
    patterns = [
        ("li.card", "span.container__headline-text", "data-open-link"),
        ("article", "h2 a", "href"),
        ("div.article", "h2 a", "href"),
        ("li.story", "a", "href"),
        ("div.post", "h2 a", "href"),
        ("tr.athing", "span.titleline a", "href"),
    ]

    best_pattern = None
    best_count = 0
    for item_sel, title_sel, link_method in patterns:
        cards = soup.select(item_sel)
        if len(cards) > best_count:
            # Verify that title elements exist inside cards
            has_titles = sum(1 for c in cards if c.select_one(title_sel))
            if has_titles > best_count * 0.5:
                best_count = len(cards)
                best_pattern = (item_sel, title_sel, link_method)

    if best_pattern:
        item_sel, title_sel, link_method = best_pattern
        profile["item_selector"] = item_sel
        profile["title_selector"] = title_sel
        profile["link_attr"] = link_method

        # Determine link prefix
        if link_method != "href":
            profile["link_prefix"] = url.split("/", 3)[:3]
            profile["link_prefix"] = "/".join(profile["link_prefix"])

        # Try to find a description selector
        desc_candidates = [
            "div.container__description",
            "p.summary",
            "p.description",
            ".excerpt",
            ".snippet",
        ]
        for desc_sel in desc_candidates:
            if soup.select_one(desc_sel):
                profile["description_selector"] = desc_sel
                break

        print(
            f"  Detected pattern: {item_sel} (found {best_count} items)",
            file=sys.stderr,
        )
    else:
        print(
            "  Could not auto-detect article pattern. Manual config needed.",
            file=sys.stderr,
        )

    return profile


def build_rss_xml(items: list, channel_title: str = "Scraped Feed") -> str:
    """Build an RSS 2.0 XML string from a list of item dicts.

    Args:
        items: List of dicts with title, link, description, pub_date
        channel_title: Title for the RSS channel

    Returns RSS XML as string
    """
    root = ET.Element("rss", version="2.0")
    channel = ET.SubElement(root, "channel")
    ET.SubElement(channel, "title").text = channel_title
    ET.SubElement(channel, "link").text = ""
    ET.SubElement(channel, "description").text = f"Scraped RSS feed - {channel_title}"
    ET.SubElement(channel, "lastBuildDate").text = datetime.now(timezone.utc).strftime(
        "%a, %d %b %Y %H:%M:%S +0000"
    )

    for item in items:
        item_elem = ET.SubElement(channel, "item")
        ET.SubElement(item_elem, "title").text = item.get("title", "")
        ET.SubElement(item_elem, "link").text = item.get("link", "")
        ET.SubElement(item_elem, "description").text = item.get("description", "")
        if item.get("pub_date"):
            ET.SubElement(item_elem, "pubDate").text = item["pub_date"]

    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="unicode", xml_declaration=True)


def scrape_feed(feed_config: dict, limit: int = 0) -> list:
    """Scrape a feed based on its configuration.

    Args:
        feed_config: Dict from feeds.toml with source, url, site_profile, etc.
        limit: Max items (0 = all)

    Returns list of item dicts with title, link, description
    """
    source = feed_config.get("source", "html")
    site_profile_name = feed_config.get("site_profile", "")

    if source == "sitemap":
        sitemap_url = feed_config.get("sitemap_url", "")
        if not sitemap_url:
            print(
                "Error: sitemap_url not specified for sitemap source", file=sys.stderr
            )
            return []
        return parse_sitemap(sitemap_url, limit)

    elif source == "html":
        url = feed_config.get("url", "")
        if not url:
            print("Error: url not specified for html source", file=sys.stderr)
            return []

        # Load site profile
        if site_profile_name:
            profile = load_site_profile(site_profile_name)
            if not profile:
                print(
                    f"Error: site profile '{site_profile_name}' not found",
                    file=sys.stderr,
                )
                return []
        else:
            # Use inline config from feeds.toml
            profile = feed_config

        return scrape_html(url, profile, limit)

    else:
        print(f"Error: unknown source type '{source}'", file=sys.stderr)
        return []


def main():
    parser = argparse.ArgumentParser(
        description="Scrape websites and generate RSS feeds"
    )
    parser.add_argument("--feed-key", required=True, help="Feed key from feeds.toml")
    parser.add_argument("--limit", type=int, default=0, help="Max items (0=all)")
    parser.add_argument(
        "--scrape-only", action="store_true", help="Only generate RSS, don't translate"
    )
    parser.add_argument(
        "--inspect", action="store_true", help="Re-analyze site structure"
    )
    args = parser.parse_args()

    # Load feeds.toml
    feeds_path = os.path.join(SCRIPT_DIR, "feeds.toml")
    try:
        import tomllib

        with open(feeds_path, "rb") as f:
            data = tomllib.load(f)
    except Exception as e:
        print(f"Error loading feeds.toml: {e}", file=sys.stderr)
        sys.exit(1)

    feed_config = data.get("feeds", {}).get(args.feed_key)
    if not feed_config:
        print(f"Error: feed '{args.feed_key}' not found in feeds.toml", file=sys.stderr)
        sys.exit(1)

    if args.inspect:
        url = feed_config.get("url", feed_config.get("sitemap_url", ""))
        if not url:
            print("Error: no URL specified for inspection", file=sys.stderr)
            sys.exit(1)
        profile = inspect_site(url)
        site_name = feed_config.get("site_profile", args.feed_key)
        save_site_profile(site_name, profile)
        print(f"\nSite profile updated for '{site_name}'", file=sys.stderr)
        return

    # Scrape
    print(f"Scraping: {feed_config.get('name', args.feed_key)}", file=sys.stderr)
    items = scrape_feed(feed_config, args.limit)

    if not items:
        print("No items found.", file=sys.stderr)
        sys.exit(1)

    print(f"Total items: {len(items)}", file=sys.stderr)

    if args.scrape_only:
        # Generate RSS and print to stdout
        rss_xml = build_rss_xml(items, feed_config.get("name", args.feed_key))
        print(rss_xml)
        # Also save to file
        output_file = os.path.join(SCRIPT_DIR, f"{args.feed_key}_scraped.xml")
        with open(output_file, "w", encoding="utf-8") as f:
            f.write(rss_xml)
        print(f"Saved to: {output_file}", file=sys.stderr)


if __name__ == "__main__":
    main()
