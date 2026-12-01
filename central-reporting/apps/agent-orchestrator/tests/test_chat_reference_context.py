from datetime import datetime, timezone

from chatkit.types import ClientToolCallItem, InferenceOptions, UserMessageItem

from central_reporting_agent.provider import _resumed_reference


def test_resume_keeps_the_saved_reference_and_does_not_revive_removed_context() -> None:
    now = datetime.now(timezone.utc)
    first = UserMessageItem(id="first", thread_id="t", created_at=now, content=[], quoted_text="QC-001", inference_options=InferenceOptions())
    other = UserMessageItem(id="other", thread_id="t", created_at=now, content=[], quoted_text="QC-002", inference_options=InferenceOptions())
    unscoped = UserMessageItem(id="plain", thread_id="t", created_at=now, content=[], inference_options=InferenceOptions())
    continuation = ClientToolCallItem(id="tool", thread_id="t", created_at=now, call_id="call", name="inspect_canvas", arguments={}, status="completed", output={"ok": True})
    assert _resumed_reference([first]) is None  # The SDK supplies the initial quote.
    assert _resumed_reference([first, continuation]) == "QC-001"
    assert _resumed_reference([first, other, continuation]) == "QC-002"
    assert _resumed_reference([first, unscoped, continuation]) is None
    assert _resumed_reference([]) is None
