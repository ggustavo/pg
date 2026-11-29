#!/usr/bin/env python3
"""Check Antigravity/Gemini remaining quota via `agy -p /usage --output-format json`."""

import argparse
import json
import os
import subprocess
import sys

DEFAULT_AGY_BIN = "/var/lib/openbot/OpenBot/Shared/tools/bin/agy"


def parse_args():
    parser = argparse.ArgumentParser(
        description="Fail-closed Gemini weekly/5h quota check using the Antigravity CLI."
    )
    parser.add_argument(
        "--min-weekly",
        type=float,
        default=25.0,
        help="Minimum remaining percentage required in gemini-weekly (default: 25.0)",
    )
    parser.add_argument(
        "--min-5h",
        type=float,
        default=30.0,
        help="Minimum remaining percentage required in gemini-5h (default: 30.0)",
    )
    parser.add_argument(
        "--agy-bin",
        default=DEFAULT_AGY_BIN,
        help=f"Path to agy executable (default: {DEFAULT_AGY_BIN})",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=30,
        help="Command timeout in seconds (default: 30)",
    )
    return parser.parse_args()


def extract_json_payload(raw_text):
    text = (raw_text or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            pass
    return None


def find_buckets(node):
    found = {}
    if isinstance(node, dict):
        buckets = node.get("buckets")
        if isinstance(buckets, list):
            for entry in buckets:
                if isinstance(entry, dict) and entry.get("id") in (
                    "gemini-weekly",
                    "gemini-5h",
                ):
                    found[entry["id"]] = entry
            if "gemini-weekly" in found and "gemini-5h" in found:
                return found
        for val in node.values():
            sub = find_buckets(val)
            found.update(sub)
            if "gemini-weekly" in found and "gemini-5h" in found:
                return found
    elif isinstance(node, list):
        for item in node:
            sub = find_buckets(item)
            found.update(sub)
            if "gemini-weekly" in found and "gemini-5h" in found:
                return found
    return found


def emit_and_exit(payload, exit_code):
    print(json.dumps(payload, ensure_ascii=False))
    return exit_code


def main():
    args = parse_args()
    base = {
        "status": "unavailable",
        "weekly_pct": None,
        "weekly_reset": None,
        "five_hour_pct": None,
        "five_hour_reset": None,
        "min_weekly": args.min_weekly,
        "min_5h": args.min_5h,
        "message": "",
    }

    if not os.path.isfile(args.agy_bin) or not os.access(args.agy_bin, os.X_OK):
        base["message"] = f"agy binary not found or not executable at {args.agy_bin}"
        return emit_and_exit(base, 3)

    try:
        proc = subprocess.run(
            [args.agy_bin, "-p", "/usage", "--output-format", "json"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=args.timeout,
        )
    except subprocess.TimeoutExpired:
        base["message"] = f"agy /usage timed out after {args.timeout}s"
        return emit_and_exit(base, 3)
    except OSError as exc:
        base["message"] = f"failed to launch agy: {exc}"
        return emit_and_exit(base, 3)

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().replace("\n", " ")
        base["message"] = (
            f"agy /usage failed with exit code {proc.returncode}: {detail[:300]}"
        ).strip()
        return emit_and_exit(base, 3)

    parsed = extract_json_payload(proc.stdout)
    if parsed is None:
        detail = (proc.stdout or proc.stderr or "").strip().replace("\n", " ")
        base["message"] = f"agy /usage returned non-JSON output: {detail[:300]}"
        return emit_and_exit(base, 3)

    buckets = find_buckets(parsed)
    weekly = buckets.get("gemini-weekly")
    five_h = buckets.get("gemini-5h")
    if not weekly or not five_h:
        base["message"] = "missing gemini-weekly or gemini-5h bucket in agy output"
        return emit_and_exit(base, 3)

    w_frac = weekly.get("remaining_fraction")
    h_frac = five_h.get("remaining_fraction")
    if (
        not isinstance(w_frac, (int, float))
        or isinstance(w_frac, bool)
        or not isinstance(h_frac, (int, float))
        or isinstance(h_frac, bool)
    ):
        base["message"] = "invalid remaining_fraction in agy quota buckets"
        return emit_and_exit(base, 3)

    weekly_pct = round(float(w_frac) * 100.0, 2)
    five_hour_pct = round(float(h_frac) * 100.0, 2)
    base["weekly_pct"] = weekly_pct
    base["weekly_reset"] = weekly.get("reset_time")
    base["five_hour_pct"] = five_hour_pct
    base["five_hour_reset"] = five_h.get("reset_time")

    if weekly_pct < args.min_weekly or five_hour_pct < args.min_5h:
        base["status"] = "low_quota"
        base["message"] = (
            f"Gemini quota below minimum: weekly={weekly_pct}% (min {args.min_weekly}%), "
            f"5h={five_hour_pct}% (min {args.min_5h}%)"
        )
        return emit_and_exit(base, 2)

    base["status"] = "ok"
    base["message"] = (
        f"Gemini quota OK: weekly={weekly_pct}% (min {args.min_weekly}%), "
        f"5h={five_hour_pct}% (min {args.min_5h}%)"
    )
    return emit_and_exit(base, 0)


if __name__ == "__main__":
    sys.exit(main())
