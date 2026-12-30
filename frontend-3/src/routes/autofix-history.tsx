import { createFileRoute, Link } from "@tanstack/react-router";
import { useMemo, useState, type ReactNode } from "react";
import {
  Ban,
  Bot,
  ExternalLink,
  FileCode,
  GitCommitHorizontal,
  GitPullRequest,
  History,
  Trash2,
  Wand2,
  Waypoints,
} from "lucide-react";
import { PageHeader } from "@/components/layout/AppShell";
import { FixStatusPill } from "@/components/autofix/FixStatusPill";
import { PrCiStatus } from "@/components/autofix/PrCiStatus";
import { CheckAllProdButton, ProdCheckPanel } from "@/components/autofix/ProdCheck";
import {
  CopyId,
  DetailDrawer,
  PageLoader,
  PanelCard,
  RelTime,
  Segmented,
  absTime,
  btnGhost,
  fmtMs,
  inputCls,
} from "@/components/shared/primitives";
import { useDeleteFixRecord, useDismissFix, useFixHistory } from "@/api/queries";
import type { FixRecord, FixSource, FixStatus } from "@/api/client";
import {
  DISMISSABLE,
  FIX_SOURCE_LABEL,
  FIX_STATUS,
  FIX_STATUS_ORDER,
  commitUrl,
  fixEventLabel,
} from "@/lib/fix-history";
import { Can } from "@/context/auth-context";
import { cn } from "@/lib/utils";

type RouteFilter = "all" | "code" | "agent";

export const Route = createFileRoute("/autofix-history")({
  validateSearch: (
    s: Record<string, unknown>,
  ): { status?: FixStatus | undefined; record?: string | undefined } => ({
    ...(FIX_STATUS_ORDER.includes(s["status"] as FixStatus)
      ? { status: s["status"] as FixStatus }
      : {}),
    ...(typeof s["record"] === "string" && s["record"] ? { record: s["record"] } : {}),
  }),
  head: () => ({
    meta: [
      { title: "Auto-Fix history — Mistral Observability Workflow Reliability" },
      {
        name: "description",
        content:
          "Every fix Auto-Fix Studio worked on, with each step from proposal to pull request.",
      },
    ],
  }),
  component: AutoFixHistoryPage,
});

