# Auto-Fix production plan

Date: 2026-12-28. Status: **Parts 1 and 2 are complete. Part 3 is implemented (default `shadow`); the live comparison in 3.6 is pending.**
Language: ASD-STE100 Simplified Technical English.

This plan has three parts. Do them in this sequence.

| Part | Work | Result | Status |
|---|---|---|---|
| 1 | Sign-in with email and password | Only approved persons use the app. The history shows who did each step | Complete |
| 2 | Basic rate limiter and retry | A busy Mistral API gives a short wait or a clear message | Complete |
| 3 | Model selection with NeMo Switchyard | Simple defects use Nano. Complex defects use Flash | Implemented (default `shadow`; 3.6 comparison pending) |

Rules for all parts: each part is a separate module with its own settings and tests.

---

## 1. Architecture

Blue boxes are the work of this plan: the sign-in check is complete, the others are not. All other boxes operate today.

### 1.1 Parts of the system

```mermaid
flowchart TD
    USER(["Person"]) --> UI["Browser: Auto-Fix page<br/>Shows cards, progress and results"]
    UI -->|"Request with a session cookie"| AUTH["Sign-in check<br/>Who is the person?<br/>What can the person do?"]
    AUTH <-->|"Users, roles, sessions"| DB[("Sign-in database<br/>SQLite file")]

    subgraph API["Backend: FastAPI"]
        AUTH
        PROP["Propose<br/>Find the function.<br/>Tell the cause in words."]
        ENG["Verification engine<br/>Reproduce the defect.<br/>Repair and test the code."]
        SHIP["Commit and pull request"]
        PROD["Production check<br/>Did the crash occur again?"]
        SW["Switchyard<br/>Simple or complex?"]
        VIBE["Vibe program<br/>Writes the test and the patch"]
        LIMIT["Rate limiter<br/>Limits the calls at the same time.<br/>Waits and tries again."]
    end

    AUTH --> PROP
    AUTH --> ENG
    AUTH -->|"Approver only"| SHIP
    AUTH --> PROD
    ENG -->|"Select the model"| SW
    ENG --> VIBE
    PROP --> LIMIT
    SW -->|"Ask the judge"| LIMIT
    PROD --> LIMIT
    LIMIT --> MIS["Mistral gateway<br/>Traces, agents, judges"]
    VIBE -->|"Nano or Flash"| VAPI["Mistral API for Vibe"]
    SHIP --> GH["GitHub"]

    classDef new fill:#dbeafe,stroke:#1d4ed8,stroke-width:2px,color:#0b1f4b
    class AUTH,LIMIT,SW,VIBE,DB new
```

The engine also reads traces through the rate limiter. Each step writes its result to the fix history.

### 1.2 Detailed flow of one fix

```mermaid
flowchart TD
    A(["Engineer: Propose a fix"]) --> B["Find the file and the function.<br/>The agent tells the cause in words."]
    B --> C(["Engineer: Reproduce and fix"])
    C --> D["Prepare<br/>Copy the repository. Get the trace data.<br/>Hide personal data."]
    D --> E{"Switchyard:<br/>is the defect<br/>simple or complex?"}
    E -->|"simple"| F1["Start with Nano,<br/>low reasoning"]
    E -->|"complex, or no answer"| F2["Start with Flash,<br/>high reasoning"]
    F1 --> G["Vibe: test author<br/>Write a test that fails as production failed."]
    F2 --> G
    G --> H{"Does the test fail<br/>for the correct reason?"}
    H -->|"No"| H2["Use the next model level"]
    H2 --> G
    H -->|"Yes, or no tries remain"| I["Lock the tests.<br/>Run the current test suite."]
    I --> J["Vibe: fixer<br/>Change only the permitted functions."]
    J --> K{"Do all checks pass?"}
    K -->|"No"| K2["Use the next model level"]
    K2 --> J
    K -->|"No tries remain"| L["Not fixed.<br/>There is nothing to commit."]
    K -->|"Yes"| M["Store the patch, the tests,<br/>the class and the model"]
    M --> N(["Approver: approve the fix"])
    N --> O["Commit the fix and its test to dev.<br/>Open a pull request from dev to main."]
    O --> P["Merge. Wait for the installation."]
    P --> Q{"Did the crash<br/>occur again?"}
    Q -->|"Yes"| R1["Regressed"]
    Q -->|"No"| R2["Verified in production"]
    Q -->|"Not clear"| R3["Cannot confirm.<br/>A person must examine it."]

    classDef new fill:#dbeafe,stroke:#1d4ed8,stroke-width:2px,color:#0b1f4b
    class E,F1,F2,H2,K2 new
```

If no test shows the defect, the best result is "needs review". The approver must then read the patch before the commit.

The diagram shows Route B, which repairs Python code. Route A repairs the instructions of a cloud agent. Route A does not use Vibe, so Part 3 does not change it. Parts 1 and 2 apply to the two routes.

---

## 2. Part 1: sign-in

