# harq

A small, dependency-free Python CLI that analyzes HAR (HTTP Archive) files —
the `.har` exports you get from browser devtools (Network tab → Export HAR).

Point it at a capture and it tells you where the requests, bytes, and time
actually went, without opening the file in a viewer.

## What it reports

- Request counts by **status code**, **method**, and **host**
- **Total transfer size** (wire bytes: `bodySize + headersSize`, falling back
  to `content.size` when the recorder left sizes unknown)
- **Slowest requests** (configurable with `--top`)
- **Cache hit hints** — 304 revalidations, `X-Cache` / `CF-Cache-Status` HITs,
  positive `Age` headers, and browser-cache flags (`_fromDiskCache` etc.)
- **Waterfall summary** — total and average time per phase:
  blocked, DNS, connect, TLS, send, wait (TTFB), and receive.
  Phases recorded as `-1` (not applicable, e.g. a reused connection) are
  skipped rather than counted as zero.

## Requirements

Python 3.8+. No third-party packages.

## Usage

```bash
python3 harq.py capture.har
python3 harq.py capture.har --top 10
python3 harq.py capture.har --json
```

Example output:

```
Requests: 5
Total transfer: 4.3 KiB (4450 bytes)
Sum of request times: 990 ms

By status:
  200: 2
  201: 1
  304: 1
  404: 1

By method:
  GET: 4
  POST: 1

By host:
  example.com: 4
  api.example.com: 1

Slowest requests:
       500 ms  POST 201      700 B  https://api.example.com/data
       300 ms  GET 200      1.2 KiB  https://example.com/
       ...

Cache hits: 1
  GET 304 https://example.com/logo.png  [304 Not Modified (revalidated)]

Waterfall totals (ms):
  blocked      total          5  avg      1.0  over 5 requests
  DNS          total         50  avg     10.0  over 5 requests
  connect      total        100  avg     20.0  over 5 requests
  TLS (ssl)    total         75  avg     15.0  over 5 requests
  send         total          5  avg      1.0  over 5 requests
  wait (TTFB)  total        200  avg     40.0  over 5 requests
  receive      total         65  avg     13.0  over 5 requests
```

With `--json` the same report is printed as JSON, so it pipes cleanly into
`jq` or a script:

```bash
python3 harq.py capture.har --json | jq '.by_host'
python3 harq.py capture.har --json | jq '.slowest[0]'
```

## Getting a HAR file

- **Chrome / Edge:** DevTools → Network → right-click → "Save all as HAR with content"
- **Firefox:** DevTools → Network → gear icon → "Save All As HAR"
- **Safari:** Web Inspector → Network → Export

Note: HAR files can contain cookies and auth headers. Treat captures of
logged-in sessions as sensitive and don't commit them.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

The tests build a small synthetic HAR in code (example.com hosts only), so
no fixture files are needed.

## License

MIT
