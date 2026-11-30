#!/usr/bin/env python3
"""Send PostgreSQL 19 research experiment notifications to Discord via Webhook."""

import argparse
import datetime
import json
import os
import sys
import time
import urllib.error
import urllib.request

STATUS_COLORS = {
    "champion": 0x2ECC71,
    "discarded": 0xE67E22,
    "error": 0xE74C3C,
    "info": 0x3498DB,
}

MAX_DESC_CHARS = 3850
MAX_EMBEDS_PER_POST = 5
MAX_CHARS_PER_POST = 5500


def parse_args():
    parser = argparse.ArgumentParser(
        description="Send single or multi-embed experiment summaries to a Discord Webhook."
    )
    parser.add_argument(
        "--title",
        default="",
        help="Embed title (required unless --sections-json is provided, max 256 chars)",
    )
    summary_group = parser.add_mutually_exclusive_group()
    summary_group.add_argument("--summary", default="", help="Markdown summary text")
    summary_group.add_argument(
        "--summary-file", help="Path to a file containing the markdown summary"
    )
    parser.add_argument(
        "--status",
        choices=sorted(STATUS_COLORS.keys()),
        default="info",
        help="Notification status determining embed color",
    )
    parser.add_argument("--exp", default="", help="Optional experiment code")
    parser.add_argument(
        "--metrics",
        action="append",
        default=[],
        help="Repeatable metric field in Key=Value format (max 10)",
    )
    parser.add_argument(
        "--sections-json",
        default="",
        help="Path to JSON file with sections list or {'embeds': [...]} for detailed multi-embed reports",
    )
    args = parser.parse_args()
    if not args.sections_json and not args.title.strip():
        parser.error("--title is required when --sections-json is not used")
    return args


def build_fields(exp_code, metric_items):
    fields = []
    if exp_code:
        fields.append(
            {
                "name": "Experimento",
                "value": exp_code[:1024],
                "inline": True,
            }
        )
    for item in metric_items[:10]:
        if "=" in item:
            key, val = item.split("=", 1)
        else:
            key, val = "Métrica", item
        key = key.strip()[:256] or "Métrica"
        val = val.strip()[:1024] or "-"
        fields.append({"name": key, "value": val, "inline": True})
    return fields


def split_text_chunks(text, limit=MAX_DESC_CHARS):
    text = (text or "").strip()
    if not text:
        return [""]
    if len(text) <= limit:
        return [text]

    chunks = []
    current = []
    cur_len = 0
    for line in text.splitlines(keepends=True):
        while len(line) > limit:
            if current:
                chunks.append("".join(current).rstrip())
                current = []
                cur_len = 0
            chunks.append(line[:limit].rstrip())
            line = line[limit:]
        if cur_len + len(line) > limit and current:
            chunks.append("".join(current).rstrip())
            current = [line]
            cur_len = len(line)
        else:
            current.append(line)
            cur_len += len(line)
    if current:
        tail = "".join(current).rstrip()
        if tail:
            chunks.append(tail)
    return chunks or [""]


def normalize_fields(raw_fields):
    out = []
    for item in (raw_fields or [])[:25]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "")).strip()[:256] or "Campo"
        val = str(item.get("value", "")).strip()[:1024] or "-"
        out.append({"name": name, "value": val, "inline": bool(item.get("inline", True))})
    return out


def embed_char_len(embed):
    total = len(embed.get("title", "")) + len(embed.get("description", ""))
    for f in embed.get("fields", []):
        total += len(f.get("name", "")) + len(f.get("value", ""))
    footer = embed.get("footer")
    if isinstance(footer, dict):
        total += len(footer.get("text", ""))
    return total


