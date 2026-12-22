#!/usr/bin/env python3
"""harq - analyze HAR (HTTP Archive) files from the command line.

Dependency-free. Python 3.8+.

Usage:
    python3 harq.py capture.har
    python3 harq.py capture.har --json
    python3 harq.py capture.har --top 10
"""

import argparse
import json
import sys
from collections import Counter
from urllib.parse import urlparse

TIMING_PHASES = ("blocked", "dns", "connect", "ssl", "send", "wait", "receive")


def load_har(path):
    """Load a HAR file and return its list of entries."""
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    return extract_entries(data)


def extract_entries(data):
    """Pull log.entries out of a parsed HAR document."""
    if not isinstance(data, dict):
        raise ValueError("HAR root must be a JSON object")
    log = data.get("log")
    if not isinstance(log, dict):
        raise ValueError("HAR file is missing the 'log' object")
    entries = log.get("entries")
    if not isinstance(entries, list):
        raise ValueError("HAR file is missing 'log.entries' list")
    return entries


def _host(url):
    try:
        return urlparse(url).hostname or "(unknown)"
    except ValueError:
        return "(unknown)"


def _transfer_size(entry):
    """Best-effort transferred bytes for one entry.

    Prefers response.bodySize + headersSize (actual wire bytes when the
    recorder filled them in); falls back to content.size. HAR uses -1
    for "unknown", which we treat as 0.
    """
    response = entry.get("response") or {}
    body = response.get("bodySize", -1)
    headers = response.get("headersSize", -1)
    total = 0
    if isinstance(body, (int, float)) and body > 0:
        total += body
    if isinstance(headers, (int, float)) and headers > 0:
        total += headers
    if total:
        return int(total)
    content = response.get("content") or {}
    size = content.get("size", 0)
    if isinstance(size, (int, float)) and size > 0:
        return int(size)
    return 0


def _header_value(headers, name):
    name = name.lower()
    for header in headers or []:
        if str(header.get("name", "")).lower() == name:
            return str(header.get("value", ""))
    return ""


def cache_hint(entry):
    """Return a short cache-hit hint for an entry, or None.

    Signals checked, in order: recorder flags (_fromCache and friends),
    304 Not Modified, CDN cache headers (X-Cache / CF-Cache-Status),
    and a positive Age header.
    """
    if entry.get("_fromCache") or entry.get("_fromDiskCache") or entry.get("_fromMemoryCache"):
        return "served from browser cache"
    response = entry.get("response") or {}
    if response.get("status") == 304:
        return "304 Not Modified (revalidated)"
    headers = response.get("headers")
    for name in ("x-cache", "cf-cache-status", "x-cache-status"):
        value = _header_value(headers, name)
        if "hit" in value.lower():
            return f"{name}: {value}"
    age = _header_value(headers, "age")
    if age.strip().isdigit() and int(age) > 0:
        return f"Age: {age}s (cached upstream)"
    return None


