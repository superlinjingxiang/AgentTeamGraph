import { useState } from "react";
import { ChevronDown, ChevronRight, Plug } from "lucide-react";
import { useI18n } from "../i18n";
import type { IntegrationSummary } from "../types";

interface Props {
  profiles: IntegrationSummary[];
}

export function IntegrationsPanel({ profiles }: Props) {
  const { t } = useI18n();
  const [expanded, setExpanded] = useState(false);
  const enabledCount = profiles.filter((p) => p.enabled).length;

  return (
    <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
      <button
        type="button"
        aria-expanded={expanded}
        onClick={() => setExpanded((v) => !v)}
        className="flex w-full items-center justify-between gap-2 text-left"
      >
        <div className="flex items-center gap-2">
          <Plug className="h-4 w-4 text-emerald-400" aria-hidden="true" />
          <span className="text-xs font-semibold text-white">{t("integrations.title")}</span>
          <span className="rounded-full bg-emerald-500/15 px-2 py-0.5 text-[10px] font-semibold tabular-nums text-emerald-300">
            {t("integrations.onBadge", { ready: enabledCount, total: profiles.length })}
          </span>
        </div>
        {expanded ? (
          <ChevronDown className="h-4 w-4 text-slate-400" aria-hidden="true" />
        ) : (
          <ChevronRight className="h-4 w-4 text-slate-400" aria-hidden="true" />
        )}
      </button>

      {!expanded ? (
        <div className="mt-2.5 flex flex-wrap gap-1.5">
          {profiles.filter((p) => p.enabled).map((p) => (
            <span
              key={p.id}
              className="inline-flex items-center gap-1 rounded-md border border-slate-800 bg-slate-950/80 px-2 py-0.5 text-[10px] text-slate-300"
            >
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
              {p.id}
            </span>
          ))}
        </div>
      ) : (
        <div className="mt-3 space-y-2">
          {profiles.length === 0 ? (
            <p className="text-xs text-slate-400">{t("integrations.empty")}</p>
          ) : (
            profiles.map((p) => (
              <div
                key={p.id}
                className="rounded-xl border border-slate-800/90 bg-slate-950/70 p-2.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <span
                      className={`h-2 w-2 shrink-0 rounded-full ${
                        p.enabled ? "bg-emerald-400" : "bg-slate-600"
                      }`}
                    />
                    <span className="truncate font-mono text-xs font-semibold text-slate-100">
                      {p.id}
                    </span>
                  </div>
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] uppercase text-slate-400">
                    {p.kind}
                  </span>
                </div>
                {p.description && (
                  <p className="mt-1 text-[11px] leading-snug text-slate-400">{p.description}</p>
                )}
                <div className="mt-1.5 flex flex-wrap gap-1.5 text-[10px] text-slate-500">
                  {p.mode && <span>mode: {p.mode}</span>}
                  {p.transport && <span>transport: {p.transport}</span>}
                  {p.command && <span>cmd: {p.command}</span>}
                  {p.cli_binary && <span>cli: {p.cli_binary}</span>}
                  {p.owner && <span>owner: {p.owner}</span>}
                </div>
              </div>
            ))
          )}
        </div>
      )}
    </div>
  );
}
