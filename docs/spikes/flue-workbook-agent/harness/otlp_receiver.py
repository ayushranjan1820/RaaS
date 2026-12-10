"""Minimal OTLP/HTTP JSON trace receiver: appends one JSON line per span to argv[2]."""

from __future__ import annotations

import gzip
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(sys.argv[1])
LOG = sys.argv[2]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_: object) -> None:
        pass

    def _body(self) -> bytes:
        if self.headers.get("Content-Length"):
            body = self.rfile.read(int(self.headers["Content-Length"]))
        else:  # chunked transfer encoding
            body = b""
            while True:
                size = int(self.rfile.readline().strip().split(b";")[0], 16)
                if size == 0:
                    self.rfile.readline()
                    break
                body += self.rfile.read(size)
                self.rfile.readline()
        if self.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        return body

    def do_POST(self) -> None:
        body = self._body()
        ctype = self.headers.get("Content-Type", "")
        with open(LOG, "a") as f:
            if "json" not in ctype:
                f.write(json.dumps({"error": f"non-json payload {ctype}", "bytes": len(body)}) + "\n")
            else:
                payload = json.loads(body)
                for rs in payload.get("resourceSpans", []):
                    res = {a["key"]: a["value"] for a in rs.get("resource", {}).get("attributes", [])}
                    for ss in rs.get("scopeSpans", []):
                        for sp in ss.get("spans", []):
                            f.write(json.dumps({
                                "service": res.get("service.name", {}).get("stringValue"),
                                "scope": ss.get("scope", {}).get("name"),
                                "name": sp["name"],
                                "traceId": sp["traceId"],
                                "parent": sp.get("parentSpanId") or None,
                                "attributes": sorted(a["key"] for a in sp.get("attributes", [])),
                            }) + "\n")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b"{}")


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
