"""Agent-queue tasks (agent-worker).

Task names are the contract with `raas_core.questionnaires.runs`.
"""

from __future__ import annotations

import logging
import uuid

from procrastinate import JobContext, RetryStrategy

from raas_core.jobs import Queue, app
from raas_core.llm.client import BudgetExceededError, LLMUnavailableError, llm_client
from raas_core.retrieval.service import RetrievalUnavailableError, retrieval_service
from raas_worker.agent import answer

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 4
RETRY = RetryStrategy(
    max_attempts=MAX_ATTEMPTS,
    exponential_wait=5,
    retry_exceptions={LLMUnavailableError, RetrievalUnavailableError, OSError},
)


@app.task(name="run.answer_question", queue=Queue.AGENT.value, pass_context=True, retry=RETRY)
async def answer_question(
    context: JobContext, tenant_id: str, run_id: str, question_id: str
) -> str:
    tenant, run, question = uuid.UUID(tenant_id), uuid.UUID(run_id), uuid.UUID(question_id)
    try:
        return await answer.answer_question(
            llm_client(), retrieval_service(), tenant, run, question
        )
    except BudgetExceededError as exc:
        # A spent budget stops the whole run, not just this question: the rest would only
        # fail the same way one by one.
        await answer.fail(tenant, run, question, f"Run budget reached: {exc}")
        requeued = await answer.halt(tenant, run, f"Budget reached: {exc}")
        log.warning("run=%s stopped on budget; %d questions back to pending", run, requeued)
        return "failed"
    except LLMUnavailableError as exc:
        if exc.refused:
            await answer.fail(tenant, run, question, "The model declined to answer this question")
            return "failed"
        await _retry_or_fail(context, tenant, run, question, exc)
        raise
    except RetrievalUnavailableError as exc:
        await _retry_or_fail(context, tenant, run, question, exc)
        raise
    except Exception as exc:
        # Unexpected errors are bugs: fail the question visibly rather than retrying blindly.
        log.exception("question=%s run=%s crashed", question, run)
        await answer.fail(tenant, run, question, f"Internal error: {type(exc).__name__}")
        return "failed"


async def _retry_or_fail(
    context: JobContext,
    tenant: uuid.UUID,
    run: uuid.UUID,
    question: uuid.UUID,
    exc: Exception,
) -> None:
    attempts = context.job.attempts
    if attempts + 1 >= MAX_ATTEMPTS:
        await answer.fail(tenant, run, question, f"Unavailable after {attempts + 1} attempts")
        return
    log.warning("question=%s run=%s attempt=%s will retry: %r", question, run, attempts, exc)
