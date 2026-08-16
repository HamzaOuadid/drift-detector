"""Synthetic "systems of record" for the demo: a small support-docs corpus.

This stands in for the source-of-truth in the spec's architecture ("a
folder of documents"). Six realistic multi-section help-center articles,
each split into 3-4 sections by the hasher -- enough surface area for the
demo paths (legitimate update, silent failure, deletion, new document) to
each touch a different document.
"""
from __future__ import annotations

from pathlib import Path
from typing import Union

DOCUMENTS: dict[str, str] = {
    "password-reset": """# Password Reset

## Requesting a reset link
Go to the sign-in page and click "Forgot password". Enter the email
address on your account and we'll send a reset link within a few minutes.
Links expire after 30 minutes for security.

## Choosing a new password
Passwords must be at least 10 characters and include a number and a
symbol. We check new passwords against a breached-password list and will
reject anything that shows up there.

## Troubleshooting
If the email doesn't arrive, check spam first. If it's still missing after
15 minutes, contact support with the email address you used to sign up.
""",
    "billing-faq": """# Billing FAQ

## Payment methods
We accept Visa, Mastercard, and Amex. Invoices over $500/month can be paid
by bank transfer on request.

## Billing cycle
Accounts are billed monthly on the signup anniversary date. Annual plans
are billed once per year and receive a 15% discount versus monthly.

## Failed payments
If a card is declined we retry twice over 5 days and email the account
owner each time. After the third failed attempt the account is
downgraded to the free tier until payment succeeds.
""",
    "shipping-policy": """# Shipping Policy

## Domestic shipping
Orders ship within 2 business days. Standard shipping takes 3-5 business
days; expedited shipping takes 1-2 business days.

## International shipping
International orders ship within 3 business days and typically arrive in
7-14 business days depending on customs processing in the destination
country.

## Lost or damaged packages
Report a lost or damaged package within 30 days of the expected delivery
date. We will reship at no cost once the carrier confirms the loss.
""",
    "api-rate-limits": """# API Rate Limits

## Default limits
The default plan allows 60 requests per minute per API key, with a burst
allowance of 100 requests in any 10-second window.

## Raising your limit
Enterprise plans can request a custom rate limit by contacting your
account manager. Custom limits typically take one business day to take
effect.

## Handling 429 responses
When you exceed your limit the API returns HTTP 429 with a
`Retry-After` header in seconds. Clients should back off for at least
that long before retrying.
""",
    "refund-policy": """# Refund Policy

## Eligibility window
Refund requests must be submitted within 14 days of the original charge.
Requests outside this window are handled case-by-case by support.

## Processing time
Approved refunds are issued to the original payment method and typically
appear within 5-10 business days, depending on the card issuer.

## Partial refunds
Mid-cycle downgrades are refunded on a prorated basis for the unused
portion of the current billing period.
""",
    "account-security": """# Account Security

## Two-factor authentication
We support TOTP authenticator apps and SMS-based codes. TOTP is
recommended since SMS can be intercepted via SIM-swap attacks.

## Session management
Sessions expire after 30 days of inactivity. You can view and revoke
active sessions from Account Settings > Security > Active Sessions.

## Suspicious activity alerts
We email the account owner whenever a sign-in occurs from a new device
or an unrecognized location.
""",
}


def write_demo_source(source_dir: Union[str, Path]) -> list[str]:
    """(Re)write the synthetic source corpus into ``source_dir``.

    Returns the list of document ids written. Idempotent -- safe to call
    repeatedly; it always resets the corpus to its pristine state (any
    documents added/removed by prior demo runs are cleared first).
    """
    path = Path(source_dir)
    path.mkdir(parents=True, exist_ok=True)
    for existing in path.glob("*.md"):
        existing.unlink()
    for doc_id, content in DOCUMENTS.items():
        (path / f"{doc_id}.md").write_text(content, encoding="utf-8")
    return list(DOCUMENTS.keys())
