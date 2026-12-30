import { Sparkles } from "lucide-react";
import { useState, type FormEvent } from "react";

import { Field, FormError } from "@/components/shared/form";
import { btnPrimary } from "@/components/shared/primitives";
import { useSignIn } from "@/context/auth-context";
import { cn } from "@/lib/utils";

export function SignInPage() {
  const signIn = useSignIn();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");

  const submit = (e: FormEvent) => {
    e.preventDefault();
    signIn.mutate({ email, password });
  };

  return (
    <main className="flex min-h-screen items-center justify-center bg-background px-4">
      <form onSubmit={submit} className="w-full max-w-sm space-y-4 rounded-lg border bg-card p-6">
        <div className="flex items-center gap-2">
          <div className="grid size-7 place-items-center rounded-md bg-primary text-primary-foreground">
            <Sparkles className="size-4" />
          </div>
          <div className="font-semibold tracking-tight">
            Mistral <span className="text-accent-foreground">Observability</span>
          </div>
        </div>
        <h1 className="text-lg font-semibold">Sign in</h1>
        <Field
          label="Email"
          type="email"
          autoComplete="username"
          autoFocus
          required
          value={email}
          onChange={setEmail}
        />
        <Field
          label="Password"
          type="password"
          autoComplete="current-password"
          required
          value={password}
          onChange={setPassword}
        />
        <FormError error={signIn.error} />
        <button type="submit" disabled={signIn.isPending} className={cn(btnPrimary, "w-full justify-center")}>
          {signIn.isPending ? "Signing in…" : "Sign in"}
        </button>
        <p className="text-xs text-muted-foreground">
          No account, or password forgotten? Speak to your administrator.
        </p>
      </form>
    </main>
  );
}
