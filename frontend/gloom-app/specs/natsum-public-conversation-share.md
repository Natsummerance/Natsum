# Natsum public conversation sharing

Reuse the original thirteen-member `IConversationShareService`, public projection,
integrity/schema validation, artifact allowlist, progress events, immutable import
copy and atomic import workflow. Only the HTTP authentication and destination are
adapted to the configured DeekSuck origin. A website session is never represented
as a Gloom JWT. Resolving or describing the local service graph must not contact
the website.

The DeekSuck owner stores a separately confirmed public projection and owned
artifact copies; it never reads private chat tables. Preparations are account
owned and idempotent by client request ID plus immutable payload digest. Confirm
verifies the original canonical JSON hashes, public identifiers, terminal rows,
disclosure acknowledgment, content references and actual uploaded bytes.

Private shares require the publishing account. Public readonly shares permit
preview; public importable shares additionally issue durable, short-lived import
grants. Revocation, deletion and expiry invalidate existing artifact grants.
Restore does not silently renew expiry. Management never affects source chats.
Original native rows/attachment and session import ports must be genuine; an
unimplemented native adapter remains a visible integration error.

Verification uses synthetic rows/artifacts and isolated accounts/storage, without
private conversations, model calls, network credentials or model loading.
