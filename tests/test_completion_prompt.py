from freefall.brain import prompt
from freefall.brain.prompt import build_context
from freefall.types import Frame


def test_prompt_requires_done_and_clarification():
    text = prompt._platform_prompt("windows")
    assert 'write done "summary" immediately and stop' in text
    assert 'reply with only say "short question"' in text
    assert "same action or sequence indefinitely" in text
    assert "1000 characters on Windows Drive" in text


def test_context_reminds_the_model_to_finish_and_does_not_show_a_million_turns():
    frame = Frame(b"screen", 100, 100, 0.0)
    context = build_context(
        task="do it",
        frame=frame,
        turn=1,
        max_turns=1_000_000,
        held="none",
        confirmed=[],
        feedback=[],
    )
    assert "Finish check" in context
    assert 'done "summary"' in context
    assert "1000000" not in context
    assert "Turn 1. No fixed turn limit" in context
