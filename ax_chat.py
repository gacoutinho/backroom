"""Adapters for installed chat desktop apps on macOS (Claude, ChatGPT), driven in the BACKGROUND.

No private web APIs, no cookies: it drives each app's own UI through the macOS Accessibility API,
using the small "Backroom Helper" app (helper/ax_helper.swift).

Per question:
  1. press the app's "New chat" control (AXPress; the app is NOT activated),
  2. put exactly the query in the composer (AXValue),
  3. press "Send" (AXPress),
  4. wait until streaming stops and the reply text is stable,
  5. read the reply from the accessibility tree.

Focus: the target app is never activated in the normal path. The frontmost app is logged before,
during and after every query (focus.log); if something did steal the focus, it is given back.
Only in the rare case where macOS hides the app's window from Accessibility (the window lives on
another Space and the app has no "main window" yet) is the app activated once to prime it, and the
previous app is restored right away. That is recorded as `primed` in the focus log.

Safety: the helper only presses the labels listed here (New chat, Send) and reads the screen. It
never presses approval buttons, connectors or anything else, and requests are serialized with one
lock because there is one UI.
"""
import asyncio, contextlib, json, os, re, subprocess, tempfile, time, uuid
from pathlib import Path

ROOT = Path(__file__).parent
APP = ROOT / "helper" / "app" / "Backroom Helper.app"
BUILD = ROOT / "helper" / "build.sh"
FOCUS_LOG = ROOT / "focus.log"
UI_LOCK = asyncio.Lock()          # one UI at a time (shared by all app adapters)

PROFILES = {
    "claude": dict(
        bundle="com.anthropic.claudefordesktop", path="/Applications/Claude.app",
        launch_args=["--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows",
                     "--disable-features=CalculateNativeWinOcclusion"],
        root="Painel principal|Main panel|Main content",
        new_chat=["Criar", "New chat", "Nova conversa", "Nova sessão"],
        send=["Enviar mensagem", "Send message", "Send Message"],
        stop=["Interromper resposta", "Stop response", "Stop Response", "Parar resposta"],
        reply_prefixes=("O Claude respondeu:", "Claude responded:", "Claude said:"),
        user_prefixes=("Você disse:", "You said:"),
        noise={"agora", "now", "O Claude é uma IA e pode cometer erros.", "Claude is AI and can make mistakes."},
    ),
    "chatgpt": dict(
        bundle="com.openai.codex", path="/Applications/ChatGPT.app",   # the ChatGPT app's runtime bundle id
        root=None,
        # Chromium throttles windows that are occluded / on another Space, which stalls the reply stream.
        # These switches (applied when Backroom launches the app) keep it running in the background.
        launch_args=["--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows",
                     "--disable-features=CalculateNativeWinOcclusion"],
        new_chat=["New chat", "Novo chat", "Nova conversa"],
        send=["Send", "Enviar", "Send prompt", "Enviar prompt"],
        stop=["^Stop", "^Parar", "^Interromper"],
        reply_prefixes=("ChatGPT said:", "O ChatGPT disse:", "ChatGPT disse:"),
        user_prefixes=("You said:", "Você disse:"),
        noise={"Latest response", "Response complete", "Última resposta"},
    ),
}


def ensure_helper() -> Path:
    if not (APP / "Contents" / "MacOS" / "ax_helper").exists():
        subprocess.run([str(BUILD)], check=True, capture_output=True, timeout=300)
    return APP


