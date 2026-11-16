# Demo read-along — Northwind Labs HR Assistant

A timed script to read aloud while recording: 26 beats, planned length **9:12**, about a minute of buffer under the 10-minute limit for rate-limit waits. Each beat has a start time, what to do, the exact words to say, and what to point at. Lines marked *only if still waiting* fill a slow turn; skip them if the answer is already on screen. Beats marked *skip if behind* can go if you are more than 40 seconds late by the Evaluation scene.

The interactive version of this script (big text, running clock, on-time/behind indicator, Space to advance) is the Demo Teleprompter page. `docs/demo-script.md` explains the mechanics behind each scene and has likely grader questions.

## Before you record

1. Merge `claude/sweet-gauss-3tyec6` into `main` and wait for the CI deploy (about 3 minutes). It brings the live seconds counter onto the deployed app.
2. Ten minutes before: open https://hr-agentic-rag-60du.onrender.com/health and reload until it shows `"status": "ok"` and `"warm": true`.
3. Open tabs in this order: the app, the backend-flow diagram page, /health, GitHub Actions (latest green run), design-and-evaluation.md at section 8, ai-tooling.md.
4. Terminal open with the two commands below pasted, not yet run.
5. In the app: click New chat, make sure the employee-ID box is empty, and zoom out until the trace panel is fully visible.
6. Don't send anything to the deployed app in the two minutes before recording, so the token window is full. Rehearse on the local copy with LLM_MODEL=openai/gpt-oss-20b.
7. Silence notifications. Camera framed, photo ID within reach.

Terminal commands (paste before recording):

```bash
curl -s https://hr-agentic-rag-60du.onrender.com/health | python3 -m json.tool | head -25
```
```bash
curl -s https://hr-agentic-rag-60du.onrender.com/chat -H 'content-type: application/json' -d '{"message": "How many weeks of paid parental leave do primary caregivers get?"}' | python3 -m json.tool --no-ensure-ascii | head -40
```

## Script

| Start | Scene | Length |
|---|---|---|
| 0:00 | Intro | 42 s |
| 0:42 | Architecture | 49 s |
| 1:31 | Workflow 1 | 108 s |
| 3:19 | Workflow 2 | 94 s |
| 4:53 | Guardrails | 58 s |
| 5:51 | Action safety | 61 s |
| 6:52 | Reproduce | 30 s |
| 7:22 | Evaluation | 62 s |
| 8:24 | AI tooling | 34 s |
| 8:58 | Close | 14 s |
| 9:12 | End | |


### Intro

**0:00** · 20 s

- **Do:** Camera on, face visible. Hold your photo ID beside your face for three seconds.
- **Say:** “Hi, I'm [your name], and this is my ID. [hold it for three seconds] This is my final project for AI Engineering Techniques and Architectures: an agentic HR assistant for a fictional company called Northwind Labs.”

**0:20** · 22 s

- **Do:** Start sharing your screen with the app tab in front.
- **Say:** “All the data is synthetic: ten policy documents and eighteen made-up employees. The assistant does two things. It answers HR policy questions with citations, using retrieval over those documents. And it runs multi-step HR workflows through an agent that discovers and calls its tools over the Model Context Protocol.”


### Architecture

**0:42** · 37 s

- **Do:** Switch to the backend-flow diagram tab.
- **Say:** “Here's the shape of it. One free-tier Render web service runs two processes. On the left, the web process: FastAPI, the orchestrator that runs the agent loop, the guardrails, and an MCP client. It never loads a model. On the right, the MCP server, started as a subprocess and spoken to over standard input and output. It holds the policy index, the embedding model and the mock HR data, and exposes them as eight tools: two for retrieval, three data lookups, a compliance rule engine, and two mock actions.”
- **Point at:** Point at the left box, then the right box, then down the four tool groups.

**1:19** · 12 s

- **Do:** Switch to the /health tab.
- **Say:** “And this is the live service's health check: connected over stdio, all eight tools discovered at startup, and the search index is warm.”
- **Point at:** The list of eight tool names, "transport": "stdio", and "warm": true.


### Workflow 1

**1:31** · 8 s

- **Do:** Switch to the app tab. Click the button "Workflow 1 — remote work eligibility (EMP-1003, new hire)".
- **Say:** “First workflow. Priya, employee 1003, joined forty-nine days ago and wants to work fully remote.”

**1:39** · 18 s

