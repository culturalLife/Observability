import { createFileRoute } from "@tanstack/react-router";
import { useState, useCallback, useMemo } from "react";
import { motion, AnimatePresence } from "motion/react";
import {
  Database,
  Plus,
  RefreshCw,
  Search,
  Trash2,
  X,
  FileText,
  Download,
  Layers,
  ChevronRight,
  ChevronDown,
  ChevronUp,
  Inbox,

  AlertCircle,
  Sparkles,
  Bot,
  Wrench,
  User,
  Cpu,
  Code,
  Check,
  Copy,
  ExternalLink,
} from "lucide-react";
import { Can } from "@/context/auth-context";
import { PageHeader } from "@/components/layout/AppShell";
import { PanelCard, popVar } from "@/components/shared/primitives";
import {
  useDatasetsList,
  useDatasetRecords,
  useCreateDataset,
  useDeleteDataset,
  useCreateRecord,
  useExportDataset,
} from "@/api/queries";
import type { ApiDataset, ApiDatasetRecord } from "@/api/client";

export const Route = createFileRoute("/datasets")({
  head: () => ({
    meta: [
      { title: "Datasets — Mistral Observability Workflow Reliability" },
      {
        name: "description",
        content:
          "Curated evaluation datasets built from captured Mistral chat completion events.",
      },
      { property: "og:title", content: "Datasets — Mistral Observability Workflow Reliability" },
      {
        property: "og:description",
        content: "Browse curated evaluation datasets and records.",
      },
    ],
  }),
  component: Datasets,
});

// ── Helpers ────────────────────────────────────────────────────────────────────

function formatDate(iso?: string): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return iso;
  }
}

interface RecordInfo {
  llmCallsCount: number;
  hasTools: boolean;
  toolNames: string[];
  modelName: string | null;
  userPrompt: string;
  assistantResponse: string | null;
  systemPrompt: string | null;
  messageCount: number;
}

function extractRecordInfo(record: ApiDatasetRecord): RecordInfo {
  const payload = record.payload || {};
  const messages = (payload["messages"] as Array<Record<string, unknown>>) || [];

  let llmCallsCount = 0;
  let hasTools = false;
  const toolNamesSet = new Set<string>();
  let userPrompt = "—";
  let assistantResponse: string | null = null;
  let systemPrompt: string | null = null;
  const modelName = (payload["model"] as string) || null;

  for (const m of messages) {
    const role = (m["role"] as string)?.toLowerCase();
    const rawContent = m["content"];
    const content =
      typeof rawContent === "string"
        ? rawContent
        : JSON.stringify(rawContent ?? "");
    const toolCalls = (m["tool_calls"] as Array<Record<string, unknown>>) || [];

    if (role === "system" && !systemPrompt) {
      systemPrompt = content;
    } else if (role === "user" && userPrompt === "—") {
      userPrompt = content;
    } else if (role === "assistant") {
      llmCallsCount++;
      if (content && !assistantResponse) {
        assistantResponse = content;
      }
      if (toolCalls.length > 0) {
        hasTools = true;
        for (const tc of toolCalls) {
          const fn = (tc["function"] as Record<string, unknown>) || {};
          const fnName =
            (fn["name"] as string) || (tc["name"] as string) || "tool_call";
          toolNamesSet.add(fnName);
        }
      }
    } else if (role === "tool") {
      hasTools = true;
    }
  }

  const payloadTools = payload["tools"];
  if (Array.isArray(payloadTools) && payloadTools.length > 0) {
    hasTools = true;
  }

  return {
    llmCallsCount,
    hasTools,
    toolNames: Array.from(toolNamesSet),
    modelName,
    userPrompt,
    assistantResponse,
    systemPrompt,
    messageCount: messages.length,
  };
}


// ── Expandable Text Component ──────────────────────────────────────────────────

function ExpandableText({
  text,
  maxChars = 140,
  maxLinesClass = "line-clamp-3",
  className = "",
}: {
  text: string;
  maxChars?: number;
  maxLinesClass?: string;
  className?: string;
}) {
  const [expanded, setExpanded] = useState(false);
  const isLong = text.length > maxChars || text.includes("\n");

  if (!isLong) {
    return <div className={className}>{text}</div>;
  }

  return (
    <div className="relative">
      <div
        className={`${className} ${
          !expanded ? `${maxLinesClass} overflow-hidden` : ""
        } transition-all`}
      >
        {text}
      </div>
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          setExpanded((prev) => !prev);
        }}
        className="mt-1.5 inline-flex items-center gap-1 tnum text-xs font-medium text-accent-foreground hover:opacity-80 transition-opacity cursor-pointer"
      >
        {expanded ? (
          <>
            Shrink <ChevronUp size={12} />
          </>
        ) : (
          <>
            Expand <ChevronDown size={12} />
          </>
        )}
      </button>
    </div>
  );
}

