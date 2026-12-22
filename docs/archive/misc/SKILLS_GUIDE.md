# Antigravity Skills & Taste-Skill Reference Guide

This document catalogs the agent skills installed in your global Antigravity configuration, explains their filesystem locations, and details how to invoke and leverage them for **Mistral Observability Workflow Reliability** (`observability-auto-fix`).

---

## 1. Global Architecture & File Locations

All skills are stored globally in your machine's configuration directory to ensure they remain accessible across all workspaces while keeping the project repository clean.

| Component | Global Filesystem Path | Purpose |
| :--- | :--- | :--- |
| **Global Skills Directory** | `C:\Users\Himanshu\.gemini\config\skills\` | Direct progressive disclosure skills recognized natively by Antigravity across all sessions. |
| **Legacy / CLI Skills Directory** | `C:\Users\Himanshu\.gemini\antigravity\skills\` | Mirrored skills directory for backward compatibility with older tooling and CLI commands. |
| **Taste-Skill Plugin** | `C:\Users\Himanshu\.gemini\config\plugins\taste-skill\` | Complete plugin package including docs, research notes, assets, and utility scripts (`skill.sh`). |
| **Antigravity Skills Catalog** | `C:\Users\Himanshu\.gemini\config\antigravity-skills\` | Isolated repository containing 307 specialized skills, `catalog.json`, `CATALOG.md`, and `skills_cli.py`. |

> **Why is `antigravity-skills` isolated?**  
> `antigravity-skills` contains 307 skills. Dumping them into the root `skills/` directory would overwhelm the model's system prompt and lead to naming collisions. It is contained in its own directory so individual skills can be queried or activated on demand.

---

## 2. Taste-Skill Guide (Frontend Design & UX)

**Repository**: [leonxlnx/taste-skill](https://github.com/leonxlnx/taste-skill)  
**Target**: `observability-auto-fix/frontend` (TanStack Start, React 19, Tailwind CSS v4, Lucide, Recharts, Motion)

### Installed Taste Skills

| Skill Name | Registered ID | Primary Purpose & Best For |
| :--- | :--- | :--- |
| **`design-taste-frontend`** | `taste-skill` | **Core Anti-Slop Engine**: Infers design direction, enforces strict typographical rules, bans generic AI gradients and cookie-cutter card grids. |
| **`minimalist-ui`** | `minimalist-skill` | **Observability Dashboards**: High-contrast warm monochrome, subtle borders, flat bento-grid layouts, muted status badges. |
| **`redesign-existing-projects`** | `redesign-skill` | **Component Refactoring**: Performs structured UI audits and upgrades existing pages without breaking TanStack router or state bindings. |
| **`high-end-visual-design`** | `soft-skill` | **Motion & Polish**: Luxury-tier micro-interactions, smooth bezier curves (Motion/Framer), and haptic UI depth. |
| **`full-output-enforcement`** | `output-skill` | **Code Completeness**: Enforces unabridged code generation, blocking truncation and `// ... existing code` placeholders. |
| **`stitch-design-taste`** | `stitch-skill` | **Semantic Design Systems**: Generates declarative design tokens and system specifications. |
| **`image-to-code`** | `image-to-code-skill` | Generates visual section design references before implementing frontend code. |
| **`imagegen-frontend-web`** | `imagegen-frontend-web` | Directs AI image generators to create clean, section-by-section mockups. |
| **`imagegen-frontend-mobile`**| `imagegen-frontend-mobile` | Mobile-first screen concepts and layout references. |
| **`industrial-brutalist-ui`** | `brutalist-skill` | Technical, high-density terminal layouts and raw Swiss typography. |
| **`brandkit`** | `brandkit` | Visual identity boards, typography hierarchies, and curated color palettes. |
| **`gpt-tasteskill`** | `gpt-tasteskill` | Advanced GSAP motion engineering, gapless grids, and kinetic typography. |
| **`design-taste-frontend-v1`** | `taste-skill-v1` | Legacy fallback version of the original taste-skill engine. |

---

### How to Use Taste Skills in `observability-auto-fix/frontend`

Because these skills are registered globally under `~/.gemini/config/skills/`, Antigravity activates them automatically based on contextual triggers. You can also explicitly trigger them in your prompts:

#### Scenario A: Designing or Refactoring Complex Observability Views
When working on the Clusters page, Log Stream, or Anomaly views, request the **`minimalist-ui`** or **`design-taste-frontend`** persona:
```markdown
"Using the minimalist-ui skill, redesign the cluster detail view in the frontend. Ensure dense metrics, flat bento panels, and subtle status borders instead of heavy shadows."
```

#### Scenario B: Auditing and Upgrading Existing Pages
When auditing a page that looks dated or AI-generated:
```markdown
"Run redesign-existing-projects on frontend/src/routes/clusters.tsx to audit the visual hierarchy and improve the information density without breaking the TanStack route loader."
```

#### Scenario C: Preventing Truncation on Large Frontend Components
When modifying complex data tables or multi-tab views:
```markdown
"Using full-output-enforcement, generate the complete ClustersTable component with all sort, filter, and modal interaction handlers."
```

---

## 3. Usable Skills from `antigravity-skills` Catalog