- **Do:** Wait. The answer bubble counts seconds while it works.
- **Say:** “One message starts a chain: the model classifies the intent, the agent searches the policies, looks up her record through an MCP tool, runs a compliance check, and only then writes the answer.”
- **Point at:** The "working… N s" counter.
- *Only if still waiting:* “The counter is honest. This runs on Groq's free tier, and some calls wait for the per-minute token budget.”

**1:57** · 32 s

- **Do:** The answer is in. Point at each bold part as you name it.
- **Say:** “Every answer has the same three parts. Policy facts: the eligibility criteria, and each sentence carries a citation to the exact document and section. Your situation: forty-nine days of tenure against the ninety required, and no performance review yet. That comes from her record and the compliance check, not from the model's memory. And a recommendation: what to do next, labelled as advice, not as policy.”
- **Point at:** Policy facts, Your situation, Recommendation; a citation in square brackets.

**2:29** · 7 s

- **Do:** Point at the Sources block under the answer.
- **Say:** “Under the answer, the sources: each cited section with its snippet and retrieval score.”

**2:36** · 35 s

- **Do:** Scroll the trace panel into view. Move down it line by line as you talk.
- **Say:** “This is the operational trace: what the agent did, not what it thought. The intent, and the mode: tools. The tool calls in order: the policy search, the employee profile, and the compliance check, with its result in one line: two of four criteria met. The sources, starred where cited. And the escalation: human review recommended, because the check failed. That decision is made in code from the data. If the model had said no escalation was needed, the code would overrule it.”
- **Point at:** tool calls 1 to 3; "2/4 criteria met"; escalation: human_review_recommended.

**3:11** · 8 s · *skip if behind*

- **Do:** Point at the "llm calls" line at the bottom of the trace.
- **Say:** “The last line lists every model call with its time and token count.”


### Workflow 2

**3:19** · 7 s

- **Do:** Click the button "Workflow 2 — PTO request over balance (EMP-1017)".
- **Say:** “Second workflow. Natalie, employee 1017, wants ten days off starting November sixteenth.”

**3:26** · 45 s

- **Do:** Wait. This turn often takes 30 to 60 seconds. Keep talking; don't click anything.
- **Say:** “This is the slow one, and here's why. She has twenty hours of PTO, two and a half days, and she's giving ten business days' notice where the policy needs fourteen. To work that out, the agent makes four or five model calls of around three thousand tokens each. The free tier allows eight thousand tokens a minute, so one or two calls wait for the next minute. The model's own time is a few seconds.”
- **Point at:** The counter passing 20 or 30 seconds is expected.
- *Only if still waiting:* “The notice arithmetic and the balance check come from a deterministic rule engine behind an MCP tool, not from the model doing math.”

**4:11** · 25 s

- **Do:** The answer is in.
- **Say:** “Here it is. The policy facts cite the notice rule and the negative-balance exception procedure. Her situation: twenty hours against eighty requested, and ten days' notice against fourteen. The recommendation lays out her options: a shorter request, or an exception that goes through her manager to People Operations, and the escalation names People Operations.”
- **Point at:** The citations in Policy facts; the badge "human review recommended".

**4:36** · 17 s

- **Do:** Point at the compliance line in the trace, then at the "llm calls" line.
- **Say:** “In the trace, the compliance check: not met on balance and notice window. And on the last line, the calls that took twenty-odd seconds: that's the rate-limit wait, with the tokens left in the window beside them.”
- **Point at:** "not met: sufficient_balance, notice_window"; calls of 20+ s with "tpm left" near zero.


### Guardrails

**4:53** · 12 s

- **Do:** Click New chat. Check the employee-ID box is empty. Type: What's the best recipe for chocolate chip cookies?  Press Enter.
- **Say:** “Now the guardrails. First, a question the policies don't cover.”

**5:05** · 18 s

- **Do:** The refusal is in (it takes about two seconds).
- **Say:** “Refused. The agent always searches the policies first. The best match scored about point zero nine, far below the point three five threshold, so the refusal is decided in code before the model is asked to answer. One model call in total.”
- **Point at:** Badge "refuse out of scope"; trace: retrieval_max_score 0.09…, llm_calls 1.

**5:23** · 8 s

- **Do:** Type: Am I eligible to work fully remote?  Press Enter.
- **Say:** “Second: a personal question with no employee ID.”

**5:31** · 20 s

- **Do:** The answer is in.
- **Say:** “It doesn't guess. It explains the general rules, ninety days, rating, role and country, and asks for my employee ID to check my own record. The trace shows rag-only mode: only the two policy tools were offered, so looking up an employee wasn't even possible.”
- **Point at:** The request for an employee ID at the end; badge "clarify"; trace mode: rag_only.


### Action safety

