"""Scripted OpenAI-compatible /v1/chat/completions server (stand-in for LiteLLM).

Turn 1 (no tool results yet): call `inspect_workbook`.
Turn 2 (inspection result present): derive a structure from the inspection JSON
and call `submit_structure` with it.
Turn 3 (submit result present): plain final text.
Every request is appended to the JSONL log given as argv[2], including the
Authorization header, model and offered tool names, so the spike can assert on
what reached the "gateway".
"""

from __future__ import annotations

import json
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(sys.argv[1])
LOG = sys.argv[2]
MODE = sys.argv[3] if len(sys.argv) > 3 else "good"  # "bad-first": first submit violates the schema


def structure_from(inspection: dict) -> dict:
    sheets = inspection["sheets"]
    target = next(s for s in sheets if s["header_candidates"])
    header = target["header_candidates"][0]
    cols = {v.lower(): k for k, v in header["cells"].items()}
    validation = next((v for v in target["validations"] if v["type"] == "list"), None)
    allowed: list[str] = []
    if validation:
        m = re.fullmatch(r"(\w+)!\$?([A-Z]+)\$?(\d+):\$?[A-Z]+\$?(\d+)", validation["formula1"])
        if m:
            src = next(s for s in sheets if s["name"] == m.group(1))
            col, lo, hi = m.group(2), int(m.group(3)), int(m.group(4))
            allowed = [
                r["cells"][col] for r in src["sample_rows"] if lo <= r["row"] <= hi and col in r["cells"]
            ]
    first = header["row"] + 1
    last = max(r["row"] for r in target["sample_rows"])
    return {
        "sheet": target["name"],
        "headerRow": header["row"],
        "firstQuestionRow": first,
        "lastQuestionRow": last,
        "columns": {
            "id": cols.get("id"),
            "section": cols.get("domain"),
            "question": cols["question"],
            "answer": cols["response"],
            "comment": cols.get("comments"),
        },
        "answerFormat": {"type": "enum" if allowed else "text", "allowedValues": allowed},
        "confidence": 0.93,
        "notes": ["Rows 1-2 are a merged banner; header detected on row 3."],
    }


def chunk(cid: str, delta: dict, finish: str | None = None, usage: dict | None = None) -> bytes:
    body = {
        "id": cid,
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": "raas-fast",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}] if delta is not None else [],
    }
    if usage:
        body["usage"] = usage
    return f"data: {json.dumps(body)}\n\n".encode()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_: object) -> None:  # quiet
        pass

    def do_POST(self) -> None:
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        msgs = req.get("messages", [])
        tool_msgs = [m for m in msgs if m.get("role") == "tool"]
        calls = {
            tc["id"]: tc["function"]["name"]
            for m in msgs
            if m.get("role") == "assistant"
            for tc in m.get("tool_calls") or []
        }
        done = {calls.get(m.get("tool_call_id")) for m in tool_msgs}
        done_ids = {m.get("tool_call_id") for m in tool_msgs}
        if MODE == "bad-first" and "call_submit" not in done_ids:
            done.discard("submit_structure")  # only the bad attempt has a result so far
        with open(LOG, "a") as f:
            f.write(json.dumps({
                "path": self.path,
                "authorization": self.headers.get("Authorization"),
                "model": req.get("model"),
                "stream": req.get("stream"),
                "tools": [t["function"]["name"] for t in req.get("tools", [])],
                "turn": len(done),
                "tool_results": [
                    {"id": m.get("tool_call_id"), "content": str(m.get("content"))[:240]}
                    for m in tool_msgs if m.get("tool_call_id", "").startswith("call_submit")
                ],
            }) + "\n")

        cid = f"chatcmpl-{len(msgs)}"
        out = [chunk(cid, {"role": "assistant", "content": ""})]
        if "inspect_workbook" not in done:
            args = "{}"
            out.append(chunk(cid, {"tool_calls": [{"index": 0, "id": "call_inspect", "type": "function",
                                                    "function": {"name": "inspect_workbook", "arguments": args}}]}))
            out.append(chunk(cid, {}, "tool_calls"))
        elif "submit_structure" not in done:
            inspection_msg = next(m for m in tool_msgs if calls.get(m["tool_call_id"]) == "inspect_workbook")
            content = inspection_msg["content"]
            if isinstance(content, list):
                content = "".join(p.get("text", "") for p in content)
            structure = structure_from(json.loads(content))
            call_id = "call_submit"
            if MODE == "bad-first" and "call_submit_bad" not in done_ids:
                structure["columns"]["answer"] = "answer column"  # violates ^[A-Z]{1,3}$
                structure["confidence"] = 7
                call_id = "call_submit_bad"
            args = json.dumps(structure)
            out.append(chunk(cid, {"tool_calls": [{"index": 0, "id": call_id, "type": "function",
                                                    "function": {"name": "submit_structure", "arguments": ""}}]}))
            for i in range(0, len(args), 64):  # stream arguments in pieces like real providers
                out.append(chunk(cid, {"tool_calls": [{"index": 0, "function": {"arguments": args[i:i + 64]}}]}))
            out.append(chunk(cid, {}, "tool_calls"))
        else:
            out.append(chunk(cid, {"content": "Structure proposed for review."}))
            out.append(chunk(cid, {}, "stop"))
        out.append(chunk(cid, None, usage={"prompt_tokens": 120, "completion_tokens": 40, "total_tokens": 160}))
        out.append(b"data: [DONE]\n\n")

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        for piece in out:
            self.wfile.write(piece)
            self.wfile.flush()


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
