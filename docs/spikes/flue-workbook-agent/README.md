# Flue workbook-agent spike (Phase 0 go/no-go)

Reproducible evidence for [ADR-0012](../../adr/0012-flue-workbook-agent.md). It runs entirely on
your machine. A scripted, OpenAI-compatible mock stands in for LiteLLM, so you need no real model
keys.

This folder is **not** a pnpm workspace member and is excluded from ruff. It is throwaway spike
code. The production service will be `apps/workbook-agent` (Phase 4).

## What runs

```
harness/client.py ──POST /v1/analyze──► app/server.mjs (Flue 2.3.1, start() in plain Node)
  (pydantic check)                        ├─ WorkbookAnalyzer agent
                                          │    ├─ useModel('litellm/raas-fast') ──► harness/mock_llm.py
                                          │    ├─ tool inspect_workbook ──► python3 -I app/inspect_workbook.py <staged file>
                                          │    └─ tool submit_structure (Valibot schema) ──► useDataWriter('structure')
                                          └─ @flue/opentelemetry (content: false) ──OTLP/HTTP──► harness/otlp_receiver.py
```

- **Model.** The model is reached through a custom Pi provider (`createProvider` + `openAICompletionsApi`). It uses the LiteLLM base URL and resolves the virtual key on every request.
- **Providers.** `start({ providers: [litellm] })` registers no built-in providers, so the agent has no other route to a model.
- **Tools.** The agent declares **no sandbox**, so Flue offers no `bash`/`read`/`write` tools. The model sees two app-defined tools, plus Flue's always-present `task` tool, which is inert without subagents.
- **Inspector.** The inspector runs with a fixed argv, a timeout and a minimal environment. It works on a file staged in a per-request `mkdtemp` directory, which is deleted afterwards.

## Run it

```bash
cd docs/spikes/flue-workbook-agent
npm install --ignore-scripts          # exact pins in package.json / package-lock.json
./run-spike.sh                        # functional run
MOCK_MODE=bad-first ./run-spike.sh    # first submit violates the schema -> rejected, retried
sudo ./run-spike.sh --hardened        # nobody, no caps, no_new_privs, read-only root, tmpfs TMPDIR
SPIKE_OTEL_CONTENT=on ./run-spike.sh  # control: Flue's default content capture
```

Requirements:
- Node ≥ 22.19 and `python3` for the stdlib harness scripts.
- `uv` for the pydantic client, which runs from the repo's workspace venv.
- `--hardened` is Linux-only. It uses `unshare -m` to remount `/` read-only inside a private mount namespace, then `setpriv` to drop to uid/gid 65534.

Each run writes `out/` and prints PASS/FAIL per criterion (`harness/check.py`).

## Results (2026-12-10, Node 22.23, Flue 2.3.1)

```
PASS  1 model via LiteLLM base URL + virtual key         2 requests; tools offered: ['task', 'inspect_workbook', 'submit_structure']
PASS  2 Python inspector ran on the supplied file        dropdown values recovered from the hidden Lists sheet
PASS  3 HTTP from Python, schema-valid JSON              pydantic-validated structure for sheet 'Questions'
PASS  3b invalid submit rejected and retried             Valibot error returned to model        (MOCK_MODE=bad-first)
PASS  4 non-root, no caps, read-only rootfs, temp wiped  see agent.log                          (--hardened)
PASS  5 OTel spans exported, no content                  5 spans: chat, execute_tool x2, invoke_agent
```

Control run with `SPIKE_OTEL_CONTENT=on`: the spans carry `gen_ai.input.messages`, `gen_ai.output.messages`, `gen_ai.system_instructions`, `gen_ai.tool.call.arguments`, `gen_ai.tool.call.result` and `gen_ai.tool.definitions`. Those are customer questionnaire contents, so `content: false` is mandatory.

## Not covered here

- Real providers. Phase 4 needs a smoke test against LiteLLM → Azure OpenAI or Claude.
- Kata pod sandboxing, AKS NetworkPolicy egress, and a container image. The `--hardened` run approximates the pod security context with Linux primitives.
- DOCX analysis and the self-check loop.
- Real-world template accuracy. The Phase 4 exit criterion is ≥ 90 % on 20 unseen templates.
