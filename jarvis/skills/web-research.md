---
name: Web Research
description: Research a question online with sources, and optionally save the findings
triggers: [research, find out, look into, compare, comparison, latest news, what's new in, pros and cons, which is better]
tools: [research, read_webpage, web_search, brain_write, notepad_write]
---
1. Call research(question) once. It reads several sources in the background and returns a digest.
2. Answer from the digest: lead with the direct answer, then 2-5 key points. For comparisons, a short table is fine.
3. Cite sources as inline markdown links [Site name](https://url). Never invent a source or a figure that isn't in the digest.
4. If the digest is thin, one targeted web_search plus at most one read_webpage, then answer with what you have and say what's uncertain.
5. If they asked to save or keep it: use brain_write(path="wiki/notes/<Topic>", content=findings with source links, summary=one line, kind="note") for the Second Brain, or notepad_write for Notepad. Saving after reading the web will ask the owner for approval; that's expected.
