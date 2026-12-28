"""The moderation pipeline: detectors, then (only if needed) the LLM and the decision gate in parallel, then the
policy."""
import asyncio
import logging
import time
from dataclasses import dataclass, field

from . import config, decisions, detectors, llm, policy
from .prompts import PROMPT_VERSION

log = logging.getLogger("moderator.pipeline")


@dataclass
class ModerationResult:
    decision: policy.Decision
    # Stored in the audit log. Findings still carry their values here; db.add_comment keeps only kind, position and
    # a keyed hash. Model text is masked before it gets here.
    details: dict = field(default_factory=dict)


def gate_text(author: str, content: str) -> str:
    return f"Author: {author}\nComment:\n{content}"


async def moderate(author: str, content: str) -> ModerationResult:
    start = time.perf_counter()
    findings = detectors.scan(f"{author}\n{content}")
    rules = policy.active()
    details = {"findings": [{"kind": f.kind, "value": f.value, "start": f.start, "end": f.end}
                            for f in findings],
               "policy_version": rules.version_label, "policy_digest": rules.digest}

    decision = policy.decide_without_llm(content, detectors.personal_data(findings),
                                         detectors.is_trivially_empty(content))
    if decision is None:
        details.update(model=config.MODEL_NAME, prompt_version=PROMPT_VERSION,
                       reasoning_effort=config.REASONING_EFFORT or "default")
        gate_task = None
        if config.DECISION_GATE:
            gate = decisions.decider()
            gate_task = asyncio.create_task(gate.ask(decisions.outcome_for(gate), gate_text(author, content)))
        try:
            result = await llm.classify(author, content)
        except llm.LLMError as e:
            log.exception("Moderation call failed; queueing the comment for human review")
            details["error"] = detectors.mask(str(e))
            decision = policy.fallback("bg" if detectors.looks_bulgarian(content) else "en")
        else:
            v = result.verdict
            decision = policy.decide_from_verdict(v.decision, v.category, v.toxicity_score, v.reason, rules)
            # The parsed verdict, not the raw answer: the reason may quote the comment, so it is masked.
            details.update(model_decision=v.decision, llm_latency_ms=result.latency_ms,
                           reasoning_tokens=result.reasoning_tokens,
                           verdict={"decision": v.decision, "category": v.category,
                                    "toxicity_score": v.toxicity_score, "reason": detectors.mask(v.reason)})
        if gate_task is not None:
            answer = await gate_task         # never raises: an unreachable model is an "unknown" decision
            details["gate"] = answer.record.model_dump(mode="json")
            decision = policy.apply_gate(decision, answer)

    details.update(rule=decision.rule, total_latency_ms=int((time.perf_counter() - start) * 1000))
    return ModerationResult(decision, details)
