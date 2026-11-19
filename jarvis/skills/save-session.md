---
name: Save Session
description: Record progress in the Second Brain so any model can continue later
triggers: [save progress, save my progress, wrap up, end of session, end the session, log this session, remember where we are, save where we are, handoff]
tools: [brain_read, brain_write, brain_search]
---
1. Work out from this conversation: what was done, decisions made (and why), what's still open, and the very next step.
2. brain_write(path="handoff/Continue Here", mode="append", summary="Latest state of work", kind="hub", content=…), with content starting "## Update <today's date>" and three short lists: Done, Open, Next. Link the pages it touches with [[Page Title]].
3. For each real decision, brain_write(path="wiki/decisions/<Decision title>", kind="decision", content="what was decided, why, alternatives considered", with links to [[JARVIS]] or the project).
4. Confirm in one sentence what was saved. Never write secrets, keys or passwords.
