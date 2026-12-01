# Mockup sources

Exported from the Claude design canvas where the UI was designed and approved
(2026-11-25). The canvas link is private to the author.

* `desktop.dc.html` — desktop main screen. Interactive: clicking an agent card
  expands it; the card data lives in the script's `renderVals()`.
* `phone.dc.html` — phone summary, 390×844.

The files use the canvas component format (`{{holes}}`, `<sc-for>`,
`<sc-if>`, a `DCLogic` class) and load a `support.js` runtime that is not in
this repo, so they do not open as plain pages. Read them for layout, copy,
colors and spacing; `docs/design.md` is the spec in words.

Copy is Russian; data is sample data. Personal planning panels (calendar,
TODO, training) were removed in the second iteration and are phase 2.
