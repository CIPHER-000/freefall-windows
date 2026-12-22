"""Patch an installed/upstream Freefall brain:

- Windows user takeover interrupts the running planner instead of stopping it;
- a finished task with no explicit say/answer forwards its done summary as the
  reply (so phone questions always get a response).

Run with the target brain's Python, or pass the `freefall/server` directory.
The edits are targeted text replacements and are idempotent.
"""

from __future__ import annotations

import sys
from pathlib import Path

MARKER = "Freefall Windows takeover patch"
SERVER_DIR = Path(
    sys.argv[1]
    if len(sys.argv) > 1
    else Path(__file__).resolve().parents[2] / "src" / "freefall" / "server"
)


def patch_session(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    original = text

    field = "        self.planning = None  # the Brain of the running task, for draw.event feedback\n"
    if "self.last_user_input_t = 0.0" not in text:
        addition = (
            field
            + "        # Windows clients send computer.input.nack when the user takes over.\n"
            + "        # That is a pause/re-plan, not a stop; track when the user was last\n"
            + "        # active so the brain waits briefly for them to finish before retrying.\n"
            + "        self.last_user_input_t = 0.0\n"
        )
        if field not in text:
            raise RuntimeError(f"session.py: planning field not found in {path}")
        text = text.replace(field, addition, 1)

    old_tail = (
        '                draw_visible="draw.visible" in self.capabilities and not self.local,\n'
        "            ),\n"
        "        )\n"
        '        if planning and not self.local and self.mode == "background"'
    )
    if "b.user_idle = lambda" not in text:
        new_tail = (
            '                draw_visible="draw.visible" in self.capabilities and not self.local,\n'
            "            ),\n"
            "        )\n"
            "        b.user_idle = lambda: time.monotonic() - self.last_user_input_t\n"
            '        if planning and not self.local and self.mode == "background"'
        )
        if old_tail not in text:
            raise RuntimeError(f"session.py: brain construction not found in {path}")
        text = text.replace(old_tail, new_tail, 1)

    old_nack = (
        '            case "computer.input.nack":\n'
        "                await self.stop()\n"
        '                if d.get("scope") == "escape":\n'
        "                    await self.live_stop()  # Esc twice ends the live session too\n"
    )
    new_nack = (
        '            case "computer.input.nack":\n'
        '                if d.get("scope") == "escape":\n'
        "                    await self.stop()\n"
        "                    await self.live_stop()  # Esc twice ends the live session too\n"
        "                elif self.transcription and not self.transcription.done():\n"
        "                    # A spoken correction is being prepared while a task runs.\n"
        "                    # Stop the old task so transcription can finish and become\n"
        "                    # the next request, as the voice path expects.\n"
        "                    await self.stop()\n"
        "                else:\n"
        "                    # A single Esc or ordinary mouse/keyboard takeover: release\n"
        "                    # the input and let the planner re-check the screen. Do not\n"
        "                    # mark the task stopped.\n"
        "                    self.last_user_input_t = time.monotonic()\n"
        "                    b = self.planning\n"
        "                    if b is not None:\n"
        '                        b.interrupt("user input")\n'
    )
    older_patched_nack = (
        '            case "computer.input.nack":\n'
        '                if d.get("scope") == "escape":\n'
        "                    await self.stop()\n"
        "                    await self.live_stop()  # Esc twice ends the live session too\n"
        "                else:\n"
        "                    # A single Esc or ordinary mouse/keyboard takeover: release\n"
        "                    # the input and let the planner re-check the screen. Do not\n"
        "                    # mark the task stopped.\n"
        "                    self.last_user_input_t = time.monotonic()\n"
        "                    b = self.planning\n"
        "                    if b is not None:\n"
        '                        b.interrupt("user input")\n'
    )
    if older_patched_nack in text:
        text = text.replace(older_patched_nack, new_nack, 1)
    elif "b.interrupt(\"user input\")" not in text or "await self.stop()\n                if d.get(\"scope\") == \"escape\"" in text:
        if old_nack not in text:
            raise RuntimeError(f"session.py: input.nack handler not found in {path}")
        text = text.replace(old_nack, new_nack, 1)

    if text != original:
        path.write_text(text, encoding="utf-8")


def patch_final_summary(path: Path) -> None:
    """Forward a done summary as a session-level reply when the model used
    neither say nor answer. This keeps phone questions from ending with only
    an empty 'Done' status."""
    text = path.read_text(encoding="utf-8")
    if 'await self.emit("say", text=result.summary)' in text:
        return
    old = (
        "                finally:\n"
        "                    self.planning = None\n"
        "            if b.cfg.guide:\n"
    )
    new = (
        "                finally:\n"
        "                    self.planning = None\n"
        "            if result.status == \"done\" and result.summary and not b.said:\n"
        "                await self.emit(\"say\", text=result.summary)\n"
        "                b.said.append(result.summary)\n"
        "            if b.cfg.guide:\n"
    )
    if old not in text:
        raise RuntimeError(f"session.py: final-summary point not found in {path}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")



def patch_dispatch(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    original = text

    if "\nimport time\n" not in text:
        marker = "import os\n"
        if marker not in text:
            raise RuntimeError(f"dispatch.py: import block not found in {path}")
        text = text.replace(marker, marker + "import time\n", 1)

    typing_block = (
        "        # Windows stops a typed line as soon as the user touches the keyboard\n"
        "        # or mouse. That is a takeover: re-plan, do not trip the kill switch.\n"
        '        if isinstance(error, str) and error.startswith("interrupted: user input"):\n'
        "            self._done_summary = None\n"
        "            self._refused_turn = True\n"
        '            self.interrupt("user input")\n'
        "            s = self.executor.s\n"
        "            s.last_user_input_t = time.monotonic()\n"
        "            return\n"
    )
    nack_block = (
        "        # The Windows client reports user takeover as a NACKed command. The\n"
        "        # session marks the running planner interrupted so it can re-plan; this\n"
        "        # expected error must not trip the \"command failed\" kill switch.\n"
        "        if (\n"
        "            self.interrupted.is_set()\n"
        "            and isinstance(error, str)\n"
        '            and error.startswith("bad_command: interrupted by the user")\n'
        "        ):\n"
        "            return\n"
    )
    marker = '        error = timing.extra.get("error")\n'
    if "interrupted: user input" not in text:
        if marker not in text:
            raise RuntimeError(f"dispatch.py: error handling not found in {path}")
        text = text.replace(marker, marker + typing_block, 1)
    if 'error.startswith("bad_command: interrupted by the user")' not in text:
        if marker not in text:
            raise RuntimeError(f"dispatch.py: error handling not found in {path}")
        # Put the NACK special case after the typing special case if present.
        text = text.replace(marker, marker + nack_block, 1)

    if text != original:
        path.write_text(text, encoding="utf-8")


def main() -> int:
    server = SERVER_DIR
    if not server.is_dir():
        print(f"not a Freefall server directory: {server}", file=sys.stderr)
        return 1
    patch_session(server / "session.py")
    patch_final_summary(server / "session.py")
    patch_dispatch(server / "dispatch.py")
    for pyc in server.rglob("*.pyc"):
        try:
            pyc.unlink()
        except OSError:
            pass
    print(f"{MARKER}: patched {server}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
