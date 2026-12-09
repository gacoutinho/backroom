"""Pure-logic tests (no desktop apps, no network)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import ax_chat  # noqa: E402
import hub  # noqa: E402

CLAUDE = ax_chat.PROFILES["claude"]
CHATGPT = ax_chat.PROFILES["chatgpt"]

DUMP = "\n".join([
    "0\tAXWindow\tChat\t",
    "5\tAXHeading\tYou said: hi\t",
    "5\tAXHeading\tChatGPT said:\t",
    "6\tAXStaticText\t\tChatGPT said:",
    "6\tAXStaticText\t\tHello there.",
    "6\tAXStaticText\t\tSecond line.",
    "5\tAXButton\tRead aloud\t",
    "5\tAXTextArea\tWork with ChatGPT\t",
])


def test_matches():
    assert ax_chat.matches("Stop generating", ["^Stop"])
    assert ax_chat.matches("Send message", ["~Send"])
    assert ax_chat.matches("Send", ["Send"])
    assert not ax_chat.matches("Sender", ["Send"])


def test_snapshot_reads_reply_and_state():
    sn = ax_chat.Snap(CHATGPT, DUMP)
    assert sn.users == 1
    assert sn.text.startswith("Hello there.")
    assert sn.done and not sn.streaming
    assert sn.has_box


def test_streaming_detected():
    sn = ax_chat.Snap(CHATGPT, DUMP + "\n5\tAXButton\tStop streaming\t")
    assert sn.streaming


def test_profiles_have_all_keys():
    for p in (CLAUDE, CHATGPT):
        for k in ("bundle", "path", "new_chat", "send", "stop", "done", "reply_prefixes", "user_prefixes", "noise"):
            assert k in p


def test_loop_guard():
    names = {b["name"] for b in hub.load_bots()}
    assert hub.blocked_for("claude-app") == {"claude-app"} & names
    assert hub.blocked_for(None) == set()


def test_env_parser():
    assert hub._parse_env('# c\nA=1\nB="x y"\n\nC=\n') == {"A": "1", "B": "x y", "C": ""}