### Method
A person signs in with an email address and a password. The sign-in module is a part of our backend. It is not a separate server. The design comes from the auth service of the Knowledge-Synthesis project (MIT licence).

```mermaid
sequenceDiagram
    actor P as Person
    participant B as Browser
    participant S as Backend
    participant D as Sign-in database

    P->>B: Open the app
    B->>S: Who is the person?
    S-->>B: 401. Show the sign-in page
    P->>B: Enter the email address and the password
    B->>S: Sign in
    S->>S: Too many incorrect tries? Then refuse
    S->>D: Compare the password with the stored hash
    S->>D: Store the hash of a new session token
    S-->>B: Set the session cookie
    B->>S: Propose a fix (with the cookie)
    S->>D: Find the session, the user and the role
    S->>S: Does the role have the permission?
    S-->>B: Show the result, or 403
```

The cookie contains only a random number. The browser code cannot read it. The database keeps only a hash of the number, so a copy of the database does not let a person sign in. There is no secret key to protect.

### Roles and permissions

A user has one role. A role is a list of permissions. The administrator can change the permissions of a role and can create new roles.

| Permission | Viewer | Engineer | Approver | Admin |
|---|---|---|---|---|
| Read traces, workflows, results and history | Yes | Yes | Yes | Yes |
| Run judges and trace scans | | Yes | Yes | Yes |
| Rate and comment on results | | Yes | Yes | Yes |
| Propose, verify and dismiss fixes | | Yes | Yes | Yes |
| Create, change and delete datasets | | Yes | Yes | Yes |
| Commit fixes and open pull requests | | | Yes | Yes |
| Create and delete judges, and save provider keys | | | | Yes |
| Delete Auto-Fix history records | | | | Yes |
| Manage users and roles | | | | Yes |

- Only an administrator creates accounts. There is no registration page.
- The main administrator account always has full access. No person can deactivate it or change its role.
- If a user forgets the password, the administrator sets a new one. The app does not send email.
- A user is deactivated and not deleted, because the history refers to the user.

### Modules

| Module | Function |
|---|---|
| [backend/app/auth/](../backend/app/auth/) | Users, roles, sessions, passwords and the sign-in limit |
| [permissions.py](../backend/app/auth/permissions.py) | The list of permissions and the first roles |
| [policy.py](../backend/app/auth/policy.py) | One table: which permission each route needs |
| [auth-context.tsx](../frontend-3/src/context/auth-context.tsx) | The signed-in user in the browser. `Can` hides the buttons that the role cannot use |
| [users.tsx](../frontend-3/src/routes/users.tsx) | The page "Users and roles" |

A route that changes data and is not in `policy.py` is open to the administrator only. A test fails when a route is not in the table.

### First start
1. Set `ADMIN_EMAIL` and `ADMIN_PASSWORD` in `backend/.env`.
2. Start the backend. It creates the administrator account.
3. If you forget the administrator password, run `uv run python -m app.auth.cli` in `backend`.

### Limits of Part 1
- **A verified fix stays in the browser of the engineer.** An approver cannot open it. The approver must verify the fix again, and can then commit it.
- Commits use the one shared GitHub token. The Auto-Fix history shows the person who approved the commit.
- Vibe runs on the server and not in a container.
- The count of incorrect sign-ins is in memory. A restart sets it to zero. This is sufficient for one server.
- SQLite is sufficient for one server. For more than one server, set `AUTH_DATABASE_URL` to a PostgreSQL database.

---

## 3. Part 2: basic rate limiter and retry

### What occurs today

| Item | Result |
|---|---|
| Traces and judges | Each call tries again for a maximum of 30 seconds. The calls do not share the information |
| Propose step | An API error is shown as the root cause of the defect |
| Server | 38 routes are `async def`, but none of them uses `await`. Slow work in one of them stops all users |
| Vibe on a rate limit | Vibe waits and tries again, and uses the 500-second limit of the session. The engine then counts a bad try |

We ran the real Vibe 3.2.7 program against a local test server to examine the last item.

### Work

**2.1 Server.** Change 37 of the `async def` routes to `def`. Keep `/api/health` as it is. A wait then does not stop the other users. Do this first.

**2.2 Limiter.** Add one small module, `app/integrations/mistral/rate_limiter.py`. It needs no other server.
- Permit a maximum number of Mistral calls at the same time: traces, judges and agents.
- When Mistral replies 429, wait and try again a small number of times. Use the `Retry-After` time. If there is none, increase the wait after each failure.
- If Mistral is still busy, stop. The API replies 429 with the message "Mistral is busy. Try again later."

**2.3 Propose.** Do not change an API error into a root cause. Show the error.

**2.4 Browser.** Show the message and a "Try again" button. The browser already does not repeat a refused request (Part 1).

**2.5 Vibe.** When a Vibe session ends because of a rate limit, show "Mistral is busy" and do not count the try. Read this from the `vibe.log` file of the run.

### Settings

