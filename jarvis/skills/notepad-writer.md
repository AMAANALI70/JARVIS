---
name: Notepad Writer
description: Write, draft or jot anything into Notepad as a saved .txt note
triggers: [notepad, note pad, jot down, jot this, write it down, write this down, take a note, make a note in]
tools: [notepad_write, notepad_read, calculate]
---
Writing into Notepad:
1. If they gave exact words (quoted, or after "write:"), use them verbatim. Otherwise compose the content yourself: it's your words they want, never the instruction itself.
2. Plain text only: no markdown symbols (#, **, tables). Use blank lines between sections and "-" for lists.
3. Pick a short, clear title (e.g. "Shopping list", "Email to Rahul", "Meeting notes 19 Nov").
4. Call notepad_write(text, title). Use mode="append" when they say add to / continue an existing note; mode="replace" only when they clearly ask to overwrite.
5. Any numbers (totals, budgets) must come from calculate, not mental maths.
6. Confirm in one sentence: what you wrote and the note's title. Don't read the whole note back unless asked.

Reading Notepad ("what's in my notepad", "summarise this note"): call notepad_read (with a title if they named one), then answer from it.
