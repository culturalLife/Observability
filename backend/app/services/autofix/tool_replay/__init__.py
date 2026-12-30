"""
Real tool replay: lets a changed agent use the target repo's real tool code in the sandbox, so
the effect of the change is seen instead of guessed.

  discovery   finds the code behind each of the agent's tools (reads files, runs nothing)
  service     the tool list of an agent: draft, approval by a person, and the check
  session     starts the tool runner in the sandbox copy and calls tools in it
  recorded    the tool calls a production trace recorded
  fidelity    replays those calls on the real tools and compares the answers

_tool_runner.py is copied into the sandbox; the backend never imports it.
"""
