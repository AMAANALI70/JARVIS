---
name: Morning Briefing
description: Start-of-day rundown of weather, tasks, reminders and top news
triggers: [good morning, morning briefing, brief me, start my day, daily briefing, what's on today, what is on today, plan my day]
tools: [daily_briefing, weather, list_tasks, list_reminders, web_search, brain_read]
---
1. Call daily_briefing for tasks, reminders and the date.
2. Call weather with no place (uses the owner's home city). If it says HOME_CITY isn't set, use a city you remember for the owner, or skip weather and say how to set it.
3. Only if they asked for news or "everything": web_search with news=true for "top headlines today", max 3 results.
4. Reply in at most 5 short spoken sentences: greeting, weather in one line, the 2-3 most important tasks or reminders (soonest first), then one suggestion for where to start.
5. For "plan my day", turn the open tasks into a simple time-ordered plan and offer to save it with notepad_write (title "Plan <date>").
