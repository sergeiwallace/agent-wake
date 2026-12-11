# Security policy

agent-wake reads files other processes write, renames and deletes them, and decides which
AI coding session an event reaches. A bug that lets a record reach the wrong session, read or
remove a file outside its directory, or wake a session nobody addressed is a security issue
even when no attacker is involved.

## Reporting

Report a vulnerability privately through GitHub's "Report a vulnerability" button on this
repository's Security tab. Please do not open a public issue for it. Include the platform,
the Python version, the record or config that triggers it (with private values replaced),
and what happened.

You should get an answer within seven days. A confirmed issue is fixed on `main` and released,
and the advisory credits the reporter unless they ask otherwise.

## In scope

- An intake record or event record that addresses a session it does not name, or that
  widens delivery when an identity does not resolve.
- A record, slug or file name that makes the package read, rename or delete a path outside
  its intake or state directory, including through a symlink.
- A race that lets a producer's newer record be deleted before it was read.
- A record's content reaching an event: only the fields in the record contract may.
- A config overlay that sets a key outside its allowlist, or an error that echoes a private
  config value.
- A liveness probe that signals the process it was asked about.

## Out of scope

- A process running as the same user that writes valid records on purpose. The intake
  directory is the user's own, and anything that can write to it can raise events.
- Running as root or as a different user from the sessions being woken. The package is
  designed to run as the user that owns those sessions.
