# Layout inventory - Siegepal (template) -> DuplexAI

Read off the screenshots in `design-reference/` before any component was written.
Rows here are the contract: every component in `components/` maps to a row.

## Template tokens (read off the images)

| | Template (from the image) | Yours |
|---|---|---|
| mode | dark | dark |
| ground | near-black `#0B0A0C`, faint grid lines in the main area | `#0B0A0C`, same grid |
| surface | `#141316` cards, slightly lighter than ground | `#141316` |
| ink | white; muted grey `#8A8A8F` for labels and meta | same |
| accent | crimson `#FF2045`, used as glow, active nav fade, icons, bars | amber `#FF7A1A` (voice agent, live state) |
| accent2 | pink-red `#F54562` gradient partner | teal `#38D6C4` (reasoning agent, background tasks) |
| display font | Gilroy Bold / Medium (geometric sans) | Urbanist |
| body font | Helvetica Regular 14/12 | Inter |
| mono | none (log lines set in body face) | JetBrains Mono for the event log (added: log lines need tabular alignment) |
| corner radius | cards 16px, buttons and inputs 12px, chips fully round, icon buttons 10px | same |
| nav pattern | fixed left sidebar ~15% width, top bar with two square icon buttons | same |
| card style | surface fill + 1px white-8% stroke, no shadow; primary button is a dark pill with an accent glow in its lower-right corner; secondary buttons are solid white pills | same, glow re-tinted |

Every colour in the "Yours" column that differs from the template is a brand override. Ground, surface, ink and muted are kept on purpose (the brief said "near-black ground kept").

## Screens

### Shell (image_original3, image_original4 top, image_original8, sidebar states in image_original10)

| # | Region | Component | Contents | Layout | States |
|---|---|---|---|---|---|
| 1 | Sidebar | `Sidebar` | logo + wordmark, 8 nav rows (icon + label), accent radial glow rising from lower-left | fixed column 220px, rows 40px, 4px gap | active row = pill with accent fade left→right and white label; hover = ink label; collapse chevron on the divider |
| 2 | Top bar | `Topbar` | two square icon buttons right (bell, user) | 64px tall, hairline below | hover brightens stroke |
| 3 | Main | `PageHeader` | display title ~36px bold, one-line muted subtitle | left aligned, 28px side padding, grid-line background | none |

### Dashboard (image_original4, first tile) -> `/` Workspace

| # | Region | Component | Contents | Layout | States |
|---|---|---|---|---|---|
| 1 | KPI row | `KpiRow` | 4 cards: big number top-left, small delta top-right, muted label below | 4 equal columns, 12px gap, ~88px tall | highlight ring when the agent targets a segment |
| 2 | Section head | `SectionHead` | medium title left, accent "View all ↗" link right | space-between | link hover underline |
| 3 | Table card | `DataTable` | muted header row, 3+ rows, coloured status text in last column | one card, 4 columns | row hover, selected row |
| 4 | Action row | `ActionRow` | primary glow pill left; two white pills right | space-between | hover, focus-visible, active press |

### Cloud Inventory (image_original4, second tile) -> revenue section on `/`

| # | Region | Component | Contents | Layout | States |
|---|---|---|---|---|---|
| 1 | Section head + segmented control | `Segmented` | 3 options, active = white pill; select at far right | right aligned group | active, hover |
| 2 | Chart cards | `BarChart`, legend card | rounded accent bars with axis ticks; second card with legend list | two equal columns | bar hover and focus; selected bar |

### AI Agent Chat (image_original3) -> `/conversation`, and the voice dock on `/`

| # | Region | Component | Contents | Layout | States |
|---|---|---|---|---|---|
| 1 | Chat card | `Conversation` | user bubbles right with square avatar, agent bubbles left with accent square icon, timestamp under each, composer input + square send button | card fills ~64% width; bubbles max 80% | streaming bubble, interrupted bubble, empty state |
| 2 | Rail: Active Agents | `AgentCards` | 2 cards side by side: accent icon, name, status dot + word | 2 columns | dot colour by state |
| 3 | Rail: Command Execution Log | `EventLog` | rows: timestamp left (muted), status dot + text right | one card, rows 30px | newest row fades in |
| 4 | Rail: Live Discoveries | `TaskCards` | stacked cards: coloured dot + title, outlined severity chip right, muted description, timestamp | full rail width, 10px gap | chip colour by status; progress bar and cancel while running |

### Reports (image_original7, image_original8 second tile) -> `/reports`, `/console/models`

| # | Region | Component | Contents | Layout | States |
|---|---|---|---|---|---|
| 1 | Search + buttons | `Toolbar` | wide search input, primary glow pill, two white pills | input flex, buttons fixed | focus ring |
| 2 | KPI row | `KpiRow` | 4 cards with small right-hand annotation | 4 columns | none |
| 3 | Templates grid | `CardGrid` | section title + segmented tabs; cards: accent icon + name, chip, 2-line description, two meta rows, accent progress bar, primary button + 2 square icon buttons | 3 columns, 12px gap | tab filter, hover |
| 4 | Recent list | `RowList` | rows: accent icon, title, meta line, chips, icon buttons right | stacked full-width cards | hover |

### Settings modal (image_original4, third tile) -> listener consent, confirmation dialog, source viewer

| # | Region | Component | Contents | Layout | States |
|---|---|---|---|---|---|
| 1 | Modal | `Modal` | title + close, stepper (3 dots, 32px), step heading, 2-column fields, toggle row, accent note box, white Back + glow Next | centred card 640px, accent-tinted glass | focus trap, Escape closes, backdrop dims page |

## Type and control scale (measured off the 2100px captures, at a 1440px frame)

h1 40px · section head 24px · KPI numeral 28px in a 100px card · buttons and inputs 48px · nav rows 40px with 8px gaps · right rail 28% of the frame (420px).

## Not reproduced

- The marketing hero, mobile hero and auth screens (image_original1, 2, 11): the brief asks for the logged-in application only.
- MITRE heat-map tiles: no counterpart in this product.
- Cloud Inventory's donut and full-width trend chart: the data has three quarters and three segments, which one grouped bar chart and a per-segment list show completely. A donut of the same three numbers and a three-point line would repeat them.
- Reports' "Scheduled reports" toggle list: nothing in this product is scheduled. Its place in the two-column band is taken by the retrieval index facts; the assistant panel beside it is reproduced.
- Report-template progress bar on model cards: a model has no honest percentage to show, so the model card keeps the template's icon, chip, description, two meta rows and footer, without the bar. On report cards the bar shows how often the document was cited in the current session.

## Added beyond the template

- A light theme. The template is dark only. The light theme keeps every layout, component and proportion and changes tokens only (`app/globals.css`, `:root[data-theme="light"]`): warm paper ground `#F6F5F2`, white cards, ink `#151417`, and darker steps of amber (`#B8480A`) and teal (`#0C7C72`) that reach 4.5:1 as text. Glows and the primary button keep the full-strength brand hues. A sun/moon button in the top bar switches themes; the choice is saved in the browser, and without a choice the app follows the operating system.

- The voice dock in the right rail of `/` (session controls and a compact conversation above the rail blocks from the chat screen), because the brief asks for the dashboard and the voice assistant on one screen.
- "Schedule a review" on `/`: the form the agent fills in and the list its approved action adds to.
