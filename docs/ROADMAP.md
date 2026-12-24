# Roadmap

| Status | Milestone |
| --- | --- |
| Implemented | Interactive research, script ingestion, stable claim inventory, coverage reporting, source registry and independent Critic review. |
| Implemented | Script evaluation harness, development and holdout splits, baseline comparison, bounded engineering workflow and live budgets. |
| Implemented and historically exercised live | Separate hosted search and tool-free structured interpretation for required searches. This improved output reliability in several runs. The Quebec case continued to fail. |
| Verified offline | Passage IDs, evidence association, sanitized capture and deterministic replay. Phase 1 passed independent production-path regression review. |
| Completed on one development fixture | Controlled comparison of GPT-4.1 mini and GPT-6.2 Sol at medium reasoning on the same pipeline. Both hit the call cap and missed source-linked passages. The comparison consumed its two approved arms. |
| Verified offline | Bind native citations across final message text parts and complete two-phase first-pass reviews before optional follow-up. Preserve strict citation attribution and report incomplete processing explicitly. |
| Verified live | Restore citation handoff for provider hostname links, reach 5/5 correct and 5/5 reviewed under the 20-call cap, and independently source the Quebec counterexample. |
| Verified live | Check the frozen build on two unseen cases with 4/4 correct and 10/10 grounded rows. |
| Verified live | Calendar-script repair: 10/10 on the final calendar run; fresh scripts 13/13 units on the final build, 18/19 on the prior frozen build. |
| Verified offline | Web editor: margin comments, per-comment discussion, paragraph re-check, .docx import, demo mode. Not yet used with live API calls. |
| Verified live | Reference documents (RAG): 14/14 on held-out retrieval; two small live checks. |
| Verified live | MCP server, driven by an MCP client. A conversation in the Claude app is still untried. |
| Open | Compound polarity with superlative components (Kilimanjaro), reference resolution that loses detail, duplicate evidence rows, and fallback overuse on compounds. |
| Open | Verify quotations against retrieved page content, calibrate semantic relevance across more topics and broaden supported claim shapes. |
