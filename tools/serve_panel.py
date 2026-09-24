#!/usr/bin/env python3
"""
Lightweight read-only static HTTP server for RH ATS Observation Panel.
Conforms strictly to Audit 13 R13-4 rules:
1. Strict loopback binding: 127.0.0.1:8788
2. Read-only: only GET and HEAD requests allowed (POST/PUT/DELETE return 405)
3. Zero outbound RPC connections.
4. Serves ui/ (HTML/JS/CSS) and reports/panel/*.json (/api/panel/*).
"""

from __future__ import annotations

import argparse
import http.server
import json
import os
import signal
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
UI_DIR = ROOT / "ui"
PANEL_DIR = ROOT / "reports" / "panel"

PANEL_MANIFEST = [
    {"page_id": "00_overview", "title": "⓪ 系统总览"},
    {"page_id": "01_runtime", "title": "① 运行与安全"},
    {"page_id": "02_capture_health", "title": "② 采集健康"},
    {"page_id": "03_rpc_budget", "title": "③ 节点请求与预算"},
    {"page_id": "04_feed", "title": "④ 实时事件流"},
    {"page_id": "05_coverage", "title": "⑤ 覆盖与分母"},
    {"page_id": "06_radar", "title": "⑥ 机会雷达"},
    {"page_id": "07_quoter", "title": "⑦ 报价对照"},
    {"page_id": "08_flash_capacity", "title": "⑧ 闪电贷容量"},
    {"page_id": "09_incumbent", "title": "⑨ 竞争对手"},
    {"page_id": "10_morpho", "title": "⑩ Morpho 借贷清算"},
    {"page_id": "11_stock_tokens", "title": "⑪ 股票代币"},
    {"page_id": "12_lp_metrics", "title": "⑫ 做市收益"},
    {"page_id": "13_node_value", "title": "⑬ 节点价值"},
    {"page_id": "14_bsc_radar", "title": "⑭ BSC 链雷达"},
    {"page_id": "15_stock_arb", "title": "⑮ 股票代币套利"},
    {"page_id": "16_longtail_census", "title": "⑯ 长尾普查"},
]


def _safe_panel_file(name: str) -> "Path | None":
    """Resolve a panel JSON path; reject traversal outside PANEL_DIR and non-.json files."""
    base = PANEL_DIR.resolve()
    candidate = (PANEL_DIR / name).resolve()
    if candidate.suffix != ".json" or not candidate.is_relative_to(base):
        return None
    return candidate if candidate.is_file() else None


class PanelHTTPRequestHandler(http.server.BaseHTTPRequestHandler):
    server_version = "RH-ATS-StaticPanel/1.0"

    def do_HEAD(self) -> None:
        self._handle_request(send_body=False)

    def do_GET(self) -> None:
        self._handle_request(send_body=True)

    def do_POST(self) -> None:
        self._send_error_response(405, "Method Not Allowed (Panel is Read-Only)")

    def do_PUT(self) -> None:
        self._send_error_response(405, "Method Not Allowed (Panel is Read-Only)")

    def do_DELETE(self) -> None:
        self._send_error_response(405, "Method Not Allowed (Panel is Read-Only)")

    def log_message(self, format: str, *args: Any) -> None:
        # Suppress routine access logs unless verbose requested
        pass

    def _send_error_response(self, code: int, message: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        body = json.dumps({"status": "UNKNOWN", "missing_reason": f"—（未知：{message}）"}).encode("utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle_request(self, send_body: bool = True) -> None:
        raw_path = self.path.split("?", 1)[0].split("#", 1)[0]

        # Healthcheck
        if raw_path == "/healthz":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            payload = b"healthy\n"
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if send_body:
                self.wfile.write(payload)
            return

        # UI static files
        if raw_path in ("/", "/index.html"):
            target_file = UI_DIR / "index.html"
            content_type = "text/html; charset=utf-8"
        elif raw_path in ("/app.js", "/ui/app.js"):
            target_file = UI_DIR / "app.js"
            content_type = "application/javascript; charset=utf-8"
        elif raw_path in ("/style.css", "/ui/style.css"):
            target_file = UI_DIR / "style.css"
            content_type = "text/css; charset=utf-8"
        elif raw_path in ("/demo.html", "/ui/demo.html"):
            target_file = UI_DIR / "demo.html"
            content_type = "text/html; charset=utf-8"
        elif raw_path == "/api/panel":
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            payload = json.dumps(PANEL_MANIFEST).encode("utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if send_body:
                self.wfile.write(payload)
            return
        elif raw_path.startswith("/api/panel/"):
            page_id = raw_path[len("/api/panel/"):]
            candidate = _safe_panel_file(page_id if page_id.endswith(".json") else f"{page_id}.json")
            if candidate is not None:
                target_file = candidate
                content_type = "application/json; charset=utf-8"
            else:
                self._send_error_response(404, f"面板 {page_id} 尚未就绪或文件不存在")
                return
        elif raw_path.startswith("/reports/panel/"):
            rel_name = raw_path[len("/reports/panel/"):]
            candidate = _safe_panel_file(rel_name)
            if candidate is not None:
                target_file = candidate
                content_type = "application/json; charset=utf-8"
            else:
                self._send_error_response(404, f"文件 reports/panel/{rel_name} 不存在")
                return
        else:
            self._send_error_response(404, f"资源 {raw_path} 未找到")
            return

        if not target_file.exists():
            self._send_error_response(404, f"目标文件 {target_file.name} 丢失")
            return

        try:
            with open(target_file, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if send_body:
                self.wfile.write(data)
        except Exception as e:
            self._send_error_response(500, f"读取失败: {e}")


def run_server(host: str = "127.0.0.1", port: int = 8788) -> None:
    if host not in ("127.0.0.1", "localhost"):
        print(f"[FATAL] Refusing to bind to non-loopback interface: {host}", file=sys.stderr)
        sys.exit(1)

    server_address = (host, port)
    httpd = http.server.HTTPServer(server_address, PanelHTTPRequestHandler)

    def signal_handler(sig, frame):
        print("\nShutting down RH ATS panel server...")
        httpd.server_close()
        sys.exit(0)

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    print(f"[*] RH ATS Read-Only Panel Server running at http://{host}:{port}/")
    print(f"    - UI Directory: {UI_DIR}")
    print(f"    - Reports Directory: {PANEL_DIR}")
    print(f"    - Allowed methods: GET, HEAD")

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(description="RH ATS Read-Only Panel Server")
    parser.add_argument("--host", default="127.0.0.1", help="Host interface (must be loopback)")
    parser.add_argument("--port", type=int, default=8788, help="Port to listen on (default 8788)")
    args = parser.parse_args()

    run_server(host=args.host, port=args.port)


if __name__ == "__main__":
    main()