**Repository**: [rmyndharis/antigravity-skills](https://github.com/rmyndharis/antigravity-skills)  
**Location**: `C:\Users\Himanshu\.gemini\config\antigravity-skills\`

The catalog contains **307 skills**. Below are the recommended skills tailored specifically to the architecture of **`observability-auto-fix`**:

### 3.1. Observability, Telemetry & Incident Remediation

| Skill ID | Name | Relevance to Our Project |
| :--- | :--- | :--- |
| `observability-engineer` | Observability Engineer | Core architecture for metric collectors, trace propagation, structured logging pipelines, and telemetry schema standardization. |
| `incident-response-smart-fix` | Incident Response Smart Fix | Pipeline for ingesting stack traces, finding the root cause, and synthesizing git diffs (the exact core flow of our auto-fix engine). |
| `distributed-tracing` | Distributed Tracing | End-to-end tracing with OpenTelemetry, Jaeger, and Tempo across asynchronous tasks and microservices. |
| `incident-responder` | Incident Responder | SRE incident triage, alert correlation, anomaly mitigation, and incident lifecycle management. |
| `slo-implementation` | SLO Implementation | Defining SLIs/SLOs, tracking error budget burn rates, and alerting on SLO degradation (useful for cluster health scores). |
| `incident-runbook-templates` | Runbook Templates | Generating standardized remediation runbooks for recurrent cluster errors. |

### 3.2. Backend & Core Infrastructure (`FastAPI`, `Python`, `uv`)

| Skill ID | Name | Relevance to Our Project |
| :--- | :--- | :--- |
| `fastapi-pro` | FastAPI Pro | Asynchronous endpoints, Pydantic v2 serialization, dependency injection, and SSE/WebSocket streaming. |
| `uv-package-manager` | uv Package Manager | High-performance Python package management, lockfile caching, and script execution (matching our active `uv run` setup). |
| `async-python-patterns` | Async Python Patterns | Safe `asyncio` concurrency, connection pooling, and background worker queues for high-throughput log ingestion. |
| `api-design-principles` | API Design Principles | Clean RESTful route conventions, semantic HTTP status codes, structured error payloads, and pagination. |
| `python-testing-patterns` | Python Testing Patterns | Pytest fixtures, mock telemetry streams, and async route unit/integration tests. |

### 3.3. AI, Mistral LLM & Vector Analysis

| Skill ID | Name | Relevance to Our Project |
| :--- | :--- | :--- |
| `vector-database-engineer` | Vector Database Engineer | Vector indexing, distance metrics, and storage optimization for log embeddings and cluster similarity. |
| `rag-implementation` | RAG Implementation | Multi-query retrieval, context window minimization, and reranking for log context passed to Mistral. |
| `prompt-engineering-patterns` | Prompt Engineering Patterns | Deterministic JSON extraction, few-shot formatting, and code repair prompting strategies for Mistral models. |
| `context-manager` | Context Manager | Managing token budget limits when aggregating massive log streams into LLM prompts. |

### 3.4. Frontend, TanStack & Data Visualization

| Skill ID | Name | Relevance to Our Project |
| :--- | :--- | :--- |
| `tailwind-design-system` | Tailwind Design System | Modern Tailwind v4 configuration, theme variables, and reusable utility classes. |
| `typescript-pro` | TypeScript Pro | Strict typing across client/server boundaries, zod validation, and TanStack Router type inference. |
| `kpi-dashboard-design` | KPI Dashboard Design | High-density telemetry layouts, latency histograms, error rate charts, and status indicators. |
| `react-modernization` | React Modernization | Modern React 19 patterns: server actions, optimistic state, Suspense boundaries, and transitions. |

---

## 4. How to Manage and Install Skills from the Catalog

### Method 1: Using the Built-in Python CLI
The catalog includes a standalone CLI tool in its folder:

```powershell
# List available skills in the catalog
python C:\Users\Himanshu\.gemini\config\antigravity-skills\skills_cli.py list

# Search for skills by topic or keyword (e.g., tracing, fastapi, slo)
python C:\Users\Himanshu\.gemini\config\antigravity-skills\skills_cli.py search tracing

# Install any skill into the active global skills directory
python C:\Users\Himanshu\.gemini\config\antigravity-skills\skills_cli.py install observability-engineer

# Verify locally installed skills
python C:\Users\Himanshu\.gemini\config\antigravity-skills\skills_cli.py installed
```

### Method 2: Manual Directory Copy
Any skill directory from `C:\Users\Himanshu\.gemini\config\antigravity-skills\skills\<skill-id>` can be copied directly into your active global skills:

```powershell
Copy-Item -Path "C:\Users\Himanshu\.gemini\config\antigravity-skills\skills\observability-engineer" -Destination "C:\Users\Himanshu\.gemini\config\skills\" -Recurse -Force
```

---

## 5. Quick Reference Prompting Cheatsheet

| Task in `observability-auto-fix` | Recommended Prompt Trigger |
| :--- | :--- |
| **New cluster telemetry chart** | *"Using kpi-dashboard-design and minimalist-ui, build a Recharts latency percentiles component."* |
| **Upgrading existing UI** | *"Apply redesign-skill to the clusters overview page to increase information density and contrast."* |
| **Refining log clustering API** | *"Using async-python-patterns and fastapi-pro, optimize the cluster batch aggregation endpoint."* |
| **Auto-fix diff generator** | *"Following incident-response-smart-fix, structure the Mistral prompt to generate verified unified git diffs."* |
| **Generating complete components** | *"Use full-output-enforcement to implement the complete cluster detail route."* |
