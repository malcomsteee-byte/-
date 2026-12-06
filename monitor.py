#!/usr/bin/env python3
"""Public Opinion Monitor.

A small, dependency-free tool that collects the latest headlines from a
handful of public RSS news feeds, groups them into topics by keyword
matching, and writes a short Markdown briefing (plus an optional
standalone HTML page) with an extractive summary per topic.

Everything runs on the Python standard library only. No API keys, no
accounts, no paid services — it only reads public RSS feeds.

Usage:
    python3 monitor.py                 # writes briefing.md + briefing.html
    python3 monitor.py --out briefs/   # write outputs into a folder
    python3 monitor.py --format md     # Markdown only
    python3 monitor.py --config my.json
"""

import argparse
import html
import json
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from xml.etree import ElementTree as ET

USER_AGENT = "public-opinion-monitor/1.0"
OTHER_TOPIC = "Other"

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")


def clean_text(text):
    """Strip HTML tags, unescape entities, collapse whitespace."""
    if not text:
        return ""
    text = TAG_RE.sub(" ", text)
    text = html.unescape(text)
    return WS_RE.sub(" ", text).strip()


def first_sentence(text):
    """Return the first sentence of a text (extractive summary unit)."""
    text = clean_text(text)
    if not text:
        return ""
    parts = SENTENCE_RE.split(text)
    return parts[0].strip()


def load_config(path):
    with open(path, encoding="utf-8") as f:
        config = json.load(f)
    if not config.get("feeds"):
        raise ValueError("config has no feeds")
    if not config.get("topics"):
        raise ValueError("config has no topics")
    return config


def fetch_feed(name, url, timeout=20):
    """Fetch one RSS feed; return a list of item dicts.

    A failing feed never aborts the run — it is reported and skipped.
    """
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = response.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        print(f"  ! {name}: fetch failed ({exc})", file=sys.stderr)
        return []
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        print(f"  ! {name}: not valid XML ({exc})", file=sys.stderr)
        return []

    items = []
    for node in root.iter("item"):
        title = clean_text(node.findtext("title"))
        link = (node.findtext("link") or "").strip()
        description = node.findtext("description") or ""
        if not title or not link:
            continue
        items.append({
            "title": title,
            "link": link,
            "description": clean_text(description),
            "source": name,
        })
    return items


def compile_topics(topics):
    """Pre-compile one word-boundary regex per topic for keyword matching."""
    compiled = []
    for topic in topics:
        patterns = []
        for keyword in topic["keywords"]:
            # \b keeps short words like "tech" from matching "technology"
            # inside other words, and "war" from matching "award".
            patterns.append(r"\b" + re.escape(keyword.lower()) + r"\b")
        compiled.append((topic["name"], re.compile("|".join(patterns))))
    return compiled


def classify(item, compiled_topics):
    """Return the first topic whose keywords match the item, else Other."""
    text = (item["title"] + " " + item["description"]).lower()
    for name, pattern in compiled_topics:
        if pattern.search(text):
            return name
    return OTHER_TOPIC


