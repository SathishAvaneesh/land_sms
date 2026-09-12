"""
Stage 1+2 triage: read the SMS inbox, enrich replies with county parcel data,
comp the parcels, print a ranked call list.

**Read only.** Nothing in this package sends a message. Outbound belongs behind
`sms.guardrails.can_send()`, which is the single chokepoint by design; a send
path here would route around it.

Stdlib only, Python 3.9+, same as `comping/`. It imports `comping` for
valuation and does not import `sms/`.
"""
