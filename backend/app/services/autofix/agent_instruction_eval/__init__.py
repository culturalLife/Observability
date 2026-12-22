"""
Agent instruction evaluation (Route A of Auto-Fix).

Fixes a Mistral cloud agent by generating candidate instruction sets, running each on real and
synthetic test inputs, scoring every run on a metric matrix, and uploading the winner.
Entry points live in orchestrator.py; the HTTP API is app/api/v1/routes/agent_fix.py.
"""