function AutoFixHistoryPage() {
  const { status, record: openId } = Route.useSearch();
  const nav = Route.useNavigate();
  const { data, isLoading, isError, error } = useFixHistory();
  const records = useMemo(() => data ?? [], [data]);
  const [query, setQuery] = useState("");
  const [route, setRoute] = useState<RouteFilter>("all");
  const [source, setSource] = useState<FixSource | "all">("all");

  const counts = useMemo(() => {
    const c: Partial<Record<FixStatus, number>> = {};
    for (const r of records) c[r.status] = (c[r.status] ?? 0) + 1;
    return c;
  }, [records]);

  const rows = useMemo(() => {
    const q = query.toLowerCase().trim();
    return records.filter(
      (r) =>
        (!status || r.status === status) &&
        (route === "all" || r.route === route) &&
        (source === "all" || r.source === source) &&
        (!q ||
          r.trace_id.toLowerCase().includes(q) ||
          r.failing_component.toLowerCase().includes(q) ||
          r.anomaly_category.toLowerCase().includes(q) ||
          (r.target ?? "").toLowerCase().includes(q)),
    );
  }, [records, status, route, source, query]);

  const open = openId ? records.find((r) => r.id === openId) : undefined;
  const setSearch = (next: { status?: FixStatus | undefined; record?: string | undefined }) =>
    void nav({ search: { status, record: openId, ...next }, replace: true });

  return (
    <div className="mx-auto w-full max-w-[1440px] px-6 py-6">
      <PageHeader
        title="Auto-Fix history"
        description="One record per fix, with every step from proposal to pull request. Recorded by the backend as each step runs."
        right={
          <div className="flex flex-wrap items-center justify-end gap-2">
            <CheckAllProdButton records={records} />
            <Link
              to="/evaluations"
              search={{ trace_id: undefined, source: undefined }}
              className={btnGhost}
            >
              <Wand2 className="size-3.5" /> Auto-Fix Studio
            </Link>
          </div>
        }
      />

      {/* Status filter: one chip per status that has records */}
      <div className="mb-3 flex flex-wrap items-center gap-1.5">
        <StatusChip
          active={!status}
          onClick={() => setSearch({ status: undefined })}
          label="All"
          count={records.length}
        />
        {FIX_STATUS_ORDER.filter((s) => counts[s]).map((s) => (
          <StatusChip
            key={s}
            active={status === s}
            onClick={() => setSearch({ status: status === s ? undefined : s })}
            label={FIX_STATUS[s].label}
            count={counts[s] ?? 0}
            title={FIX_STATUS[s].hint}
          />
        ))}
      </div>

      <div className="mb-3 flex flex-wrap items-center gap-2">
        <input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search trace ID, component, category or file"
          aria-label="Search fixes"
          className={cn(inputCls, "w-full sm:w-80")}
        />
        <Segmented<RouteFilter>
          value={route}
          onChange={setRoute}
          options={[
            { value: "all", label: "All fixes" },
            { value: "code", label: "Code" },
            { value: "agent", label: "Agent instructions" },
          ]}
        />
        <select
          aria-label="Source"
          value={source}
          onChange={(e) => setSource(e.target.value as FixSource | "all")}
          className={inputCls}
        >
          <option value="all">All sources</option>
          {(Object.keys(FIX_SOURCE_LABEL) as FixSource[]).map((s) => (
            <option key={s} value={s}>
              {FIX_SOURCE_LABEL[s]}
            </option>
          ))}
        </select>
      </div>

      <div className="overflow-x-auto rounded-lg border bg-card">
        {isLoading ? (
          <PageLoader
            icon={History}
            title="Loading Auto-Fix history"
            hint="Fetching every recorded fix and its timeline."
          />
        ) : (
          <table className="w-full text-[13px]">
            <thead className="border-b text-xs text-subtle">
              <tr>
                {["Fix", "Status", "Type", "Target", "Attempts", "Last step", "Updated"].map(
                  (h) => (
                    <th key={h} className="px-3 py-2 text-left font-medium whitespace-nowrap">
                      {h}
                    </th>
                  ),
                )}
              </tr>
            </thead>
            <tbody className="divide-y">
              {rows.map((r) => {
                const last = r.events[r.events.length - 1];
                return (
                  <tr
                    key={r.id}
                    onClick={() => setSearch({ record: r.id })}
                    className={cn(
                      "cursor-pointer hover:bg-muted/50",
                      openId === r.id && "bg-accent/30",
                    )}
                  >
                    <td className="px-3 py-2.5">
                      <div className="font-medium">{r.failing_component}</div>
                      <div className="font-mono text-[11px] text-subtle">{r.anomaly_category}</div>
                    </td>
                    <td className="px-3">
                      <FixStatusPill status={r.status} />
                    </td>
                    <td className="px-3 whitespace-nowrap text-muted-foreground">
                      {r.route === "agent" ? "Agent instructions" : "Code"}
                    </td>
                    <td
                      className="max-w-[260px] truncate px-3 font-mono text-xs text-muted-foreground"
                      title={r.target ?? ""}
                    >
                      {r.target ?? "—"}
                    </td>
                    <td className="tnum px-3 text-muted-foreground">{r.attempts}</td>
                    <td
                      className="max-w-[280px] truncate px-3 text-muted-foreground"
                      title={last?.detail ?? ""}
                    >
                      {last ? fixEventLabel(last.event) : "—"}
                    </td>
                    <td className="px-3 whitespace-nowrap text-subtle">
                      <RelTime iso={r.updated_at} />
                    </td>
                  </tr>
                );
              })}
              {rows.length === 0 && (
                <tr>
                  <td
                    colSpan={7}
                    className={cn(
                      "py-12 text-center text-[13px]",
                      isError ? "text-destructive" : "text-muted-foreground",
                    )}
                  >
                    {isError
                      ? `Could not load history: ${(error as Error | null)?.message ?? "backend unavailable"}`
                      : records.length === 0
                        ? "No fixes recorded yet. A record appears here as soon as you propose a fix in Auto-Fix Studio."
                        : "No fixes match these filters."}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        )}
      </div>

      <DetailDrawer
        open={Boolean(open)}
        onClose={() => setSearch({ record: undefined })}
        title={open?.failing_component ?? ""}
        subtitle={open?.anomaly_category}
        width={680}
      >
        {open && <FixDetail record={open} onDeleted={() => setSearch({ record: undefined })} />}
      </DetailDrawer>
    </div>
  );
}

function StatusChip({
  active,
  onClick,
  label,
  count,
  title,
}: {
  active: boolean;
  onClick: () => void;
  label: string;
  count: number;
  title?: string;
}) {
  return (
    <button
      onClick={onClick}
      title={title}
      aria-pressed={active}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs",
        active
          ? "bg-muted font-medium text-foreground"
          : "bg-card text-muted-foreground hover:text-foreground",
      )}
    >
      {label}
      <span className="tnum text-subtle">{count}</span>
    </button>
  );
}

