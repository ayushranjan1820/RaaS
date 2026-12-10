"""Evaluate a spike run in OUT against the ADR-0012 go/no-go criteria."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

CONTENT_ATTRS = (
    "gen_ai.input.messages",
    "gen_ai.output.messages",
    "gen_ai.system_instructions",
    "gen_ai.tool.call.arguments",
    "gen_ai.tool.call.result",
    "gen_ai.tool.definitions",
)


def lines(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()] if path.exists() else []


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--hardened", default="0")
    ap.add_argument("--mode", default="good")
    ap.add_argument("--content", default="off")
    a = ap.parse_args()

    llm = lines(a.out / "llm.jsonl")
    spans = lines(a.out / "spans.jsonl")
    log = (a.out / "agent.log").read_text()
    try:
        client = json.loads((a.out / "client.json").read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        client = {}
    names = {s["name"] for s in spans}
    attrs = set().union(*(set(s["attributes"]) for s in spans)) if spans else set()
    structure = client.get("structure", {})

    results: list[tuple[str, bool | None, str]] = [
        (
            "1 model via LiteLLM base URL + virtual key",
            len(llm) >= 2
            and all(r["path"] == "/v1/chat/completions" for r in llm)
            and all(r["authorization"] == "Bearer sk-litellm-virtual-tenant-test" for r in llm)
            and all(r["model"] == "raas-fast" for r in llm),
            f"{len(llm)} requests; tools offered: {llm[0]['tools'] if llm else '-'}",
        ),
        (
            "2 Python inspector ran on the supplied file",
            "execute_tool inspect_workbook" in names
            and structure.get("answerFormat", {}).get("allowedValues") == ["Yes", "No", "N/A"],
            "dropdown values recovered from the hidden Lists sheet",
        ),
        (
            "3 HTTP from Python, schema-valid JSON",
            client.get("status") == "valid",
            f"pydantic-validated structure for sheet {structure.get('sheet')!r}",
        ),
    ]
    if a.mode == "bad-first":
        rejected = any("Validation failed" in t["content"] for r in llm for t in r.get("tool_results", []))
        results.append(("3b invalid submit rejected and retried", rejected, "Valibot error returned to model"))
    if a.hardened == "1":
        ok = all(
            s in log
            for s in ("Uid:\t65534\t65534", "Gid:\t65534\t65534", "CapEff:\t0000000000000000",
                      "NoNewPrivs:\t1", "--- rootfs: ro", "TMPDIR entries after shutdown: []")
        )
        results.append(("4 non-root, no caps, read-only rootfs, temp wiped", ok, "see agent.log"))
    else:
        results.append(("4 non-root / read-only rootfs", None, "not exercised: rerun with --hardened"))
    leaked = sorted(attrs & set(CONTENT_ATTRS))
    otel_ok = {"chat raas-fast", "execute_tool inspect_workbook"} <= names and any(
        n.startswith("invoke_agent") for n in names
    )
    if a.content == "on":
        results.append(("5 OTel spans (content capture ON control)", otel_ok and bool(leaked), f"content attrs: {leaked}"))
    else:
        results.append(("5 OTel spans exported, no content", otel_ok and not leaked, f"{len(spans)} spans: {sorted(names)}"))

    width = max(len(r[0]) for r in results)
    for name, ok, detail in results:
        label = "SKIP" if ok is None else "PASS" if ok else "FAIL"
        print(f"{label}  {name.ljust(width)}  {detail}")
    return 0 if all(ok is not False for _, ok, _ in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
