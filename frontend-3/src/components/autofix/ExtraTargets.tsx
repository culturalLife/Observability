import { Plus, X } from "lucide-react";
import { useState } from "react";

import type { ApiProposeFixResponse, FixTarget } from "@/api/client";
import { btnGhost, inputCls } from "@/components/shared/primitives";
import { cn } from "@/lib/utils";

const same = (a: FixTarget, b: FixTarget) => a.file === b.file && a.function === b.function;

/**
 * Other functions the fixer may edit besides the main target. Nothing selected keeps the
 * default: only the target function may change.
 */
export function ExtraTargets({
  proposal,
  value,
  onChange,
  disabled,
}: {
  proposal: ApiProposeFixResponse;
  value: FixTarget[];
  onChange: (next: FixTarget[]) => void;
  disabled?: boolean | undefined;
}) {
  const [file, setFile] = useState("");
  const [fn, setFn] = useState("");

  const mainFn = String(proposal.callable_metadata?.["function_name"] ?? "");
  const main: FixTarget = { file: proposal.target_file, function: mainFn };
  const suggested = (proposal.suggested_targets ?? []).filter((t) => !same(t, main));
  const added = value.filter((t) => !suggested.some((s) => same(s, t)));
  // The backend counts the main target too.
  const room = (proposal.max_targets ?? 4) - 1;
  const full = value.length >= room;

  const draft: FixTarget = { file: file.trim(), function: fn.trim() };
  const canAdd =
    !!draft.file &&
    !!draft.function &&
    !full &&
    !same(draft, main) &&
    !value.some((t) => same(t, draft));
  const remove = (t: FixTarget) => onChange(value.filter((v) => !same(v, t)));

  if (room < 1) return null;

  return (
    <details className="w-full rounded-md border bg-background px-3 py-2 text-xs">
      <summary className="cursor-pointer text-muted-foreground select-none">
        Let the fixer edit other functions too
        {value.length > 0 && (
          <span className="ml-1.5 font-medium text-foreground">({value.length} added)</span>
        )}
      </summary>
      <fieldset disabled={disabled} className="mt-2 space-y-2">
        <p className="text-muted-foreground">
          By default only{" "}
          <span className="font-mono text-foreground">{mainFn || "the target function"}</span> may
          change. Add up to {room} more if the fix needs them.
        </p>
        {suggested.length > 0 && (
          <div className="space-y-1">
            <div className="text-subtle">From the failing stack trace</div>
            {suggested.map((t) => {
              const checked = value.some((v) => same(v, t));
              return (
                <label key={`${t.file}:${t.function}`} className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={checked}
                    disabled={!checked && full}
                    onChange={() => (checked ? remove(t) : onChange([...value, t]))}
                  />
                  <span className="font-mono break-all">
                    {t.function} <span className="text-subtle">in {t.file}</span>
                  </span>
                </label>
              );
            })}
          </div>
        )}
        {added.map((t) => (
          <div key={`${t.file}:${t.function}`} className="flex items-center gap-2">
            <span className="font-mono break-all">
              {t.function} <span className="text-subtle">in {t.file}</span>
            </span>
            <button
              type="button"
              onClick={() => remove(t)}
              aria-label={`Remove ${t.function}`}
              className="text-subtle hover:text-foreground"
            >
              <X className="size-3" />
            </button>
          </div>
        ))}
        <div className="flex flex-wrap items-center gap-2">
          <input
            value={file}
            onChange={(e) => setFile(e.target.value)}
            placeholder="src/claims/helper.py"
            aria-label="File of the extra function"
            className={cn(inputCls, "w-56 font-mono text-xs")}
          />
          <input
            value={fn}
            onChange={(e) => setFn(e.target.value)}
            placeholder="function name"
            aria-label="Name of the extra function"
            className={cn(inputCls, "w-40 font-mono text-xs")}
          />
          <button
            type="button"
            disabled={!canAdd}
            onClick={() => {
              onChange([...value, draft]);
              setFile("");
              setFn("");
            }}
            className={btnGhost}
          >
            <Plus className="size-3.5" /> Add
          </button>
        </div>
      </fieldset>
    </details>
  );
}
