# Changelog

Versions follow [SemVer](https://semver.org): a new tool or setting is a minor
version, a fix is a patch.

## 1.0.0

First release.

- Agent tools `outline_search`, `outline_list`, `outline_get`,
  `outline_comments`, `outline_status`, `outline_create`, `outline_update`,
  `outline_move`, `outline_comment`, `outline_archive`, `outline_delete`
  (toolset `outline`), switchable with `OUTLINE_TOOLS=all|read|off`.
- `outline-cli` for the agent's terminal and coding sub-agents (file-based;
  exit codes for conflicts, policy refusals and missing configuration), and a
  sub-agent skill.
- One Outline account per Hermes profile, from that profile's `.env`; a named
  profile never falls back to the process environment. API key preferably in a
  `chmod 600` file.
- Collection allowlists for reading and writing, enforced for documents
  addressed by id; an unknown collection name fails closed.
- Replacing text requires the revision that was read (client check plus the
  server's `lastRevision`); append/prepend/patch use Outline's edit modes, which
  keep inline comment anchors, after a harmless capability probe, with a safe
  fallback for older servers.
- Duplicate-safe create (exact title under the same parent); empty text never
  wipes a document.
- No redirects followed (the key cannot travel to another host), reads retried,
  writes never retried blindly, the key redacted from errors, plain http only
  for localhost unless allowed.
- Per-profile JSON-lines audit log of every write, with the requester.
- Delete off by default (trash only); no public share links.
- `hermes outline setup | status | install-cli | install-subagent-skill`.
