import { createFileRoute, Link } from "@tanstack/react-router";
import { useState, type ReactNode } from "react";
import {
  Gavel,
  Plus,
  Play,
  Trash2,
  X,
  Sparkles,
  CheckCircle2,
  AlertCircle,
  KeyRound,
  Globe,
  Sliders,
  ChevronDown,
  ChevronUp,
  Save,
  Eye,
  EyeOff,
  RefreshCw,
  ArrowRight,
  ShieldCheck,
  Cpu,
} from "lucide-react";
import { PageHeader } from "@/components/layout/AppShell";
import { LiveDot, Segmented, btnGhost, btnPrimary, inputCls } from "@/components/shared/primitives";
import {
  useJudgesList,
  useJudgeProviders,
  useSaveCredentials,
  useTestProviderCredentials,
  useCreateJudge,
  useEvalJudge,
  useDeleteJudge,
  useDetectorsList,
} from "@/api/queries";
import { useFilters } from "@/context/filter-context";
import { Can } from "@/context/auth-context";
import { cn } from "@/lib/utils";
import { detectorBadgeStyle } from "@/lib/detector-colors";
import type { ApiJudge, ApiProviderInfo, ApiProviderModel, ApiTokenDetector } from "@/api/client";

export const Route = createFileRoute("/judges")({
  head: () => ({
    meta: [
      { title: "Judges — Mistral Observability Workflow Reliability" },
      {
        name: "description",
        content:
          "Multi-provider LLM-as-judge definitions, rubrics, and scoring schemas (Mistral, OpenAI, Anthropic, NVIDIA, Groq, Google).",
      },
      { property: "og:title", content: "Judges — Mistral Observability Workflow Reliability" },
      {
        property: "og:description",
        content: "Manage multi-provider judge rubrics and scoring schemas.",
      },
    ],
  }),
  component: Judges,
});

// ── Provider Colors & Helpers ─────────────────────────────────────────────────

const PROVIDER_COLORS: Record<string, { bg: string; text: string; border: string }> = {
  mistral: {
    bg: "rgba(249, 115, 22, 0.12)",
    text: "#F97316",
    border: "rgba(249, 115, 22, 0.4)",
  },
  openai: {
    bg: "rgba(16, 185, 129, 0.12)",
    text: "#10B981",
    border: "rgba(16, 185, 129, 0.4)",
  },
  anthropic: {
    bg: "rgba(217, 119, 6, 0.12)",
    text: "#D97706",
    border: "rgba(217, 119, 6, 0.4)",
  },
  nvidia: {
    bg: "rgba(118, 185, 0, 0.15)",
    text: "#76B900",
    border: "rgba(118, 185, 0, 0.5)",
  },
  groq: {
    bg: "rgba(236, 72, 153, 0.12)",
    text: "#EC4899",
    border: "rgba(236, 72, 153, 0.4)",
  },
  google: {
    bg: "rgba(59, 130, 246, 0.12)",
    text: "#3B82F6",
    border: "rgba(59, 130, 246, 0.4)",
  },
  custom: {
    bg: "rgba(139, 92, 246, 0.12)",
    text: "#8B5CF6",
    border: "rgba(139, 92, 246, 0.4)",
  },
};

function getProviderStyle(provider?: string) {
  const p = (provider || "mistral").toLowerCase();
  return (
    PROVIDER_COLORS[p] || {
      bg: "rgba(139, 92, 246, 0.12)",
      text: "#8B5CF6",
      border: "rgba(139, 92, 246, 0.4)",
    }
  );
}

function getProviderDisplayName(provider?: string) {
  const p = (provider || "mistral").toLowerCase();
  switch (p) {
    case "mistral":
      return "Mistral AI";
    case "openai":
      return "OpenAI";
    case "anthropic":
      return "Anthropic";
    case "nvidia":
      return "NVIDIA NIM";
    case "groq":
      return "Groq";
    case "google":
      return "Google Gemini";
    default:
      return "Custom LLM";
  }
}

// ── Skeletons ─────────────────────────────────────────────────────────────────

function SkeletonCard() {
  return <div className="h-[168px] animate-pulse rounded-lg border bg-card" />;
}

// ── Cards ─────────────────────────────────────────────────────────────────────
// Both cards follow one shape: what it is (name, one meta line), what it does
// (two lines), and one action. Everything else sits behind "Details".

/** How many label chips a card shows before folding the rest into "+N". */
const VISIBLE_LABELS = 3;

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-subtle">{label}</dt>
      <dd className="mt-0.5 break-words text-foreground/90">{children}</dd>
    </div>
  );
}

function DetailsToggle({ open, onClick }: { open: boolean; onClick: () => void }) {
  return (
    <button
      onClick={onClick}
      aria-expanded={open}
      className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
    >
      <ChevronDown className={cn("size-3.5 transition-transform", open && "rotate-180")} />
      {open ? "Hide details" : "Details"}
    </button>
  );
}