async def run_helper(*args, timeout=25) -> tuple[int, str, str]:
    """Run the helper as its own app (via `open`), so macOS Accessibility applies to it only."""
    for attempt in range(5):
        out_path = Path(tempfile.gettempdir()) / f"backroom-ax-{uuid.uuid4().hex}"
        proc = await asyncio.create_subprocess_exec(
            "open", "-g", "-n", "-W", "-a", str(ensure_helper()), "--args", *args, "--out", str(out_path),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        try:
            await asyncio.wait_for(proc.communicate(), timeout)
        except asyncio.TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            return 124, "", "helper timeout"
        rc_file = out_path.with_name(out_path.name + ".rc")
        try:
            if rc_file.exists():
                return (int(rc_file.read_text().strip() or 1), out_path.read_text(errors="replace"),
                        out_path.with_name(out_path.name + ".err").read_text(errors="replace"))
        finally:
            for suffix in ("", ".rc", ".err"):
                with contextlib.suppress(FileNotFoundError):
                    out_path.with_name(out_path.name + suffix).unlink()
        await asyncio.sleep(0.3)   # `open -W` occasionally returns before the helper ran: retry
    return 1, "", "helper não rodou"


async def front() -> str:
    rc, out, _ = await run_helper("front")
    return out.strip()


async def state(p) -> dict:
    rc, out, err = await run_helper("--app", p["bundle"], "state")
    if rc == 2:
        return {"running": 0}
    d = dict(kv.split("=", 1) for kv in out.split() if "=" in kv)
    return {k: (int(v) if v.isdigit() else v) for k, v in d.items()}


async def ax(p, *args, timeout=25):
    return await run_helper("--app", p["bundle"], *args, timeout=timeout)


def parse(dump: str):
    rows = []
    for line in dump.splitlines():
        parts = line.split("\t")
        if len(parts) >= 4 and parts[0].isdigit():
            rows.append((int(parts[0]), parts[1], parts[2], "\t".join(parts[3:]).replace("\\n", "\n")))
    return rows


def join_parts(parts):
    out = ""
    for p in parts:
        if not out:
            out = p
        elif out.endswith((" ", "\n")) or p.startswith((" ", ",", ".", ";", ":", ")", "!", "?")):
            out += p
        elif re.search(r"[.!?:]$", out) or p[:1].isupper() or p.startswith(("-", "•", "#")):
            out += "\n" + p
        else:
            out += p if out[-1:] in "(*`" else " " + p
    return out


def last_reply(p, rows):
    """(number of user messages, text of the last reply or None)."""
    users = sum(1 for d, r, l, v in rows if r == "AXHeading" and l.startswith(p["user_prefixes"]))
    idx = [i for i, (d, r, l, v) in enumerate(rows) if r == "AXHeading" and l.startswith(p["reply_prefixes"])]
    if not idx:
        return users, None
    i = idx[-1]
    depth, heading = rows[i][0], rows[i][2]
    parts = []
    for d, r, l, v in rows[i + 1:]:
        if d <= depth or r in ("AXToolbar", "AXButton", "AXCheckBox", "AXPopUpButton"):
            break
        if r == "AXStaticText" and v.strip() and v.strip() not in p["noise"] and not v.startswith(p["reply_prefixes"]):
            parts.append(v)
    text = join_parts(parts)
    head_text = heading.split(":", 1)[1].strip() if ":" in heading else ""
    if len(head_text) > len(text):          # (Claude) the heading carries the whole reply
        text = head_text
    return users, (text.strip() or None)


# ------------------------------------------------------------------ focus bookkeeping
def log_focus(entry: dict):
    with contextlib.suppress(Exception):
        with FOCUS_LOG.open("a") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")


async def restore_front(prev: str):
    if prev and prev != "?":
        subprocess.run(["open", "-b", prev], timeout=10)
        await asyncio.sleep(0.4)


async def ensure_window(p, focus: dict, deadline: float):
    """Make sure the app is running, un-minimized, un-hidden and its window reachable. Never activates it
    unless the window is invisible to Accessibility (then: prime once and give the focus back)."""
    st = await state(p)
    before_launch = focus["before"]
    if not st.get("running"):
        focus["launched"] = True
        subprocess.run(["open", "-g", "-a", p["path"], "--args", *p.get("launch_args", [])], timeout=15)
        await asyncio.sleep(1.0)
        await restore_front(before_launch)   # launching can raise the window once: give the focus back
        for _ in range(40):
            await asyncio.sleep(0.5)
            st = await state(p)
            if st.get("running"):
                break
        else:
            raise RuntimeError("não consegui abrir o app")
    if st.get("hidden"):
        await ax(p, "unhide")
    if st.get("minimized"):
        await ax(p, "unminimize")
    for _ in range(6):
        st = await state(p)
        if st.get("windows", 0) >= 1:
            return
        await asyncio.sleep(0.5)
    # window not visible to Accessibility: prime once (brief activation), then restore the previous app
    prev = focus["before"]
    focus["primed"] = True
    subprocess.run(["open", "-b", p["bundle"]], timeout=15)
    for _ in range(20):
        await asyncio.sleep(0.4)
        st = await state(p)
        if st.get("windows", 0) >= 1:
            break
    await restore_front(prev)
    if (await state(p)).get("windows", 0) < 1:
        raise RuntimeError("janela do app não está acessível (abra o app uma vez na tela do mini)")


# ------------------------------------------------------------------ public API
async def health(name: str) -> tuple[bool, str]:
    p = PROFILES[name]
    if not Path(p["path"]).exists():
        return False, f"{Path(p['path']).name} não instalado"
    try:
        st = await state(p)
    except Exception as e:
        return False, f"helper falhou: {e}"
    if not st.get("running"):
        return False, f"{Path(p['path']).name} não está aberto"
    if not st.get("trusted"):
        return False, "sem permissão de Acessibilidade (Ajustes > Privacidade e Segurança > Acessibilidade > Backroom Helper)"
    return True, ""


async def ask(name: str, query: str, timeout: float = 120.0, last_focus: dict | None = None) -> str:
    p = PROFILES[name]
    async with UI_LOCK:
        deadline = time.monotonic() + timeout
        before = await front()
        seen = {before}
        focus = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "app": name, "before": before}

        async def sample():
            f = await front()
            seen.add(f)
            return f

        try:
            await ensure_window(p, focus, deadline)

            # 1) new chat; wait for an empty conversation and a composer
            base_users = None
            for attempt in range(8):
                if time.monotonic() > deadline:
                    raise RuntimeError("timeout abrindo uma conversa nova")
                rc, _, _ = await ax(p, "press", *p["new_chat"])
                if rc not in (0, 1):
                    raise RuntimeError(f"não consegui abrir nova conversa (rc={rc})")
                await asyncio.sleep(1.0 if attempt == 0 else 1.5)
                rc, out, _ = await ax(p, "dump", *(["--root", p["root"]] if p["root"] else []))
                rows = parse(out)
                users, _ = last_reply(p, rows)
                has_box = any(r == "AXTextArea" for d, r, l, v in rows)
                if has_box and users == 0:
                    base_users = 0
                    break
            if base_users is None:
                raise RuntimeError("a conversa nova não abriu")

            # 2) the query, exactly, in the composer
            for _ in range(4):
                await ax(p, "setinput", query)
                await asyncio.sleep(0.4)
                rc, cur, _ = await ax(p, "getinput")
                if cur.rstrip("\n") == query.rstrip("\n") or cur.strip() == query.strip():
                    break
            else:
                raise RuntimeError("não consegui preencher o campo de mensagem")

            # 3) send (only this button is ever pressed). Apps update their internal state a moment after the
            #    text is set, so a press can be ignored: confirm the message really left and press again if not.
            await asyncio.sleep(0.8)
            sent = False
            for attempt in range(4):
                for _ in range(10):
                    rc, _, _ = await ax(p, "press", *p["send"])
                    if rc == 0:
                        break
                    await asyncio.sleep(0.5)
                else:
                    raise RuntimeError("não consegui apertar Enviar")
                for _ in range(6):
                    await asyncio.sleep(0.7)
                    rc, out, _ = await ax(p, "dump", *(["--root", p["root"]] if p["root"] else []))
                    rows = parse(out)
                    users, _ = last_reply(p, rows)
                    box = [v for d, r, l, v in rows if r == "AXTextArea"]
                    if users > base_users or (box and not box[0].strip()):
                        sent = True
                        break
                if sent:
                    break
            if not sent:
                raise RuntimeError("a mensagem não foi enviada")
            await sample()

            # 4) wait for the reply to finish streaming and stabilise
            last, stable, text = None, 0, None
            await asyncio.sleep(1.5)
            while time.monotonic() < deadline:
                await sample()
                rc_stop, _, _ = await ax(p, "has", *p["stop"])
                rc, out, _ = await ax(p, "dump", *(["--root", p["root"]] if p["root"] else []))
                users, text = last_reply(p, parse(out))
                if users > base_users and text and rc_stop != 0:
                    stable = stable + 1 if text == last else 0
                    if stable >= 2:
                        return text
                last = text
                await asyncio.sleep(1.0)
            if text:
                return text + "\n\n[aviso: resposta pode estar incompleta — timeout]"
            raise RuntimeError(f"timeout esperando a resposta ({p['path'].split('/')[-1]}; pode haver um pedido de aprovação na tela)")
        finally:
            after = await front()
            seen.add(after)
            focus["after"] = after
            focus["seen_during"] = sorted(seen)
            focus["target_ever_frontmost"] = p["bundle"] in seen and before != p["bundle"]
            if after != before and after == p["bundle"]:
                focus["restored"] = True
                await restore_front(before)
                focus["after_restore"] = await front()
            focus["ms"] = int((time.monotonic() - (deadline - timeout)) * 1000)
            log_focus(focus)
            if last_focus is not None:
                last_focus.update(focus)
