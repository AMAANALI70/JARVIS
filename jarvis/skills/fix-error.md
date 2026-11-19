---
name: Fix Error
description: Diagnose an error message or something not working, and fix it safely
triggers: [error, exception, traceback, not working, isn't working, doesn't work, crashed, crashing, broken, fix this, failed, failing, bug]
tools: [look_at_screen, brain_search, web_search, read_file, run_command, project_overview, list_directory]
---
1. Get the exact error text: from the message, or look_at_screen if it's on screen ("this error"), or read_file for a log they name.
2. brain_search the key part of the error. The owner's Lessons pages may already hold the fix.
3. If it's still unclear, web_search the exact error message (in quotes) plus the app or language name.
4. Explain the cause in one or two plain sentences, then the fix as numbered steps.
5. Only run the fix yourself if they asked you to. Commands and file changes go through the normal approval prompt. Check the result after each step.
6. If the fix worked and was non-obvious, offer to save it as a lesson: brain_write(path="wiki/lessons/<Short title>", kind="lesson").
