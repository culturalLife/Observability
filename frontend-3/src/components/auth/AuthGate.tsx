import type { ReactNode } from "react";

import { SignInPage } from "@/components/auth/SignInPage";
import { PageLoader, btnPrimary } from "@/components/shared/primitives";
import { AuthProvider, useSession } from "@/context/auth-context";

/** Shows the app to a signed-in user, and the sign-in page to all others. */
export function AuthGate({ children }: { children: ReactNode }) {
  const session = useSession();

  if (session.data) return <AuthProvider user={session.data}>{children}</AuthProvider>;
  if (session.data === null) return <SignInPage />;
  if (session.isError) {
    return (
      <main className="flex min-h-screen flex-col items-center justify-center gap-3 px-4 text-center">
        <h1 className="text-lg font-semibold">The server does not answer</h1>
        <p className="max-w-sm text-[13px] text-muted-foreground">
          Make sure that the backend operates. Then try again.
        </p>
        <button onClick={() => session.refetch()} disabled={session.isFetching} className={btnPrimary}>
          {session.isFetching ? "Connecting…" : "Try again"}
        </button>
      </main>
    );
  }
  return <PageLoader title="Connecting" className="min-h-screen" />;
}
