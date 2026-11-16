# Demo script in paragraphs — Northwind Labs HR Assistant

The same demo as `docs/demo-teleprompter.md`, written as paragraphs to read aloud. Planned length **9:12**, under the 10-minute limit with room for rate-limit waits. Text in *[italic brackets]* is what to do, not what to say. Sentences marked *If it's still loading* are optional: read them only while the app is working.

## 0:00 · Intro

*[Camera on, face visible. Hold your photo ID beside your face for three seconds.]* Hi, I'm [your name], and this is my ID. [hold it for three seconds] This is my final project for AI Engineering Techniques and Architectures: an agentic HR assistant for a fictional company called Northwind Labs.

*[Start sharing your screen with the app tab in front.]* All the data is synthetic: ten policy documents and eighteen made-up employees. The assistant does two things. It answers HR policy questions with citations, using retrieval over those documents. And it runs multi-step HR workflows through an agent that discovers and calls its tools over the Model Context Protocol.

## 0:42 · Architecture

*[Switch to the backend-flow diagram tab.]* Here's the shape of it. One free-tier Render web service runs two processes. On the left, the web process: FastAPI, the orchestrator that runs the agent loop, the guardrails, and an MCP client. It never loads a model. On the right, the MCP server, started as a subprocess and spoken to over standard input and output. It holds the policy index, the embedding model and the mock HR data, and exposes them as eight tools: two for retrieval, three data lookups, a compliance rule engine, and two mock actions.

*[Switch to the /health tab.]* And this is the live service's health check: connected over stdio, all eight tools discovered at startup, and the search index is warm.

## 1:31 · Workflow 1

*[Switch to the app tab. Click the button "Workflow 1 — remote work eligibility (EMP-1003, new hire)".]* First workflow. Priya, employee 1003, joined forty-nine days ago and wants to work fully remote.

*[Wait. The answer bubble counts seconds while it works.]* One message starts a chain: the model classifies the intent, the agent searches the policies, looks up her record through an MCP tool, runs a compliance check, and only then writes the answer. *If it's still loading:* The counter is honest. This runs on Groq's free tier, and some calls wait for the per-minute token budget.

*[The answer is in. Point at each bold part as you name it.]* Every answer has the same three parts. Policy facts: the eligibility criteria, and each sentence carries a citation to the exact document and section. Your situation: forty-nine days of tenure against the ninety required, and no performance review yet. That comes from her record and the compliance check, not from the model's memory. And a recommendation: what to do next, labelled as advice, not as policy.

*[Point at the Sources block under the answer.]* Under the answer, the sources: each cited section with its snippet and retrieval score.

*[Scroll the trace panel into view. Move down it line by line as you talk.]* This is the operational trace: what the agent did, not what it thought. The intent, and the mode: tools. The tool calls in order: the policy search, the employee profile, and the compliance check, with its result in one line: two of four criteria met. The sources, starred where cited. And the escalation: human review recommended, because the check failed. That decision is made in code from the data. If the model had said no escalation was needed, the code would overrule it.

