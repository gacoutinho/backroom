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


# ---- Grok Bot app parsing ------------------------------------------------------------
SAND = "\n".join([
    "10\tAXGroup\tGrok Bot · Demo\t",
    "13\tAXHeading\tGrok Bot · Demo\t",
    "15\tAXGroup\tYou 6:56:08 PM\t",
    "18\tAXGroup\tYou hello there\t",
    "20\tAXStaticText\t\tYou",
    "21\tAXStaticText\t\thello there",
    "16\tAXGroup\t6:56:08 PM\t",
    "17\tAXStaticText\t\t6:56 PM",
    "15\tAXGroup\tGrok Bot · Demo 6:56:15 PM\t",
    "20\tAXStaticText\t\tGrok Bot · Demo",
    "21\tAXStaticText\t\tFirst paragraph.",
    "22\tAXListMarker\t\t1. ",
    "23\tAXStaticText\t\tItem one.",
    "15\tAXTextArea\tPrompt\t\\n",
    "16\tAXButton\tSend message\t",
])


def _sand(text):
    return ax_chat.SandSnap(ax_chat.parse(text))


def test_sand_reads_messages_and_composer():
    sn = _sand(SAND)
    assert sn.heading == "Grok Bot · Demo" and sn.n_you == 1 and sn.last_you[2] == "hello there"
    assert sn.text.startswith("First paragraph.") and "1. Item one." in sn.text
    assert sn.has_box and not sn.draft and not sn.working


def test_sand_draft_and_working_are_detected():
    assert _sand(SAND.replace("Prompt\t\\n", "Prompt\tunsent text")).draft
    assert _sand(SAND + "\n12\tAXButton\tCancel reply\t").draft
    assert _sand(SAND + "\n11\tAXStaticText\t\tGrok Bot · Demo is working").working


# ---- client installer ----------------------------------------------------------------
def test_toml_strip_keeps_everything_else():
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    import clients
    base = 'model = "x"\n\n[desktop]\nsize = 1\n'
    with_block = base + "\n" + clients.codex_block("chatgpt-app", None) + "\n[mcp_servers.backroom.env]\nA = \"b\"\n\n[other]\nk = 1\n"
    out = clients.toml_strip(with_block)
    assert "backroom" not in out and "[other]" in out and out.startswith(base.rstrip("\n"))


def test_json_install_is_idempotent_and_reversible(tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    import clients
    cfg = tmp_path / "mcp.json"
    cfg.write_text('{"mcpServers": {"other": {"command": "x"}}, "keep": 1}')
    assert clients.json_install(cfg, "cursor", None)["status"] == "configured"
    assert clients.json_install(cfg, "cursor", None)["status"] == "already"
    assert clients.json_uninstall(cfg) == "removed"
    import json
    assert json.loads(cfg.read_text()) == {"mcpServers": {"other": {"command": "x"}}, "keep": 1}
    assert list(tmp_path.glob("mcp.json.bak-*"))


def test_grok_is_the_app_and_grok_api_is_xai():
    bots = {b["name"]: b for b in hub.load_bots()}
    assert bots["grok"]["type"] == "chat_app" and bots["grok"]["app"] == "grokbot" and bots["grok"]["in_all"] is False
    assert bots["grok-api"]["type"] == "openai_compat"
    assert "grok" in bots["grok"]["exclude_for_callers"]
