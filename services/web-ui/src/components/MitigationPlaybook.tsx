import { useState } from "react";
import {
  CheckCircle2,
  Circle,
  Clock,
  Lightbulb,
  ShieldAlert,
  Sparkles,
  Target,
} from "lucide-react";
import type {
  AlertDomain,
  MitigationPriority,
  MitigationRecommendation,
} from "../types/api";

interface MitigationPlaybookProps {
  recommendations: MitigationRecommendation[];
  loading: boolean;
}

const ADOPTED_STORAGE_KEY = "focus-shield:adopted-mitigation-steps";

const PRIORITY_STYLE: Record<
  MitigationPriority,
  { label: string; badge: string; border: string; icon: typeof ShieldAlert }
> = {
  high: {
    label: "High Priority",
    badge: "bg-rose-100 text-rose-800 border-rose-200",
    border: "border-l-rose-500",
    icon: ShieldAlert,
  },
  medium: {
    label: "Recommended",
    badge: "bg-amber-100 text-amber-800 border-amber-200",
    border: "border-l-amber-500",
    icon: Lightbulb,
  },
  positive: {
    label: "Keep It Up",
    badge: "bg-emerald-100 text-emerald-800 border-emerald-200",
    border: "border-l-emerald-500",
    icon: Sparkles,
  },
};

const DOMAIN_LABEL: Record<AlertDomain, string> = {
  attention: "Attention",
  focus_hygiene: "Focus Hygiene",
  recovery: "Recovery",
};

function loadAdoptedSteps(): string[] {
  try {
    const raw = window.localStorage.getItem(ADOPTED_STORAGE_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter((v): v is string => typeof v === "string") : [];
  } catch {
    return [];
  }
}

function saveAdoptedSteps(keys: string[]): void {
  try {
    window.localStorage.setItem(ADOPTED_STORAGE_KEY, JSON.stringify(keys.slice(-200)));
  } catch {
    // ignore storage errors
  }
}

export function MitigationPlaybook({ recommendations, loading }: MitigationPlaybookProps) {
  const [adoptedKeys, setAdoptedKeys] = useState<string[]>(() => loadAdoptedSteps());
  const adoptedSet = new Set(adoptedKeys);

  const toggleStep = (stepKey: string) => {
    setAdoptedKeys((prev) => {
      const next = prev.includes(stepKey)
        ? prev.filter((k) => k !== stepKey)
        : [...prev, stepKey];
      saveAdoptedSteps(next);
      return next;
    });
  };

  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-slate-900">
            Actionable Mitigation Playbook &amp; Next Steps
          </h2>
          <p className="text-xs text-slate-500">
            Data-backed focus adjustments generated from your real trigger rules, culprit apps, and
            peak vulnerability windows (checklist saved locally in this browser).
          </p>
        </div>
      </div>

      {loading ? (
        <div className="py-10 text-center text-xs text-slate-500">
          Analyzing behavioral patterns and building mitigation steps...
        </div>
      ) : recommendations.length === 0 ? (
        <div className="py-10 text-center text-xs text-slate-500">
          No insights available for the selected range yet.
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {recommendations.map((rec) => {
            const style = PRIORITY_STYLE[rec.priority];
            const Icon = style.icon;
            const completedCount = rec.next_steps.filter((_, idx) =>
              adoptedSet.has(`${rec.id}:${idx}`),
            ).length;

            return (
              <article
                key={rec.id}
                className={`flex flex-col justify-between rounded-xl border border-slate-200 border-l-4 ${style.border} bg-white p-4 shadow-sm`}
              >
                <div>
                  {/* Card header */}
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span
                        className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase ${style.badge}`}
                      >
                        <Icon className="h-3 w-3" />
                        {style.label}
                      </span>
                      <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-medium text-slate-700">
                        {DOMAIN_LABEL[rec.domain]}
                      </span>
                    </div>

                    {rec.peak_window_local && (
                      <span className="inline-flex items-center gap-1 text-[11px] font-medium text-slate-500">
                        <Clock className="h-3 w-3 text-slate-400" />
                        {rec.peak_window_local}
                      </span>
                    )}
                  </div>

                  {/* Title */}
                  <h3 className="mt-2.5 text-sm font-semibold text-slate-900">{rec.title}</h3>

                  {/* Observed Evidence */}
                  <div className="mt-2 rounded-lg border border-slate-100 bg-slate-50 px-3 py-2 text-xs text-slate-700">
                    <span className="font-semibold text-slate-900">Observed: </span>
                    {rec.evidence}
                  </div>

                  {/* Affected Apps */}
                  {rec.affected_apps.length > 0 && (
                    <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
                      <span className="text-[11px] font-medium text-slate-400">Triggers:</span>
                      {rec.affected_apps.map((app) => (
                        <span
                          key={app}
                          className="rounded-md bg-indigo-50 px-2 py-0.5 text-[11px] font-medium text-indigo-700"
                        >
                          {app}
                        </span>
                      ))}
                    </div>
                  )}

                  {/* Concrete Next Steps Checklist */}
                  <div className="mt-3">
                    <div className="mb-1.5 flex items-center justify-between text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                      <span>Next Steps</span>
                      <span className="font-normal normal-case text-slate-400">
                        {completedCount}/{rec.next_steps.length} adopted
                      </span>
                    </div>
                    <ul className="space-y-1.5">
                      {rec.next_steps.map((step, idx) => {
                        const key = `${rec.id}:${idx}`;
                        const done = adoptedSet.has(key);
                        return (
                          <li key={key}>
                            <button
                              type="button"
                              onClick={() => toggleStep(key)}
                              className={`flex w-full items-start gap-2 rounded-lg px-2 py-1.5 text-left text-xs transition ${
                                done
                                  ? "bg-emerald-50/70 text-slate-500 line-through"
                                  : "text-slate-700 hover:bg-slate-50"
                              }`}
                            >
                              {done ? (
                                <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-600" />
                              ) : (
                                <Circle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-slate-300" />
                              )}
                              <span>{step}</span>
                            </button>
                          </li>
                        );
                      })}
                    </ul>
                  </div>
                </div>

                {/* Target Success Metric */}
                <div className="mt-3 flex items-center gap-1.5 border-t border-slate-100 pt-2.5 text-[11px] text-slate-600">
                  <Target className="h-3.5 w-3.5 shrink-0 text-indigo-500" />
                  <span>
                    <strong className="font-semibold text-slate-800">Goal:</strong>{" "}
                    {rec.target_metric}
                  </span>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
