# Tasks

Use this file as the lightweight task board for this project unless the project explicitly uses GitHub Issues, Linear, Notion, or another tracker.

## Next

## In Progress

## Backlog

## Done

- [x] Define initial project goal and success criteria
- [x] Confirm tech stack and architecture constraints
- [x] Set up first runnable version
- [x] Schedule windows that start late in the evening keep running past midnight (they were skipped after 00:00); unit tests and CI for schedule evaluation
- [x] `doctor` warns when `global.timezone` cannot be used (misspelt name, or Windows without the tzdata package), since schedules then silently follow the computer's own time zone
- [x] The UI's own .html / .js / .css are served with fixed content types (Windows can map them to text/plain); `/api/run/<not a number>` answers 404 instead of a server error
- [x] CLI output is decoded as UTF-8 (Windows used the console code page, garbling Chinese in logs) and runs get an empty stdin
