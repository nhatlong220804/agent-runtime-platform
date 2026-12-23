"""M4-T05 tool-call gateway: resolve, validate, ownership, policy, invoke, envelope, audit."""

from __future__ import annotations

import hashlib
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from ..domain.clock import Clock, SystemClock
from ..domain.errors import (
    ApprovalExpired,
    ApprovalNotApproved,
    ApprovalNotFound,
    ApprovalReplayed,
    ApprovalStale,
    InvalidRequest,
    ToolCallExists,
)
from ..policy.approvals import Approval, ApprovalService
from ..policy.engine import PolicyDecision, fail_closed_decision
from ..policy.enums import ApprovalStatus, PolicyEffect, ReasonCode, ToolCallStatus
from ..policy.service import PolicyService
from ..service.runs import RunService
from .adapters.base import AdapterCallResult
from .contracts import AuditEvent, McpServer, ToolCall, ToolDefinition
from .envelope import ResultEnvelopeError, build_result_envelope
from .schema import validate_arguments

DEFAULT_ARGS_MAX_BYTES = 16 * 1024
DEFAULT_TOOL_TIMEOUT_SECONDS = 10.0
MAX_TOOL_TIMEOUT_SECONDS = 120.0
DEFAULT_TOOL_TIMEOUTS: dict[str, float] = {
    "search_policy": 5.0,
    "query_sql": 3.0,
}
DEFAULT_MAX_CALLS_PER_TOOL_PER_RUN = 20
COUNTED_TOOL_CALL_STATUSES = frozenset(
    {
        ToolCallStatus.AWAITING_APPROVAL.value,
        ToolCallStatus.RUNNING.value,
        ToolCallStatus.SUCCEEDED.value,
        ToolCallStatus.FAILED.value,
        ToolCallStatus.TIMEOUT.value,
    }
)


def _validate_timeout(name: str, value: Any) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not 0 < float(value) <= MAX_TOOL_TIMEOUT_SECONDS
    ):
        raise ValueError(
            f"{name} must be a positive timeout up to {MAX_TOOL_TIMEOUT_SECONDS:g}s"
        )
    return float(value)


@dataclass(frozen=True)
class GatewayResult:
    status_code: int
    body: dict[str, Any]


def _iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _version_key(version: str) -> tuple[tuple[int, Any], ...]:
    return tuple(
        (0, int(part)) if part.isdigit() else (1, part)
        for part in version.split(".")
    )


