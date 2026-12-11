# Skills

Each folder is one skill in the Agent Skills layout: a `SKILL.md` with YAML frontmatter
(`name`, `description`) and a Markdown body of instructions, plus optional `references/`.

The answer graph routes each question to at most two skills (`raas_core.skills`) and gives
their bodies to the drafter as guidance. Routing uses `metadata`:

| Key | Meaning |
|---|---|
| `topic` | Topic the question is tagged with; topic owners (Settings) receive its reviews |
| `keywords` | Words or phrases that route a question here (case-insensitive, whole words) |
| `templates` | Questionnaire templates that always use this skill (e.g. `caiq_v4`) |

Skill bodies are instructions for answering from evidence. They never supply facts about
the company: every claim in an answer still has to come from a cited passage.
