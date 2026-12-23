# Design system

A working tool for long sessions: **calm, simple, Databricks-like**. Dark menu at the left, white pages, one red accent.

![Home](../images/ui-home.png)

## Where things are

- Colours and fonts: `apps/web/src/styles/tokens.css`, for the light and the dark theme. **No other file names a colour.**
- Styles: one file per area in `apps/web/src/styles/`. `small-screens.css` comes last.
- Shared parts (badge, dialog, grid, tabs, messages): `apps/web/src/components/`. Icons: `Icon.tsx`, never emoji.

## Rules

The editors work like the ones in Databricks, so people feel at home: run at the left of a cell, language and delete at the right, the same keys. Our own: the engine badge, named results, and no cluster to choose.

- **Say it in words.** "Daily at 02:00", not `0 2 * * *`. "5 min ago", with the exact time on hover.
- **Show only what is special.** A task box names its queue or retries only when they are not the default.
- **The engine is always visible**: DuckDB or Polars, on cells, tasks and runs.
- **Rare actions go in the "⋯" menu**; **everything that deletes asks first**.
- **No work gets lost**: notebooks save by themselves, and nothing replaces a text that somebody is writing.
- **Fields next to each other line up**: labels on one line, boxes of the same height on one line.
- **Status is text and colour**, never colour alone. Text contrast is at least 4.5:1 in both themes.
- **Empty lists say what to do next.**
- **Numbers line up on the right** in result grids.
- **Phone**: below 800 px the menu folds away and nothing makes the page scroll sideways; a browser test checks this.
- **Everything works with the keyboard**: what can be clicked is a button or a link.
- **A page that nobody looks at asks for nothing**: ask again and again only with `usePoll` (`components/ui.tsx`), and keep such lists small.
- **First load stays small**: pages with the code editor are loaded when they are opened (`lazyPage.ts`); a browser test checks this.

After a change to the look, run `make screenshots` and commit `docs/images`.
