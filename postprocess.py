#!/usr/bin/env python3
"""
Post-processing plugins for translated RSS feeds.

Each plugin is a function registered via the @register decorator.
Feeds can specify which plugins to run via the `postprocess` list in feeds.toml.

Usage:
    from postprocess import run_postprocess
    xml = run_postprocess(xml, ["copy_desc_to_itunes", "copy_desc_to_content_encoded"])

To add a new plugin:
    @register("my_plugin")
    def _my_plugin(xml_content: str, feed_key: str = "") -> str:
        # modify xml_content
        return xml_content
"""

import sys
import xml.etree.ElementTree as ET
from typing import Callable

# Registry of postprocessor functions
_processors: dict[str, Callable] = {}


def register(name: str) -> Callable:
    """Decorator to register a postprocessor function by name."""

    def decorator(func: Callable) -> Callable:
        _processors[name] = func
        return func

    return decorator


def run_postprocess(xml_content: str, steps: list, feed_key: str = "") -> str:
    """Run postprocessing steps in order.

    Args:
        xml_content: The translated RSS XML string.
        steps: List of processor names to run.
        feed_key: Feed identifier for logging.

    Returns:
        Processed XML string.
    """
    if not steps:
        return xml_content

    tag = f"[{feed_key}] " if feed_key else ""

    # Register namespaces to preserve them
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

    for step_name in steps:
        if step_name in _processors:
            print(f"  {tag}Postprocess: {step_name}", file=sys.stderr)
            xml_content = _processors[step_name](xml_content, feed_key)
        else:
            print(
                f"  {tag}Warning: unknown postprocessor '{step_name}', skipping",
                file=sys.stderr,
            )

    return xml_content


def list_processors() -> list:
    """Return list of registered processor names."""
    return list(_processors.keys())


# =====================================================================
# Postprocessors
# =====================================================================


@register("copy_desc_to_itunes")
def _copy_desc_to_itunes(xml_content: str, feed_key: str = "") -> str:
    """Copy translated <description> to <itunes:summary> for each item.

    Useful for podcast feeds where iTunes apps read itunes:summary
    instead of description.
    """
    root = ET.fromstring(xml_content)

    for item in root.findall(".//item"):
        desc_elem = item.find("description")
        if desc_elem is None or not desc_elem.text:
            continue

        itunes_summary = item.find("{http://www.itunes.com/dtds/podcast-1.0.dtd}summary")
        if itunes_summary is None:
            itunes_summary = ET.SubElement(
                item, "{http://www.itunes.com/dtds/podcast-1.0.dtd}summary"
            )
        itunes_summary.text = desc_elem.text

    ET.indent(root, space="    ")
    return ET.tostring(root, encoding="unicode", xml_declaration=True)


@register("copy_desc_to_content_encoded")
def _copy_desc_to_content_encoded(xml_content: str, feed_key: str = "") -> str:
    """Copy translated <description> to <content:encoded> for each item.

    Wraps the description in a <p> tag for HTML formatting.
    Useful for podcast feeds and readers that use content:encoded.
    """
    root = ET.fromstring(xml_content)
    content_ns = "{http://purl.org/rss/1.0/modules/content/}"

    for item in root.findall(".//item"):
        desc_elem = item.find("description")
        if desc_elem is None or not desc_elem.text:
            continue

        content_elem = item.find(f"{content_ns}encoded")
        if content_elem is None:
            content_elem = ET.SubElement(item, f"{content_ns}encoded")
        content_elem.text = f"<p>{desc_elem.text}</p>"

    ET.indent(root, space="    ")
    return ET.tostring(root, encoding="unicode", xml_declaration=True)
