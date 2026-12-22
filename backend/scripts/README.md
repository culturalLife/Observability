# backend/scripts

Judge provisioning scripts. They hold the definitions (name, instructions, output
schema, model) of the workspace LLM judges and push them to Mistral.

**These call the live Mistral API with the key in `backend/.env` and create, update
or delete judges in the workspace.** Read a script before running it.

Run from `backend/`:

```
uv run python scripts/<script>.py
```

| Script | What it does |
|---|---|
| `create_all_workspace_judges.py` | Syncs the 8 workspace judges: updates the ones that exist, creates the rest, then lists what is live. |
| `create_the_judges.py` | Creates judges through `judge_service.create_new_judge`. |
| `update_all_judges.py` | Updates the Goal Attainment and Tool-Call judge instructions for batch trace evaluation. |
| `update_regression_judges.py` | Moves the two regression judges to a 1–5 scale. |

Tests live in `backend/tests/` and run offline; nothing in this folder is a test.
