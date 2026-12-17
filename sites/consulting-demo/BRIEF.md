# Page brief and content plan: Acme AI Partners

`Acme AI Partners` is a placeholder name. No founder or company names appear on the page.
Written by Claude Sonnet 5.5 (coding worker). Not yet independently reviewed.

## Decisions

| # | Decision | Reason |
|---|---|---|
| D1 | **Buyer:** the engineering lead (Head or Director of Engineering) at a small hardware company | Owns the problem and can sponsor a pilot; a narrow buyer gives concrete copy. Hardware fits engineering-led consulting. This is an assumption, not market research. |
| D2 | **Problem:** engineers rebuild the same test-data reports and status dashboards by hand | Frequent, easy to recognise, and small enough to show in a demo. |
| D3 | **Value proposition:** "Turn one manual engineering report into a working dashboard your team owns." | Names one outcome and ownership; promises no unproven savings. |
| D4 | **Goal:** credibility, then one conversion action, **Request a demo** | A single action avoids competing choices. |
| D5 | Every call to action uses the label "Request a demo" and jumps to the contact section | One consistent path. |
| D6 | The contact form is a front-end demo: it sends and stores nothing, and says so | Sending or collecting data needs the founder's approval. |
| D7 | Demos run in the browser on synthetic data, labeled "Sample data" | No backend, no client data, no model cost. |
| D8 | Case studies are labeled "Illustrative example" and state no results | They are not real engagements. |
| D9 | No testimonials, client logos, metrics, prices or delivery times | None are backed by evidence. |
| D10 | One page, in the section order below | The buyer reads problem, proof, offer, then acts. |

## Tone

Plain, direct, engineer to engineer. Short sentences. Say what is done and what is not. No hype words.

## Visual direction

| Choice | Reason |
|---|---|
| React, TypeScript and shadcn/ui | Project front-end default. |
| Neutral greys with one deep teal accent, used mainly for the action button | The action stands out; the page stays calm. |
| Sans-serif for text, monospace for data labels | Readable, with an engineering feel. |
| Line diagrams and the live demos instead of stock photos or robot imagery | Shows the work rather than decorating it. |
| Light and dark mode, phone layout first | Project front-end default. |
| Visible keyboard focus, readable contrast, reduced-motion support | Everyone can use the page. |

## Content plan

### Hero
- **Headline:** Turn one manual engineering report into a working dashboard your team owns.
- **Subline:** For hardware engineering leads whose engineers still assemble test results by hand.
- **Button:** Request a demo
- **Reason:** says who it is for, what they get and what to do next without scrolling.

### Interactive demos
Sample data only.
1. **Test-run dashboard:** filter synthetic test runs by board and result.
2. **Report draft:** pick a week and see a summary built from a fixed template.
- **Reason:** the buyer can try the outcome. The template demo must not be presented as live AI.

### Services
- **Workflow review:** pick the one report worth automating first.
- **Dashboard build:** a working internal tool, with tests and a delivery report.
- **Handover:** documentation and a walkthrough so your team can change it.
- **Reason:** three steps of one offer, not a catalogue.

### Illustrative case studies
Each card carries the label "Illustrative example" and has: situation, approach, deliverable.
1. **Illustrative example: board bring-up.** Results spread across spreadsheets; one import step; a pass/fail view per board.
2. **Illustrative example: weekly status.** A report assembled by hand; a generated draft; an engineer checks it before it is shared.
- **Reason:** shows how the work would go without claiming past clients or results.

### Process
1. Scope one workflow and agree what "done" means.
2. Build in small slices you can open and try.
3. Test and review, including a check of AI-generated code.
4. Hand over code, tests and a delivery report.
- **Reason:** lowers the perceived risk of a pilot.

### FAQ
- **What do you need from us?** One workflow, a sample of its data and someone who knows it.
- **Where does our data go?** We agree this in writing before any data is shared.
- **Who owns the code?** You do; the engagement terms state it.
- **Will AI make mistakes?** It can. Outputs are tested and reviewed, and your engineer approves what is used.
- **Are these real clients?** No. The case studies are illustrative examples.
- **Reason:** answers the objections an engineering lead raises first.

### Demo contact
- **Heading:** Request a demo
- **Fields:** name, work email, the report you would automate
- **Notice:** "This is a demonstration form. Nothing is sent or stored."
- **Reason:** the fields are the minimum for a useful first conversation.

## Before any public launch (founder decisions)
- Real company name, and confirmation of the buyer (D1).
- A real contact channel and a privacy notice to replace D6.
- Confirmation that the FAQ statements on data and code ownership match actual terms.
