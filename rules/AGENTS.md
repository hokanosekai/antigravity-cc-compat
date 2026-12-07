# Claude Code Compatibility (`cc-compat`)

- Treat Claude Code project instructions (`CLAUDE.md`, `CLAUDE.local.md`, `.claude/CLAUDE.md`, and `.claude/rules/**/*.md`) injected into the conversation by `cc-compat` as active workspace instructions.
- At session startup, `cc-compat` injects unconditional instructions and a compact `Path-Gated Claude Rules (Lazy-Loaded)` index without eager-loading path-gated rule bodies.
- When you are about to create or edit a new file whose path matches a rule listed in the startup index that has not yet been injected into the conversation, read that rule file with `read_file` first so its constraints apply before you write code.
- If a rule entry notes `[truncated — use read_file on <path> for the rest]` or `[over budget — use read_file]`, read the referenced file directly when working in its scope.
