#!/usr/bin/env python3
"""Send PostgreSQL 19 research experiment notifications to Discord via Webhook."""

import argparse
import datetime
import json
import os
import re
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

MAX_PLAIN_CHARS = 1900
MAX_DESC_CHARS = 3850
MAX_EMBEDS_PER_POST = 5
MAX_CHARS_PER_POST = 5500


def parse_args():
    parser = argparse.ArgumentParser(
        description=(
            "Send plain-text (recommended) or legacy embed experiment reports to a Discord Webhook."
        )
    )
    parser.add_argument(
        "--title",
        default="",
        help="Optional title for plain/legacy mode (max 256 chars)",
    )
    summary_group = parser.add_mutually_exclusive_group()
    summary_group.add_argument(
        "--plain-file",
        default="",
        help="Path to a plain-text report file with paragraphs separated by blank lines (no Markdown/embeds)",
    )
    summary_group.add_argument(
        "--plain-text",
        default="",
        help="Inline plain-text report with paragraphs separated by blank lines (no Markdown/embeds)",
    )
    summary_group.add_argument(
        "--summary", default="", help="Legacy Markdown summary text (embed mode)"
    )
    summary_group.add_argument(
        "--summary-file",
        default="",
        help="Legacy path to a file containing the markdown summary (embed mode)",
    )
    parser.add_argument(
        "--status",
        choices=sorted(STATUS_COLORS.keys()),
        default="info",
        help="Notification status determining embed color in legacy embed mode",
    )
    parser.add_argument("--exp", default="", help="Optional experiment code")
    parser.add_argument(
        "--metrics",
        action="append",
        default=[],
        help="Legacy repeatable metric field in Key=Value format (max 10)",
    )
    parser.add_argument(
        "--sections-json",
        default="",
        help="Legacy path to JSON file with sections list or {'embeds': [...]}",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and print formatted output chunks without posting to Discord",
    )
    args = parser.parse_args()
    has_plain = bool(args.plain_file or args.plain_text)
    if not has_plain and not args.sections_json and not args.title.strip():
        parser.error(
            "Provide --plain-file / --plain-text, or --sections-json, or --title for legacy mode"
        )
    if has_plain and args.sections_json:
        parser.error("--plain-file/--plain-text cannot be combined with --sections-json")
    return args


