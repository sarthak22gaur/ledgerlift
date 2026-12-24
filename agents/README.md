# LedgerLift agents

This is the source of truth for role prompts, rules, and skills. AgentSync 0.6.0 generates Codex, Claude Code, and OpenCode configuration and the skill directories.

- `roles/` holds one prompt per agent and native overrides for reasoning effort and display. Roles are personas with full permissions. Add a native key such as `tools` to a surface block to restrict one.
- `rules/` and `skills/` hold shared instructions. `AGENTS.md` is the workspace guide template.
- `claude/` and `codex/configs/` hold client-specific configuration.

Run `bash agents/scripts/sync_agents.sh` from the repo root after checkout or after editing the sources. The generated client directories and root `AGENTS.md` are local. Commit the source changes when authorized. The tracked root `CLAUDE.md` is the checkout entry point.

## Model selection

Run from the repo root with the client and account that provide the target model. The `opus` alias always selects the latest Opus.

```sh
codex --model gpt-6.3-astra
claude --model opus
```

In an existing session, select the matching model in the client's model picker. Subagents inherit that selection. Codex uses high effort for the architect, reviewer, and engineer, and medium for the librarian. Claude uses medium for each role as the Opus baseline. Change the launch model for a session without changing the shared prompts.

The roles use explicit scope, code evidence, and observable completion criteria. Verify the behavior touched by a task and expand checks when a shared contract or failure requires it.

- [OpenAI GPT-6.3 Astra guidance](https://developers.openai.com/api/docs/guides/latest-model?model=gpt-6.3-astra)
- [Claude prompting guidance](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices)
- [AgentSync 0.6.0 source](https://github.com/sarthak22gaur/agentsync/commit/727a5655080b920ebc340c854f26f081c3b82e4c)
