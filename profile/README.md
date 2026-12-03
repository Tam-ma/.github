# Tamma

*Tam-ma, meaning "it's done".*

Tamma runs AI coding agents that take work from a GitHub issue or a chat request
through requirements, planning, coding, review, testing and delivery. The agents
follow engineering workflows step by step, with checks and human approvals,
rather than answering one prompt.

## Products

**Tamma Desktop** is an app and a `tamma` command-line tool that run AI coding
agents on your own computer, through the coding tools you already use (Claude Code,
Codex, Gemini CLI, Cursor Agent, OpenCode). Agents plan the change, write a failing
test first, write the code in your project, run your tests and lint, and have a
second account review the work. You approve the plan and the merge. An autonomy
dial (0–100) sets how often it asks before acting. It works without a Tamma account.

**Tamma SaaS** is the hosted version for teams. It plans, codes and opens pull
requests for your GitHub issues, running the coding agent in your own repository's
GitHub Actions. A person on your team approves plans and merges.

**Tamma AI** is the cloud workflow service behind both. It decides the next step of
a run and hands the client one step at a time. It comes in two tiers: Tamma AI Lite,
and the full service built on Elsa workflows. For Desktop it is an optional, opt-in
add-on: the AI calls still run on your computer, and it never receives your code
or diffs.

## Repositories

| Repository | What it is | Main stack |
|---|---|---|
| [tamma](https://github.com/Tam-ma/tamma) | Tamma SaaS: the API, Elsa workflows, dashboards and the GitHub Actions agent runner | C# / .NET 8, Elsa 3, PostgreSQL; TypeScript and React for the dashboards |
| [tamma-desktop](https://github.com/Tam-ma/tamma-desktop) | Tamma Desktop: the local service, `tamma` CLI, desktop app and mobile companion | Rust; Tauri 2 and Svelte 5 |
| [tamma-brain](https://github.com/Tam-ma/tamma-brain) | Tamma AI: the gateway that hands out workflow steps to Desktop and SaaS | Rust (axum) |
| [tamma-desktop-web](https://github.com/Tam-ma/tamma-desktop-web) | The Tamma Desktop website and account portal: sign-in, device linking and billing | TypeScript, Hono on Cloudflare Workers |
| [marketing-site](https://github.com/Tam-ma/marketing-site) | The public website at tamma.dev | HTML and CSS on Cloudflare |
| [test-platform](https://github.com/Tam-ma/test-platform) | Plans and tooling for testing and benchmarking AI coding agents | TypeScript |
| [doc-review](https://github.com/Tam-ma/doc-review) | A tool for reviewing and commenting on Tamma's documentation | TypeScript, React Router on Cloudflare |

## Links

- Website: [tamma.dev](https://tamma.dev)
- Tamma Desktop downloads: [releases](https://github.com/Tam-ma/tamma-desktop/releases/latest) · account: [desktop.tamma.dev](https://desktop.tamma.dev)
- Documentation: [wiki.tamma.dev](https://wiki.tamma.dev)
- Questions and ideas: [Discussions](https://github.com/Tam-ma/tamma/discussions)
- Bugs: [Issues](https://github.com/Tam-ma/tamma/issues)