def sanitize_plain_text(text):
    """Strip residual Markdown syntax while keeping readable paragraphs, numbers, and hyphens."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    # Remove fenced code block delimiters (keeping inner lines)
    text = re.sub(r"(?m)^[ \t]*```[^\n]*\n?", "", text)
    text = text.replace("```", "")
    # Remove inline code backticks, bold, double-underscore, and strikethrough markers
    text = text.replace("`", "")
    text = text.replace("**", "")
    text = text.replace("__", "")
    text = text.replace("~~", "")
    # Strip paired *italic* spans without touching standalone asterisks or spacing
    text = re.sub(r"(?<!\S)\*([^*\n]+)\*(?!\S)", r"\1", text)
    # Remove Markdown table separator rows such as |---|---|
    text = re.sub(
        r"(?m)^[ \t]*\|?(?:[ \t]*:?-+:?[ \t]*\|)+[ \t]*:?-+:?[ \t]*\|?[ \t]*\n?",
        "",
        text,
    )
    # Strip Markdown heading prefixes (#, ##, ### ...)
    text = re.sub(r"(?m)^[ \t]*#{1,6}[ \t]+", "", text)

    # Convert accidental Markdown table rows (| a | b |) into clean readable lines
    cleaned_lines = []
    for raw_line in text.split("\n"):
        stripped = raw_line.strip()
        if len(stripped) >= 3 and stripped.startswith("|") and stripped.endswith("|") and "|" in stripped[1:-1]:
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            cleaned_lines.append(" — ".join(c for c in cells if c))
        else:
            cleaned_lines.append(raw_line.rstrip())

    normalized = "\n".join(cleaned_lines).strip()
    normalized = re.sub(r"\n{3,}", "\n\n", normalized)
    return normalized


def _split_oversized_line(line, limit):
    parts = []
    remaining = line.strip()
    while len(remaining) > limit:
        cut = remaining.rfind(" ", 0, limit + 1)
        if cut <= 0:
            cut = limit
        piece = remaining[:cut].rstrip()
        if piece:
            parts.append(piece)
        remaining = remaining[cut:].lstrip()
    if remaining:
        parts.append(remaining)
    return parts


def _split_oversized_paragraph(paragraph, limit):
    chunks = []
    current = ""
    for line in paragraph.split("\n"):
        sublines = _split_oversized_line(line, limit) if len(line) > limit else [line]
        for sub in sublines:
            candidate = sub if not current else f"{current}\n{sub}"
            if len(candidate) <= limit:
                current = candidate
            else:
                if current:
                    chunks.append(current)
                current = sub
    if current:
        chunks.append(current)
    return chunks


def split_plain_paragraphs(text, limit=MAX_PLAIN_CHARS):
    """Group paragraphs separated by blank lines into chunks <= limit characters."""
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", text.strip()) if p.strip()]
    if not paragraphs:
        return []

    chunks = []
    current = ""
    for para in paragraphs:
        if len(para) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.extend(_split_oversized_paragraph(para, limit))
            continue

        candidate = para if not current else f"{current}\n\n{para}"
        if len(candidate) <= limit:
            current = candidate
        else:
            if current:
                chunks.append(current)
            current = para

    if current:
        chunks.append(current)
    return chunks


def post_json_payload(webhook_url, payload_obj):
    payload = json.dumps(payload_obj, ensure_ascii=False).encode("utf-8")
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
        first_chunk_limit = max(
            1200, min(MAX_DESC_CHARS, MAX_CHARS_PER_POST - len(title) - fields_budget - 100)
        )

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
        all_embeds.extend(
            section_to_embeds(sec, default_status=default_status, timestamp_iso=timestamp_iso)
        )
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


def send_plain_mode(args, webhook_url):
    if args.plain_file:
        with open(args.plain_file, "r", encoding="utf-8") as fh:
            raw_text = fh.read()
    else:
        raw_text = args.plain_text

    if args.title.strip():
        header = args.title.strip()
        if args.exp.strip():
            header = f"{header} ({args.exp.strip()})"
        raw_text = f"{header}\n\n{raw_text}"

    clean_text = sanitize_plain_text(raw_text)
    chunks = split_plain_paragraphs(clean_text, limit=MAX_PLAIN_CHARS)
    if not chunks:
        print("Error: Plain text input is empty after sanitization.", file=sys.stderr)
        return 1

    if args.dry_run:
        print(f"[DRY-RUN] Plain mode: {len(chunks)} message(s), max {MAX_PLAIN_CHARS} chars.")
        for idx, chunk in enumerate(chunks, start=1):
            print(f"--- Message {idx}/{len(chunks)} ({len(chunk)} chars) ---")
            print(chunk)
        return 0

    try:
        for idx, chunk in enumerate(chunks):
            if idx > 0:
                time.sleep(0.6)
            status_code = post_json_payload(webhook_url, {"content": chunk})
            print(
                f"Discord plain message {idx + 1}/{len(chunks)} sent "
                f"({len(chunk)} chars, HTTP {status_code})."
            )
        return 0
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        print(f"Discord webhook HTTP error {exc.code}: {body[:500]}", file=sys.stderr)
        return 1
    except (urllib.error.URLError, RuntimeError) as exc:
        print(f"Discord webhook request failed: {exc}", file=sys.stderr)
        return 1


def main():
    args = parse_args()
    webhook_url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not args.dry_run and not webhook_url:
        print(
            "Error: DISCORD_WEBHOOK_URL environment variable is not set.",
            file=sys.stderr,
        )
        return 1

    if args.plain_file or args.plain_text:
        return send_plain_mode(args, webhook_url)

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
    if args.dry_run:
        print(
            f"[DRY-RUN] Legacy embed mode: {len(batches)} batch(es), {len(embeds)} embed(s)."
        )
        return 0

    try:
        for idx, batch in enumerate(batches):
            if idx > 0:
                time.sleep(0.6)
            status_code = post_json_payload(webhook_url, {"embeds": batch})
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