// ── Detail drawer ─────────────────────────────────────────────────────────────

function FixDetail({ record: r, onDeleted }: { record: FixRecord; onDeleted: () => void }) {
  const dismiss = useDismissFix();
  const remove = useDeleteFixRecord();
  const [dismissing, setDismissing] = useState(false);
  const [reason, setReason] = useState("");
  const commitLink = commitUrl(r.commit?.repo, r.commit?.sha);

  return (
    <div className="space-y-5 text-[13px]">
      <div className="space-y-1.5">
        <FixStatusPill status={r.status} />
        <p className="text-muted-foreground">{FIX_STATUS[r.status]?.hint}</p>
      </div>

      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5">
        <Fact label="Trace">
          <span className="inline-flex items-center gap-2">
            <CopyId value={r.trace_id} chars={18} />
            <Link
              to="/traces"
              search={{ trace: r.trace_id }}
              className="inline-flex items-center gap-1 text-xs text-primary hover:underline"
            >
              <Waypoints className="size-3" /> Open trace
            </Link>
          </span>
        </Fact>
        <Fact label="Type">
          {r.route === "agent" ? "Agent instruction fix (Route A)" : "Code fix"}
        </Fact>
        <Fact label="Target">
          <span className="inline-flex items-center gap-1.5 font-mono text-xs">
            {r.route === "agent" ? <Bot className="size-3.5" /> : <FileCode className="size-3.5" />}
            {r.target ?? "—"}
          </span>
        </Fact>
        {r.patch_type && (
          <Fact label="Patch type">{r.patch_type.replace(/_/g, " ").toLowerCase()}</Fact>
        )}
        <Fact label="Source">{FIX_SOURCE_LABEL[r.source] ?? r.source}</Fact>
        <Fact label="Attempts">{r.attempts}</Fact>
        <Fact label="First seen">{absTime(r.created_at)}</Fact>
      </dl>

      <Section title="Timeline">
        <ol className="space-y-3 border-l pl-4">
          {r.events.map((e, i) => (
            <li key={`${e.at}-${i}`} className="relative">
              <span className="absolute top-1.5 -left-[21px] size-2 rounded-full border-2 border-card bg-subtle" />
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{fixEventLabel(e.event)}</span>
                <FixStatusPill status={e.status} />
              </div>
              {e.detail && <div className="mt-0.5 text-muted-foreground">{e.detail}</div>}
              <div className="mt-0.5 text-xs text-subtle">
                {e.actor} · <RelTime iso={e.at} />
              </div>
            </li>
          ))}
        </ol>
      </Section>

      {r.proposal && (
        <Section title="Proposal">
          {r.proposal.summary && <p>{r.proposal.summary}</p>}
          {r.proposal.root_cause && (
            <p className="text-muted-foreground">
              <span className="font-medium text-foreground">Root cause: </span>
              {r.proposal.root_cause}
            </p>
          )}
          {(r.proposal.before || r.proposal.after) && (
            <div className="grid gap-2 md:grid-cols-2">
              <CodeBlock label="Before" code={r.proposal.before} />
              <CodeBlock label="After" code={r.proposal.after} />
            </div>
          )}
          {r.proposal.truncated && (
            <p className="text-xs text-subtle">The snippets were long and are shown cut short.</p>
          )}
        </Section>
      )}

      {r.verification && (
        <Section title="Verification">
          <div className="flex flex-wrap items-center gap-2">
            <FixStatusPill
              status={
                r.verification.passed
                  ? "verification_passed"
                  : r.verification.level === "unverified_patch"
                    ? "verification_unverified"
                    : "verification_failed"
              }
            />
            {r.verification.decision && (
              <span className="font-mono text-xs">{r.verification.decision}</span>
            )}
            {r.verification.checks_total ? (
              <span className="tnum text-muted-foreground">
                {r.verification.checks_passed}/{r.verification.checks_total} checks
              </span>
            ) : null}
            {r.verification.scenarios_total ? (
              <span className="tnum text-muted-foreground">
                {r.verification.scenarios_passed}/{r.verification.scenarios_total} tests pass after the fix
              </span>
            ) : null}
            {r.verification.duration_ms != null && (
              <span className="tnum text-subtle">{fmtMs(r.verification.duration_ms)}</span>
            )}
          </div>
          {r.verification.detail && (
            <p className="text-muted-foreground">{r.verification.detail}</p>
          )}
          {r.verification.routing && (
            <div className="space-y-1.5 rounded-md border bg-background/60 p-2.5 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium text-foreground">Model routing</span>
                <span className="font-mono text-[11px] text-muted-foreground">
                  mode: {r.verification.routing.mode}
                </span>
                {r.verification.routing.defect_class && (
                  <span className="rounded border px-1.5 py-0.5 font-medium">
                    {r.verification.routing.defect_class}
                  </span>
                )}
                {r.verification.routing.reason && (
                  <span className="text-muted-foreground">{r.verification.routing.reason}</span>
                )}
              </div>
              {(r.verification.routing.attempts?.length ?? 0) > 0 && (
                <ul className="space-y-0.5 font-mono text-[11px] text-muted-foreground">
                  {r.verification.routing.attempts!.map((a, idx) => (
                    <li key={`${a.role}-${a.attempt}-${idx}`}>
                      {a.role === "test_author" ? "test author" : a.role} #{a.attempt}: {a.model}
                      {a.thinking ? ` (${a.thinking})` : ""}
                      {a.duration_s != null ? ` · ${a.duration_s.toFixed(1)}s` : ""}
                      {a.tokens?.total_tokens != null
                        ? ` · ${a.tokens.total_tokens.toLocaleString()} tok`
                        : ""}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </Section>
      )}

      {(r.commit || r.pr || r.agent_version) && (
        <Section title="Shipped">
          {r.commit && (
            <div className="flex flex-wrap items-center gap-2">
              <GitCommitHorizontal className="size-3.5 text-muted-foreground" />
              <span>
                Committed to <span className="font-mono text-xs">{r.commit.branch}</span>
                {r.commit.repo && (
                  <>
                    {" "}
                    in <span className="font-mono text-xs">{r.commit.repo}</span>
                  </>
                )}
              </span>
              {commitLink ? (
                <a
                  href={commitLink}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 font-mono text-xs text-primary hover:underline"
                >
                  {r.commit.sha?.slice(0, 7)} <ExternalLink className="size-3" />
                </a>
              ) : (
                r.commit.sha && (
                  <span className="font-mono text-xs">{r.commit.sha.slice(0, 7)}</span>
                )
              )}
            </div>
          )}
          {r.pr?.url && (
            <div className="flex flex-wrap items-center gap-2">
              <GitPullRequest className="size-3.5 text-muted-foreground" />
              <a
                href={r.pr.url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 text-primary hover:underline"
              >
                {r.pr.number ? `PR #${r.pr.number}` : "Pull request"}
                {r.pr.title ? ` — ${r.pr.title}` : ""} <ExternalLink className="size-3" />
              </a>
              <PrCiStatus prNumber={r.pr.number} repo={r.commit?.repo} />
            </div>
          )}
          {r.agent_version && (
            <div className="flex items-center gap-2">
              <Bot className="size-3.5 text-muted-foreground" />
              <span>
                Agent version {r.agent_version.applied_version ?? "?"} (was{" "}
                {r.agent_version.previous_version ?? "?"})
              </span>
            </div>
          )}
        </Section>
      )}

      <ProdCheckPanel key={r.id} record={r} />

      {r.dismiss_reason && (
        <Section title="Dismissed because">
          <p className="text-muted-foreground">{r.dismiss_reason}</p>
        </Section>
      )}

      <div className="flex flex-wrap items-center gap-2 border-t pt-4">
        <Link
          to="/evaluations"
          search={{ trace_id: r.trace_id, source: undefined }}
          className={btnGhost}
        >
          <Wand2 className="size-3.5" /> Open in Auto-Fix Studio
        </Link>
        {DISMISSABLE.has(r.status) && !dismissing && (
          <Can permission="autofix:run">
            <button onClick={() => setDismissing(true)} className={btnGhost}>
              <Ban className="size-3.5" /> Dismiss
            </button>
          </Can>
        )}
        <Can permission="history:delete">
          <button
            onClick={() => {
              if (confirm("Delete this history record? This cannot be undone.")) {
                remove.mutate(r.id, { onSuccess: onDeleted });
              }
            }}
            disabled={remove.isPending}
            className={cn(btnGhost, "text-destructive")}
          >
            <Trash2 className="size-3.5" /> Delete record
          </button>
        </Can>
      </div>

      {dismissing && (
        <div className="space-y-2 rounded-md border p-3">
          <label htmlFor="dismiss-reason" className="block text-xs text-muted-foreground">
            Why dismiss this fix? (optional)
          </label>
          <textarea
            id="dismiss-reason"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            rows={2}
            maxLength={1000}
            className={cn(inputCls, "h-auto w-full py-2")}
            placeholder="e.g. false positive: the retries are expected for this tool"
          />
          <div className="flex gap-2">
            <button
              onClick={() =>
                dismiss.mutate(
                  {
                    trace_id: r.trace_id,
                    failing_component: r.failing_component,
                    anomaly_category: r.anomaly_category,
                    reason: reason.trim() || undefined,
                  },
                  { onSuccess: () => setDismissing(false) },
                )
              }
              disabled={dismiss.isPending}
              className={btnGhost}
            >
              {dismiss.isPending ? "Dismissing…" : "Dismiss fix"}
            </button>
            <button onClick={() => setDismissing(false)} className={btnGhost}>
              Cancel
            </button>
          </div>
          {dismiss.isError && (
            <p className="text-xs text-destructive">{(dismiss.error as Error).message}</p>
          )}
        </div>
      )}
      {remove.isError && (
        <p className="text-xs text-destructive">{(remove.error as Error).message}</p>
      )}
    </div>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-xs text-subtle">{label}</dt>
      <dd className="min-w-0">{children}</dd>
    </>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <PanelCard title={title} className="[&>div:last-child]:space-y-2 [&>div:last-child]:pt-3">
      {children}
    </PanelCard>
  );
}

function CodeBlock({ label, code }: { label: string; code: string | null }) {
  return (
    <div className="min-w-0">
      <div className="mb-1 text-xs text-subtle">{label}</div>
      <pre className="max-h-64 overflow-auto rounded-md border bg-background p-2.5 font-mono text-[11px] leading-relaxed whitespace-pre">
        {code || "—"}
      </pre>
    </div>
  );
}
