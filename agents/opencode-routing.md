### OpenCode only

Keep the main model. Delegate through native subagents. Never invoke another CLI for an OpenCode review. Check the available roles first. Report missing models or failed reviews as incomplete without substituting providers.

- Use `architect` for plans. “Codex architect” means `architect-astra`. Use `engineer-mechanical` for straightforward edits, `engineer` for everyday work, and `engineer-complex` for complex work. For explicit GPT implementation use `engineer-astra`.
- Review with `code-reviewer` by default. For Claude or Fable choose `code-reviewer-fable`. For GPT, Codex, ChatGPT or Astra choose `code-reviewer-astra`. For a second opinion or peer gate choose the opposite family from the prior reviewer or, if none, the parent.
- “Review using both” means launch `code-reviewer-fable` and `code-reviewer-astra` in parallel, once each, for the requested pass. Give them the same diff, scope and constraints. Neither edits files, and each works independently. Never send one the other's findings.
- Wait for both terminal results before giving a verdict. Background results arrive automatically. Never poll or resume a running reviewer. Identify both models, merge duplicates and resolve disagreements against evidence. Preserve existing approval gates and limits on rounds.