def shorten(sentence, limit=300):
    """Truncate a very long sentence at a word boundary."""
    if len(sentence) <= limit:
        return sentence
    cut = sentence[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:") + " …"


def build_briefing(items, config):
    """Group items by topic and build one extractive summary per topic."""
    compiled = compile_topics(config["topics"])
    grouped = {}
    for item in items:
        grouped.setdefault(classify(item, compiled), []).append(item)

    # Keep topics in config order, with "Other" last.
    ordered = [t["name"] for t in config["topics"] if t["name"] in grouped]
    if OTHER_TOPIC in grouped:
        ordered.append(OTHER_TOPIC)

    limit = config.get("max_items_per_topic", 8)
    max_sentences = config.get("max_summary_sentences", 3)
    patterns = dict(compiled)
    sections = []
    for name in ordered:
        topic_items = grouped[name][:limit]
        # Prefer summary sentences that actually contain a topic keyword;
        # fall back to the lead sentence of the remaining stories.
        on_topic, off_topic = [], []
        for item in topic_items:
            sentence = first_sentence(item["description"])
            if len(sentence) < 20:  # stub descriptions like "Comments"
                sentence = item["title"]
            sentence = shorten(sentence)
            if not sentence:
                continue
            bucket = on_topic if patterns.get(name) and patterns[name].search(sentence.lower()) else off_topic
            if sentence not in on_topic and sentence not in off_topic:
                bucket.append(sentence)
        summary = (on_topic + off_topic)[:max_sentences]
        sections.append({"topic": name, "items": topic_items, "summary": summary})
    return sections


def render_markdown(sections, total_items, generated_at):
    lines = [
        "# Public Opinion Briefing",
        "",
        f"Generated: {generated_at}  |  Headlines collected: {total_items}",
        "",
    ]
    for section in sections:
        lines.append(f"## {section['topic']} ({len(section['items'])})")
        lines.append("")
        for sentence in section["summary"]:
            lines.append(f"> {sentence}")
        if section["summary"]:
            lines.append("")
        for item in section["items"]:
            lines.append(f"- [{item['title']}]({item['link']}) — {item['source']}")
        lines.append("")
    return "\n".join(lines)


def render_html(sections, total_items, generated_at):
    parts = [
        "<!DOCTYPE html>",
        "<html lang=\"en\"><head><meta charset=\"utf-8\">",
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">",
        "<title>Public Opinion Briefing</title>",
        "<style>body{font-family:system-ui,sans-serif;max-width:760px;margin:2em auto;"
        "padding:0 1em;line-height:1.6}blockquote{border-left:3px solid #888;"
        "margin:.5em 0;padding-left:1em;color:#444}h2{border-bottom:1px solid #ddd;"
        "padding-bottom:.2em}li{margin:.3em 0}</style></head><body>",
        "<h1>Public Opinion Briefing</h1>",
        f"<p>Generated: {html.escape(generated_at)} &nbsp;|&nbsp; "
        f"Headlines collected: {total_items}</p>",
    ]
    for section in sections:
        parts.append(f"<h2>{html.escape(section['topic'])} "
                     f"({len(section['items'])})</h2>")
        for sentence in section["summary"]:
            parts.append(f"<blockquote>{html.escape(sentence)}</blockquote>")
        parts.append("<ul>")
        for item in section["items"]:
            parts.append(
                f"<li><a href=\"{html.escape(item['link'], quote=True)}\">"
                f"{html.escape(item['title'])}</a> — "
                f"{html.escape(item['source'])}</li>"
            )
        parts.append("</ul>")
    parts.append("</body></html>")
    return "\n".join(parts)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build a public-opinion briefing from RSS feeds.")
    parser.add_argument("--config", default="config.json", help="path to config file")
    parser.add_argument("--out", default=".", help="output directory")
    parser.add_argument("--format", choices=["md", "html", "both"], default="both",
                        help="output format(s)")
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: cannot load config {args.config}: {exc}", file=sys.stderr)
        return 1

    all_items = []
    seen_links = set()
    for feed in config["feeds"]:
        print(f"Fetching {feed['name']} ...")
        for item in fetch_feed(feed["name"], feed["url"]):
            if item["link"] in seen_links:
                continue
            seen_links.add(item["link"])
            all_items.append(item)

    if not all_items:
        print("error: no headlines collected from any feed", file=sys.stderr)
        return 1

    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    sections = build_briefing(all_items, config)

    import os
    os.makedirs(args.out, exist_ok=True)
    written = []
    if args.format in ("md", "both"):
        path = os.path.join(args.out, "briefing.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write(render_markdown(sections, len(all_items), generated_at))
        written.append(path)
    if args.format in ("html", "both"):
        path = os.path.join(args.out, "briefing.html")
        with open(path, "w", encoding="utf-8") as f:
            f.write(render_html(sections, len(all_items), generated_at))
        written.append(path)

    print(f"Collected {len(all_items)} headlines from {len(config['feeds'])} feeds.")
    for section in sections:
        print(f"  {section['topic']}: {len(section['items'])}")
    for path in written:
        print(f"Wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
