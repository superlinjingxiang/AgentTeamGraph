"""Root abstract base classes and Template Method lifecycle for pluggable WorkerAdapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from agentteamgraph.adapters.context import (
    AdapterCategory,
    AdapterExecutionContext,
    HealthCheckResult,
)
from agentteamgraph.core.policy import PolicyEngine, PolicyViolation
from agentteamgraph.core.schemas import (
    AdapterType,
    DispatchResult,
    MissionSpec,
    PortfolioConfig,
    RiskLevel,
    WorkOrder,
    WorkOrderStatus,
)

_WORKSPACE_PATH_FIELDS: tuple[str, ...] = ("target_path", "working_dir", "output_path")


def _format_exception_chain(exc: BaseException) -> str:
    """Unwrap TaskGroup ExceptionGroups so HTTP/transport errors surface clearly."""
    if isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        parts = [_format_exception_chain(sub) for sub in exc.exceptions]
        return "; ".join(dict.fromkeys(parts))
    return f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__


class BaseWorkerAdapter(ABC):
    """Template-Method base class for all Layer-2 worker execution adapters.

    Accepts either the v0.4 `AdapterExecutionContext` or legacy v0.1 `PortfolioConfig` so all
    callers and tests remain seamlessly compatible while new code is fully decoupled.
    """

    adapter_type: AdapterType
    category: AdapterCategory = AdapterCategory.ARTIFACT
    supported_actions: tuple[str, ...] = ()
    default_risk_level: RiskLevel = RiskLevel.READ_ONLY

    def _coerce_context(
        self,
        config_or_ctx: AdapterExecutionContext | PortfolioConfig,
        *,
        artifacts_dir: Path | None = None,
        dry_run: bool | None = None,
    ) -> AdapterExecutionContext:
        if isinstance(config_or_ctx, AdapterExecutionContext):
            updates: dict[str, Any] = {}
            if artifacts_dir is not None and artifacts_dir != config_or_ctx.artifacts_dir:
                updates["artifacts_dir"] = artifacts_dir
            if dry_run is not None and dry_run != config_or_ctx.dry_run:
                updates["dry_run"] = dry_run
            return config_or_ctx.model_copy(update=updates) if updates else config_or_ctx
        return AdapterExecutionContext.from_legacy(
            config_or_ctx,
            artifacts_dir=artifacts_dir,
            dry_run=bool(dry_run),
        )

    def validate(
        self,
        work_order: WorkOrder,
        config_or_ctx: AdapterExecutionContext | PortfolioConfig,
    ) -> list[str]:
        """Run common domain validation, workspace path containment, and subclass payload checks."""
        ctx = self._coerce_context(config_or_ctx)
        errors: list[str] = []
        if not work_order.title.strip():
            errors.append("WorkOrder title cannot be empty.")
        if not work_order.objective.strip():
            errors.append("WorkOrder objective cannot be empty.")

        if self.supported_actions:
            action = str(work_order.payload.get("action") or "").strip()
            if action and action not in self.supported_actions:
                allowed = ", ".join(self.supported_actions)
                errors.append(
                    f"Unsupported action `{action}` for adapter `{self.adapter_type.value}` "
                    f"(supported: {allowed})."
                )

        errors.extend(
            self.validate_workspace_paths(
                work_order,
                mission=ctx.mission,
                policy=ctx.policy,
            )
        )
        errors.extend(self._validate_payload(work_order, ctx))
        return errors

    def _validate_payload(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> list[str]:
        """Subclass validation hook for adapter-specific payload and profile checks."""
        return []

    def validate_workspace_paths(
        self,
        work_order: WorkOrder,
        mission: MissionSpec | None = None,
        policy: PolicyEngine | None = None,
    ) -> list[str]:
        """Validate optional path fields in `work_order.payload` against `mission.workspaces`."""
        if mission is None:
            return []

        payload = work_order.payload or {}
        active_policy = policy or PolicyEngine()
        raw_ws_id = (
            work_order.workspace_id.strip() or str(payload.get("workspace_id") or "").strip()
        )
        workspace_ids = [raw_ws_id] if raw_ws_id else None

        errors: list[str] = []
        for field_name in _WORKSPACE_PATH_FIELDS:
            raw_value = payload.get(field_name)
            if raw_value is None:
                continue
            if isinstance(raw_value, str) and not raw_value.strip():
                continue
            if not isinstance(raw_value, (str, Path)):
                errors.append(
                    f"Payload field `{field_name}` must be a path string, got {type(raw_value).__name__}."
                )
                continue
            try:
                active_policy.validate_path_in_workspaces(
                    raw_value,
                    mission.workspaces,
                    workspace_ids=workspace_ids,
                )
            except PolicyViolation as exc:
                errors.append(f"Payload field `{field_name}` failed workspace policy: {exc}")
        return errors

    def preview(
        self,
        work_order: WorkOrder,
        config_or_ctx: AdapterExecutionContext | PortfolioConfig,
    ) -> str:
        """Return a redacted human-readable side-effect preview for HITL review."""
        ctx = self._coerce_context(config_or_ctx)
        raw_preview = self._build_preview(work_order, ctx)
        return ctx.secrets.redact_text(raw_preview)

    @abstractmethod
    def _build_preview(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> str:
        """Build human-readable HITL preview string (secrets are auto-redacted by base class)."""

    async def execute(
        self,
        work_order: WorkOrder,
        config_or_ctx: AdapterExecutionContext | PortfolioConfig,
        artifacts_dir: Path | None = None,
        dry_run: bool | None = None,
    ) -> DispatchResult:
        """Template Method executing validation, dry-run/live dispatch, error safety, and redaction."""
        ctx = self._coerce_context(
            config_or_ctx,
            artifacts_dir=artifacts_dir,
            dry_run=dry_run,
        )
        errors = self.validate(work_order, ctx)
        if errors:
            return self._redact_result(
                DispatchResult(
                    work_order_id=work_order.id,
                    adapter_type=self.adapter_type,
                    status=WorkOrderStatus.FAILED,
                    dry_run=ctx.dry_run,
                    summary="Validation failed before execution: " + "; ".join(errors),
                ),
                ctx,
            )

        try:
            if ctx.dry_run:
                result = await self._execute_dry_run(work_order, ctx)
            else:
                result = await self._execute_live(work_order, ctx)
        except Exception as exc:  # noqa: BLE001
            detail = _format_exception_chain(exc)
            result = DispatchResult(
                work_order_id=work_order.id,
                adapter_type=self.adapter_type,
                status=WorkOrderStatus.FAILED,
                dry_run=ctx.dry_run,
                summary=f"Adapter `{self.adapter_type.value}` failed: {detail}",
            )

        return self._redact_result(result, ctx)

    async def _execute_dry_run(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> DispatchResult:
        """Default dry-run implementation returning a validated preview summary."""
        preview_text = self._build_preview(work_order, ctx)
        return DispatchResult(
            work_order_id=work_order.id,
            adapter_type=self.adapter_type,
            status=WorkOrderStatus.EXECUTED,
            dry_run=True,
            summary=f"[Dry-Run] {preview_text}",
            output_excerpt=preview_text[:500],
        )

    @abstractmethod
    async def _execute_live(
        self,
        work_order: WorkOrder,
        ctx: AdapterExecutionContext,
    ) -> DispatchResult:
        """Execute the approved side effect against the target system."""

    async def health_check(
        self,
        ctx: AdapterExecutionContext,
        *,
        profile_id: str | None = None,
    ) -> HealthCheckResult:
        """Default health check hook overridden by remote HTTP/MCP adapters."""
        return HealthCheckResult(
            healthy=True,
            adapter_type=self.adapter_type,
            profile_id=profile_id,
            summary=f"Adapter `{self.adapter_type.value}` is ready.",
        )

    @staticmethod
    def _write_audit_artifact(
        artifacts_dir: Path,
        subdir: str,
        filename: str,
        content: str,
    ) -> Path:
        out_dir = artifacts_dir / subdir
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / filename
        out_path.write_text(content, encoding="utf-8")
        return out_path

    @staticmethod
    def _redact_result(
        result: DispatchResult,
        ctx: AdapterExecutionContext,
    ) -> DispatchResult:
        return result.model_copy(
            update={
                "summary": ctx.secrets.redact_text(result.summary),
                "output_excerpt": ctx.secrets.redact_text(result.output_excerpt),
            }
        )


class BaseArtifactAdapter(BaseWorkerAdapter):
    """Intermediate base class for local artifact/plan exporters."""

    category = AdapterCategory.ARTIFACT
    default_risk_level = RiskLevel.READ_ONLY


class BaseProtocolBridgeAdapter(BaseWorkerAdapter):
    """Intermediate base class for protocol-level tool bridges (e.g. MCP)."""

    category = AdapterCategory.PROTOCOL_BRIDGE
    default_risk_level = RiskLevel.WRITE_LOW

    @abstractmethod
    async def list_remote_tools(
        self,
        profile_id: str,
        ctx: AdapterExecutionContext,
    ) -> list[dict[str, Any]]:
        """Discover available remote tool descriptors from the configured protocol endpoint."""


__all__ = [
    "BaseArtifactAdapter",
    "BaseProtocolBridgeAdapter",
    "BaseWorkerAdapter",
]
