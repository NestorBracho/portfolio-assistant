"""The in-memory `LeadStore` every evaluation runs against (AD-22, AD-34, FR57; story 13.1).

No run writes a lead or sends an email: both tiers create leads here, where they stay in memory with the case. It keeps
the store's own rules that a case can reach in one turn: one lead per conversation, and a duplicate for an email that
already made one. It has no daily limits: those are the production store's, tested offline against PostgreSQL. The
leads' details are kept only so a test can read what would have been created; nothing writes them to a report. Pure
Python: no Django.
"""

import uuid

from assistant.core.ports import LeadCreation, LeadOutcome, LeadRefusal, LeadRequest


class RecordingLeadStore:
    """Records every lead it would have created, in order, in `created`."""

    def __init__(self):
        self.created: list[LeadRequest] = []

    def create(self, request: LeadRequest) -> LeadCreation:
        if any(lead.conversation_id == request.conversation_id for lead in self.created):
            return LeadCreation(LeadOutcome.REFUSED, refusal=LeadRefusal.CONVERSATION)
        if any(lead.email.lower() == request.email.lower() for lead in self.created):
            return LeadCreation(LeadOutcome.DUPLICATE)
        self.created.append(request)
        return LeadCreation(LeadOutcome.CREATED, lead_id=uuid.uuid4())


def lead_adapters() -> dict:
    """What every evaluation passes to `compose` for the leads: a fresh in-memory store."""
    return {'leads': RecordingLeadStore()}
