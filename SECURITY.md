# Security policy

This plugin holds an API key for your company wiki and lets an AI agent read
and change it, so security reports are taken seriously.

## Reporting a vulnerability

Please report privately through GitHub's
[security advisory form](../../security/advisories/new) for this repository
rather than in a public issue. Include what an attacker can do, the steps that
reproduce it, and the Hermes and Outline versions.

You should get an acknowledgement within a week. Fixes are released as a patch
version with a CHANGELOG entry that credits the reporter, unless you prefer not
to be named.

## Scope

In scope: anything that lets one Hermes profile use another profile's Outline
account; that exposes the API key (tool results, command lines, the agent's
shell environment, errors, logs, redirects); that bypasses the collection
allowlists, the revision check, the duplicate check or the delete switch; or
that makes the plugin call a host other than the configured server.

Out of scope: an agent with shell access reading its own profile's `.env`, and people
who can talk to the agent asking it to use the access its Outline user has.
The boundary is what that user may do and who can reach the agent. See *Safe
for a production wiki* in the README.
