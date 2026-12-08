# Build brief - web

**Request:** Next.js web app for DuplexAI, a self-hosted real-time voice and agent orchestration platform: logged-in app shell with sidebar, analyst dashboard with a voice dock, agent conversation with right rail, reports library, listener mode and a developer console
**Platform:** web  |  **Company:** DuplexAI
**Reference design:** Siegepal - AI Cybersecurity Agents SaaS Platform (`ui-ux-designer-for-ai-cybersecurity-saas-platform-design`)
**Reference folder:** `UI UX Designer for AI cybersecurity SaaS platform design`
**Look at these before writing code:** `UI UX Designer for AI cybersecurity SaaS platform design/image_original1.jpg`, `UI UX Designer for AI cybersecurity SaaS platform design/image_original10.jpg`, `UI UX Designer for AI cybersecurity SaaS platform design/image_original11.jpg`, `UI UX Designer for AI cybersecurity SaaS platform design/image_original2.jpg`, `UI UX Designer for AI cybersecurity SaaS platform design/image_original3.jpg`, `UI UX Designer for AI cybersecurity SaaS platform design/image_original4.jpg`

## Direction
- Style: **dark-tech** (also minimal, cyberpunk)
- Mode: **dark**
- Industry: security, ai, saas
- Layout: sidebar, bento-grid, split, centered, full-bleed, split-screen

## Tokens - template -> yours

_template tokens are authored in meta.json_

| Role | Template | Yours |
|---|---|---|
| ground | `#0B0A0C` | `#0B0A0C` |
| surface | `#141316` | `#141316` |
| ink | `#FFFFFF` | `#FFFFFF` |
| muted | `#8A8A8F` | `#8A8A8F` |
| accent | `#FF2045` | `#FF7A1A` **<-** |
| accent2 | `#F54562` | `#38D6C4` **<-** |
| display font | Gilroy | Urbanist **<-** |
| body font | Helvetica | Inter **<-** |

## Tokens
- Roles: ground=#0B0A0C  surface=#141316  ink=#FFFFFF  muted=#8A8A8F  accent=#FF7A1A  accent2=#38D6C4
- Fonts: Urbanist, Inter
- Radius: 10px  |  Shadow: none
- Section padding: 112px desktop / 72px mobile
- Display type: clamp(2.5rem, 5vw, 4rem), leading 1.1
- Body type: 16px

## Sections, in order
1. sidebar
2. topbar
3. page-header
4. kpi-row
5. activity-table
6. action-row
7. conversation
8. agent-rail
9. report-grid
10. modal

## Motion
- **static** via none - motion limited to hover and focus states

## Non-negotiables
- No purple-to-blue gradient on a white card unless the reference design actually uses one.
- No emoji as icons. Use a real icon set or draw inline SVG.
- Body text is never below 15px, and never pure #000 on pure #FFF.
- Every section must differ from its neighbour in background, rhythm or column count - eleven identical centred slabs is the single clearest tell of a generated page.
- Buttons need real hover, focus-visible and active states, not just a colour change.
- Respect prefers-reduced-motion: hold transforms, keep opacity fades.
- Images need explicit width/height or aspect-ratio so nothing shifts on load.
- Ship real copy, not lorem ipsum, and not three-word headlines that say nothing.
- On dark, raise surfaces with a lighter background plus a 1px translucent border - a drop shadow is invisible on black and does nothing.

## Image prompts

**hero** (16:9)
> Wide cinematic hero image for a security, ai website. DuplexAI. dark-tech, minimal art direction, palette #0B0A0C, #141316, #FF2045, #FFFFFF, no text, no watermark, no UI chrome. Strong single focal point positioned off-centre with generous negative space on the left third for a headline overlay. Shallow depth of field, controlled contrast so white type stays readable over it.

**feature-texture** (1:1)
> Abstract close-up texture evoking security, ai. dark-tech, minimal art direction, palette #0B0A0C, #141316, #FF2045, #FFFFFF, no text, no watermark, no UI chrome. Macro detail, soft directional light, extremely shallow depth of field, reads as a background at low opacity rather than as a subject.

**section-support** (4:3)
> Editorial supporting photograph for a security, ai website section. DuplexAI. dark-tech, minimal art direction, palette #0B0A0C, #141316, #FF2045, #FFFFFF, no text, no watermark, no UI chrome. Documentary framing, natural light, one human gesture or one object in use, nothing staged or stock-like.

