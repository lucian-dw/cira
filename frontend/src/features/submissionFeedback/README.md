# Submission feedback

This module owns browser presentation for one unresolved composer submission per
session. `state.ts` shares state between Composer and Conversation, persists a
recovery copy before clearing the draft, and reconciles only matching durable
server receipts. `SubmissionEcho` bridges the time before the server snapshot
contains the message. `RecoveryCard` edits a copy without changing the immutable
request used for reconciliation.

Transport, request identity, and deduplication remain in `lib/turnSubmission.ts`.
No subscription, mount, or reload resends a request. Explicit recovery first
queries the original identity and only then retries the same payload and ID.
A saved `sending` state becomes `unknown` on page reload. New typing, quotes, and
attachments belong to the next draft; sending it waits for the earlier request
to resolve. A draft that already exists is never overwritten by the recovery card.

The browser keys are `cira.submission-feedback.<sid>` (presentation plus the
original draft) and the existing `cira.submission.<sid>` (transport identity).
Once a server snapshot contains the matching receipt, server messages and
execution errors own the display. A lost POST response after this handoff cannot
restore an unsent-message card. An accepted receipt followed by a failed snapshot
refresh remains accepted and offers a read-only refresh action.