def _canonical_arguments(arguments: Any) -> bytes:
    try:
        return json.dumps(
            arguments,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            default=str,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise InvalidRequest("arguments are not JSON serializable") from exc


def _args_summary(arguments: Any, size_bytes: int) -> dict[str, Any]:
    keys = sorted(str(key) for key in arguments.keys())[:50] if isinstance(arguments, dict) else []
    return {"keys": keys, "size_bytes": size_bytes}


def _token_matches(run_token: Any, provided: Any) -> bool:
    if run_token is None:
        return False
    try:
        return uuid.UUID(str(run_token)) == uuid.UUID(str(provided))
    except (ValueError, AttributeError, TypeError):
        return False


class ToolGateway:
    def __init__(
        self,
        repository: Any,
        adapter: Any,
        clock: Clock | None = None,
        *,
        args_max_bytes: int = DEFAULT_ARGS_MAX_BYTES,
        policy_service: Any = None,
        approval_service: Any = None,
        approval_ttl_seconds: int = 86_400,
        run_service: Any = None,
        default_timeout_seconds: float | None = None,
        tool_timeouts: dict[str, float] | None = None,
        max_calls_per_tool_per_run: int = DEFAULT_MAX_CALLS_PER_TOOL_PER_RUN,
    ) -> None:
        if args_max_bytes <= 0:
            raise ValueError("args_max_bytes must be positive")
        if approval_ttl_seconds <= 0:
            raise ValueError("approval_ttl_seconds must be positive")
        if (
            isinstance(max_calls_per_tool_per_run, bool)
            or not isinstance(max_calls_per_tool_per_run, int)
            or max_calls_per_tool_per_run <= 0
        ):
            raise ValueError("max_calls_per_tool_per_run must be a positive integer")
        self.repo = repository
        self.adapter = adapter
        self.clock = clock or SystemClock()
        self.args_max_bytes = args_max_bytes
        self.approval_ttl_seconds = approval_ttl_seconds
        self.max_calls_per_tool_per_run = max_calls_per_tool_per_run
        self.default_timeout_seconds = (
            _validate_timeout("default_timeout_seconds", default_timeout_seconds)
            if default_timeout_seconds is not None
            else None
        )
        self.tool_timeouts = {
            str(name): _validate_timeout(f"tool_timeouts[{name!r}]", timeout)
            for name, timeout in (tool_timeouts or {}).items()
        }
        self.policy = (
            policy_service
            if policy_service is not None
            else PolicyService(repository, clock=self.clock)
        )
        self.run_service = (
            run_service
            if run_service is not None
            else RunService(repository, self.clock)
        )
        self.approvals = (
            approval_service
            if approval_service is not None
            else ApprovalService(repository, self.clock)
        )

    def _admitted_tool_call_count(self, run_id: str, tool_name: str) -> int:
        """Count calls for this (run, tool) that reached the tool or approval path."""
        return sum(
            1
            for call in self.repo.list_tool_calls(run_id=run_id)
            if call.tool_name == tool_name
            and call.status in COUNTED_TOOL_CALL_STATUSES
        )

    def _rate_limited(self, run_id: str, tool_name: str) -> bool:
        return (
            self._admitted_tool_call_count(run_id, tool_name)
            >= self.max_calls_per_tool_per_run
        )

    def _record_audit(
        self,
        *,
        audit_id: str,
        ts: datetime,
        run_id: str | None,
        attempt_token: str | None,
        tool_name: str | None,
        tool_version: str | None,
        decision: str | None,
        reason_code: str | None,
        latency_ms: int | None,
        meta: dict[str, Any],
        approval_id: str | None = None,
    ) -> AuditEvent:
        event = AuditEvent(
            id=audit_id,
            ts=ts,
            actor="tool_gateway",
            run_id=run_id,
            attempt_token=attempt_token,
            action="tool.call",
            tool_name=tool_name,
            tool_version=tool_version,
            decision=decision,
            reason_code=reason_code,
            approval_id=approval_id,
            latency_ms=latency_ms,
            meta=meta,
        )
        return self.repo.create_audit_event(event)

    def _deny(
        self,
        *,
        run: Any,
        run_id: str,
        attempt_token: str,
        tool_name: str,
        tool_version: str | None,
        step: int,
        reason: ReasonCode,
        args_hash: str,
        args_summary: dict[str, Any],
        status: str = ToolCallStatus.DENIED.value,
        policy_rule_id: str | None = None,
        rule_version: int | None = None,
        http_status: int = 200,
        persist_call: bool = True,
    ) -> GatewayResult:
        now = self.clock.now()
        audit_id = str(uuid.uuid4())
        audit_meta: dict[str, Any] = {
            "step": step,
            "outcome": "denied",
            "status": status,
        }
        if policy_rule_id is not None:
            audit_meta["policy_rule_id"] = policy_rule_id
        if rule_version is not None:
            audit_meta["rule_version"] = rule_version
        audit = self._record_audit(
            audit_id=audit_id,
            ts=now,
            run_id=run.id if run is not None else None,
            attempt_token=attempt_token,
            tool_name=tool_name,
            tool_version=tool_version,
            decision="deny",
            reason_code=reason.value,
            latency_ms=None,
            meta=audit_meta,
        )
        tool_call_id: str | None = None
        if persist_call and run is not None:
            existing = self.repo.get_tool_call_by_step(run.id, attempt_token, step)
            if existing is not None:
                return GatewayResult(
                    200,
                    {
                        "outcome": "denied",
                        "reason_code": ReasonCode.REPLAY_REJECTED.value,
                        "tool_call_id": existing.id,
                        "audit_id": audit.id,
                    },
                )
            tool_call_id = str(uuid.uuid4())
            call = ToolCall(
                id=tool_call_id,
                run_id=run.id,
                attempt_token=attempt_token,
                step=step,
                tool_name=tool_name or "unknown",
                tool_version=tool_version or "",
                args_hash=args_hash,
                args_summary=args_summary,
                status=status,
                policy_rule_id=policy_rule_id,
                reason_code=reason.value,
                started_at=None,
                finished_at=None,
                latency_ms=None,
                output_bytes=None,
                result_summary=None,
                error_code=None,
                audit_id=audit.id,
            )
            try:
                self.repo.create_tool_call(call)
            except ToolCallExists:
                existing = self.repo.get_tool_call_by_step(run.id, attempt_token, step)
                tool_call_id = existing.id if existing is not None else None
        return GatewayResult(
            http_status,
            {
                "outcome": "denied",
                "reason_code": reason.value,
                "tool_call_id": tool_call_id,
                "audit_id": audit.id,
            },
        )

    def _resolve_tool(
        self, tool_name: str, tool_version: str | None
    ) -> tuple[ToolDefinition | None, McpServer | None, ReasonCode | None]:
        tools = self.repo.list_tool_definitions(name=tool_name)
        if not tools:
            return None, None, ReasonCode.TOOL_UNKNOWN
        if tool_version:
            matches = [tool for tool in tools if tool.version == tool_version]
            if not matches:
                return None, None, ReasonCode.VERSION_UNKNOWN
            tool = sorted(matches, key=lambda item: (item.server_id, item.id))[0]
        else:
            tool = sorted(
                tools,
                key=lambda item: (_version_key(item.version), item.server_id, item.id),
            )[-1]
        server = self.repo.get_mcp_server(tool.server_id)
        if server is None:
            return tool, None, ReasonCode.SERVER_UNAVAILABLE
        return tool, server, None

    def _request_approval(
        self,
        *,
        run: Any,
        attempt_token: str,
        tool: ToolDefinition,
        step: int,
        args_hash: str,
        args_summary: dict[str, Any],
        decision: PolicyDecision,
    ) -> GatewayResult:
        now = self.clock.now()
        tool_call_id = str(uuid.uuid4())
        audit_id = str(uuid.uuid4())
        approval_id = str(uuid.uuid4())
        expires_at = now + timedelta(seconds=self.approval_ttl_seconds)
        initial = ToolCall(
            id=tool_call_id,
            run_id=run.id,
            attempt_token=attempt_token,
            step=step,
            tool_name=tool.name,
            tool_version=tool.version,
            args_hash=args_hash,
            args_summary=args_summary,
            status=ToolCallStatus.AWAITING_APPROVAL.value,
            policy_rule_id=decision.rule_id,
            reason_code=ReasonCode.APPROVAL_REQUIRED.value,
            started_at=None,
            finished_at=None,
            latency_ms=None,
            output_bytes=None,
            result_summary=None,
            error_code=None,
            audit_id=audit_id,
        )
        try:
            self.repo.create_tool_call(initial)
        except ToolCallExists:
            existing = self.repo.get_tool_call_by_step(run.id, attempt_token, step)
            audit = self._record_audit(
                audit_id=str(uuid.uuid4()),
                ts=self.clock.now(),
                run_id=run.id,
                attempt_token=attempt_token,
                tool_name=tool.name,
                tool_version=tool.version,
                decision="deny",
                reason_code=ReasonCode.REPLAY_REJECTED.value,
                latency_ms=None,
                meta={"step": step, "outcome": "denied", "status": "replay"},
            )
            return GatewayResult(
                200,
                {
                    "outcome": "denied",
                    "reason_code": ReasonCode.REPLAY_REJECTED.value,
                    "tool_call_id": existing.id if existing is not None else None,
                    "audit_id": audit.id,
                },
            )

        approval = Approval(
            id=approval_id,
            tool_call_id=tool_call_id,
            run_id=run.id,
            attempt_token=attempt_token,
            reason=f"policy requires approval for {tool.name}@{tool.version}",
            decision=None,
            decided_by=None,
            decision_reason=None,
            decided_at=None,
            expires_at=expires_at,
            status=ApprovalStatus.PENDING.value,
            used_at=None,
            used_by_tool_call_id=None,
        )
        self.repo.create_approval(approval)
        self.repo.update_tool_call(tool_call_id, approval_id=approval.id)

        suspended = self.run_service.suspend_for_approval(
            run,
            approval_id=approval.id,
            tool_call_id=tool_call_id,
            tool_name=tool.name,
            tool_version=tool.version,
            step=step,
            expires_at=expires_at,
        )
        if suspended is None:
            # A concurrent transition moved the run between ownership check and suspend.
            # Fail closed: the approval can never authorise anything and the call is denied.
            self.repo.update_approval(approval.id, status=ApprovalStatus.STALE.value)
            self.repo.update_tool_call(
                tool_call_id,
                status=ToolCallStatus.DENIED.value,
                reason_code=ReasonCode.RUN_NOT_RUNNING.value,
            )
            audit = self._record_audit(
                audit_id=audit_id,
                ts=self.clock.now(),
                run_id=run.id,
                attempt_token=attempt_token,
                tool_name=tool.name,
                tool_version=tool.version,
                decision="deny",
                reason_code=ReasonCode.RUN_NOT_RUNNING.value,
                latency_ms=None,
                approval_id=approval.id,
                meta={
                    "step": step,
                    "outcome": "denied",
                    "status": ToolCallStatus.DENIED.value,
                    "policy_rule_id": decision.rule_id,
                    "rule_version": decision.rule_version,
                },
            )
            return GatewayResult(
                409,
                {
                    "outcome": "denied",
                    "reason_code": ReasonCode.RUN_NOT_RUNNING.value,
                    "tool_call_id": tool_call_id,
                    "approval_id": approval.id,
                    "audit_id": audit.id,
                },
            )

        self._record_audit(
            audit_id=audit_id,
            ts=now,
            run_id=run.id,
            attempt_token=attempt_token,
            tool_name=tool.name,
            tool_version=tool.version,
            decision="require_approval",
            reason_code=ReasonCode.APPROVAL_REQUIRED.value,
            latency_ms=None,
            approval_id=approval.id,
            meta={
                "step": step,
                "outcome": "awaiting_approval",
                "status": ToolCallStatus.AWAITING_APPROVAL.value,
                "policy_rule_id": decision.rule_id,
                "rule_version": decision.rule_version,
            },
        )
        return GatewayResult(
            202,
            {
                "outcome": "awaiting_approval",
                "tool_call_id": tool_call_id,
                "approval_id": approval.id,
                "reason_code": ReasonCode.APPROVAL_REQUIRED.value,
                "expires_at": _iso(expires_at),
                "audit_id": audit_id,
            },
        )

    def _deny_resumed_call(
        self,
        *,
        run: Any,
        attempt_token: str,
        existing: ToolCall,
        step: int,
        reason_code: str,
        approval_id: str | None,
    ) -> GatewayResult:
        now = self.clock.now()
        self.repo.update_tool_call(
            existing.id,
            status=ToolCallStatus.DENIED_BY_POLICY.value,
            reason_code=reason_code,
            error_code=reason_code,
            finished_at=now,
        )
        rule = (
            self.repo.get_policy_rule(existing.policy_rule_id)
            if existing.policy_rule_id
            else None
        )
        audit_id = str(uuid.uuid4())
        audit = self._record_audit(
            audit_id=audit_id,
            ts=now,
            run_id=run.id,
            attempt_token=attempt_token,
            tool_name=existing.tool_name,
            tool_version=existing.tool_version,
            decision="deny",
            reason_code=reason_code,
            latency_ms=None,
            approval_id=approval_id,
            meta={
                "step": step,
                "outcome": "denied",
                "status": ToolCallStatus.DENIED_BY_POLICY.value,
                "policy_rule_id": existing.policy_rule_id,
                "rule_version": rule.rule_version if rule is not None else None,
            },
        )
        return GatewayResult(
            409,
            {
                "outcome": "denied",
                "reason_code": reason_code,
                "tool_call_id": existing.id,
                "approval_id": approval_id,
                "audit_id": audit.id,
            },
        )

    def _resume_approved_call(
        self,
        *,
        run: Any,
        attempt_token: str,
        existing: ToolCall,
        tool: ToolDefinition,
        server: McpServer,
        arguments: dict[str, Any],
        args_hash: str,
        step: int,
    ) -> GatewayResult:
        if (
            existing.tool_name != tool.name
            or existing.tool_version != tool.version
            or existing.args_hash != args_hash
        ):
            audit = self._record_audit(
                audit_id=str(uuid.uuid4()),
                ts=self.clock.now(),
                run_id=run.id,
                attempt_token=attempt_token,
                tool_name=existing.tool_name,
                tool_version=existing.tool_version,
                decision="deny",
                reason_code=ReasonCode.REPLAY_REJECTED.value,
                latency_ms=None,
                approval_id=existing.approval_id,
                meta={"step": step, "outcome": "denied", "status": "replay"},
            )
            return GatewayResult(
                200,
                {
                    "outcome": "denied",
                    "reason_code": ReasonCode.REPLAY_REJECTED.value,
                    "tool_call_id": existing.id,
                    "audit_id": audit.id,
                },
            )

        if (
            self._admitted_tool_call_count(run.id, existing.tool_name)
            > self.max_calls_per_tool_per_run
        ):
            return self._deny_resumed_call(
                run=run,
                attempt_token=attempt_token,
                existing=existing,
                step=step,
                reason_code=ReasonCode.RATE_LIMITED.value,
                approval_id=existing.approval_id,
            )

        approval = (
            self.repo.get_approval(existing.approval_id)
            if existing.approval_id is not None
            else self.repo.get_approval_by_tool_call(existing.id)
        )
        if approval is None:
            return self._deny_resumed_call(
                run=run,
                attempt_token=attempt_token,
                existing=existing,
                step=step,
                reason_code=ReasonCode.APPROVAL_REQUIRED.value,
                approval_id=existing.approval_id,
            )
        try:
            self.approvals.consume(
                approval.id,
                tool_call_id=existing.id,
                attempt_token=attempt_token,
            )
        except (
            ApprovalExpired,
            ApprovalStale,
            ApprovalReplayed,
            ApprovalNotApproved,
            ApprovalNotFound,
        ) as exc:
            return self._deny_resumed_call(
                run=run,
                attempt_token=attempt_token,
                existing=existing,
                step=step,
                reason_code=exc.code,
                approval_id=approval.id,
            )

        started_at = self.clock.now()
        audit_id = str(uuid.uuid4())
        self.repo.update_tool_call(
            existing.id,
            status=ToolCallStatus.RUNNING.value,
            reason_code=None,
            error_code=None,
            started_at=started_at,
            finished_at=None,
            latency_ms=None,
            output_bytes=None,
            result_summary=None,
            audit_id=audit_id,
        )
        rule = (
            self.repo.get_policy_rule(existing.policy_rule_id)
            if existing.policy_rule_id
            else None
        )
        return self._execute_call(
            run=run,
            attempt_token=attempt_token,
            tool=tool,
            server=server,
            tool_call_id=existing.id,
            arguments=arguments,
            step=step,
            started_at=started_at,
            audit_id=audit_id,
            policy_rule_id=existing.policy_rule_id,
            rule_version=rule.rule_version if rule is not None else None,
            approval_id=approval.id,
            advance_cursor=True,
        )

    def _execute_call(
        self,
        *,
        run: Any,
        attempt_token: str,
        tool: ToolDefinition,
        server: McpServer,
        tool_call_id: str,
        arguments: dict[str, Any],
        step: int,
        started_at: datetime,
        audit_id: str,
        policy_rule_id: str | None,
        rule_version: int | None,
        approval_id: str | None = None,
        advance_cursor: bool = False,
    ) -> GatewayResult:
        failure_reason: str | None = None
        timeout = self.tool_timeouts.get(
            tool.name, self.default_timeout_seconds
        )
        try:
            if timeout is None:
                adapter_result = self.adapter.call_tool(
                    server, tool.name, arguments
                )
            else:
                executor = ThreadPoolExecutor(max_workers=1)
                future = executor.submit(
                    self.adapter.call_tool, server, tool.name, arguments
                )
                try:
                    adapter_result = future.result(timeout=timeout)
                finally:
                    executor.shutdown(wait=False, cancel_futures=True)
        except TimeoutError:
            failure_reason = ReasonCode.TIMEOUT.value
            adapter_result = AdapterCallResult(
                data=None, is_error=True, error_code=failure_reason
            )
        except Exception:
            failure_reason = ReasonCode.SERVER_UNAVAILABLE.value
            adapter_result = AdapterCallResult(
                data=None, is_error=True, error_code=failure_reason
            )

        finished_at = self.clock.now()
        latency_ms = max(
            0, int(round((finished_at - started_at).total_seconds() * 1000.0))
        )
        is_error = bool(adapter_result.is_error) or failure_reason is not None
        if is_error:
            error_code = (
                failure_reason
                or adapter_result.error_code
                or (
                    ReasonCode.MALFORMED_REPLY.value
                    if adapter_result.data is None
                    else "tool_error"
                )
            )
        else:
            error_code = None
        try:
            built = build_result_envelope(
                tool_name=tool.name,
                tool_version=tool.version,
                data=adapter_result.data,
                error_code=error_code,
                latency_ms=latency_ms,
                is_error=is_error,
            )
        except ResultEnvelopeError:
            is_error = True
            error_code = ReasonCode.RESULT_INVALID.value
            built = build_result_envelope(
                tool_name=tool.name,
                tool_version=tool.version,
                data=None,
                error_code=error_code,
                latency_ms=latency_ms,
                is_error=True,
            )
        envelope = built.envelope
        call_status = (
            ToolCallStatus.FAILED.value if is_error else ToolCallStatus.SUCCEEDED.value
        )
        result_summary = {
            "status": envelope["status"],
            "output_count": envelope["output_count"],
            "output_bytes": envelope["output_bytes"],
            "truncated": envelope["truncated"],
            "error_code": error_code,
            "original_output_bytes": built.original_bytes,
            "raw_cap_exceeded": built.raw_cap_exceeded,
        }
        self.repo.update_tool_call(
            tool_call_id,
            status=call_status,
            reason_code=error_code,
            finished_at=finished_at,
            latency_ms=latency_ms,
            output_bytes=envelope["output_bytes"],
            result_summary=result_summary,
            error_code=error_code,
        )
        self._record_audit(
            audit_id=audit_id,
            ts=finished_at,
            run_id=run.id,
            attempt_token=attempt_token,
            tool_name=tool.name,
            tool_version=tool.version,
            decision="error" if is_error else "allow",
            reason_code=error_code,
            latency_ms=latency_ms,
            approval_id=approval_id,
            meta={
                "step": step,
                "outcome": "failed" if is_error else "succeeded",
                "status": call_status,
                "policy_rule_id": policy_rule_id,
                "rule_version": rule_version,
            },
        )
        if advance_cursor:
            self.run_service.advance_step_cursor(
                run, next_step=step + 1, clear_pending=True
            )
        body: dict[str, Any] = {
            "outcome": "failed" if is_error else "succeeded",
            "tool_call_id": tool_call_id,
            "started_at": _iso(started_at),
            "finished_at": _iso(finished_at),
            "latency_ms": latency_ms,
            "output": envelope,
            "audit_id": audit_id,
        }
        if is_error:
            body["reason_code"] = error_code
        return GatewayResult(200, body)

    def handle_tool_call(
        self,
        *,
        run_id: str,
        attempt_token: str,
        tool_name: str,
        tool_version: str | None,
        arguments: dict[str, Any],
        step: int,
    ) -> GatewayResult:
        attempt_token = str(attempt_token)
        run = self.repo.get_run(run_id)
        args_hash = ""
        args_summary: dict[str, Any] = {"keys": [], "size_bytes": 0}
        canonical: bytes | None = None
        try:
            canonical = _canonical_arguments(arguments)
            args_hash = hashlib.sha256(canonical).hexdigest()
            args_summary = _args_summary(arguments, len(canonical))
        except InvalidRequest:
            pass

        # 1. Resolve registered tool + server (deny unknown tool/version before anything else).
        tool, server, resolve_error = self._resolve_tool(tool_name, tool_version)
        if resolve_error is not None or tool is None or server is None:
            return self._deny(
                run=run,
                run_id=run_id,
                attempt_token=attempt_token,
                tool_name=tool_name,
                tool_version=tool_version,
                step=step,
                reason=resolve_error or ReasonCode.TOOL_UNKNOWN,
                args_hash=args_hash,
                args_summary=args_summary,
            )

        # 2. Validate arguments against captured input schema and size cap.
        if canonical is None:
            return self._deny(
                run=run,
                run_id=run_id,
                attempt_token=attempt_token,
                tool_name=tool.name,
                tool_version=tool.version,
                step=step,
                reason=ReasonCode.SCHEMA_INVALID,
                args_hash=args_hash,
                args_summary=args_summary,
            )
        try:
            validate_arguments(arguments, tool.input_schema)
        except InvalidRequest:
            return self._deny(
                run=run,
                run_id=run_id,
                attempt_token=attempt_token,
                tool_name=tool.name,
                tool_version=tool.version,
                step=step,
                reason=ReasonCode.SCHEMA_INVALID,
                args_hash=args_hash,
                args_summary=args_summary,
            )
        if len(canonical) > self.args_max_bytes:
            return self._deny(
                run=run,
                run_id=run_id,
                attempt_token=attempt_token,
                tool_name=tool.name,
                tool_version=tool.version,
                step=step,
                reason=ReasonCode.ARGS_TOO_LARGE,
                args_hash=args_hash,
                args_summary=args_summary,
            )

        # 3. Ownership: run must be running and the attempt token must match.
        if run is None or str(run.status) != "running":
            return self._deny(
                run=run,
                run_id=run_id,
                attempt_token=attempt_token,
                tool_name=tool.name,
                tool_version=tool.version,
                step=step,
                reason=ReasonCode.RUN_NOT_RUNNING,
                args_hash=args_hash,
                args_summary=args_summary,
                http_status=409,
                persist_call=False,
            )
        if not _token_matches(run.attempt_token, attempt_token):
            return self._deny(
                run=run,
                run_id=run_id,
                attempt_token=attempt_token,
                tool_name=tool.name,
                tool_version=tool.version,
                step=step,
                reason=ReasonCode.ATTEMPT_NOT_OWNER,
                args_hash=args_hash,
                args_summary=args_summary,
            )
        existing = self.repo.get_tool_call_by_step(run.id, attempt_token, step)
        if existing is not None:
            if existing.status == ToolCallStatus.AWAITING_APPROVAL.value:
                return self._resume_approved_call(
                    run=run,
                    attempt_token=attempt_token,
                    existing=existing,
                    tool=tool,
                    server=server,
                    arguments=arguments,
                    args_hash=args_hash,
                    step=step,
                )
            audit = self._record_audit(
                audit_id=str(uuid.uuid4()),
                ts=self.clock.now(),
                run_id=run.id,
                attempt_token=attempt_token,
                tool_name=existing.tool_name,
                tool_version=existing.tool_version,
                decision="deny",
                reason_code=ReasonCode.REPLAY_REJECTED.value,
                latency_ms=None,
                meta={"step": step, "outcome": "denied", "status": "replay"},
            )
            return GatewayResult(
                200,
                {
                    "outcome": "denied",
                    "reason_code": ReasonCode.REPLAY_REJECTED.value,
                    "tool_call_id": existing.id,
                    "audit_id": audit.id,
                },
            )

        # 4. Policy: deterministic first match, deny by default, fail closed on error.
        try:
            decision = self.policy.evaluate(
                tool_name=tool.name,
                tool_version=tool.version,
                arguments=arguments,
                risk_class=tool.risk_class,
            )
        except Exception:
            decision = fail_closed_decision()
        if decision.effect is PolicyEffect.REQUIRE_APPROVAL:
            if self._rate_limited(run.id, tool.name):
                return self._deny(
                    run=run,
                    run_id=run_id,
                    attempt_token=attempt_token,
                    tool_name=tool.name,
                    tool_version=tool.version,
                    step=step,
                    reason=ReasonCode.RATE_LIMITED,
                    args_hash=args_hash,
                    args_summary=args_summary,
                    status=ToolCallStatus.BUDGET_EXCEEDED.value,
                    policy_rule_id=decision.rule_id,
                    rule_version=decision.rule_version,
                )
            return self._request_approval(
                run=run,
                attempt_token=attempt_token,
                tool=tool,
                step=step,
                args_hash=args_hash,
                args_summary=args_summary,
                decision=decision,
            )
        if decision.effect is not PolicyEffect.ALLOW:
            return self._deny(
                run=run,
                run_id=run_id,
                attempt_token=attempt_token,
                tool_name=tool.name,
                tool_version=tool.version,
                step=step,
                reason=decision.reason_code or ReasonCode.TOOL_NOT_ALLOWED,
                args_hash=args_hash,
                args_summary=args_summary,
                status=ToolCallStatus.DENIED_BY_POLICY.value,
                policy_rule_id=decision.rule_id,
                rule_version=decision.rule_version,
            )
        if self._rate_limited(run.id, tool.name):
            return self._deny(
                run=run,
                run_id=run_id,
                attempt_token=attempt_token,
                tool_name=tool.name,
                tool_version=tool.version,
                step=step,
                reason=ReasonCode.RATE_LIMITED,
                args_hash=args_hash,
                args_summary=args_summary,
                status=ToolCallStatus.BUDGET_EXCEEDED.value,
                policy_rule_id=decision.rule_id,
                rule_version=decision.rule_version,
            )

        # 5. Insert the running row first so a concurrent duplicate delivery of the same
        # attempt/step is rejected by the unique constraint before any provider call.
        started_at = self.clock.now()
        tool_call_id = str(uuid.uuid4())
        audit_id = str(uuid.uuid4())
        initial = ToolCall(
            id=tool_call_id,
            run_id=run.id,
            attempt_token=attempt_token,
            step=step,
            tool_name=tool.name,
            tool_version=tool.version,
            args_hash=args_hash,
            args_summary=args_summary,
            status=ToolCallStatus.RUNNING.value,
            policy_rule_id=decision.rule_id,
            reason_code=None,
            started_at=started_at,
            finished_at=None,
            latency_ms=None,
            output_bytes=None,
            result_summary=None,
            error_code=None,
            audit_id=audit_id,
        )
        try:
            self.repo.create_tool_call(initial)
        except ToolCallExists:
            existing = self.repo.get_tool_call_by_step(run.id, attempt_token, step)
            audit = self._record_audit(
                audit_id=str(uuid.uuid4()),
                ts=self.clock.now(),
                run_id=run.id,
                attempt_token=attempt_token,
                tool_name=tool.name,
                tool_version=tool.version,
                decision="deny",
                reason_code=ReasonCode.REPLAY_REJECTED.value,
                latency_ms=None,
                meta={"step": step, "outcome": "denied", "status": "replay"},
            )
            return GatewayResult(
                200,
                {
                    "outcome": "denied",
                    "reason_code": ReasonCode.REPLAY_REJECTED.value,
                    "tool_call_id": existing.id if existing is not None else None,
                    "audit_id": audit.id,
                },
            )

        return self._execute_call(
            run=run,
            attempt_token=attempt_token,
            tool=tool,
            server=server,
            tool_call_id=tool_call_id,
            arguments=arguments,
            step=step,
            started_at=started_at,
            audit_id=audit_id,
            policy_rule_id=decision.rule_id,
            rule_version=decision.rule_version,
        )
