<!-- LOVABLE:BEGIN -->
> [!IMPORTANT]
> This project is connected to [Lovable](https://lovable.dev). Avoid rewriting
> published git history — force pushing, or rebasing/amending/squashing commits
> that are already pushed — as it rewrites history on Lovable's side and the
> user will likely lose their project history.
>
> Commits you push to the connected branch sync back to Lovable and show up in
> the editor, so keep the branch in a working state.
<!-- LOVABLE:END -->

- Visual language follows frontend_v3: IBM Plex Sans for all text, sentence-case labels, numbers in the foreground colour with `tnum`; `font-mono` only for IDs, code and log output.
- Colours, fonts and glass effects come only from tokens in src/styles.css (:root light, .dark default). Use the semantic tokens (primary, accent-foreground, success, warning, info, destructive, muted, subtle, chart-1..5), never Tailwind palette colours. The `--pop-*`, `--panel` and `--shell` names are legacy aliases of those tokens; do not use them in new code.
- Build pages from the shared pieces in src/components/shared/primitives.tsx (PanelCard, StatCard, KpiCard, StatusPill, DetailDrawer, `inputCls`, `btnPrimary`, `btnGhost`, `axisProps`, `tooltipProps`) so every page matches.
- Page content sits in `mx-auto w-full max-w-[1440px] px-6 py-6`; cards are `rounded-lg border bg-card`.
- Theme preference is read from localStorage after mount in AppShell — avoids SSR hydration mismatch.
- All data comes from the backend through src/api (client.ts, queries.ts). No mock or sample data in pages.