function JudgeCard({
  judge: j,
  onTest,
  onDelete,
}: {
  judge: ApiJudge;
  onTest: () => void;
  onDelete: () => void;
}) {
  const [open, setOpen] = useState(false);
  const provider = getProviderStyle(j.provider);
  const isScore = j.output?.type === "REGRESSION";
  const labels = isScore ? [] : (j.output?.options ?? []).map((o) => o.value);
  const scoring = isScore
    ? `Score ${j.output?.min ?? 1}–${j.output?.max ?? 5}`
    : `${labels.length} label${labels.length === 1 ? "" : "s"}`;

  return (
    <article className="group flex flex-col rounded-lg border bg-card p-4">
      <div className="flex items-start justify-between gap-3">
        <h3 className="text-[14px] leading-snug font-medium">{j.name}</h3>
        <Can permission="judges:manage">
          <button
            onClick={onDelete}
            aria-label={`Delete judge ${j.name}`}
            title="Delete judge"
            className="-mt-1 -mr-1 shrink-0 rounded p-1.5 text-subtle opacity-0 transition-opacity group-hover:opacity-100 hover:bg-muted hover:text-destructive focus-visible:opacity-100"
          >
            <Trash2 className="size-3.5" />
          </button>
        </Can>
      </div>

      <div className="mt-1 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-xs text-muted-foreground">
        <span className="inline-flex items-center gap-1.5">
          <span className="size-1.5 rounded-full" style={{ background: provider.text }} />
          {getProviderDisplayName(j.provider)}
        </span>
        <span className="text-subtle">·</span>
        <span className="font-mono text-[11px]">{j.model_name || "mistral-large-latest"}</span>
        <span className="text-subtle">·</span>
        <span>{scoring}</span>
      </div>

      <p className="mt-2.5 line-clamp-2 text-[13px] leading-relaxed text-muted-foreground" title={j.description}>
        {j.description}
      </p>

      {labels.length > 0 && !open && (
        <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
          {labels.slice(0, VISIBLE_LABELS).map((label) => (
            <LabelChip key={label}>{label}</LabelChip>
          ))}
          {labels.length > VISIBLE_LABELS && (
            <span className="text-[11px] text-subtle" title={labels.slice(VISIBLE_LABELS).join(", ")}>
              +{labels.length - VISIBLE_LABELS} more
            </span>
          )}
        </div>
      )}

      {open && (
        <dl className="mt-3 space-y-3 border-t pt-3 text-xs">
          {labels.length > 0 && (
            <Fact label="Labels">
              <span className="flex flex-wrap gap-1.5">
                {labels.map((label) => (
                  <LabelChip key={label}>{label}</LabelChip>
                ))}
              </span>
            </Fact>
          )}
          {isScore && (j.output?.min_description || j.output?.max_description) && (
            <Fact label="Scale">
              {j.output?.min_description && (
                <span className="block text-muted-foreground">
                  <span className="tnum text-foreground/90">{j.output?.min ?? 1}</span> — {j.output.min_description}
                </span>
              )}
              {j.output?.max_description && (
                <span className="mt-1 block text-muted-foreground">
                  <span className="tnum text-foreground/90">{j.output?.max ?? 5}</span> — {j.output.max_description}
                </span>
              )}
            </Fact>
          )}
          {j.instructions && (
            <Fact label="Rubric prompt">
              <span className="block max-h-40 overflow-y-auto leading-relaxed whitespace-pre-wrap text-muted-foreground">
                {j.instructions}
              </span>
            </Fact>
          )}
          <Fact label="Runs on">
            {j.is_custom_provider ? "Your provider key" : "Mistral, natively"}
            {j.base_url && <span className="ml-1 font-mono text-[11px] text-muted-foreground">({j.base_url})</span>}
          </Fact>
          <Fact label="Judge ID">
            <span className="font-mono text-[11px] select-all">{j.id}</span>
          </Fact>
        </dl>
      )}

      <div className="mt-auto flex items-center justify-between gap-3 pt-3.5">
        <DetailsToggle open={open} onClick={() => setOpen((v) => !v)} />
        <Can permission="evaluations:run">
          <button onClick={onTest} className={cn(btnGhost, "h-7 px-2.5 text-xs")}>
            <Play className="size-3" /> Test
          </button>
        </Can>
      </div>
    </article>
  );
}

function LabelChip({ children }: { children: ReactNode }) {
  return (
    <span className="rounded bg-muted px-1.5 py-0.5 font-mono text-[10.5px] text-muted-foreground">
      {children}
    </span>
  );
}

function DetectorCard({ detector: d }: { detector: ApiTokenDetector }) {
  const [open, setOpen] = useState(false);
  return (
    <article className="flex flex-col rounded-lg border bg-card p-4">
      <div className="flex items-start justify-between gap-3">
        <h3 className="flex items-center gap-2 text-[14px] leading-snug font-medium">
          <span
            className="shrink-0 rounded border px-1.5 py-0.5 font-mono text-[10.5px] font-semibold"
            style={detectorBadgeStyle(d.id)}
          >
            {d.code}
          </span>
          {d.name}
        </h3>
      </div>

      <div className="mt-1 text-xs text-muted-foreground">
        Rule-based, no LLM
        <span className="text-subtle"> · </span>
        {d.auto_fixable ? (
          <span className="text-success">Can be auto-fixed</span>
        ) : (
          <span title="Reported for review; no fix is generated">Observation only</span>
        )}
      </div>

      <p className="mt-2.5 line-clamp-2 text-[13px] leading-relaxed text-muted-foreground" title={d.description}>
        {d.description}
      </p>

      {open && (
        <dl className="mt-3 space-y-3 border-t pt-3 text-xs">
          <Fact label="Fires when">{d.trigger_condition}</Fact>
          <Fact label="Waste is counted as">{d.waste_model}</Fact>
          <Fact label="Suggested fix">{d.remediation_style}</Fact>
        </dl>
      )}

      <div className="mt-auto flex items-center justify-between gap-3 pt-3.5">
        <DetailsToggle open={open} onClick={() => setOpen((v) => !v)} />
        <Link
          to="/tokens"
          className="inline-flex items-center gap-1 text-xs text-accent-foreground hover:underline"
        >
          See findings <ArrowRight className="size-3" />
        </Link>
      </div>
    </article>
  );
}

// ── Main Page Component ───────────────────────────────────────────────────────

type JudgesTab = "judges" | "detectors";

