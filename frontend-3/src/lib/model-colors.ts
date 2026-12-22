const KNOWN: Record<string, string> = {
  "mistral-large-latest": "var(--chart-1)",
  "mistral-medium-latest": "var(--chart-3)",
  "mistral-small-latest": "var(--chart-2)",
  "codestral-latest": "var(--chart-4)",
  "ministral-8b-latest": "var(--chart-5)",
};

const FALLBACK = [
  "var(--chart-3)",
  "var(--chart-2)",
  "var(--chart-4)",
  "var(--chart-5)",
  "var(--chart-1)",
];

/** Stable chart/label colour for a model name; unknown models get a hashed palette colour. */
export function modelColor(model: string | null | undefined): string {
  if (!model) return "var(--subtle)";
  const known = KNOWN[model];
  if (known) return known;
  let hash = 0;
  for (let i = 0; i < model.length; i++) hash = model.charCodeAt(i) + ((hash << 5) - hash);
  return FALLBACK[Math.abs(hash) % FALLBACK.length]!;
}
