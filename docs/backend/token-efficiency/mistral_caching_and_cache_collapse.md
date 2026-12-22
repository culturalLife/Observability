# Mistral Prompt Caching: How It Works & Cache Collapse Detection

> **Audience**: Developers building or debugging Mistral-powered agentic workflows.
> **Date**: 2026-09-09

---

## 1. How Mistral Caching Works (the KV Cache)

When a Mistral model processes your prompt, it runs a **prefill** stage: every token in the prompt gets attended to, and the resulting attention states (called the **Key-Value / KV Cache**) are computed. Without caching, these states are thrown away immediately after the model generates its response.

**Prompt caching keeps them alive in server memory.** On the next request, if the *exact same prefix* is sent again, the model recognises it, skips the prefill for those tokens, and begins generating directly from the cached KV state. The result is:

- **Lower latency**: Generation starts sooner because the model doesn't re-process what it already knows.
- **Fewer compute tokens billed**: Cached tokens are charged at ~10% of the normal input rate.

The unit of caching is the **prefix** — a consecutive sequence of tokens starting from the very beginning of the prompt that matches exactly with a prior request. Even a single character difference (whitespace, punctuation, reordered keys) will bust the cache for everything after that point.

---

## 2. Caching Across the Three Main Workflow Patterns

### A. Same System Prompt + Different User Input (Multi-Turn Chat)

This is the canonical use case and the one where caching provides the most reliable benefit.

```
Turn 1: [SYSTEM PROMPT (2,000 tokens)] + [User: "What is X?"]
         ↑ computed fresh, KV state stored in server memory
         
Turn 2: [SYSTEM PROMPT (2,000 tokens)] + [User: "Now explain Y."]
         ↑ prefix match! System prompt tokens served from KV cache
         ↑ only the new user message is computed fresh
```

**The critical rule**: the system prompt must be **byte-identical** across turns. Any mutation — even injecting `f"Session: {session_id}\n"` at the top — moves the prefix boundary and the cache is invalidated for everything that follows.

**Best practice layout**:
```
[1] SYSTEM PROMPT (static, longest possible prefix)
[2] TOOL DEFINITIONS (static, included once)
[3] Conversation history (grows each turn, appended at the end)
[4] Latest user message (always last)
```

---

### B. Tool Calls

Tool calls introduce a wrinkle: after the model decides to call a tool, the tool's **return value** gets injected into the conversation history before the next model call. This means the message sequence grows each time.

```
Turn 1: [SYSTEM] + [User: "Search for X"]
         → model calls search_tool()
         
Turn 2: [SYSTEM] + [User: "Search for X"] + [TOOL_RESULT: "...big payload..."] + [User: "Summarise it"]
         ↑ SYSTEM prefix: CACHE HIT (static, matched exactly)
         ↑ Everything after SYSTEM: computed fresh (new tokens added)
```

**The cache only covers the static prefix up to the first point of change.** This is why you want your system prompt and tool *definitions* (not results) to remain identical between calls. Tool definitions are included in the prefix and are cached once; adding, removing, or reordering tools mid-session busts the cached prefix.

**What gets cached**: system instructions + static tool schemas.  
**What doesn't**: tool results, assistant replies, and conversation history (these are always new tokens appended at the end).

---

### C. Agent Handoffs

In a multi-agent workflow, the orchestrator agent delegates to subagents (for example via `agents.Subagent(...)` in `mistralai-agents` or handoff references in legacy agent configs). Each agent maintains its own system prompt and conversation context.

```
Orchestrator Agent:
  [SYSTEM: orchestrator prompt] + [conversation history up to handoff]
  → emits: type='agent.handoff', agent_id=subagent_id
  
Subagent (receives handoff context):
  [SYSTEM: subagent prompt] + [handoff payload / delegated task]
```

**Key insight**: each agent in the handoff chain has its own independent cache namespace. The orchestrator's cache only benefits the orchestrator's repeated calls; the subagent gets its own warm cache as its conversation matures. 

This means:
- **Short-lived subagents** (called once and discarded) never benefit from caching because there's no repeat prefix.
- **Persistent subagents** (called in a loop, same system prompt) can accumulate warm caches across delegated tasks.
- **Handoff payload contents** (what gets passed to the subagent) are always fresh tokens — they are never cached because they change every handoff.

---

## 3. What Telemetry Mistral Exposes

Mistral's OpenTelemetry schema surfaces cache activity at both the span and trace level:

| Field | Level | Meaning |
|:---|:---|:---|
| `cache_read_input_tokens` | Trace | Total tokens served from KV cache in this trace |
| `cache_creation_input_tokens` | Trace | Tokens written to KV cache for the first time |
| `usage_cache_read_input_tokens` | Span | Cache read tokens for this specific LLM call |
| `usage_cache_creation_input_tokens` | Span | Cache write tokens for this specific LLM call |
| `gen_ai.usage.cache_read_input_tokens` | Span attr | Same, under semantic convention namespace |

When **no caching is active** (e.g., the model hasn't seen this prefix before, or the prompt has no stable prefix), these fields return `0`. Our backend correctly returns `null` (not `0%`) for the hit rate in this case — so the dashboard shows **"No cache present"** rather than a misleading 0% hit rate.

A **healthy** cache hit rate in a multi-turn workflow typically sits between **40–80%**. The ratio is:

```
cache_hit_rate = cache_read_tokens / (uncached_input_tokens + cache_read_tokens)
```

---

## 4. Cache Collapse: What It Is and Why It Matters

Cache collapse is the failure mode where a workflow **starts with a warm cache but loses it mid-execution** — silently. The model continues operating but is now re-processing the full prompt on every turn instead of reading from cache. There's no error, no warning, and no visible output change. The only signal is in the token accounting: `cache_read_tokens` drops from a high value back to zero.

### The Most Common Causes

1. **Dynamic values prepended to the system prompt**
   ```python
   # This busts the cache on every single call:
   {"role": "system", "content": f"[{datetime.now()}] {STATIC_PROMPT}"}
   ```
   The timestamp changes every call → different prefix → full KV cache miss every time.

2. **Session IDs or request IDs injected at the top**
   ```python
   {"role": "system", "content": f"session={session_id}\n\n{STATIC_PROMPT}"}
   ```
   Same issue — changes every session → no cache persistence.

3. **Tool definition reordering**
   Adding tools dynamically, or loading tool schemas from a dict (which Python may return in different insertion order) will silently change the prefix token sequence.

4. **Mid-workflow configuration changes**
   Switching temperature, top_p, or other hyperparameters on later turns doesn't directly affect the prefix but may be a symptom of a poorly structured pipeline that's mutating the prompt as well.

---

## 5. How Our Detector (D8) Catches It

[`detect_cache_collapse`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/token_agent_service.py#L1269) in `token_agent_service.py` works as follows:

```
For each execution (grouped by workflow.execution_id or trace_id):

  Step 1: Sort all LLM spans chronologically (by start_time).

  Step 2: Scan for the first "warm turn":
          → a span where cache_read_tokens ≥ 800
          → this confirms caching was active and healthy at some point.

  Step 3: Scan all subsequent turns after the warm turn:
          → flag any span where cache_read < 100 AND input_tokens ≥ 800
          → this means: the prompt is large, but caching stopped working.

  Step 4: Waste = number_of_collapsed_turns × warm_cache_tokens
          → this is the token budget that should have been cache hits.

  Step 5: File a HIGH severity finding with:
          - exact turn indices where collapse occurred
          - affected span IDs
          - remediation hint pointing at the root cause
```

**Why thresholds of 800 and 100?**
- `≥ 800` for the warm turn: anything below 800 is likely a short utility call, not a meaningful system prompt being cached.
- `< 100` for the collapsed turn: small values (0–99) indicate no meaningful cache reading happened; values slightly above 0 can appear from partial prefix matches that are too small to be useful.

---

## 6. Why Detecting This Is Necessary

Without this detector, cache collapse is **completely invisible**:
- The model continues to respond correctly.
- No error codes are returned.
- The only observable effect is that executions become slower and token-heavier over time.

In a production multi-turn agent running 100+ sessions per hour, a cache collapse that adds 2,000 uncached tokens per turn across 10 turns per session means **2,000,000 extra tokens processed per hour** at full input rates — vs what they would have cost at cached rates.

The detector surfaces this as a concrete, actionable finding with a direct remediation: **move dynamic values to the end of the message array, not the beginning.**

---

## 7. Quick Reference: Caching Do's and Don'ts

| Do | Don't |
|:---|:---|
| Put system prompt first, static, never mutated | Inject timestamps/session IDs into the system message |
| Put tool definitions in the system prompt (static) | Dynamically add/remove/reorder tools mid-session |
| Append conversation history at the end | Insert history entries between system and user messages |
| Use a stable `prompt_cache_key` (e.g. `conversation_id`) | Generate a new cache key on every request |
| Keep subagent system prompts identical across handoff invocations | Mutate the subagent prompt based on handoff payload content |