**og-card** (16:9)
> Open Graph share card background for a security, ai brand. dark-tech, minimal art direction, palette #0B0A0C, #141316, #FF2045, #FFFFFF, no text, no watermark, no UI chrome. Simple, high contrast, centre kept visually quiet so a logo and title can be composited on top.

## Reference description

My role. UI UX design, product design, design system

Project description.

Siegepal is an AI cybersecurity SaaS platform: autonomous AI agents that run reconnaissance, vulnerability scanning, cloud posture checks, MITRE ATT&CK mapping and report generation for security teams. The capture set is a dark-tech product UI (near-black ground, crimson accent, thin white-8% strokes, 12-16px radius cards, Gilroy display + Helvetica body) covering a marketing hero plus the full logged-in app shell.

Screens in the mosaics:
- Marketing hero: top nav (Home, Agents, Pricing, Contact, Docs, "Start Free"), huge two-line display headline "Autonomous AI Agents for Cybersecurity", stat pills (13 AI Agents, 30+ Integrations), a floating terminal card streaming agent log lines ([Agent: Reconnaissance] Scanning target... Found 47 subdomains... Detected 12 critical vulnerabilities), primary pill CTA with crimson gradient edge and a video button; mobile hero with ring-stat cluster (1B+ vulnerabilities found, 10M+ scans, 99.9% uptime, 500+ security teams).
- App shell: left sidebar with logo, collapse chevron, nav items Dashboard, Agents, Chat, Cloud Inventory, MITRE ATT&CK, Tools, Reports, Settings (active item = crimson gradient fade pill); top-right bell + avatar buttons.
- Dashboard: "Welcome back, Mihai" + subtitle, 4-up KPI row (Active Agents 8 +3%, Vulnerabilities 42 +12%, Scans 23 +5%, Compliance Score 93% +3%) each a card with big number, label and green delta; "Recent Activities" table (Time, Agent, Action, Status with coloured status text) with "View all" link; action row: primary gradient pill "Start New Scan" left, white pills "View All Reports" and "Configure Agents" right.
- Cloud Inventory: title + subtitle, 4-up KPI row (Total Resources, Active Resources, Recently Deleted, Security Events), "Resource Inventory" with segmented control (List view / Graph view / Security events) and CSP dropdown, bar chart "Resources by Type", donut "CSP Distribution" with legend, full-width line chart "Resource Trends".
- Settings & Configuration with a centered 3-step modal "Connect AWS Account" (stepper, Step 2 Enter Credentials: two-column form fields, region select, toggle "Scan all regions", crimson security note box, Back (white) / Next (gradient) buttons).
- AI Agent Chat: title + subtitle, chat panel with user bubbles right-aligned and agent bubbles left with avatar, composer "Ask AI Agents to perform security tasks" with send button; right rail: "Active Agents" two cards with status dot, "Command Execution Log" timestamped list, "Live Discoveries" cards (Misconfiguration / Vulnerability / Policy Issue with High/Medium/Low severity chips).
- MITRE ATT&CK Framework: search field, Load Template (white) / Export (gradient) buttons, view tabs (Matrix, List, Flow, Heat Map), legend (Rare/Moderate/Common/Critical/Selected), tactic columns (Initial Access, Execution, Persistence) with technique tiles coloured by frequency.
- Reports: title, "Ask AI to generate reports" search, 4 KPI tiles (Total Reports, Scheduled, Generated This Week, Pending Review) with New Report / Schedule / Export buttons, "Report Templates" filter tabs (All, Security, Compliance, Custom) and a 3x2 grid of template cards (icon, name, category chip, description, sections/agents/time/coverage meta, progress bar, Generate button + preview/settings icon buttons), "Recent Reports" list rows (icon, title, generated-by meta, status + format chips, row actions), "Scheduled Reports" toggles, "AI Report Assistant" panel with suggestion chips and "Generate with AI" button.
- Auth: split "Create Account" screen (left hero image + trial benefits checklist + trust badges, right glass form with Google/GitHub buttons, email form, gradient CTA).
- Style guide pages: colors (strokes: white 8%, crimson gradient #FF2045, #F54562), fonts (Gilroy Bold 72/52, Medium 40/28/16; Helvetica Regular 16/14/12), 81 icons, sidebar states.

Skills and deliverables

UX & UI
Dashboard design
Design system
Dark mode SaaS
Security product UI