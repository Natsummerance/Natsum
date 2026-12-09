# Native worktree forks

The existing original ManagedWorktree owner creates the actual Git worktree and
holds the parent/child admission and removal gates. Its private capability port
alone may carry `forkAssistant.targetCwd`; browser JSON cannot grant that trust.

The ZCode adapter submits the unchanged official V4 fork command against the
parent's native ID and ledger. It verifies native `worktreeCwd` support and the
returned child's actual ID, workspace and cwd before recording ownership. It
never substitutes an empty session, a prompt or a flattened history import.

The child inherits the actual native profile owner and frozen account authority,
with an independent host session descriptor and actor alias. Command receipts are
durable and retries do not create another child. Parent/child lifecycle operations
must address their respective native IDs. The logical Host project stays at the
registered root; a native child may have its own workspace namespace at the real
Git worktree. Only typed routing metadata translates between these namespaces;
native headers, ledger rows, provenance and tool parameters stay original.

The read-only native ledger cache exposes original rows before the first prompt
and after cold continuation, with `nativeLedger.kind=worktreeFork`, actual row
IDs and covered request IDs. It does not mark a native fork as an import or
invent user turns. Permanent deletion uses the original V4 preview/revision/
execute owner. A fork is not a deletion descendant of its parent, and the shared
profile directory is never purged to delete one session.

Only a confirmed native `deleted` receipt reaches `native_deletion`. It maps
that receipt's actual native IDs to registered GUI aliases in the same owned
profile, then uses the existing History CAS writer, Runs and original
TaskIndexRepo to remove exactly those projections. The original native receipt
and an ownership tombstone remain for retries. Other forks, worktree
files and shared native storage are not included implicitly by parent linkage.

Validation uses isolated repositories, native ledgers and loopback fake-model
HTTP only. No private conversation, user task, global Git setting or real model
is read or changed.
