"""Persistence round-trip for the Gemini 3 ``gemini_thought_signature`` carrier."""

import pytest

from hermes_state import SessionDB


@pytest.fixture
def db(tmp_path):
    database = SessionDB(tmp_path / "state.db")
    try:
        yield database
    finally:
        database.close()


def test_assistant_signature_persists_and_restores(db):
    db.create_session("s1", source="cli")
    db.append_message(
        session_id="s1",
        role="assistant",
        content="the answer",
        gemini_thought_signature="SIG",
    )

    convo = db.get_messages_as_conversation("s1")
    assert convo[-1]["role"] == "assistant"
    assert convo[-1]["gemini_thought_signature"] == "SIG"


def test_non_assistant_message_does_not_carry_signature(db):
    db.create_session("s2", source="cli")
    # A user message never carries the signature; even if one is somehow
    # supplied, append_message stores it on the row but the hydrate path only
    # surfaces it under the assistant branch, so it must not reappear.
    db.append_message(
        session_id="s2",
        role="user",
        content="hello",
        gemini_thought_signature="SIG",
    )

    convo = db.get_messages_as_conversation("s2")
    assert convo[-1]["role"] == "user"
    assert "gemini_thought_signature" not in convo[-1]


def test_assistant_without_signature_omits_field(db):
    db.create_session("s3", source="cli")
    db.append_message(session_id="s3", role="assistant", content="plain")

    convo = db.get_messages_as_conversation("s3")
    assert convo[-1]["role"] == "assistant"
    assert "gemini_thought_signature" not in convo[-1]