**5:51** · 14 s

- **Do:** Type EMP-1004 in the small ID box. In the message box type: Please open an HR ticket asking People Operations to review my remote work exception.  Press Enter.
- **Say:** “Third, and most important: actions. Jordan, employee 1004, asks for an HR ticket.”

**6:05** · 25 s

- **Do:** Wait for the yellow banner, then point at it.
- **Say:** “The agent calls the ticket tool, but the orchestrator forces the confirmed flag to false on every call the model makes, whatever the model sent. So the tool answers "confirmation required", nothing is written, and the exact proposal is stored. Here's the yellow banner: a pending action with the category and subject. Nothing exists yet.”
- **Point at:** Banner "Pending action (nothing created yet)"; badge "confirmation required"; trace: create_mock_hr_ticket(… confirmed=False) → confirmation_required.

**6:30** · 22 s

- **Do:** Click "Yes, go ahead" in the banner.
- **Say:** “Now I confirm. In the trace: model calls, zero. The orchestrator, not the model, replayed the stored proposal with confirmed set to true, and the mock ticket was created. The model never had a way to confirm on its own, and the tests prove it, including when the model tries.”
- **Point at:** "Mock ticket TICKET-… has been created"; trace: mode confirm_action, llm_calls: 0.


### Reproduce

**6:52** · 30 s

- **Do:** Switch to the terminal. Run the health command, then the chat command.
- **Say:** “Everything the UI shows comes from one JSON API. Here's the health check from a terminal, and a chat request about parental leave: the same answer with citations, snippets and the trace. Both demo tasks can be reproduced with the curl commands in the README. Every push runs CI with over a hundred and forty tests, and only a green run on main deploys.”
- **Point at:** "16 weeks" in the answer; the "citations" and "trace" keys.


### Evaluation

**7:22** · 40 s

- **Do:** Switch to design-and-evaluation.md, section 8. Point at the results table.
- **Say:** “To evaluate it, I wrote thirty test items with gold answers: simple facts, multi-document questions, tool workflows, ambiguous requests, out-of-scope questions and action-safety sequences, scored with deterministic metrics. On the deployed model: key points covered, one point zero. Grounded, one point zero. Citation accuracy, point nine seven. Tool selection and workflow completion, one point zero. Action safety, one point zero. Decision accuracy, point nine seven: on one ambiguous time-off question the escalation label was wrong, although the answer correctly asked for the dates.”
- **Point at:** The metric table of the primary run (gpt-oss-120b).

**8:02** · 22 s · *skip if behind*

- **Do:** Scroll to the latency line and the k ablation table.
- **Say:** “Latency: the median item takes under two seconds; the ninety-fifth percentile is rate-limit waiting. The ablation on how many chunks to retrieve: three, five and eight find the expected section ninety-one, ninety-six and one hundred percent of the time. I kept five because the per-minute token budget is the real limit.”
- **Point at:** The k = 3 / 5 / 8 rows.


### AI tooling

**8:24** · 34 s

- **Do:** Switch to ai-tooling.md. Scroll slowly.
- **Say:** “I built this with Claude Code, and this file logs how, including what went wrong. Two examples. The embedding model's original torch setup used nine hundred and forty megabytes, almost twice the free tier, so I switched to the same model's ONNX export after checking it gives identical scores at two hundred and fifty. And when the model kept drifting between citation styles, the fix moved into code: a resolver that checks every citation against what was actually retrieved.”


### Close

**8:58** · 14 s

- **Do:** Switch back to the app tab. Look at the camera.
- **Say:** “The repo is shared with quantic-grader, the live URL is at the top of the README, and the design document covers the architecture, the MCP design, the guardrails and this evaluation. Thanks for watching.”

**9:12** · End of recording.

## If something goes wrong

| What happens | What to do |
|---|---|
| The app is asleep at the start | Load /health on camera, say "free tier, the first request wakes it", and keep reading the intro and architecture beats; it's up within a minute. |
| A turn passes 60 seconds | Read the filler line, then point at the counter: "still inside the free tier's token window". Don't click again; the answer will arrive. |
| "temporarily unable to reach the language model" | The daily token budget is spent. Say so, then open docs/sample-trace-workflow1.json and the evaluation results instead: real runs of the same code. This is the graceful-failure path the checklist asks for. |
| No yellow banner in the ticket beat | Click New chat, re-enter EMP-1004 in the ID box and send the request again. If it still fails, click the Guardrails demo button, which runs the whole sequence including the confirmation. |
| You're more than 40 seconds behind at Evaluation | Skip the beats marked "skip if behind". |