def section_to_embeds(sec, default_status="info", timestamp_iso=""):
    if not isinstance(sec, dict):
        return []
    title = str(sec.get("title", "")).strip()[:256] or "Relatório"
    status = str(sec.get("status", default_status)).strip().lower()
    color = sec.get("color")
    if not isinstance(color, int) or isinstance(color, bool):
        color = STATUS_COLORS.get(status, STATUS_COLORS["info"])

    desc = str(sec.get("description", "")).strip()
    fields = normalize_fields(sec.get("fields"))
    footer_raw = sec.get("footer")
    footer_text = ""
    if isinstance(footer_raw, dict):
        footer_text = str(footer_raw.get("text", "")).strip()[:2048]
    elif isinstance(footer_raw, str):
        footer_text = footer_raw.strip()[:2048]

    fields_budget = sum(len(f["name"]) + len(f["value"]) for f in fields) + len(footer_text)
    first_chunk_limit = MAX_DESC_CHARS
    if fields_budget > 0:
        first_chunk_limit = max(1200, min(MAX_DESC_CHARS, MAX_CHARS_PER_POST - len(title) - fields_budget - 100))

    if len(desc) <= first_chunk_limit:
        chunks = [desc] if desc else [""]
    else:
        chunks = split_text_chunks(desc, limit=min(MAX_DESC_CHARS, first_chunk_limit))

    embeds = []
    total_parts = len(chunks)
    for idx, chunk in enumerate(chunks, start=1):
        part_title = title if idx == 1 else f"{title[:235]} (cont. {idx}/{total_parts})"
        embed = {
            "title": part_title[:256],
            "color": color,
        }
        if chunk:
            embed["description"] = chunk
        if idx == total_parts:
            if fields:
                embed["fields"] = fields
            if footer_text:
                embed["footer"] = {"text": footer_text}
            if timestamp_iso:
                embed["timestamp"] = timestamp_iso
        embeds.append(embed)
    return embeds


def load_sections_embeds(sections_path, default_status, timestamp_iso):
    with open(sections_path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    if isinstance(raw, dict):
        items = raw.get("embeds") or raw.get("sections") or []
    elif isinstance(raw, list):
        items = raw
    else:
        raise ValueError("sections JSON must be a list or an object with 'embeds'/'sections'")

    all_embeds = []
    for sec in items:
        all_embeds.extend(section_to_embeds(sec, default_status=default_status, timestamp_iso=timestamp_iso))
    return all_embeds


def batch_embeds(embeds):
    batches = []
    cur_batch = []
    cur_chars = 0
    for embed in embeds:
        elen = embed_char_len(embed)
        if cur_batch and (
            len(cur_batch) >= MAX_EMBEDS_PER_POST or cur_chars + elen > MAX_CHARS_PER_POST
        ):
            batches.append(cur_batch)
            cur_batch = [embed]
            cur_chars = elen
        else:
            cur_batch.append(embed)
            cur_chars += elen
    if cur_batch:
        batches.append(cur_batch)
    return batches


def post_batch(webhook_url, embeds_batch):
    payload = json.dumps({"embeds": embeds_batch}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        webhook_url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "OpenBot-PG19-Research/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        if resp.status not in (200, 204):
            raise RuntimeError(f"Unexpected HTTP status from Discord: {resp.status}")
        return resp.status


def main():
    args = parse_args()
    webhook_url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not webhook_url:
        print(
            "Error: DISCORD_WEBHOOK_URL environment variable is not set.",
            file=sys.stderr,
        )
        return 1

    timestamp_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

    if args.sections_json:
        try:
            embeds = load_sections_embeds(args.sections_json, args.status, timestamp_iso)
        except Exception as exc:
            print(f"Error loading sections JSON: {exc}", file=sys.stderr)
            return 1
        if not embeds:
            print("Error: No embeds produced from sections JSON.", file=sys.stderr)
            return 1
    else:
        summary = args.summary
        if args.summary_file:
            with open(args.summary_file, "r", encoding="utf-8") as fh:
                summary = fh.read()
        fields = build_fields(args.exp.strip(), args.metrics)
        embeds = section_to_embeds(
            {
                "title": args.title,
                "description": summary,
                "status": args.status,
                "fields": fields,
            },
            default_status=args.status,
            timestamp_iso=timestamp_iso,
        )

    batches = batch_embeds(embeds)
    try:
        for idx, batch in enumerate(batches):
            if idx > 0:
                time.sleep(0.6)
            status_code = post_batch(webhook_url, batch)
            print(
                f"Discord notification batch {idx + 1}/{len(batches)} sent "
                f"({len(batch)} embeds, HTTP {status_code})."
            )
        return 0
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        print(
            f"Discord webhook HTTP error {exc.code}: {body[:500]}",
            file=sys.stderr,
        )
        return 1
    except (urllib.error.URLError, RuntimeError) as exc:
        print(f"Discord webhook request failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
