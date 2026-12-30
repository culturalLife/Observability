import { Link } from "@tanstack/react-router";
import { Activity, Loader2 } from "lucide-react";

import { useCheckProd } from "@/api/queries";
import type { FixRecord } from "@/api/client";
import { PanelCard, RelTime, absTime, btnGhost, popVar } from "@/components/shared/primitives";
import { Can } from "@/context/auth-context";
import { isProdCheckable, prodVerdict, summariseProdCheck } from "@/lib/fix-history";

function VerdictPill({ verdict }: { verdict: string }) {
  const { label, color } = prodVerdict(verdict);
  return (
    <span
      className="inline-flex items-center rounded px-1.5 py-0.5 text-[11px] leading-none font-medium whitespace-nowrap"
      style={{
        color: popVar[color],
        background: `color-mix(in oklab, ${popVar[color]} 15%, transparent)`,
      }}
    >
      {label}
    </span>
  );
}

/** Checks every shipped code fix at once and says how it went. */
export function CheckAllProdButton({ records }: { records: FixRecord[] }) {
  const check = useCheckProd();
  // The backend re-checks open and verified fixes; a regressed one is re-checked from its record.
  const count = records.filter((r) => isProdCheckable(r) && r.status !== "regressed").length;
  if (count === 0) return null;
  return (
    <div className="flex flex-wrap items-center justify-end gap-2">
      <span role="status" className="text-xs text-muted-foreground">
        {check.isError ? (
          <span className="text-destructive">{(check.error as Error).message}</span>
        ) : (
          check.data && summariseProdCheck(check.data.results)
        )}
      </span>
      <Can permission="autofix:run">
        <button
          type="button"
          onClick={() => check.mutate({})}
          disabled={check.isPending}
          title="See whether merged fixes hold up in production traces"
          className={btnGhost}
        >
          {check.isPending ? (
            <Loader2 className="size-3.5 animate-spin" />
          ) : (
            <Activity className="size-3.5" />
          )}
          {check.isPending ? "Checking…" : `Check production (${count})`}
        </button>
      </Can>
    </div>
  );
}

/** Result of the last production check of one fix, with a button to run it again. */
export function ProdCheckPanel({ record }: { record: FixRecord }) {
  const check = useCheckProd();
  if (!isProdCheckable(record)) return null;

  const prod = record.prod_verification;
  const latest = check.data?.results[0];
  // "error" and "skipped" are not saved on the record, so they are shown from the response.
  const problem = check.isError
    ? (check.error as Error).message
    : latest && !latest.prod_verification
      ? latest.detail
      : null;

  return (
    <PanelCard
      title="Production check"
      className="[&>div:last-child]:space-y-2 [&>div:last-child]:pt-3"
      right={
        <Can permission="autofix:run">
          <button
            type="button"
            onClick={() => check.mutate({ record_id: record.id })}
            disabled={check.isPending}
            className={btnGhost}
          >
            {check.isPending ? (
              <Loader2 className="size-3.5 animate-spin" />
            ) : (
              <Activity className="size-3.5" />
            )}
            {check.isPending ? "Checking…" : prod ? "Check again" : "Check production"}
          </button>
        </Can>
      }
    >
      {prod ? (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <VerdictPill verdict={prod.verdict} />
            <span className="text-xs text-subtle">
              checked <RelTime iso={prod.checked_at} />
            </span>
          </div>
          {prod.detail && <p className="text-muted-foreground">{prod.detail}</p>}
          {prod.merged_at && (
            <p className="text-xs text-subtle">
              Merged {absTime(prod.merged_at)}
              {prod.counted_from && <> · traces count from {absTime(prod.counted_from)}</>}
            </p>
          )}
          {prod.sample_trace_ids.length > 0 && (
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="text-subtle">Traces to look at:</span>
              {prod.sample_trace_ids.map((id) => (
                <Link
                  key={id}
                  to="/traces"
                  search={{ trace: id }}
                  className="font-mono text-primary hover:underline"
                >
                  {id.slice(0, 12)}
                </Link>
              ))}
            </div>
          )}
        </>
      ) : (
        <p className="text-muted-foreground">
          Not checked yet. After the pull request merges and deploys, check whether the failure
          shows up again in production traces.
        </p>
      )}
      {problem && (
        <p role="alert" className="text-xs text-destructive">
          {problem}
        </p>
      )}
    </PanelCard>
  );
}
