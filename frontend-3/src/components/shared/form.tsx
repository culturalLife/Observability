import { useId, type InputHTMLAttributes } from "react";

import { MISTRAL_BUSY_MESSAGE, isRateLimitError } from "@/api/client";
import { btnGhost, inputCls } from "@/components/shared/primitives";
import { cn } from "@/lib/utils";

/** Same rules as backend/app/auth/security.py. The server checks them. */
export const PASSWORD_HINT = "8 characters or more, with a capital letter, a small letter and a number.";

/** A text input with its label. */
export function Field({
  label,
  hint,
  onChange,
  className,
  ...input
}: Omit<InputHTMLAttributes<HTMLInputElement>, "onChange" | "id"> & {
  label: string;
  hint?: string;
  onChange: (value: string) => void;
}) {
  const id = useId();
  return (
    <div className={cn("space-y-1", className)}>
      <label htmlFor={id} className="block text-xs text-muted-foreground">
        {label}
      </label>
      <input
        id={id}
        aria-describedby={hint ? `${id}-hint` : undefined}
        className={cn(inputCls, "h-9 w-full")}
        onChange={(e) => onChange(e.target.value)}
        {...input}
      />
      {hint && (
        <p id={`${id}-hint`} className="text-xs text-subtle">
          {hint}
        </p>
      )}
    </div>
  );
}

export function FormError({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  if (!error) return null;
  const busy = isRateLimitError(error);
  const message = busy
    ? MISTRAL_BUSY_MESSAGE
    : error instanceof Error
      ? error.message
      : String(error);
  return (
    <div role="alert" className="flex flex-wrap items-center gap-2 text-xs text-destructive">
      <span>{message}</span>
      {busy && onRetry && (
        <button type="button" onClick={onRetry} className={btnGhost}>
          Try again
        </button>
      )}
    </div>
  );
}