def analyze(entries, top=5):
    """Build a summary report dict from HAR entries."""
    by_status = Counter()
    by_method = Counter()
    by_host = Counter()
    timing_totals = {phase: 0.0 for phase in TIMING_PHASES}
    timing_counts = {phase: 0 for phase in TIMING_PHASES}
    total_transfer = 0
    total_time = 0.0
    cache_hits = []
    rows = []

    for entry in entries:
        request = entry.get("request") or {}
        response = entry.get("response") or {}
        method = str(request.get("method") or "(unknown)").upper()
        url = str(request.get("url") or "")
        status = response.get("status", 0)
        status_key = str(status) if status else "(none)"
        elapsed = entry.get("time")
        elapsed = float(elapsed) if isinstance(elapsed, (int, float)) and elapsed > 0 else 0.0
        size = _transfer_size(entry)

        by_status[status_key] += 1
        by_method[method] += 1
        by_host[_host(url)] += 1
        total_transfer += size
        total_time += elapsed

        timings = entry.get("timings") or {}
        for phase in TIMING_PHASES:
            value = timings.get(phase)
            # HAR uses -1 for phases that do not apply (e.g. reused connection).
            if isinstance(value, (int, float)) and value >= 0:
                timing_totals[phase] += float(value)
                timing_counts[phase] += 1

        hint = cache_hint(entry)
        if hint:
            cache_hits.append({"method": method, "url": url, "status": status, "hint": hint})

        rows.append(
            {
                "method": method,
                "url": url,
                "status": status,
                "time_ms": round(elapsed, 2),
                "transfer_bytes": size,
            }
        )

    slowest = sorted(rows, key=lambda r: r["time_ms"], reverse=True)[: max(top, 0)]
    waterfall = {
        phase: {
            "total_ms": round(timing_totals[phase], 2),
            "count": timing_counts[phase],
            "avg_ms": round(timing_totals[phase] / timing_counts[phase], 2)
            if timing_counts[phase]
            else 0.0,
        }
        for phase in TIMING_PHASES
    }

    return {
        "request_count": len(entries),
        "by_status": dict(sorted(by_status.items())),
        "by_method": dict(by_method.most_common()),
        "by_host": dict(by_host.most_common()),
        "total_transfer_bytes": total_transfer,
        "total_time_ms": round(total_time, 2),
        "slowest": slowest,
        "cache_hits": cache_hits,
        "cache_hit_count": len(cache_hits),
        "waterfall": waterfall,
    }


def _fmt_bytes(n):
    units = ["B", "KiB", "MiB", "GiB"]
    value = float(n)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024


def format_text(report):
    lines = []
    lines.append(f"Requests: {report['request_count']}")
    lines.append(
        f"Total transfer: {_fmt_bytes(report['total_transfer_bytes'])} "
        f"({report['total_transfer_bytes']} bytes)"
    )
    lines.append(f"Sum of request times: {report['total_time_ms']:.0f} ms")
    lines.append("")

    def section(title, mapping):
        lines.append(title)
        if not mapping:
            lines.append("  (none)")
        for key, count in mapping.items():
            lines.append(f"  {key}: {count}")
        lines.append("")

    section("By status:", report["by_status"])
    section("By method:", report["by_method"])
    section("By host:", report["by_host"])

    lines.append("Slowest requests:")
    if not report["slowest"]:
        lines.append("  (none)")
    for row in report["slowest"]:
        lines.append(
            f"  {row['time_ms']:>8.0f} ms  {row['method']} {row['status']} "
            f"{_fmt_bytes(row['transfer_bytes']):>10}  {row['url']}"
        )
    lines.append("")

    lines.append(f"Cache hits: {report['cache_hit_count']}")
    for hit in report["cache_hits"]:
        lines.append(f"  {hit['method']} {hit['status']} {hit['url']}  [{hit['hint']}]")
    lines.append("")

    lines.append("Waterfall totals (ms):")
    labels = {
        "blocked": "blocked",
        "dns": "DNS",
        "connect": "connect",
        "ssl": "TLS (ssl)",
        "send": "send",
        "wait": "wait (TTFB)",
        "receive": "receive",
    }
    for phase in TIMING_PHASES:
        stats = report["waterfall"][phase]
        lines.append(
            f"  {labels[phase]:<12} total {stats['total_ms']:>10.0f}  "
            f"avg {stats['avg_ms']:>8.1f}  over {stats['count']} requests"
        )
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="harq", description="Analyze a HAR (HTTP Archive) file."
    )
    parser.add_argument("har_file", help="path to the .har file")
    parser.add_argument("--json", action="store_true", help="output the report as JSON")
    parser.add_argument(
        "--top", type=int, default=5, help="number of slowest requests to show (default 5)"
    )
    args = parser.parse_args(argv)

    try:
        entries = load_har(args.har_file)
    except FileNotFoundError:
        print(f"harq: no such file: {args.har_file}", file=sys.stderr)
        return 1
    except (json.JSONDecodeError, ValueError) as exc:
        print(f"harq: invalid HAR file: {exc}", file=sys.stderr)
        return 1

    report = analyze(entries, top=args.top)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(format_text(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