// ── Skeleton ───────────────────────────────────────────────────────────────────

function SkeletonCard() {
  return (
    <div className="h-[180px] animate-pulse rounded-lg border border-border bg-card p-4" />
  );
}


// ── Record Details Modal ───────────────────────────────────────────────────────

function RecordDetailsModal({
  record,
  onClose,
}: {
  record: ApiDatasetRecord;
  onClose: () => void;
}) {
  const [activeTab, setActiveTab] = useState<"conversation" | "properties" | "json">("conversation");
  const [copied, setCopied] = useState(false);
  const [expandedTools, setExpandedTools] = useState<Record<number, boolean>>({});

  const info = useMemo(() => extractRecordInfo(record), [record]);
  const payload = record.payload || {};
  const messages = (payload.messages as Array<Record<string, unknown>>) || [];

  const handleCopyJson = () => {
    navigator.clipboard.writeText(JSON.stringify(record, null, 2));
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const toggleToolExpand = (idx: number) => {
    setExpandedTools((prev) => ({ ...prev, [idx]: !prev[idx] }));
  };

  return (
    <motion.div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 sm:p-6"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
    >
      {/* Backdrop */}
      <motion.div
        className="absolute inset-0 bg-background/70 backdrop-blur-sm"
        onClick={onClose}
      />

      {/* Modal Box */}
      <motion.div
        className="relative flex h-[85vh] w-full max-w-4xl flex-col overflow-hidden rounded-xl border border-border bg-card shadow-2xl"
        initial={{ scale: 0.96, opacity: 0 }}
        animate={{ scale: 1, opacity: 1 }}
        exit={{ scale: 0.96, opacity: 0 }}
        transition={{ type: "spring", stiffness: 350, damping: 30 }}
      >
        {/* Modal Header */}
        <div className="flex items-start justify-between border-b border-border px-6 py-4">
          <div>
            <h2 className="text-lg font-semibold tracking-tight text-foreground">
              Record details
            </h2>
            <p className="text-xs text-muted-foreground mt-0.5">
              Overview and edit your dataset record
            </p>

            {/* Source & Badges */}
            <div className="mt-2.5 flex flex-wrap items-center gap-2">
              <span className="rounded-full border border-border bg-elevated px-2.5 py-0.5 tnum text-xs text-muted-foreground">
                Source: {record.source || "Direct input"}
              </span>

              {info.llmCallsCount > 0 && (
                <span className="flex items-center gap-1 rounded-full border border-success/30 bg-success/10 px-2.5 py-0.5 tnum text-xs text-success">
                  <Bot size={11} /> {info.llmCallsCount} LLM Call{info.llmCallsCount > 1 ? "s" : ""}
                </span>
              )}

              {info.hasTools && (
                <span className="flex items-center gap-1 rounded-full border border-warning/30 bg-warning/10 px-2.5 py-0.5 tnum text-xs text-warning">
                  <Wrench size={11} /> Tools used
                </span>
              )}

              {info.modelName && (
                <span className="flex items-center gap-1 rounded-full border border-primary/30 bg-primary/10 px-2.5 py-0.5 tnum text-xs text-accent-foreground">
                  <Cpu size={11} /> {info.modelName}
                </span>
              )}
            </div>
          </div>

          <button
            onClick={onClose}
            className="rounded-lg p-1.5 text-muted-foreground hover:bg-elevated hover:text-foreground transition-colors"
          >
            <X size={18} />
          </button>
        </div>

        {/* Tab Navigation */}
        <div className="flex items-center gap-6 border-b border-border px-6 font-medium text-xs">
          <button
            onClick={() => setActiveTab("conversation")}
            className={`border-b-2 py-3 transition-colors ${
              activeTab === "conversation"
                ? "border-primary text-foreground"
                : "border-transparent text-muted-foreground hover:text-foreground"
            }`}
          >
            Conversation ({messages.length})
          </button>

          <button
            onClick={() => setActiveTab("properties")}
            className={`border-b-2 py-3 transition-colors ${
              activeTab === "properties"
                ? "border-primary text-foreground"
                : "border-transparent text-muted-foreground hover:text-foreground"
            }`}
          >
            Properties ({Object.keys(record.properties || {}).length})
          </button>

          <button
            onClick={() => setActiveTab("json")}
            className={`border-b-2 py-3 transition-colors ${
              activeTab === "json"
                ? "border-primary text-foreground"
                : "border-transparent text-muted-foreground hover:text-foreground"
            }`}
          >
            Raw JSON
          </button>
        </div>

        {/* Modal Body Content */}
        <div className="flex-1 overflow-y-auto p-6">
          {/* TAB 1: CONVERSATION STREAM */}
          {activeTab === "conversation" && (
            <div className="space-y-4">
              {messages.length === 0 && (
                <div className="py-12 text-center text-sm text-muted-foreground">
                  No conversation messages found in payload.
                </div>
              )}

              {messages.map((m, idx) => {
                const role = ((m["role"] as string) || "user").toLowerCase();
                const rawContent = m["content"];
                const content =
                  typeof rawContent === "string"
                    ? rawContent
                    : JSON.stringify(rawContent ?? "", null, 2);
                const toolCalls = (m["tool_calls"] as Array<Record<string, unknown>>) || [];

                return (
                  <div
                    key={idx}
                    className="rounded-lg border border-border/80 bg-elevated/50 p-4 shadow-sm"
                  >
                    {/* Role Header Pill */}
                    <div className="flex items-center justify-between gap-2 mb-2.5">
                      <div className="flex items-center gap-2">
                        {role === "system" && (
                          <span className="flex items-center gap-1.5 rounded-md border border-primary/30 bg-primary/10 px-2 py-0.5 tnum text-xs font-medium text-primary">
                            <Sparkles size={11} /> System
                          </span>
                        )}
                        {role === "user" && (
                          <span className="flex items-center gap-1.5 rounded-md border border-primary/30 bg-primary/10 px-2 py-0.5 tnum text-xs font-medium text-accent-foreground">
                            <User size={11} /> User
                          </span>
                        )}
                        {role === "assistant" && (
                          <span className="flex items-center gap-1.5 rounded-md border border-success/30 bg-success/10 px-2 py-0.5 tnum text-xs font-medium text-success">
                            <Bot size={11} /> Assistant
                          </span>
                        )}
                        {role === "tool" && (
                          <span className="flex items-center gap-1.5 rounded-md border border-warning/30 bg-warning/10 px-2 py-0.5 tnum text-xs font-medium text-warning">
                            <Wrench size={11} /> Tool
                          </span>
                        )}
                      </div>
                    </div>

                    {/* Content text */}
                    {content && (
                      <ExpandableText
                        text={content}
                        maxChars={240}
                        maxLinesClass="line-clamp-4"
                        className="whitespace-pre-wrap font-sans text-xs leading-relaxed text-foreground/90"
                      />
                    )}

                    {/* Tool Calls Accordion Box (if Assistant made tool calls) */}
                    {toolCalls.length > 0 && (
                      <div className="mt-3 space-y-2">
                        {toolCalls.map((tc, tcIdx) => {
                          const fn = (tc["function"] as Record<string, unknown>) || {};
                          const name =
                            (fn["name"] as string) ||
                            (tc["name"] as string) ||
                            "Tool call";
                          const args = fn["arguments"] || tc["arguments"] || "";
                          const formattedArgs =
                            typeof args === "string"
                              ? args
                              : JSON.stringify(args, null, 2);
                          const isExpanded = expandedTools[idx * 100 + tcIdx] ?? true;

                          return (
                            <div
                              key={tcIdx}
                              className="rounded-lg border border-warning/20 bg-warning/5 p-3 text-xs"
                            >
                              <button
                                onClick={() => toggleToolExpand(idx * 100 + tcIdx)}
                                className="flex w-full items-center justify-between gap-2 tnum text-warning hover:opacity-80"
                              >
                                <div className="flex items-center gap-2">
                                  <Wrench size={13} />
                                  <span className="font-semibold">{name}</span>
                                </div>
                                <ChevronDown
                                  size={13}
                                  className={`transition-transform ${
                                    isExpanded ? "rotate-180" : ""
                                  }`}
                                />
                              </button>

                              {isExpanded && formattedArgs && (
                                <div className="mt-2 overflow-x-auto rounded bg-background/80 p-2">
                                  <ExpandableText
                                    text={formattedArgs}
                                    maxChars={160}
                                    maxLinesClass="line-clamp-3"
                                    className="font-mono text-[11px] text-muted-foreground whitespace-pre-wrap"
                                  />
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}

          {/* TAB 2: PROPERTIES */}
          {activeTab === "properties" && (
            <div>
              {Object.keys(record.properties || {}).length === 0 ? (
                <div className="py-12 text-center text-sm text-muted-foreground">
                  No properties defined for this record.
                </div>
              ) : (
                <div className="grid gap-3 sm:grid-cols-2">
                  {Object.entries(record.properties || {}).map(([key, val]) => (
                    <div
                      key={key}
                      className="rounded-lg border border-border bg-elevated/50 p-4"
                    >
                      <span className="tnum text-xs text-muted-foreground">
                        {key}
                      </span>
                      <div className="mt-1">
                        <ExpandableText
                          text={
                            typeof val === "object"
                              ? JSON.stringify(val, null, 2)
                              : String(val)
                          }
                          maxChars={110}
                          maxLinesClass="line-clamp-3"
                          className="tnum text-xs text-foreground break-words leading-relaxed"
                        />
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}


          {/* TAB 3: RAW JSON */}
          {activeTab === "json" && (
            <div className="relative">
              <button
                onClick={handleCopyJson}
                className="absolute right-3 top-3 flex items-center gap-1.5 rounded-lg border border-border bg-background/80 px-2.5 py-1 text-xs text-muted-foreground hover:text-foreground"
              >
                {copied ? <Check size={12} className="text-success" /> : <Copy size={12} />}
                {copied ? "Copied" : "Copy JSON"}
              </button>

              <pre className="overflow-x-auto rounded-lg border border-border bg-background/90 p-4 font-mono text-[11px] text-foreground/80 leading-relaxed">
                {JSON.stringify(record, null, 2)}
              </pre>
            </div>
          )}
        </div>
      </motion.div>
    </motion.div>
  );
}

// ── Add Record Modal ───────────────────────────────────────────────────────────

function AddRecordModal({
  datasetId,
  onClose,
}: {
  datasetId: string;
  onClose: () => void;
}) {
  const [userPrompt, setUserPrompt] = useState("");
  const [expected, setExpected] = useState("");
  const [difficulty, setDifficulty] = useState("medium");

  const createRecordMutation = useCreateRecord();

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!userPrompt.trim()) return;

    createRecordMutation.mutate(
      {
        datasetId,
        payload: {
          messages: [{ role: "user", content: userPrompt.trim() }],
          expected: expected.trim() || undefined,
          difficulty: difficulty || undefined,
        },
      },
      { onSuccess: () => onClose() }
    );
  };

  const isPending = createRecordMutation.isPending;

  return (
    <motion.div
      className="fixed inset-0 z-50 flex items-center justify-center p-4"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
    >
      <motion.div
        className="absolute inset-0 bg-background/70 backdrop-blur-sm"
        onClick={onClose}
      />
      <motion.div
        className="relative w-full max-w-lg overflow-hidden rounded-xl border border-border bg-card shadow-2xl"
        initial={{ scale: 0.95, opacity: 0 }}
        animate={{ scale: 1, opacity: 1 }}
        exit={{ scale: 0.95, opacity: 0 }}
      >
        <div className="flex items-center justify-between border-b border-border px-6 py-4">
          <div className="flex items-center gap-3">
            <div
              className="flex size-8 items-center justify-center rounded-lg"
              style={{
                background: `color-mix(in oklab, ${popVar.violet} 15%, transparent)`,
              }}
            >
              <Plus size={16} style={{ color: popVar.violet }} />
            </div>
            <h2 className="font-semibold">Add evaluation record</h2>
          </div>
          <button
            onClick={onClose}
            className="rounded-lg p-1.5 text-muted-foreground hover:bg-elevated hover:text-foreground"
          >
            <X size={16} />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4 p-6">
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-muted-foreground">
              User Prompt *
            </label>
            <textarea
              value={userPrompt}
              onChange={(e) => setUserPrompt(e.target.value)}
              placeholder="e.g. In what year did World War II end?"
              rows={3}
              className="w-full rounded-lg border border-border bg-elevated p-3 text-sm outline-none focus:border-primary transition-colors"
              required
            />
          </div>

          <div className="space-y-1.5">
            <label className="text-xs font-medium text-muted-foreground">
              Expected Output (Ground Truth)
            </label>
            <input
              type="text"
              value={expected}
              onChange={(e) => setExpected(e.target.value)}
              placeholder="e.g. 1945"
              className="w-full rounded-lg border border-border bg-elevated px-3 py-2 text-sm outline-none focus:border-primary transition-colors"
            />
          </div>

          <div className="space-y-1.5">
            <label className="text-xs font-medium text-muted-foreground">
              Difficulty tag
            </label>
            <select
              value={difficulty}
              onChange={(e) => setDifficulty(e.target.value)}
              className="w-full rounded-lg border border-border bg-elevated px-3 py-2 text-sm outline-none focus:border-primary transition-colors"
            >
              <option value="easy">Easy</option>
              <option value="medium">Medium</option>
              <option value="hard">Hard</option>
              <option value="expert">Expert</option>
            </select>
          </div>

          {createRecordMutation.isError && (
            <div className="flex items-center gap-2 rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">
              <AlertCircle size={14} />
              <span>
                {(createRecordMutation.error as Error)?.message ??
                  "Failed to add record"}
              </span>
            </div>
          )}

          <div className="flex items-center justify-end gap-3 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg px-4 py-2 text-sm text-muted-foreground hover:bg-elevated"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={isPending || !userPrompt.trim()}
              className="flex items-center gap-2 rounded-lg px-4 py-2 text-sm font-medium text-foreground transition-opacity disabled:opacity-50"
              style={{ background: popVar.violet }}
            >
              {isPending ? (
                <>
                  <RefreshCw size={13} className="animate-spin" /> Adding…
                </>
              ) : (
                <>
                  <Plus size={13} /> Add record
                </>
              )}
            </button>
          </div>
        </form>
      </motion.div>
    </motion.div>
  );
}

// ── View Records Drawer ────────────────────────────────────────────────────────

function RecordsDrawer({
  dataset,
  onClose,
}: {
  dataset: ApiDataset;
  onClose: () => void;
}) {
  const [showAddRecord, setShowAddRecord] = useState(false);
  const [selectedRecord, setSelectedRecord] = useState<ApiDatasetRecord | null>(null);

  const { data, isLoading, refetch } = useDatasetRecords(dataset.id);
  const records: ApiDatasetRecord[] = data?.records ?? [];

  return (
    <>
      <motion.div
        key="records-drawer"
        initial={{ x: "100%" }}
        animate={{ x: 0 }}
        exit={{ x: "100%" }}
        transition={{ type: "spring", stiffness: 300, damping: 30 }}
        className="fixed inset-y-0 right-0 z-40 flex w-[560px] flex-col border-l border-border bg-card shadow-2xl"
      >
        <div className="flex items-center justify-between border-b border-border px-5 py-4">
          <div>
            <p className="text-xs text-muted-foreground">Dataset records</p>
            <p className="mt-0.5 font-semibold leading-tight">{dataset.name}</p>
          </div>
          <div className="flex items-center gap-2">
            <Can permission="datasets:write">
              <button
                onClick={() => setShowAddRecord(true)}
                className="flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium text-foreground"
                style={{ background: popVar.violet }}
              >
                <Plus size={12} /> Add item
              </button>
            </Can>
            <button
              onClick={onClose}
              className="rounded-lg p-1.5 text-muted-foreground hover:bg-elevated hover:text-foreground"
            >
              <X size={16} />
            </button>
          </div>
        </div>

        <div className="flex items-center justify-between border-b border-border px-5 py-2.5 font-mono text-[11px] text-muted-foreground">
          <span>{dataset.id}</span>
          <span>{data?.count ?? records.length} records</span>
        </div>

        <div className="flex-1 overflow-y-auto px-5 py-4">
          {isLoading && (
            <div className="space-y-3">
              {Array.from({ length: 4 }).map((_, i) => (
                <div
                  key={i}
                  className="h-24 animate-pulse rounded-lg bg-elevated"
                />
              ))}
            </div>
          )}

          {!isLoading && records.length === 0 && (
            <div className="flex flex-col items-center justify-center gap-3 pt-16 text-center text-muted-foreground">
              <Inbox size={32} strokeWidth={1.5} />
              <p className="text-sm">No records in this dataset yet.</p>
              <Can permission="datasets:write">
                <button
                  onClick={() => setShowAddRecord(true)}
                  className="mt-2 text-xs text-accent-foreground underline underline-offset-2"
                >
                  Add your first evaluation record
                </button>
              </Can>
            </div>
          )}

          {!isLoading &&
            records.map((r, idx) => {
              const info = extractRecordInfo(r);
              const expected = r.properties?.["expected"] as string | undefined;
              const difficulty = r.properties?.["difficulty"] as string | undefined;

              return (
                <motion.div
                  key={r.id ?? idx}
                  initial={{ opacity: 0, y: 6 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ delay: idx * 0.03 }}
                  onClick={() => setSelectedRecord(r)}
                  className="group mb-3 cursor-pointer rounded-lg border border-border bg-elevated/60 p-4 shadow-sm transition-all hover:border-primary hover:bg-elevated"
                >
                  <div className="flex items-center justify-between gap-2 font-mono text-[11px] text-muted-foreground">
                    <span className="truncate">{r.id}</span>
                    {r.source && (
                      <span className="rounded bg-background/60 px-1.5 py-0.5 text-xs font-medium">
                        {r.source}
                      </span>
                    )}
                  </div>

                  <div className="mt-2 font-medium text-foreground group-hover:text-accent-foreground transition-colors">
                    <ExpandableText
                      text={info.userPrompt}
                      maxChars={120}
                      maxLinesClass="line-clamp-2"
                      className="text-xs font-medium text-foreground"
                    />
                  </div>


                  {/* LLM Calls / Tool Calls Badges Row */}
                  <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
                    {info.llmCallsCount > 0 && (
                      <span className="flex items-center gap-1 rounded-md border border-success/30 bg-success/10 px-2 py-0.5 tnum text-xs text-success">
                        <Bot size={10} /> {info.llmCallsCount} LLM call{info.llmCallsCount > 1 ? "s" : ""}
                      </span>
                    )}

                    {info.hasTools && (
                      <span className="flex items-center gap-1 rounded-md border border-warning/30 bg-warning/10 px-2 py-0.5 tnum text-xs text-warning">
                        <Wrench size={10} /> {info.toolNames.length > 0 ? info.toolNames.join(", ") : "Tools used"}
                      </span>
                    )}

                    {info.modelName && (
                      <span className="flex items-center gap-1 rounded-md border border-primary/30 bg-primary/10 px-2 py-0.5 tnum text-xs text-accent-foreground">
                        <Cpu size={10} /> {info.modelName}
                      </span>
                    )}

                    {expected && (
                      <div className="flex items-center gap-1 rounded-md bg-background/60 px-2 py-0.5 tnum text-xs">
                        <span className="text-muted-foreground">exp:</span>
                        <span style={{ color: popVar.lime }}>{expected}</span>
                      </div>
                    )}

                    {difficulty && (
                      <span className="rounded-md bg-background/60 px-2 py-0.5 font-mono text-[11px] text-muted-foreground">
                        {difficulty}
                      </span>
                    )}
                  </div>
                </motion.div>
              );
            })}
        </div>
      </motion.div>

      {/* Record Details Modal */}
      <AnimatePresence>
        {selectedRecord && (
          <RecordDetailsModal
            record={selectedRecord}
            onClose={() => setSelectedRecord(null)}
          />
        )}
      </AnimatePresence>

      {/* Add Record Modal */}
      <AnimatePresence>
        {showAddRecord && (
          <AddRecordModal
            datasetId={dataset.id}
            onClose={() => {
              setShowAddRecord(false);
              refetch();
            }}
          />
        )}
      </AnimatePresence>
    </>
  );
}

// ── Create Dataset Modal ───────────────────────────────────────────────────────

function CreateDatasetModal({ onClose }: { onClose: () => void }) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");

  const createMutation = useCreateDataset();

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim() || !description.trim()) return;

    createMutation.mutate(
      { name: name.trim(), description: description.trim() },
      { onSuccess: () => onClose() }
    );
  };

  const isPending = createMutation.isPending;

  return (
    <motion.div
      className="fixed inset-0 z-50 flex items-center justify-center p-4"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
    >
      <motion.div
        className="absolute inset-0 bg-background/70 backdrop-blur-sm"
        onClick={onClose}
      />
      <motion.div
        className="relative w-full max-w-lg overflow-hidden rounded-xl border border-border bg-card shadow-2xl"
        initial={{ scale: 0.95, opacity: 0 }}
        animate={{ scale: 1, opacity: 1 }}
        exit={{ scale: 0.95, opacity: 0 }}
      >
        <div className="flex items-center justify-between border-b border-border px-6 py-4">
          <div className="flex items-center gap-3">
            <div
              className="flex size-8 items-center justify-center rounded-lg"
              style={{
                background: `color-mix(in oklab, ${popVar.violet} 15%, transparent)`,
              }}
            >
              <Database size={16} style={{ color: popVar.violet }} />
            </div>
            <h2 className="font-semibold">New dataset</h2>
          </div>
          <button
            onClick={onClose}
            className="rounded-lg p-1.5 text-muted-foreground hover:bg-elevated hover:text-foreground"
          >
            <X size={16} />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4 p-6">
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-muted-foreground">
              Dataset Name *
            </label>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. QA Factual Benchmark (2026)"
              className="w-full rounded-lg border border-border bg-elevated px-3 py-2 text-sm outline-none focus:border-primary transition-colors"
              required
            />
          </div>

          <div className="space-y-1.5">
            <label className="text-xs font-medium text-muted-foreground">
              Description *
            </label>
            <textarea
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="e.g. Curated ground truth Q&A evaluation pair records."
              rows={3}
              className="w-full rounded-lg border border-border bg-elevated p-3 text-sm outline-none focus:border-primary transition-colors"
              required
            />
          </div>

          {createMutation.isError && (
            <div className="flex items-center gap-2 rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">
              <AlertCircle size={14} />
              <span>
                {(createMutation.error as Error)?.message ??
                  "Failed to create dataset"}
              </span>
            </div>
          )}

          <div className="flex items-center justify-end gap-3 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg px-4 py-2 text-sm text-muted-foreground hover:bg-elevated"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={isPending || !name.trim() || !description.trim()}
              className="flex items-center gap-2 rounded-lg px-4 py-2 text-sm font-medium text-foreground transition-opacity disabled:opacity-50"
              style={{ background: popVar.violet }}
            >
              {isPending ? (
                <>
                  <RefreshCw size={13} className="animate-spin" /> Creating…
                </>
              ) : (
                <>
                  <Plus size={13} /> Create dataset
                </>
              )}
            </button>
          </div>
        </form>
      </motion.div>
    </motion.div>
  );
}

// ── Dataset Card ───────────────────────────────────────────────────────────────

function DatasetCard({
  dataset,
  onViewRecords,
}: {
  dataset: ApiDataset;
  onViewRecords: (d: ApiDataset) => void;
}) {
  const deleteMutation = useDeleteDataset();
  const exportMutation = useExportDataset();

  const handleDelete = useCallback(() => {
    if (confirm(`Delete dataset "${dataset.name}"? This cannot be undone.`)) {
      deleteMutation.mutate(dataset.id);
    }
  }, [dataset.id, dataset.name, deleteMutation]);

  const handleExport = useCallback(() => {
    exportMutation.mutate(dataset.id, {
      onSuccess: (res) => {
        const downloadUrl = res.export?.url as string | undefined;
        if (downloadUrl) {
          window.open(downloadUrl, "_blank");
        } else {
          alert(
            `Dataset exported to Files API. File ID: ${
              res.export?.file_id ?? "Success"
            }`
          );
        }
      },
      onError: (err) => {
        alert(`Export failed: ${(err as Error).message}`);
      },
    });
  }, [dataset.id, exportMutation]);

  return (
    <motion.div
      layout
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, scale: 0.97 }}
      transition={{ duration: 0.25 }}
    >
      <PanelCard title={dataset.name}>
        <div className="font-mono text-[11px] text-muted-foreground truncate">
          {dataset.id}
        </div>

        <p className="mt-2 text-xs text-muted-foreground line-clamp-2">
          {dataset.description}
        </p>

        <div className="mt-4 flex items-center justify-between border-t border-border/50 pt-3">
          <div
            className="tnum text-base font-semibold"
            style={{ color: popVar.violet }}
          >
            {dataset.nb_records != null ? dataset.nb_records.toLocaleString() : "—"}{" "}
            <span className="text-xs font-normal text-muted-foreground">
              records
            </span>
          </div>

          <div className="tnum text-xs text-muted-foreground">
            {formatDate(dataset.created_at)}
          </div>
        </div>

        {/* Action row */}
        <div className="mt-4 flex items-center gap-2 border-t border-border pt-3">
          <button
            onClick={() => onViewRecords(dataset)}
            className="flex flex-1 items-center justify-center gap-1.5 rounded-lg border border-border py-1.5 text-[12px] font-medium text-foreground/70 transition-colors hover:border-primary hover:text-accent-foreground"
          >
            <Layers size={12} /> View records
          </button>

          <button
            onClick={handleExport}
            disabled={exportMutation.isPending}
            title="Export JSONL"
            className="flex size-[30px] items-center justify-center rounded-lg border border-border text-muted-foreground transition-colors hover:border-primary hover:text-accent-foreground disabled:opacity-50"
          >
            <Download
              size={13}
              className={exportMutation.isPending ? "animate-spin" : ""}
            />
          </button>

          <Can permission="datasets:write">
            <button
              onClick={handleDelete}
              disabled={deleteMutation.isPending}
              title="Delete dataset"
              className="flex size-[30px] items-center justify-center rounded-lg border border-border text-muted-foreground transition-colors hover:border-destructive/50 hover:bg-destructive/10 hover:text-destructive disabled:opacity-50"
            >
              <Trash2 size={13} />
            </button>
          </Can>
        </div>
      </PanelCard>
    </motion.div>
  );
}

// ── Main Page Component ────────────────────────────────────────────────────────

function Datasets() {
  const [search, setSearch] = useState("");
  const [showCreateModal, setShowCreateModal] = useState(false);
  const [recordsTarget, setRecordsTarget] = useState<ApiDataset | null>(null);

  const activeSearch = search.trim() || undefined;
  const { data, isLoading, isError, refetch, isFetching } = useDatasetsList(
    activeSearch ? { q: activeSearch } : undefined
  );

  const datasets: ApiDataset[] = data?.datasets ?? [];

  return (
    <div className="mx-auto w-full max-w-[1440px] px-6 py-6">
      <PageHeader
        title="Datasets"
        description="Curated sets of test cases for evaluation."
        right={
          <div className="flex items-center gap-2">
            <button
              onClick={() => refetch()}
              disabled={isFetching}
              className="flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-xs text-muted-foreground transition-colors hover:border-border hover:text-foreground disabled:opacity-50"
            >
              <RefreshCw size={12} className={isFetching ? "animate-spin" : ""} />
              Refresh
            </button>
            <Can permission="datasets:write">
              <button
                onClick={() => setShowCreateModal(true)}
                className="flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium text-foreground transition-opacity hover:opacity-90"
                style={{ background: popVar.violet }}
              >
                <Plus size={13} />
                New dataset
              </button>
            </Can>
          </div>
        }
      />

      {/* Search & Filter Bar */}
      <div className="mb-4 mt-2 flex items-center gap-3">
        <div className="relative flex-1 max-w-sm">
          <Search
            size={14}
            className="absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground"
          />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search datasets by name or description…"
            className="w-full rounded-full border border-border bg-card py-1.5 pl-9 pr-4 text-xs outline-none focus:border-primary transition-colors"
          />
        </div>
      </div>

      {/* Loading state */}
      {isLoading && (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {Array.from({ length: 6 }).map((_, i) => (
            <SkeletonCard key={i} />
          ))}
        </div>
      )}

      {/* Error state */}
      {isError && (
        <div className="flex flex-col items-center justify-center gap-3 rounded-lg border border-destructive/30 bg-destructive/5 py-16 text-center">
          <AlertCircle size={32} className="text-destructive" strokeWidth={1.5} />
          <div>
            <p className="font-medium text-destructive">Failed to load datasets</p>
            <p className="mt-1 text-sm text-muted-foreground">
              Check that the backend is running and MISTRAL_API_KEY is configured.
            </p>
          </div>
          <button
            onClick={() => refetch()}
            className="mt-2 flex items-center gap-1.5 rounded-lg border border-destructive/30 px-3 py-1.5 text-sm text-destructive hover:bg-destructive/10 transition-colors"
          >
            <RefreshCw size={13} /> Retry
          </button>
        </div>
      )}

      {/* Empty state */}
      {!isLoading && !isError && datasets.length === 0 && (
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          className="flex flex-col items-center justify-center gap-4 rounded-lg border border-border bg-card py-20 text-center"
        >
          <div
            className="flex size-14 items-center justify-center rounded-xl"
            style={{
              background: `color-mix(in oklab, ${popVar.violet} 10%, transparent)`,
            }}
          >
            <Database size={24} style={{ color: popVar.violet }} strokeWidth={1.5} />
          </div>
          <div>
            <p className="font-semibold">
              {activeSearch ? "No matching datasets" : "No datasets found"}
            </p>
            <p className="mt-1 text-sm text-muted-foreground">
              {activeSearch
                ? `No datasets matched "${activeSearch}". Try clearing your query.`
                : "Create your first dataset to start curating evaluation benchmark sets."}
            </p>
          </div>
          {!activeSearch && (
            <Can permission="datasets:write">
              <button
                onClick={() => setShowCreateModal(true)}
                className="flex items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-medium text-foreground"
                style={{ background: popVar.violet }}
              >
                <Plus size={14} /> New dataset
              </button>
            </Can>
          )}
        </motion.div>
      )}

      {/* Grid */}
      {!isLoading && !isError && datasets.length > 0 && (
        <AnimatePresence mode="popLayout">
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            {datasets.map((d) => (
              <DatasetCard
                key={d.id}
                dataset={d}
                onViewRecords={setRecordsTarget}
              />
            ))}
          </div>
        </AnimatePresence>
      )}

      {/* Summary */}
      {!isLoading && !isError && data && (
        <p className="mt-4 text-xs text-muted-foreground">
          Showing <span className="font-semibold text-foreground">{datasets.length}</span> dataset
          {datasets.length !== 1 ? "s" : ""}
          {data.count != null && data.count > datasets.length && ` of ${data.count} total`}
        </p>
      )}

      {/* Modals & Drawers */}
      <AnimatePresence>
        {showCreateModal && (
          <CreateDatasetModal onClose={() => setShowCreateModal(false)} />
        )}
      </AnimatePresence>

      <AnimatePresence>
        {recordsTarget && (
          <>
            <motion.div
              key="records-backdrop"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              className="fixed inset-0 z-30 bg-background/50 backdrop-blur-sm"
              onClick={() => setRecordsTarget(null)}
            />
            <RecordsDrawer
              dataset={recordsTarget}
              onClose={() => setRecordsTarget(null)}
            />
          </>
        )}
      </AnimatePresence>
    </div>
  );
}