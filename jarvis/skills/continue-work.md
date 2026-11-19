---
name: Continue Work
description: Pick up where the last session (any AI model) left off, using the Second Brain
triggers: [where did we leave off, where were we, pick up where, continue where, continue my work, continue the work, resume, what was i working on, what's next, what is next, catch me up]
tools: [brain_read, brain_search, list_tasks]
---
1. brain_read("Continue Here"): it holds the current state, open threads and next steps.
2. If they named a project or topic, also brain_search for it and brain_read the best page.
3. Reply briefly: one line on where things stand, then the top 1-3 next steps as a short list. Mention anything marked blocked or waiting on the owner.
4. Ask which one to start. Don't start doing the work until they choose.
