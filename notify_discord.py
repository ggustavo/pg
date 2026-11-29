#!/usr/bin/env python3
"""Send PostgreSQL 19 research experiment notifications to Discord via Webhook."""

import argparse
import datetime
import json
import os
import sys
import urllib.error
import urllib.request

STATUS_COLORS = {
    "champion": 0x2ECC71,
    "discarded": 0xE67E22,
    "error": 0xE74C3C,
    "info": 0x3498DB,
}


def parse_args():
    parser = argparse.ArgumentParser(
        description="Send an experiment summary embed to a Discord Webhook."
    )
    parser.add_argument("--title", required=True, help="Embed title (max 256 chars)")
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
    return parser.parse_args()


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


def main():
    args = parse_args()
    webhook_url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not webhook_url:
        print(
            "Error: DISCORD_WEBHOOK_URL environment variable is not set.",
            file=sys.stderr,
        )
        return 1

    summary = args.summary
    if args.summary_file:
        with open(args.summary_file, "r", encoding="utf-8") as fh:
            summary = fh.read()

    summary = summary.strip()
    if len(summary) > 4000:
        summary = summary[:3997] + "..."

    embed = {
        "title": args.title.strip()[:256],
        "color": STATUS_COLORS[args.status],
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }
    if summary:
        embed["description"] = summary

    fields = build_fields(args.exp.strip(), args.metrics)
    if fields:
        embed["fields"] = fields

    payload = json.dumps({"embeds": [embed]}).encode("utf-8")
    req = urllib.request.Request(
        webhook_url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "OpenBot-PG19-Research/1.0",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            if resp.status not in (200, 204):
                print(
                    f"Unexpected HTTP status from Discord: {resp.status}",
                    file=sys.stderr,
                )
                return 1
            print(f"Discord notification sent (HTTP {resp.status}).")
            return 0
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        print(
            f"Discord webhook HTTP error {exc.code}: {body[:500]}",
            file=sys.stderr,
        )
        return 1
    except urllib.error.URLError as exc:
        print(f"Discord webhook request failed: {exc.reason}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