function Judges() {
  const { filters } = useFilters();
  // Judges are configured here; detectors are built in. They are separate lists, never mixed.
  const [tab, setTab] = useState<JudgesTab>("judges");
  const [selectedType, setSelectedType] = useState<"all" | "REGRESSION" | "CLASSIFICATION">("all");
  const [selectedProvider, setSelectedProvider] = useState<string>("all");
  const [detectorFilter, setDetectorFilter] = useState<"all" | "fixable" | "observation">("all");
  const [activeEvalJudge, setActiveEvalJudge] = useState<ApiJudge | null>(null);
  const [showCreateModal, setShowCreateModal] = useState<boolean>(false);

  const typeFilter = selectedType !== "all" ? [selectedType] : undefined;
  const providerFilter = selectedProvider !== "all" ? [selectedProvider] : undefined;

  const queryParams: { q?: string; type_filter?: string[]; provider_filter?: string[] } = {};
  if (filters.search) queryParams.q = filters.search;
  if (typeFilter) queryParams.type_filter = typeFilter;
  if (providerFilter) queryParams.provider_filter = providerFilter;

  const { data, isLoading, isError } = useJudgesList(queryParams);
  const { data: providersData } = useJudgeProviders();
  const { data: detectorsData, isLoading: isDetectorsLoading } = useDetectorsList();

  const deleteMutation = useDeleteJudge();
  const judges: ApiJudge[] = data?.judges ?? [];
  const detectors: ApiTokenDetector[] = detectorsData?.detectors ?? [];

  const searchedDetectors = detectors.filter((d) => {
    if (!filters.search) return true;
    const q = filters.search.toLowerCase();
    return (
      d.name.toLowerCase().includes(q) ||
      d.code.toLowerCase().includes(q) ||
      d.description.toLowerCase().includes(q)
    );
  });
  const filteredDetectors = searchedDetectors.filter((d) =>
    detectorFilter === "fixable" ? d.auto_fixable : detectorFilter === "observation" ? !d.auto_fixable : true,
  );

  const handleDelete = (judgeId: string, judgeName: string) => {
    if (confirm(`Are you sure you want to delete judge "${judgeName}"?`)) {
      deleteMutation.mutate(judgeId);
    }
  };

  const providersList = providersData?.providers ?? [];
  const hasJudgeFilters = selectedProvider !== "all" || selectedType !== "all" || !!filters.search;

  const tabs: { id: JudgesTab; label: string; count: number | null }[] = [
    { id: "judges", label: "Judges", count: isLoading ? null : judges.length },
    { id: "detectors", label: "Built-in detectors", count: isDetectorsLoading ? null : searchedDetectors.length },
  ];

  return (
    <div className="mx-auto w-full max-w-[1440px] px-6 py-6">
      <PageHeader
        title="Judges"
        description="Judges score a trace against a rubric you write. Built-in detectors find token waste with fixed rules."
        right={
          <Can permission="judges:manage">
            <button onClick={() => setShowCreateModal(true)} className={btnPrimary}>
              <Plus className="size-3.5" /> New judge
            </button>
          </Can>
        }
      />

      {/* One row: which list, and the filters for that list. */}
      <div className="mb-4 flex flex-wrap items-end justify-between gap-x-6 gap-y-3 border-b">
        <div role="tablist" className="flex gap-5">
          {tabs.map((t) => (
            <button
              key={t.id}
              role="tab"
              aria-selected={tab === t.id}
              onClick={() => setTab(t.id)}
              className={cn(
                "flex shrink-0 items-center gap-1.5 border-b-2 pb-2.5 text-[13px]",
                tab === t.id
                  ? "border-primary font-medium text-foreground"
                  : "border-transparent text-muted-foreground hover:text-foreground",
              )}
            >
              {t.label}
              {t.count != null && <span className="tnum text-xs text-subtle">{t.count}</span>}
            </button>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-2 pb-2">
          {tab === "judges" ? (
            <>
              <select
                value={selectedProvider}
                onChange={(e) => setSelectedProvider(e.target.value)}
                aria-label="Provider"
                className={inputCls}
              >
                <option value="all">All providers</option>
                {providersList.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                    {p.api_key_configured ? "" : " (no key)"}
                  </option>
                ))}
              </select>
              <Segmented
                value={selectedType}
                onChange={setSelectedType}
                options={[
                  { value: "all", label: "All types" },
                  { value: "CLASSIFICATION", label: "Labels" },
                  { value: "REGRESSION", label: "Score" },
                ]}
              />
            </>
          ) : (
            <Segmented
              value={detectorFilter}
              onChange={setDetectorFilter}
              options={[
                { value: "all", label: `All ${searchedDetectors.length}` },
                {
                  value: "fixable",
                  label: `Can be auto-fixed ${searchedDetectors.filter((d) => d.auto_fixable).length}`,
                },
                {
                  value: "observation",
                  label: `Observation only ${searchedDetectors.filter((d) => !d.auto_fixable).length}`,
                },
              ]}
            />
          )}
        </div>
      </div>

      {/* ── Judges ──────────────────────────────────────────────────────────── */}
      {tab === "judges" &&
        (isLoading ? (
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            <SkeletonCard />
            <SkeletonCard />
            <SkeletonCard />
          </div>
        ) : isError ? (
          <div role="alert" className="rounded-lg border bg-card p-4 text-xs text-destructive">
            Could not load judges — check that the backend is running.
          </div>
        ) : judges.length === 0 ? (
          <div className="rounded-lg border border-dashed px-6 py-14 text-center">
            <p className="text-[13px] font-medium">
              {hasJudgeFilters ? "No judges match these filters" : "No judges yet"}
            </p>
            <p className="mt-1 text-xs text-muted-foreground">
              {hasJudgeFilters
                ? "Clear the search or the provider and type filters."
                : "Create one to score traces against your own rubric."}
            </p>
          </div>
        ) : (
          <div className="grid items-start gap-3 md:grid-cols-2 xl:grid-cols-3">
            {judges.map((j) => (
              <JudgeCard
                key={j.id}
                judge={j}
                onTest={() => setActiveEvalJudge(j)}
                onDelete={() => handleDelete(j.id, j.name)}
              />
            ))}
          </div>
        ))}

      {/* ── Built-in detectors ──────────────────────────────────────────────── */}
      {tab === "detectors" &&
        (isDetectorsLoading ? (
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            <SkeletonCard />
            <SkeletonCard />
            <SkeletonCard />
          </div>
        ) : filteredDetectors.length === 0 ? (
          <div className="rounded-lg border border-dashed px-6 py-14 text-center text-xs text-muted-foreground">
            No detectors match these filters.
          </div>
        ) : (
          <>
            <p className="mb-3 text-xs text-muted-foreground">
              These run on every scan and cannot be edited. Their results are on{" "}
              <Link to="/tokens" className="text-accent-foreground hover:underline">
                Token economics
              </Link>
              .
            </p>
            <div className="grid items-start gap-3 md:grid-cols-2 xl:grid-cols-3">
              {filteredDetectors.map((d) => (
                <DetectorCard key={d.id} detector={d} />
              ))}
            </div>
          </>
        ))}

      {/* Modals & Dialogs */}
      {activeEvalJudge && (
        <EvalModal
          judge={activeEvalJudge}
          onClose={() => setActiveEvalJudge(null)}
        />
      )}

      {showCreateModal && (
        <CreateJudgeModal
          providers={providersList}
          onClose={() => setShowCreateModal(false)}
        />
      )}
    </div>
  );
}

// ── Live Evaluation Modal ─────────────────────────────────────────────────────

function EvalModal({
  judge,
  onClose,
}: {
  judge: ApiJudge;
  onClose: () => void;
}) {
  const [prompt, setPrompt] = useState<string>("What is Mistral AI?");
  const [response, setResponse] = useState<string>(
    "Mistral AI is a French artificial intelligence company that develops open-source LLMs.",
  );
  const [apiKeyOverride, setApiKeyOverride] = useState<string>("");
  const [showOverride, setShowOverride] = useState<boolean>(false);
  const [showPasswordText, setShowPasswordText] = useState<boolean>(false);

  const evalMutation = useEvalJudge();
  const pStyle = getProviderStyle(judge.provider);
  const pName = getProviderDisplayName(judge.provider);

  const handleRun = () => {
    const payload: {
      messages: Array<{ role: string; content: string }>;
      properties?: Record<string, unknown>;
      api_key_override?: string;
    } = {
      messages: [
        { role: "user", content: prompt },
        { role: "assistant", content: response },
      ],
    };

    if (apiKeyOverride.trim()) {
      payload.api_key_override = apiKeyOverride.trim();
    }

    evalMutation.mutate({
      judgeId: judge.id,
      payload,
    });
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-background/60 p-4 backdrop-blur-sm">
      <div className="w-full max-w-xl rounded-lg border border-border bg-background p-5 shadow-2xl">
        <div className="flex items-center justify-between border-b border-border pb-3">
          <div className="flex items-center gap-2">
            <Sparkles className="size-4 text-accent-foreground" />
            <h3 className="tnum text-[13px] font-semibold">
              Evaluate with "{judge.name}"
            </h3>
            <span
              className="rounded border px-1.5 py-0.5 tnum text-xs font-semibold"
              style={{
                backgroundColor: pStyle.bg,
                color: pStyle.text,
                borderColor: pStyle.border,
              }}
            >
              {pName} · {judge.model_name}
            </span>
          </div>
          <button
            onClick={onClose}
            className="rounded p-1 text-muted-foreground hover:bg-elevated hover:text-foreground cursor-pointer"
          >
            <X className="size-4" />
          </button>
        </div>

        <div className="mt-4 space-y-3 tnum text-xs">
          <div>
            <label className="mb-1 block text-muted-foreground text-xs">
              User prompt message:
            </label>
            <textarea
              rows={2}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              className="w-full rounded-md border border-border bg-card p-2 text-foreground outline-none focus:border-primary"
            />
          </div>

          <div>
            <label className="mb-1 block text-muted-foreground text-xs">
              Assistant response message:
            </label>
            <textarea
              rows={3}
              value={response}
              onChange={(e) => setResponse(e.target.value)}
              className="w-full rounded-md border border-border bg-card p-2 text-foreground outline-none focus:border-primary"
            />
          </div>

          {/* Optional Key Override */}
          {judge.is_custom_provider && (
            <div>
              <button
                type="button"
                onClick={() => setShowOverride(!showOverride)}
                className="flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground cursor-pointer"
              >
                <KeyRound className="size-3" />
                {showOverride ? "Hide API key override" : "Pass runtime API key override"}
              </button>
              {showOverride && (
                <div className="mt-1 relative flex items-center">
                  <input
                    type={showPasswordText ? "text" : "password"}
                    name="token_override_secret"
                    autoComplete="new-password"
                    data-lpignore="true"
                    data-1p-ignore="true"
                    placeholder={`Optional: Override API key for this test call`}
                    value={apiKeyOverride}
                    onChange={(e) => setApiKeyOverride(e.target.value)}
                    className="w-full rounded-md border border-border bg-card pl-3 pr-8 py-1.5 text-foreground outline-none focus:border-primary tnum text-xs"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPasswordText(!showPasswordText)}
                    className="absolute right-2 text-muted-foreground hover:text-foreground cursor-pointer"
                  >
                    {showPasswordText ? <EyeOff className="size-3.5" /> : <Eye className="size-3.5" />}
                  </button>
                </div>
              )}
            </div>
          )}

          {/* Results Output */}
          {evalMutation.isPending ? (
            <div className="flex items-center gap-2 rounded-lg border border-border bg-card p-3 text-info">
              <LiveDot /> Running LLM-as-a-judge evaluation via {pName} ({judge.model_name})…
            </div>
          ) : evalMutation.isError ? (
            <div className="rounded-lg border border-border bg-card p-3 text-destructive">
              ⚠ Evaluation error: {(evalMutation.error as Error).message}
            </div>
          ) : evalMutation.data ? (
            <div className="rounded-lg border border-border bg-card p-3 space-y-2">
              <div className="flex items-center justify-between border-b border-border/50 pb-1.5">
                <div className="text-xs font-semibold text-success flex items-center gap-1.5">
                  <CheckCircle2 className="size-3.5" /> Evaluation result
                </div>
                {evalMutation.data.evaluation.score !== undefined && evalMutation.data.evaluation.score !== null ? (
                  <span className="font-bold text-info text-[12px]">
                    Score: {evalMutation.data.evaluation.score}
                  </span>
                ) : evalMutation.data.evaluation.label ? (
                  <span className="font-bold text-accent-foreground text-[12px]">
                    Verdict: {evalMutation.data.evaluation.label}
                  </span>
                ) : null}
              </div>

              {evalMutation.data.evaluation.reasoning && (
                <p className="text-xs text-foreground leading-relaxed">
                  {evalMutation.data.evaluation.reasoning}
                </p>
              )}

              <details className="text-xs text-muted-foreground pt-1">
                <summary className="cursor-pointer hover:text-foreground">View raw output payload</summary>
                <pre className="mt-1 max-h-32 overflow-y-auto rounded bg-elevated p-2 text-xs text-muted-foreground">
                  {JSON.stringify(evalMutation.data.evaluation, null, 2)}
                </pre>
              </details>
            </div>
          ) : null}
        </div>

        <div className="mt-5 flex justify-end gap-2 tnum text-xs">
          <button
            onClick={onClose}
            className="rounded-md border border-border bg-card px-3 py-1.5 text-muted-foreground hover:text-foreground cursor-pointer"
          >
            Close
          </button>
          <button
            onClick={handleRun}
            disabled={evalMutation.isPending}
            className="flex items-center gap-1.5 rounded-md border border-border bg-primary px-4 py-1.5 font-semibold text-primary-foreground hover:opacity-90 disabled:opacity-50 cursor-pointer"
          >
            <Play className="size-3.5" /> Execute evaluation
          </button>
        </div>
      </div>
    </div>
  );
}

