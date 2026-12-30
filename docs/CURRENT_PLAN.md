# Current plan

Date: 2026-12-30. Language: ASD-STE100 Simplified Technical English.

This file shows the work that is open and its sequence. Do one step at a time. When a step is complete, change its status and add the date.

| Step | Work | Result for the developer | Status |
|---|---|---|---|
| 0 | [Load the workflow traces](#step-0-load-the-workflow-traces) | Workflow runs do not disappear from the app | Not started |
| 1 | [Agents card](#step-1-agents-card) | See how many agents a workflow has, and which one fails | Not started |
| 2 | [Watcher and alerts](#step-2-watcher-and-alerts) | Get an email when a workflow or an agent fails too often | Not started |
| 3 | [Scheduled checks](#step-3-scheduled-checks) | Find the verdicts ready, without a manual scan | Not started |
| 4 | [Real tool replay, steps 4 to 7](#open-work-from-earlier-plans) | See proof that an agent fix works | Waits for trace data |

```mermaid
flowchart LR
    T["Mistral traces"] --> W["Watcher<br/>Reads new workflow runs<br/>at a fixed interval"]
    W --> H["Agent health"]
    W --> A["Alert rules"]
    W --> Q["Scheduled checks<br/>Judges read the failed runs"]
    Q --> V[("Saved verdicts")]
    H --> C["Agents card"]
    V --> C
    A --> E["Email or webhook"]
    V --> F(["Developer: open the verdict,<br/>then start Auto-Fix"])
    E --> F
```

---

## Step 0: load the workflow traces

**Problem.** The app loads the newest 500 traces (`MAX_TRACES`). We measured this on 2026-12-30:

| Item | Result |
|---|---|
| Time that the 500 traces cover | 21 minutes |
| Workflow runs in the 500 traces | 12 |
| Workflow runs in the last 3 days, when Mistral filters them for us | 216, read in 1.8 seconds |

The other traces are mostly API calls of other programs in the same workspace. Thus, a workflow run can disappear from the app after some minutes. The dashboard, the workflow health and the error rate are then incorrect.

**Work**
- Read workflow runs with the server filter `workflow_name != ''`, not from the shared list of 500 traces. The change is in [project_service.py](../backend/app/services/telemetry/project_service.py).
- Examine the trace list and the overview for the same problem.
- Keep the cache time short for these reads. The setting `OVERVIEW_CACHE_TTL_S` is `6000` seconds (100 minutes) in our `.env`.

**Complete when** the workflow page shows all runs of the last 3 days, and a test shows that API-call traces do not push them out.

---

## Step 1: Agents card

**Where.** On the workflow page, next to "Avg latency". The numbers in these examples are not real.

```
┌ Traces ─────┐ ┌ Success ────┐ ┌ Error rate ─┐ ┌ Avg latency ┐ ┌ Agents ─────────┐ ┌ Tokens ─────┐
│ 27          │ │ 11%         │ │ 89%         │ │ 14.2s       │ │ 4        [view] │ │ 182k        │
│ ▇▇▇▇▇▇▇▇▇▇  │ │ 3 success   │ │ 24 failed   │ │ p95 31s     │ │ ● 2 failing     │ │             │
│             │ │             │ │             │ │             │ │ ● 2 healthy     │ │             │
└─────────────┘ └─────────────┘ └─────────────┘ └─────────────┘ └─────────────────┘ └─────────────┘
```

A click on the card opens a panel at the side. The worst agent is at the top:

```
Agents in support_desk · last 20 runs
──────────────────────────────────────────────────────────────────
● ReturnsAgent       Failing      4 of 5 runs failed
    Last error: create_return_label failed
    Tool errors 6 of 10 · avg 8.1s      [Open failed trace] [Fix]
● BillingAgent       Recovering   1 of 4 runs failed
    Tool errors 6 of 8 · avg 5.4s       [Open failed trace] [Fix]
● FrontDeskAgent     Healthy      0 of 12 runs failed
● OrderStatusAgent   Healthy      0 of 3 runs failed
```

Later, add a small "Agents" column to the workflow list (`4 · 2 failing`), and the same panel to a trace.

**Health rules.** Use the four words that a workflow already uses:

| Status | Meaning |
|---|---|
| Healthy | No failed runs |
| Recovering | Some runs failed, but the last run was good |
| Degraded | The last run failed. Not more than half of the runs failed |
| Failing | The last run failed. More than half of the runs failed |

- A run of an agent failed if the agent span has an error. Count one failure for each run, also when the agent tried again.
- Show tool errors as a number only. An agent can correct a tool error and complete its work.
- An agent can give a wrong answer without an error. Only a judge finds this. After Step 3, a bad verdict that names the agent also counts as a failed run.

**How to count the agents** (from real traces)
- Group by agent **name** in one workflow. The ID is not stable: one agent had three IDs in 15 runs, because it was created again.
- Join two names if they have the same ID. 30 of 49 agent IDs had two names, for example `ReturnsAgent` and `nw-returns-agent`.
- The card shows agents that **ran**. An agent that never ran is not in the traces.

**Do not use these old parts**
- `AgentHealthPanel.tsx` is on no page. Its "proceed with fix" button only shows "fix applied" and does nothing.
- `_build_agent_graph` in [workflows.py](../backend/app/integrations/mistral/workflows.py) shows each different span name as an agent. Its count is too high.

**Speed.** To read 15 runs (2,791 spans) took 4.5 seconds. Load the card after the page, and keep the result for each completed trace.

**Complete when** `support_desk` shows its 4 agents, and each status agrees with the traces.

---

## Step 2: Watcher and alerts

**Watcher.** One small background task in the backend. At each interval it reads the new workflow runs and saves its position. After a restart, it continues from that position. Steps 2 and 3 use the same watcher.

**Life of an alert**

```mermaid
flowchart LR
    N["Normal"] -->|"Too many failures"| O["Alert open<br/>Send one email"]
    O -->|"Continues to fail"| O
    O -->|"Last 3 runs are good"| R["Resolved<br/>Send one email"]
    R --> N
```

One problem gives one email, not one email for each failed run. If more than one alert opens in the same check, send them in one email.

**First rules** (each value is a setting)

| Rule | Start value |
|---|---|
| A workflow fails too often | 3 of its last 10 runs failed |
| An agent fails too often | 3 of its last 10 runs failed |
| An open alert sends a reminder | After 24 hours |
| Interval of the watcher | 5 minutes |

Alerts are **off** for a workflow until a person turns them on. Today most of our test workflows fail on purpose, and the workspace also contains workflows of other programs.

**How to send**

| Method | Decision | Reason |
|---|---|---|
| Email with SMTP | First | Python has it. It operates with Gmail, Outlook and a company mail server. No new service is necessary |
| Webhook | Second | One URL sends the alert to Slack or Teams |
| Email service such as Resend or SendGrid | Not now | Most of them also accept SMTP, so we can change the settings later |

Notes:
- Gmail needs an app password. Use it for tests only, because it has a daily limit.
- Put the mail password in `backend/.env`. Do not show it in the app.
- An email contains the workflow, the agent, the number of failures, the error type and a link. It does **not** contain prompts, answers or customer data.
- Mistral webhooks start work when another program sends an event. We found no Mistral function that sends an alert for failed traces.

**Example email**

```
Subject: [Alert] support_desk: ReturnsAgent is failing

4 of the last 5 runs of ReturnsAgent failed.
Last error: tool error in create_return_label
Open the workflow: <link>
```

**Screen.** A new page "Alerts": open alerts, past alerts, and the rules for each workflow. It has a "Send test email" button. Only a role with the new permission `alerts:manage` can change the rules.

**Complete when** a test workflow that fails 3 times gives exactly one email, and a second email when it operates again.

---

## Step 3: Scheduled checks

**Idea.** The watcher finds failed runs. The judges examine them automatically, and the app saves the verdicts. The developer opens the app and the results are ready. Today a scan starts only by hand, and the app loses its result when the page closes.

**What occurs in one check**
1. Get the failed workflow runs since the last check.
2. Remove the runs that already have a verdict.
3. Put equal failures together (same workflow, agent and error). Send only the newest 2 of each group to the judges.
4. Run the selected judges. Save each verdict and its fix card.
5. Show the result on the page "Verdicts", with a "New" label until a person opens it.

**Settings on the screen**

| Setting | Start value |
|---|---|
| On or off | Off |
| Interval | 30 minutes |
| Workflows | The user selects them |
| Traces | Failed only. Option: also a small sample of good runs |
| Judges | All, or the user selects them |
| Maximum number of traces in one check | 10 |

**Rules**
- The check does **not** start Auto-Fix. One Auto-Fix run used 1.45 million tokens (most of them cached). The developer starts it from the verdict.
- Good runs can contain a wrong answer. The sample is the only automatic method to find them.
- A manual scan also saves its verdicts in the same list.
- If Mistral is busy, stop and continue at the next interval.

**Changes in the code**
- [trace_eval_service.py](../backend/app/services/evaluation/trace_eval_service.py) can scan the newest N traces or one trace. It must also accept a list of traces.
- A scan of one trace always starts with the status "ok", even if the trace failed. Correct this first.
- Save the verdicts in a small SQLite database, as the sign-in module does.

**Complete when** a failed run has a saved verdict after the next check, without a click, and the same run is not examined two times.

---

## Open work from earlier plans

| Work | Status |
|---|---|
| Real tool replay, steps 4 to 7: reproduce, test the fixes, "Proof" section, planted faults | **Waits.** The new traces now contain the tool calls. The agent spans still do not contain `gen_ai.system_instructions` and `gen_ai.tool.definitions` (0 of 98). See [AUTOFIX_EXPLAINED.md](AUTOFIX_EXPLAINED.md) |
| Screen to approve the tool list | Not started. It is a part of the "Proof" section |
| Compare model selection `off` and `on` with 10 defects | Not started. See [AUTOFIX_PRODUCTION_PLAN.md](AUTOFIX_PRODUCTION_PLAN.md), 3.6 |
| Automatic production check of a merged fix | Not started. The setting `AUTOFIX_PROD_WATCH_INTERVAL_S` exists, but no code uses it. The watcher of Step 2 can do this |
| Run Vibe and the tools in a container | Not started. Necessary before a customer uses the product |

---

## Decisions that are necessary

| Decision | Before step | Proposal |
|---|---|---|
| Which mailbox sends the alerts, and who receives them | 2 | A test mailbox first |
| Can the check also start Auto-Fix? | 3 | No. Only a person starts it |
