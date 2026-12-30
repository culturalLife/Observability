import { useMutation } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { changeOwnPassword } from "@/api/auth";
import { Field, FormError, PASSWORD_HINT } from "@/components/shared/form";
import { btnPrimary } from "@/components/shared/primitives";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";

/** Mount it only while it is open, so the passwords do not stay in memory. */
export function ChangePasswordDialog({ onClose }: { onClose: () => void }) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [repeat, setRepeat] = useState("");
  const [mismatch, setMismatch] = useState(false);
  const change = useMutation({ mutationFn: () => changeOwnPassword(current, next) });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setMismatch(next !== repeat);
    if (next === repeat) change.mutate();
  };

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-sm">
        <DialogHeader>
          <DialogTitle>Change password</DialogTitle>
          <DialogDescription>This signs you out on your other devices.</DialogDescription>
        </DialogHeader>
        {change.isSuccess ? (
          <div className="space-y-4">
            <p role="status" className="text-[13px]">
              Your password is changed.
            </p>
            <button onClick={onClose} className={btnPrimary}>
              Close
            </button>
          </div>
        ) : (
          <form onSubmit={submit} className="space-y-3">
            <Field label="Current password" type="password" autoComplete="current-password" required value={current} onChange={setCurrent} />
            <Field label="New password" type="password" autoComplete="new-password" required value={next} onChange={setNext} hint={PASSWORD_HINT} />
            <Field label="New password again" type="password" autoComplete="new-password" required value={repeat} onChange={setRepeat} />
            <FormError error={mismatch ? "The two new passwords are not the same." : change.error} />
            <button type="submit" disabled={change.isPending} className={btnPrimary}>
              {change.isPending ? "Saving…" : "Change password"}
            </button>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}
