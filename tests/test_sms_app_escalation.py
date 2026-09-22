"""
End-to-end check of CLAUDE.md constraint #8 at the orchestration level:
malformed model output must escalate, never send, never drop silently.
test_llm.py already proves run_turn() raises LLMError on bad output; this
proves app._handle() reacts to that the right way -- store.escalate() is
called, and no send/writeback path is touched.

sms.app constructs real GHL()/Store() objects at import time, so the very
first import here is done from a scratch temp directory (so a stray
land_sms.db never lands in the project) and with dummy env vars (no real
credentials are ever used -- ghl/store are monkeypatched out in every test).
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

_import_dir = tempfile.mkdtemp(prefix="land_sms_test_import_")
_prev_cwd = os.getcwd()
os.environ.setdefault("GHL_PIT", "test-pit")
os.environ.setdefault("GHL_LOCATION_ID", "test-location")
os.environ.setdefault("WEBHOOK_SECRET", "test-secret")
os.chdir(_import_dir)
try:
    import sms.app as app  # noqa: E402
finally:
    os.chdir(_prev_cwd)

import pytest  # noqa: E402

from sms.llm import LLMError  # noqa: E402


class FakeGHL:
    def __init__(self):
        self.sent = []
        self.tags_added = []
        self.fields_updated = []

    def find_conversation(self, contact_id):
        return "convo-1"

    def get_contact(self, contact_id):
        return {"firstName": "Ray", "address1": "0 Bradley Cove Rd"}

    def get_messages(self, conversation_id, limit=40):
        return [{"direction": "inbound", "body": "asdkjfhalksjdhf garbage"}]

    def send_sms(self, contact_id, message):
        self.sent.append((contact_id, message))
        return {"ok": True}

    def update_custom_fields(self, contact_id, fields):
        self.fields_updated.append((contact_id, fields))

    def add_tags(self, contact_id, tags):
        self.tags_added.append((contact_id, tags))


class FakeStore:
    def __init__(self):
        self.escalations = []

    def escalate(self, contact_id, reason):
        self.escalations.append((contact_id, reason))

    def is_opted_out(self, contact_id):
        return False

    def msgs_last_24h(self, contact_id):
        return 0

    def ai_turns(self, contact_id):
        return 0

    def est_value(self, contact_id):
        return None

    def save_turn(self, contact_id, turn, priority, telemetry):
        raise AssertionError("save_turn must not be reached when the LLM call fails")

    def record_send(self, contact_id):
        raise AssertionError("record_send must not be reached when the LLM call fails")


def test_malformed_llm_output_escalates_and_never_sends(monkeypatch):
    fake_ghl = FakeGHL()
    fake_store = FakeStore()
    monkeypatch.setattr(app, "ghl", fake_ghl)
    monkeypatch.setattr(app, "store", fake_store)

    def blows_up(system_prompt, transcript):
        raise LLMError("no schema-valid output after 2 attempts")

    monkeypatch.setattr(app, "run_turn", blows_up)

    app._handle("contact-123")

    assert len(fake_store.escalations) == 1
    contact_id, reason = fake_store.escalations[0]
    assert contact_id == "contact-123"
    assert reason.startswith("llm_invalid:")

    assert fake_ghl.sent == []
    assert fake_ghl.fields_updated == []
    assert fake_ghl.tags_added == []


def test_handle_wrapper_escalates_on_any_unexpected_exception(monkeypatch):
    # app.handle() is the BackgroundTasks entry point -- it must never let an
    # exception vanish into FastAPI's background-task error log unlogged and
    # un-escalated. This is the top-level safety net above _handle().
    fake_store = FakeStore()
    monkeypatch.setattr(app, "store", fake_store)

    def explodes(contact_id):
        raise RuntimeError("boom")

    monkeypatch.setattr(app, "_handle", explodes)

    app.handle("contact-456")

    assert len(fake_store.escalations) == 1
    contact_id, reason = fake_store.escalations[0]
    assert contact_id == "contact-456"
    assert reason == "handler_exception"


def test_no_conversation_found_escalates_without_calling_llm(monkeypatch):
    fake_ghl = FakeGHL()
    fake_ghl.find_conversation = lambda contact_id: None
    fake_store = FakeStore()
    monkeypatch.setattr(app, "ghl", fake_ghl)
    monkeypatch.setattr(app, "store", fake_store)

    def must_not_be_called(system_prompt, transcript):
        raise AssertionError("run_turn must not be called with no conversation")

    monkeypatch.setattr(app, "run_turn", must_not_be_called)

    app._handle("contact-789")

    assert fake_store.escalations == [("contact-789", "no_conversation")]