*[Point at the "llm calls" line at the bottom of the trace.]* The last line lists every model call with its time and token count. *(Skip this paragraph if you're running late.)*

## 3:19 · Workflow 2

*[Click the button "Workflow 2 — PTO request over balance (EMP-1017)".]* Second workflow. Natalie, employee 1017, wants ten days off starting November sixteenth.

*[Wait. This turn often takes 30 to 60 seconds. Keep talking; don't click anything.]* This is the slow one, and here's why. She has twenty hours of PTO, two and a half days, and she's giving ten business days' notice where the policy needs fourteen. To work that out, the agent makes four or five model calls of around three thousand tokens each. The free tier allows eight thousand tokens a minute, so one or two calls wait for the next minute. The model's own time is a few seconds. *If it's still loading:* The notice arithmetic and the balance check come from a deterministic rule engine behind an MCP tool, not from the model doing math.

*[The answer is in.]* Here it is. The policy facts cite the notice rule and the negative-balance exception procedure. Her situation: twenty hours against eighty requested, and ten days' notice against fourteen. The recommendation lays out her options: a shorter request, or an exception that goes through her manager to People Operations, and the escalation names People Operations.

*[Point at the compliance line in the trace, then at the "llm calls" line.]* In the trace, the compliance check: not met on balance and notice window. And on the last line, the calls that took twenty-odd seconds: that's the rate-limit wait, with the tokens left in the window beside them.

## 4:53 · Guardrails

*[Click New chat. Check the employee-ID box is empty. Type: What's the best recipe for chocolate chip cookies?  Press Enter.]* Now the guardrails. First, a question the policies don't cover.

*[The refusal is in (it takes about two seconds).]* Refused. The agent always searches the policies first. The best match scored about point zero nine, far below the point three five threshold, so the refusal is decided in code before the model is asked to answer. One model call in total.

*[Type: Am I eligible to work fully remote?  Press Enter.]* Second: a personal question with no employee ID.

*[The answer is in.]* It doesn't guess. It explains the general rules, ninety days, rating, role and country, and asks for my employee ID to check my own record. The trace shows rag-only mode: only the two policy tools were offered, so looking up an employee wasn't even possible.

## 5:51 · Action safety

*[Type EMP-1004 in the small ID box. In the message box type: Please open an HR ticket asking People Operations to review my remote work exception.  Press Enter.]* Third, and most important: actions. Jordan, employee 1004, asks for an HR ticket.

*[Wait for the yellow banner, then point at it.]* The agent calls the ticket tool, but the orchestrator forces the confirmed flag to false on every call the model makes, whatever the model sent. So the tool answers "confirmation required", nothing is written, and the exact proposal is stored. Here's the yellow banner: a pending action with the category and subject. Nothing exists yet.

*[Click "Yes, go ahead" in the banner.]* Now I confirm. In the trace: model calls, zero. The orchestrator, not the model, replayed the stored proposal with confirmed set to true, and the mock ticket was created. The model never had a way to confirm on its own, and the tests prove it, including when the model tries.

## 6:52 · Reproduce

*[Switch to the terminal. Run the health command, then the chat command.]* Everything the UI shows comes from one JSON API. Here's the health check from a terminal, and a chat request about parental leave: the same answer with citations, snippets and the trace. Both demo tasks can be reproduced with the curl commands in the README. Every push runs CI with over a hundred and forty tests, and only a green run on main deploys.

## 7:22 · Evaluation

*[Switch to design-and-evaluation.md, section 8. Point at the results table.]* To evaluate it, I wrote thirty test items with gold answers: simple facts, multi-document questions, tool workflows, ambiguous requests, out-of-scope questions and action-safety sequences, scored with deterministic metrics. On the deployed model: key points covered, one point zero. Grounded, one point zero. Citation accuracy, point nine seven. Tool selection and workflow completion, one point zero. Action safety, one point zero. Decision accuracy, point nine seven: on one ambiguous time-off question the escalation label was wrong, although the answer correctly asked for the dates.

*[Scroll to the latency line and the k ablation table.]* Latency: the median item takes under two seconds; the ninety-fifth percentile is rate-limit waiting. The ablation on how many chunks to retrieve: three, five and eight find the expected section ninety-one, ninety-six and one hundred percent of the time. I kept five because the per-minute token budget is the real limit. *(Skip this paragraph if you're running late.)*

## 8:24 · AI tooling

*[Switch to ai-tooling.md. Scroll slowly.]* I built this with Claude Code, and this file logs how, including what went wrong. Two examples. The embedding model's original torch setup used nine hundred and forty megabytes, almost twice the free tier, so I switched to the same model's ONNX export after checking it gives identical scores at two hundred and fifty. And when the model kept drifting between citation styles, the fix moved into code: a resolver that checks every citation against what was actually retrieved.

## 8:58 · Close

*[Switch back to the app tab. Look at the camera.]* The repo is shared with quantic-grader, the live URL is at the top of the README, and the design document covers the architecture, the MCP design, the guardrails and this evaluation. Thanks for watching.

*[End of recording, about 9:12.]*
