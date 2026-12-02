# 2026 Autonomous Executive Assistant Research & Safety Design

`grok-ea-bot-public` implements a self-hosted GTD (Getting Things Done) operating loop and Executive Assistant designed around **structural containment** rather than prompt-level promises.

## 1. Comparison with 2026 Open-Source AI Executive Assistants

| Project | Strengths | Operational Gap Closed Here |
|---|---|---|
| `langchain-ai/executive-ai-assistant` | Rich LangGraph Gmail/Calendar OAuth triage & Agent Inbox UI | Gives the LLM process direct OAuth tool reach; lacks OS-level read-only vault + outbox isolation and integer-coded shadow mode. |
| `n8n` AI Triage Workflows | Visual branching and quick webhook setup | Hard to version-control complex thread-to-matter deduplication or run 70+ deterministic unit tests offline. |
| **This Repo (`grok-ea-bot-public`)** | Deterministic GTD thread->matter state machine (`twin/`), pre-meeting brief builder, fail-closed `ActionBroker` (`1010 DRY-RUN`, `1050 PAUSE`, `1060 BUDGET`), and systemd cgroup bounds | Built specifically so an untrusted email body cannot trigger an unauthorized external write or corrupt human-authored notes. |
