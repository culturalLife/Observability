export type ModelName =
  | "mistral-large-latest"
  | "mistral-medium-latest"
  | "mistral-small-latest"
  | "codestral-latest"
  | "ministral-8b-latest";

export interface ChatCompletionEvent {
  event_id: string;
  trace_id?: string;
  model: string;
  correlation_id: string;
  duration_ms?: number;
  service_name?: string;
  environment?: string;
  nb_messages?: number;
  nb_input_tokens?: number;
  nb_output_tokens?: number;
  created_at: string;
  enabled_tools?: string[];
  tools_used?: string[];
  latency_ms?: number;
  status: "success" | "warning" | "error" | "completed" | "failed" | string;
  extra_fields?: Record<string, string | number | boolean>;
  request_messages?: TranscriptMessage[];
  response_messages?: TranscriptMessage[];
  usage?: { prompt_tokens?: number; completion_tokens?: number; total_tokens?: number };
}


export interface TranscriptMessage {
  role: "system" | "user" | "assistant" | "tool";
  content: string;
  tool_name?: string | undefined;
}

export interface ChatCompletionEventDetail extends ChatCompletionEvent {
  request_messages: TranscriptMessage[];
  response_messages: TranscriptMessage[];
  chat_transcription_events: { audio_url: string; duration_s: number; text: string }[];
}

export interface Judge {
  judge_id: string;
  name: string;
  description: string;
  instructions: string;
  model_name: ModelName;
  output: "classification" | "regression";
  options?: string[];
  range?: { min: number; max: number };
  tools: string[];
  pass_rate: number;
  history: number[];
}

export interface Dataset {
  dataset_id: string;
  name: string;
  description: string;
  nb_records: number;
  created_at: string;
  campaigns: string[];
}

export interface DatasetRecord {
  record_id: string;
  input: string;
  expected: string;
  tags: string[];
  tokens: number;
}

export interface LogLine {
  log_id: string;
  ts: string;
  severity: "info" | "warn" | "error" | "debug";
  service: string;
  message: string;
  payload: Record<string, unknown>;
}

export interface Span {
  span_id: string;
  parent_span_id: string | null;
  trace_id: string;
  name: string;
  kind: "agent" | "activity" | "llm" | "tool" | "state" | "internal";
  start_ms: number;
  duration_ms: number;
  status: "ok" | "error";
  agent_name?: string | undefined;
  tokens?: number | undefined;
  event_id?: string | undefined;
  attributes: Record<string, string | number>;
}

export interface Trace {
  trace_id: string;
  root: string;
  duration_ms: number;
  nb_spans: number;
  status: "ok" | "error";
  started_at: string;
  spans: Span[];
}

export type ExecutionStatus =
  | "RUNNING"
  | "COMPLETED"
  | "FAILED"
  | "CANCELED"
  | "TERMINATED"
  | "TIMED_OUT"
  | "RETRYING_AFTER_ERROR"
  | "CONTINUED_AS_NEW";

export interface WorkflowExecution {
  execution_id: string;
  workflow_name: string;
  status: ExecutionStatus;
  started_at: string;
  duration_ms: number;
  nb_activities: number;
  nb_errors: number;
  runs: { run_id: string; attempt: number; status: ExecutionStatus; reset_from?: string }[];
  trace_id: string;
}

export interface WorkflowEvent {
  event_id: string;
  ts_ms: number;
  type:
    | "agent_started"
    | "handoff"
    | "activity_completed"
    | "retry"
    | "error"
    | "state_updated"
    | "internal";
  agent_name?: string;
  to_agent?: string;
  message: string;
  internal?: boolean;
  state_patch?: Record<string, unknown>;
}

export interface AgentNode {
  id: string;
  label: string;
  model: ModelName;
  color: "cyan" | "violet" | "lime" | "amber" | "pink" | "primary";
  x: number;
  y: number;
  tokens: number;
  elapsed_ms: number;
  status: "idle" | "running" | "waiting" | "done" | "error";
  span_id: string;
}

export interface AgentEdge {
  from: string;
  to: string;
  at_ms: number;
  kind: "handoff" | "read" | "write";
}

export interface Worker {
  worker_id: string;
  host: string;
  status: "alive" | "stalled";
  task_queue: string;
  assignment: string;
  last_heartbeat_s: number;
  load: number;
}

export interface Schedule {
  schedule_id: string;
  workflow_name: string;
  cron: string;
  recurring: boolean;
  next_run_in_s: number;
  enabled: boolean;
}

export interface Deployment {
  deployment_id: string;
  workflow_name: string;
  version: string;
  status: "live" | "rolling" | "failed";
  rollout: number;
  deployed_at: string;
}

export type AgentGrade = "good" | "average" | "bad";

export interface AgentFixSuggestion {
  fix_id: string;
  title: string;
  rationale: string;
  patch: string;
  expected_gain: string;
}

export interface AgentHealth {
  agent_id: string;
  grade: AgentGrade;
  score: number;
  error_rate: number;
  p95_ms: number;
  retry_rate: number;
  issues: string[];
  suggestions: AgentFixSuggestion[];
}