// ── Multi-Provider Create Judge Modal ─────────────────────────────────────────

function CreateJudgeModal({
  providers,
  onClose,
}: {
  providers: ApiProviderInfo[];
  onClose: () => void;
}) {
  const [selectedProviderId, setSelectedProviderId] = useState<string>("nvidia");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [modelName, setModelName] = useState("deepseek-ai/deepseek-r1");
  const [customModelInput, setCustomModelInput] = useState("");
  const [isCustomModel, setIsCustomModel] = useState(false);
  const [outputType, setOutputType] = useState<"REGRESSION" | "CLASSIFICATION">("REGRESSION");
  const [instructions, setInstructions] = useState(
    "Score the response quality from 1 (poor) to 5 (excellent) based on factual correctness, conciseness, and tool alignment."
  );
  const [minVal, setMinVal] = useState<number>(1.0);
  const [maxVal, setMaxVal] = useState<number>(5.0);

  // Credential States
  const [apiKey, setApiKey] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [showKeyOverride, setShowKeyOverride] = useState(false);
  const [showBaseUrlOverride, setShowBaseUrlOverride] = useState(false);
  const [showPasswordText, setShowPasswordText] = useState(false);
  const [savedKeySuccess, setSavedKeySuccess] = useState(false);

  const createMutation = useCreateJudge();
  const saveCredentialsMutation = useSaveCredentials();
  const testCredentialsMutation = useTestProviderCredentials();

  const [liveModels, setLiveModels] = useState<ApiProviderModel[]>([]);
  const [testResult, setTestResult] = useState<{
    valid: boolean;
    message: string;
    model_count?: number;
  } | null>(null);

  const activeProvider =
    providers.find((p) => p.id === selectedProviderId) || providers[0] || {
      id: "mistral",
      name: "Mistral AI",
      badge_color: "#F97316",
      env_key_name: "MISTRAL_API_KEY",
      default_base_url: "https://api.mistral.ai",
      models: [],
      api_key_configured: true,
    };

  const availableModels =
    liveModels.length > 0
      ? liveModels
      : activeProvider.models.length > 0
      ? activeProvider.models
      : [];

  const handleProviderChange = (newProviderId: string) => {
    setSelectedProviderId(newProviderId);
    setSavedKeySuccess(false);
    setTestResult(null);
    const targetP = providers.find((p) => p.id === newProviderId);
    const pModels = targetP?.models && targetP.models.length > 0 ? targetP.models : [];
    setLiveModels(pModels);
    if (pModels.length > 0) {
      setModelName(pModels[0]?.id || "custom-model");
      setIsCustomModel(false);
      setBaseUrl(targetP?.base_url_configured || targetP?.default_base_url || "");
    } else {
      setIsCustomModel(true);
      setCustomModelInput("");
    }
  };

  const handleTestCredentialsOnly = () => {
    setTestResult(null);
    const testPayload: {
      provider: string;
      api_key?: string;
      base_url?: string;
    } = {
      provider: selectedProviderId,
    };
    if (apiKey.trim()) testPayload.api_key = apiKey.trim();
    if (baseUrl.trim()) testPayload.base_url = baseUrl.trim();

    testCredentialsMutation.mutate(testPayload, {
      onSuccess: (data) => {
        setTestResult({
          valid: data.valid,
          message: data.message,
          model_count: data.model_count,
        });
        if (data.valid && data.models && data.models.length > 0) {
          setLiveModels(data.models);
          if (!data.models.some((m) => m.id === modelName)) {
            const firstModel = data.models[0];
            if (firstModel) {
              setModelName(firstModel.id);
              setIsCustomModel(false);
            }
          }
        }
      },
      onError: (err) => {
        setTestResult({
          valid: false,
          message: err instanceof Error ? err.message : "Connection failed",
        });
      },
    });
  };

  const handleSaveCredentialsOnly = () => {
    if (!apiKey.trim()) return;
    const credPayload: {
      provider: string;
      api_key?: string;
      base_url?: string;
    } = {
      provider: selectedProviderId,
      api_key: apiKey.trim(),
    };
    if (baseUrl.trim()) {
      credPayload.base_url = baseUrl.trim();
    }
    saveCredentialsMutation.mutate(credPayload, {
      onSuccess: () => {
        setSavedKeySuccess(true);
        setShowKeyOverride(false);
        // Automatically test key & fetch live models
        handleTestCredentialsOnly();
      },
    });
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const effectiveModel = isCustomModel ? customModelInput.trim() : modelName;

    const payload: {
      name: string;
      description: string;
      provider?: string;
      model_name?: string;
      output_type?: "REGRESSION" | "CLASSIFICATION";
      instructions: string;
      min_val?: number;
      max_val?: number;
      api_key?: string;
      base_url?: string;
    } = {
      name,
      description,
      provider: selectedProviderId,
      model_name: effectiveModel,
      output_type: outputType,
      instructions,
    };

    if (outputType === "REGRESSION") {
      payload.min_val = minVal;
      payload.max_val = maxVal;
    }

    if (apiKey.trim()) {
      payload.api_key = apiKey.trim();
    }

    if (baseUrl.trim() && baseUrl.trim() !== activeProvider.default_base_url) {
      payload.base_url = baseUrl.trim();
    }

    createMutation.mutate(payload, {
      onSuccess: () => {
        onClose();
      },
    });
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-background/60 p-4 backdrop-blur-sm">
      <form
        onSubmit={handleSubmit}
        className="w-full max-w-2xl max-h-[90vh] overflow-y-auto rounded-lg border border-border bg-background p-5 shadow-2xl"
      >
        <div className="flex items-center justify-between border-b border-border pb-3">
          <div className="flex items-center gap-2">
            <Gavel className="size-4 text-accent-foreground" />
            <h3 className="tnum text-[13px] font-semibold">
              Configure LLM-as-a-Judge
            </h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 text-muted-foreground hover:bg-elevated hover:text-foreground cursor-pointer"
          >
            <X className="size-4" />
          </button>
        </div>

        <div className="mt-4 space-y-4 tnum text-xs">
          {/* Step 1: Provider Selection */}
          <div>
            <label className="mb-1.5 block text-muted-foreground text-xs font-semibold">
              1. Select LLM Provider:
            </label>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
              {providers.map((p) => {
                const isSelected = selectedProviderId === p.id;
                const style = getProviderStyle(p.id);
                return (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => handleProviderChange(p.id)}
                    className="flex flex-col items-start rounded-lg border p-2 text-left transition-all cursor-pointer"
                    style={{
                      backgroundColor: isSelected ? style.bg : "var(--panel)",
                      borderColor: isSelected ? style.border : "var(--border)",
                    }}
                  >
                    <div className="flex items-center justify-between w-full">
                      <span
                        className="font-semibold text-xs"
                        style={{ color: isSelected ? style.text : "var(--foreground)" }}
                      >
                        {p.name}
                      </span>
                      {p.api_key_configured ? (
                        <span title="API key configured on server">
                          <CheckCircle2 className="size-3 text-success" />
                        </span>
                      ) : (
                        <span title="API key missing on server">
                          <AlertCircle className="size-3 text-warning" />
                        </span>
                      )}
                    </div>
                    <span className="text-xs text-muted-foreground mt-0.5">
                      {p.api_key_configured ? "Ready" : "Key required"}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Dynamic Provider Credential Status */}
          <div
            className="rounded-lg border p-3 flex flex-col gap-2.5"
            style={{
              backgroundColor: activeProvider.api_key_configured
                ? "rgba(16, 185, 129, 0.05)"
                : "rgba(245, 158, 11, 0.08)",
              borderColor: activeProvider.api_key_configured
                ? "rgba(16, 185, 129, 0.3)"
                : "rgba(245, 158, 11, 0.35)",
            }}
          >
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <KeyRound
                  className="size-3.5"
                  style={{
                    color: activeProvider.api_key_configured ? "#10B981" : "#F59E0B",
                  }}
                />
                <span className="font-semibold text-xs">
                  {activeProvider.name} Credentials (<code>{activeProvider.env_key_name}</code>)
                </span>
              </div>
              <span
                className="text-xs px-2 py-0.5 rounded font-semibold"
                style={{
                  backgroundColor: activeProvider.api_key_configured
                    ? "rgba(16, 185, 129, 0.2)"
                    : "rgba(245, 158, 11, 0.2)",
                  color: activeProvider.api_key_configured ? "#10B981" : "#F59E0B",
                }}
              >
                {activeProvider.api_key_configured
                  ? "✓ Server Configured"
                  : "⚠ Needs Configuration"}
              </span>
            </div>

            {activeProvider.api_key_configured ? (
              <div className="flex items-center justify-between text-xs text-muted-foreground">
                <span>The server authenticates using the saved environment credential.</span>
                <button
                  type="button"
                  onClick={() => setShowKeyOverride(!showKeyOverride)}
                  className="text-accent-foreground hover:underline flex items-center gap-0.5 cursor-pointer"
                >
                  {showKeyOverride ? <ChevronUp className="size-3" /> : <ChevronDown className="size-3" />}
                  {showKeyOverride ? "Hide override" : "Update key"}
                </button>
              </div>
            ) : (
              <p className="text-xs text-warning/90 leading-relaxed">
                No API key was detected in server configuration. Enter your API key below and click <strong>"Save to .env"</strong> to persist it permanently.
              </p>
            )}

            {(!activeProvider.api_key_configured || showKeyOverride) && (
              <div className="space-y-2 pt-1">
                <div className="relative flex items-center">
                  <input
                    type={showPasswordText ? "text" : "password"}
                    name="provider_api_token"
                    autoComplete="new-password"
                    data-lpignore="true"
                    data-1p-ignore="true"
                    autoCorrect="off"
                    spellCheck="false"
                    placeholder={`Enter ${activeProvider.name} API Key (${activeProvider.env_key_name})`}
                    value={apiKey}
                    onChange={(e) => {
                      setApiKey(e.target.value);
                      setSavedKeySuccess(false);
                      setTestResult(null);
                    }}
                    className="w-full rounded-md border border-border bg-card pl-3 pr-8 py-1.5 text-foreground outline-none focus:border-primary tnum text-xs"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPasswordText(!showPasswordText)}
                    className="absolute right-2 text-muted-foreground hover:text-foreground cursor-pointer"
                    title={showPasswordText ? "Hide key" : "Show key"}
                  >
                    {showPasswordText ? <EyeOff className="size-3.5" /> : <Eye className="size-3.5" />}
                  </button>
                </div>

                {/* Dedicated Action Buttons: Save to .env + Test Key */}
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={!apiKey.trim() || saveCredentialsMutation.isPending}
                      onClick={handleSaveCredentialsOnly}
                      className="flex items-center gap-1.5 rounded-md border border-border bg-elevated px-3 py-1 text-xs font-semibold text-foreground hover:border-primary hover:text-accent-foreground disabled:opacity-40 cursor-pointer shadow-xs transition-colors"
                    >
                      {saveCredentialsMutation.isPending ? (
                        "Saving to .env…"
                      ) : savedKeySuccess ? (
                        <span className="text-success flex items-center gap-1">
                          <CheckCircle2 className="size-3" /> Saved to .env!
                        </span>
                      ) : (
                        <>
                          <Save className="size-3" /> Save to .env
                        </>
                      )}
                    </button>

                    <button
                      type="button"
                      disabled={testCredentialsMutation.isPending}
                      onClick={handleTestCredentialsOnly}
                      className="flex items-center gap-1.5 rounded-md border border-border bg-card px-3 py-1 text-xs font-semibold text-muted-foreground hover:text-foreground hover:border-foreground/40 disabled:opacity-40 cursor-pointer transition-colors"
                    >
                      <RefreshCw
                        className={`size-3 ${
                          testCredentialsMutation.isPending ? "animate-spin text-accent-foreground" : ""
                        }`}
                      />
                      {testCredentialsMutation.isPending ? "Testing API..." : "Test key & fetch models"}
                    </button>
                  </div>

                  {savedKeySuccess && (
                    <span className="text-xs text-success font-semibold flex items-center gap-1">
                      ✓ Stored in backend/.env
                    </span>
                  )}
                </div>
              </div>
            )}

            {/* Test Result Verification Box */}
            {testResult && (
              <div
                className="mt-1 rounded-md border p-2 text-xs flex items-center justify-between"
                style={{
                  backgroundColor: testResult.valid
                    ? "rgba(16, 185, 129, 0.08)"
                    : "rgba(239, 68, 68, 0.08)",
                  borderColor: testResult.valid
                    ? "rgba(16, 185, 129, 0.35)"
                    : "rgba(239, 68, 68, 0.35)",
                  color: testResult.valid ? "#10B981" : "#EF4444",
                }}
              >
                <div className="flex items-center gap-1.5 font-medium">
                  {testResult.valid ? (
                    <CheckCircle2 className="size-3.5 shrink-0" />
                  ) : (
                    <AlertCircle className="size-3.5 shrink-0" />
                  )}
                  <span>{testResult.message}</span>
                </div>
              </div>
            )}

            {/* Optional Base URL Override */}
            <div className="mt-1 pt-1.5 border-t border-border/30 flex items-center justify-between text-xs">
              <div className="flex items-center gap-1 text-muted-foreground">
                <Globe className="size-3" />
                <span>Base URL: <code>{baseUrl || activeProvider.default_base_url}</code></span>
              </div>
              <button
                type="button"
                onClick={() => setShowBaseUrlOverride(!showBaseUrlOverride)}
                className="text-muted-foreground hover:text-foreground cursor-pointer"
              >
                {showBaseUrlOverride ? "Done" : "Customize URL"}
              </button>
            </div>

            {showBaseUrlOverride && (
              <div className="space-y-1.5">
                <input
                  type="text"
                  placeholder={activeProvider.default_base_url}
                  value={baseUrl}
                  onChange={(e) => setBaseUrl(e.target.value)}
                  className="w-full rounded-md border border-border bg-card px-3 py-1 text-xs text-foreground outline-none focus:border-primary"
                />
              </div>
            )}
          </div>

          {/* Judge Name & Description */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block text-muted-foreground text-xs font-semibold">
                Judge name:
              </label>
              <input
                type="text"
                required
                placeholder="e.g. DeepSeek R1 Instruction Adherence"
                value={name}
                onChange={(e) => setName(e.target.value)}
                className="w-full rounded-md border border-border bg-card px-3 py-1.5 text-foreground outline-none focus:border-primary"
              />
            </div>

            <div>
              <label className="mb-1 block text-muted-foreground text-xs font-semibold">
                Description:
              </label>
              <input
                type="text"
                required
                placeholder="e.g. Evaluates tool-call reasoning & goal completion"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                className="w-full rounded-md border border-border bg-card px-3 py-1.5 text-foreground outline-none focus:border-primary"
              />
            </div>
          </div>

          {/* Step 2: Model & Output Type */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <div className="flex items-center justify-between mb-1">
                <label className="block text-muted-foreground text-xs font-semibold">
                  Model:
                </label>
                <span className="text-xs text-muted-foreground tnum">
                  {availableModels.length} model(s) available
                </span>
              </div>
              {!isCustomModel ? (
                <div className="space-y-1.5">
                  <select
                    value={modelName}
                    onChange={(e) => {
                      if (e.target.value === "__custom__") {
                        setIsCustomModel(true);
                        setCustomModelInput("");
                      } else {
                        setModelName(e.target.value);
                      }
                    }}
                    className="w-full rounded-md border border-border bg-card px-3 py-1.5 text-foreground outline-none focus:border-primary"
                  >
                    {availableModels.map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.name} ({m.id})
                      </option>
                    ))}
                    <option value="__custom__">+ enter custom model ID…</option>
                  </select>
                </div>
              ) : (
                <div className="flex gap-2">
                  <input
                    type="text"
                    required
                    placeholder="e.g. deepseek-ai/deepseek-r1"
                    value={customModelInput}
                    onChange={(e) => setCustomModelInput(e.target.value)}
                    className="flex-1 rounded-md border border-border bg-card px-3 py-1.5 text-foreground outline-none focus:border-primary"
                  />
                  {availableModels.length > 0 && (
                    <button
                      type="button"
                      onClick={() => setIsCustomModel(false)}
                      className="rounded border border-border bg-elevated px-2.5 py-1 text-xs text-muted-foreground hover:text-foreground cursor-pointer"
                    >
                      Presets
                    </button>
                  )}
                </div>
              )}
            </div>

            <div>
              <label className="mb-1 block text-muted-foreground text-xs font-semibold">
                Output type & scoring scale:
              </label>
              <select
                value={outputType}
                onChange={(e) =>
                  setOutputType(e.target.value as "REGRESSION" | "CLASSIFICATION")
                }
                className="w-full rounded-md border border-border bg-card px-3 py-1.5 text-foreground outline-none focus:border-primary"
              >
                <option value="REGRESSION">Regression (continuous numeric score)</option>
                <option value="CLASSIFICATION">Classification (categorical labels: good / okay / poor)</option>
              </select>
            </div>
          </div>

          {/* Numeric Scale settings if REGRESSION */}
          {outputType === "REGRESSION" && (
            <div className="flex items-center gap-3 rounded-lg border border-border bg-card p-2.5">
              <span className="text-muted-foreground text-xs font-semibold">Score range:</span>
              <div className="flex items-center gap-2">
                <span className="text-muted-foreground">Min:</span>
                <input
                  type="number"
                  step="0.5"
                  value={minVal}
                  onChange={(e) => setMinVal(parseFloat(e.target.value) || 1.0)}
                  className="w-16 rounded border border-border bg-elevated px-2 py-0.5 text-center text-foreground outline-none"
                />
              </div>
              <div className="flex items-center gap-2">
                <span className="text-muted-foreground">Max:</span>
                <input
                  type="number"
                  step="0.5"
                  value={maxVal}
                  onChange={(e) => setMaxVal(parseFloat(e.target.value) || 5.0)}
                  className="w-16 rounded border border-border bg-elevated px-2 py-0.5 text-center text-foreground outline-none"
                />
              </div>
            </div>
          )}

          {/* Evaluation Rubric / Instructions */}
          <div>
            <label className="mb-1 block text-muted-foreground text-xs font-semibold">
              Evaluation Instructions (Rubric Prompt):
            </label>
            <textarea
              rows={4}
              required
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
              placeholder="Specify the exact evaluation criteria, rules, and scoring standards..."
              className="w-full rounded-md border border-border bg-card p-2.5 text-foreground outline-none focus:border-primary leading-relaxed"
            />
          </div>

          {createMutation.isError && (
            <div className="rounded-lg border border-border bg-card p-2.5 text-destructive">
              ⚠ Create failed: {(createMutation.error as Error).message}
            </div>
          )}
        </div>

        <div className="mt-5 flex items-center justify-between border-t border-border/60 pt-4 tnum text-xs">
          <div className="flex items-center gap-1.5 text-muted-foreground text-xs">
            <Sliders className="size-3.5 text-accent-foreground" />
            <span>Target: {activeProvider.name} · {isCustomModel ? customModelInput || "Custom" : modelName}</span>
          </div>

          <div className="flex gap-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded-md border border-border bg-card px-3 py-1.5 text-muted-foreground hover:text-foreground cursor-pointer"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={createMutation.isPending}
              className="flex items-center gap-1.5 rounded-md border border-border bg-primary px-4 py-1.5 font-semibold text-primary-foreground hover:opacity-90 disabled:opacity-50 cursor-pointer shadow-sm"
            >
              {createMutation.isPending ? "Creating..." : "Save judge"}
            </button>
          </div>
        </div>
      </form>
    </div>
  );
}