| Setting | Start value | Function |
|---|---|---|
| `MISTRAL_MAX_CONCURRENCY` | `5` | Calls at the same time |
| `MISTRAL_MAX_RETRIES` | `3` | Automatic tries after a 429 |
| `MISTRAL_MAX_WAIT_S` | `30` | Maximum total wait for one call |

### Part 2 is complete when
- A test sends 429 to the calls. The calls wait, try again, and obey the limit of 5.
- A test shows the message and the "Try again" button.
- A test shows that a rate limit does not use a repair try.
- A slow page does not stop `/api/health`.

### Not in this part
The live progress reader looks for `session_*` folders, but Vibe 3.2.7 uses a `unified` folder. Correct this in Part 3, because Part 3 changes the same file.

---

## 4. Part 3: model selection with NeMo Switchyard

### What we use from ModelRouter
`ModelRouter/component` runs Switchyard in the Python process. A small judge model reads the task. Switchyard then gives a list of models in sequence. We use the same method, with two groups and not seven.

We do not install the full `component` package. It needs Python 3.14 and has optimization tools that Auto-Fix does not use. We add `nemo-switchyard` and a small adapter from `router.py`.

### Which model does the work

Switchyard selects the class one time for each run. After that, a table selects the model for each try. The test author and the fixer each start at try 1.

| Try | Simple defect | Complex defect |
|---|---|---|
| 1 | Nano, low | Flash, high |
| 2 | Nano, high | Flash, max |
| 3 | Flash, high | Flash, max |

- A failed check moves the work to the next level. A rate limit does not.
- If the judge does not give a clear answer, ask the next judge: Large 4, then Medium, then Small. The order is in `routes.toml`. If no judge answers in 60 seconds, use **complex**. A weak model on a difficult defect wastes more time than a strong model on an easy defect.
- If the fix must change more than one function, use **complex**. Do not ask the judge.

| Class | Meaning |
|---|---|
| Simple | One function, a clear exception, and a change of a few lines. Example: a missing key |
| Complex | More than one function, incorrect logic without an exception, `async` or shared data, slow or costly calls, or a cause that is not clear |

### Facts that we examined

| Question | Result |
|---|---|
| Can Vibe use these models? | Yes. `--model mistral-5-nano --thinking low` and `--model mistral-5-flash --thinking max` sent the correct model and level |
| Which levels are available? | `low`, `high` and `max`, for the two models |
| Which model operates today? | `mistral-large-4` for all defects. The level comes from the personal Vibe file on the computer |
| Can we install Switchyard? | Yes. Version 0.4.0 adds one package to our backend |
| Can the judge find the class? | 8 of 8 correct, 0.4 to 0.7 seconds each. **These were easy examples that we wrote. This does not prove accuracy on real defects** |

The judge is `mistral-5-0-nano` with `reasoning_effort = "low"` on the sandbox endpoint (`MISTRAL_SANDBOX_API_KEY` and `MISTRAL_SANDBOX_BASE_URL`). Each Vibe try keeps its own folder at `<run_dir>/vibe_home/<role>_<attempt>` on disk (pruned with old runs by `runs.prune()`).

### Work

**3.1** Add `app/services/autofix/model_routing/` with `routes.toml`, `router.py` (the adapter) and `ladder.py` (the table).
**3.2** In `engine.py`, select the class after the trace data is ready. Send only these facts: defect type, exception, cause, proposed fix, number of functions, and function code.
**3.3** In `vibe_runner.py`, send `--model` and `--thinking` for each try. Give each run its own `VIBE_HOME` folder, so that the run does not use the personal settings on the computer. Read the live progress from the `unified` folder.
**3.4** Record the class, the reason, the model, the level, the time and the tokens for each try. Show them on the card and in the history.
**3.5** Add the setting `AUTOFIX_ROUTING`:

| Value | Function |
|---|---|
| `off` | Use `VIBE_MODEL`, as today |
| `shadow` | Select and record the class, but use `VIBE_MODEL` |
| `on` | Use the table |

**3.6** Compare `off` and `on` with a minimum of 10 known defects. Include the two classes. Measure the fixes that pass, the time and the tokens.

### Part 3 is complete when
- Tests show the correct model and level for each class and each try.
- If one judge fails, the next judge answers. If all judges fail, the class is "complex", and the run continues.
- The comparison shows that `on` repairs no fewer defects than `off`. Until then, the default is `shadow`.

---

## 5. Risks

| Risk | Control |
|---|---|
| Nano writes a bad test or patch | The checks are the same for all models. A bad patch cannot pass because of the model |
| Nano fails, and the run becomes slower | The next try uses a higher level. The comparison in 3.6 measures the time |
| Text in a trace tries to control the judge | The judge can answer only "simple" or "complex" |
| `max` reasoning needs more than 500 seconds | Measure this in 3.6 before you change the limit |
| The Nano and Flash models are previews | The model names are in one file. `AUTOFIX_ROUTING=off` returns to the old model |
