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
never presses approval buttons, connectors or anything else, and requests to the same app are
serialized with a lock (one UI per app); different apps run in parallel.
"""
import asyncio, contextlib, json, re, subprocess, tempfile, time, uuid
from pathlib import Path

ROOT = Path(__file__).parent
APP = ROOT / "helper" / "app" / "Backroom Helper.app"
BUILD = ROOT / "helper" / "build.sh"
FOCUS_LOG = ROOT / "focus.log"
LOCKS: dict[str, asyncio.Lock] = {}   # one UI at a time PER APP (Claude and ChatGPT may run in parallel)

PROFILES = {
    "claude": dict(
        bundle="com.anthropic.claudefordesktop", path="/Applications/Claude.app",
        launch_args=["--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows",
                     "--disable-features=CalculateNativeWinOcclusion"],
        root="Painel principal|Main panel|Main content",
        new_chat=["Criar", "New chat", "Nova conversa", "Nova sessão"],
        send=["Enviar mensagem", "Send message", "Send Message"],
        stop=["Interromper resposta", "Stop response", "Stop Response", "Parar resposta"],
        done=["Resposta ruim", "Bad response", "Tentar novamente", "Retry"],      # reply action bar: shown only when finished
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
        done=["Read aloud", "Ler em voz alta", "Feedback"],
        reply_prefixes=("ChatGPT said:", "O ChatGPT disse:", "ChatGPT disse:"),
        user_prefixes=("You said:", "Você disse:"),
        noise={"Latest response", "Response complete", "Última resposta"},
    ),
    "grokbot": dict(
        # The Grok Bot desktop app (it hosts the calling agent too, so it gets extra guards in _ask_sand).
        kind="sand", bundle="com.anysphere.sand", path="/Applications/Grok Bot.app",
        launch_args=[], root=None, lock_wait=5,
        send=["Send message"], stop=[], done=[], new_chat=[],
        reply_prefixes=(), user_prefixes=(), noise=set(),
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
    """Bundle id of the frontmost app (LaunchServices; ~10 ms, no helper process needed)."""
    try:
        asn = (await _run("lsappinfo", "front")).strip()
        out = await _run("lsappinfo", "info", "-only", "bundleid", asn)
        m = re.search(r'"CFBundleIdentifier"="([^"]+)"', out)
        if m:
            return m.group(1)
    except Exception:
        pass
    rc, out, _ = await run_helper("front")
    return out.strip() or "?"


async def _run(*cmd) -> str:
    proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    out, _ = await asyncio.wait_for(proc.communicate(), 5)
    return out.decode(errors="replace")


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



PRESSABLE = {"AXButton", "AXPopUpButton", "AXLink", "AXCheckBox", "AXRadioButton", "AXMenuItem", "AXMenuButton"}


def matches(label: str, specs) -> bool:
    """Same matching as the helper's `press`: exact, "~prefix" or "^substring"."""
    for sp in specs:
        if sp.startswith("~"):
            if label.startswith(sp[1:]):
                return True
        elif sp.startswith("^"):
            if sp[1:] in label:
                return True
        elif label == sp:
            return True
    return False


class Snap:
    """One parsed accessibility dump: everything the adapter needs from a single helper call."""
    def __init__(self, p, out: str):
        rows = parse(out)
        self.users, self.text = last_reply(p, rows)
        box = [v for d, r, l, v in rows if r == "AXTextArea"]
        self.has_box = bool(box)
        self.box = box[0] if box else None
        self.streaming = any(r in PRESSABLE and matches(l, p["stop"]) for d, r, l, v in rows)
        self.done = any(r in PRESSABLE and matches(l, p["done"]) for d, r, l, v in rows)


async def snap(p) -> Snap:
    rc, out, _ = await ax(p, "dump", *(["--root", p["root"]] if p["root"] else []))
    return Snap(p, out)


# ------------------------------------------------------------------ focus bookkeeping
def log_focus(entry: dict):
    with contextlib.suppress(Exception):
        with FOCUS_LOG.open("a") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")


async def restore_front(prev: str):
    if prev and prev != "?":
        subprocess.run(["open", "-b", prev], timeout=10)
        await asyncio.sleep(0.4)


async def ensure_window(p, focus: dict):
    """Make sure the app is running, un-minimized, un-hidden and its window reachable. Never activates it
    unless the window is invisible to Accessibility (then: prime once and give the focus back)."""
    st = await state(p)
    if not st.get("running"):
        focus["launched"] = True
        subprocess.run(["open", "-g", "-a", p["path"], "--args", *p.get("launch_args", [])], timeout=15)
        await asyncio.sleep(1.0)
        await restore_front(focus["before"])   # launching can raise the window once: give the focus back
        for _ in range(60):
            await asyncio.sleep(0.4)
            st = await state(p)
            if st.get("running"):
                break
        else:
            raise RuntimeError("não consegui abrir o app")
    if st.get("hidden"):
        await ax(p, "unhide")
        st = await state(p)
    if st.get("minimized"):
        await ax(p, "unminimize")
        st = await state(p)
    for _ in range(6):
        if st.get("windows", 0) >= 1:
            return
        await asyncio.sleep(0.4)
        st = await state(p)
    if p.get("kind") == "sand":
        raise RuntimeError("janela do Grok Bot não está acessível (abra o app uma vez na tela do mini)")
    # window not visible to Accessibility: prime once (brief activation), then restore the previous app
    prev = focus["before"]
    focus["primed"] = True
    subprocess.run(["open", "-b", p["bundle"]], timeout=15)
    for _ in range(25):
        await asyncio.sleep(0.3)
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


async def _press_send(p, base_users: int) -> None:
    """Press Send until the message has really left (apps update their state a moment after the text is set,
    so a press can be ignored). Only the Send button is ever pressed."""
    for attempt in range(5):
        rc, _, _ = await ax(p, "press", *p["send"])
        for i in range(8):
            if rc == 0 or i > 0:
                await asyncio.sleep(0.12 if i == 0 else 0.2)
            sn = await snap(p)
            if sn.users > base_users or (sn.box is not None and not sn.box.strip()):
                return
            if rc != 0:
                break          # button not there yet: press again
        await asyncio.sleep(0.15)
    raise RuntimeError("a mensagem não foi enviada")


# ------------------------------------------------------------------ Grok Bot app ("sand")
_SAND_TS = re.compile(r"^(.+) (\d{1,2}:\d{2}:\d{2}\s?[AP]M)$")
_SAND_CLOCK = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?\s?[AP]M$")


class SandSnap:
    """Parsed accessibility dump of the Grok Bot window: selected chat, messages, composer and busy state."""
    def __init__(self, rows):
        self.rows = rows
        self.heading = next((l for d, r, l, v in rows if r == "AXHeading"), "")
        self.box = next((v for d, r, l, v in rows if r == "AXTextArea" and l == "Prompt"), None)
        self.has_box = self.box is not None
        # a draft in progress: text, an attachment list or a reply-to in the composer
        self.draft = bool((self.box or "").strip()) or any(
            (r == "AXList" and l == "Attachments") or (r == "AXButton" and l == "Cancel reply") for d, r, l, v in rows)
        # "<bot> is working" status text. It also appears for OTHER bots in the sidebar, so only the open chat counts.
        self.working = any(r == "AXStaticText" and v.strip() == f"{self.heading} is working" for d, r, l, v in rows)
        # messages: groups labelled "<author> <h:mm:ss AM>"
        self.blocks, i = [], 0
        while i < len(rows):
            d, r, l, v = rows[i]
            m = _SAND_TS.match(l) if r == "AXGroup" else None
            if not m:
                i += 1
                continue
            j = i + 1
            while j < len(rows) and rows[j][0] > d:
                j += 1
            self.blocks.append((m.group(1), m.group(2), self._text(m.group(1), rows[i + 1:j])))
            i = j
        yous = [b for b in self.blocks if b[0] == "You"]
        self.n_you = len(yous)
        self.last_you = yous[-1] if yous else None
        k = max((n for n, b in enumerate(self.blocks) if b[0] == "You"), default=-1)
        replies = [b[2] for b in self.blocks[k + 1:] if b[2]]
        self.text = "\n\n".join(replies) or None

    @staticmethod
    def _text(author, content):
        out, base, marker = "", None, False
        for d, r, l, v in content:
            if r == "AXListMarker":
                out += "\n" + v.strip() + " "
                marker = True
            elif r == "AXStaticText" and v.strip() and v.strip() != author and not _SAND_TS.match(v.strip()) and not _SAND_CLOCK.match(v.strip()):
                if base is None:
                    base = d
                if not out or marker or out.endswith((" ", "\n")) or v.startswith((" ", ",", ".", ";", ":", ")", "!", "?")):
                    out += v
                elif d == base:
                    out += "\n" + v
                else:
                    out += v if out[-1:] in "(*`" else " " + v
                marker = False
        return out.strip()


def _sand_chats(rows):
    """Sidebar chats: [(name, tags, label)] from buttons labelled 'Name, tag, tag'."""
    out = []
    for d, r, l, v in rows:
        if r == "AXButton" and d in (16, 19) and v == "" and l:
            name, *tags = [x.strip() for x in l.split(", ")]
            out.append((name, tags, l))
    return out


async def _sand_snap(p) -> SandSnap:
    rc, out, _ = await ax(p, "dump")
    return SandSnap(parse(out))


async def _ask_sand(p, query: str, deadline: float, target: str | None) -> str:
    """Send `query` into one chat of the Grok Bot app and read the answer.

    Guards (this app hosts the caller itself): refuses if the target chat is busy (an agent that is working
    would never see the question in time; this is also the anti-loop), or if the composer holds a draft."""
    sn = await _sand_snap(p)
    if not sn.has_box:
        raise RuntimeError("não achei o campo de mensagem do Grok Bot (abra um bot na tela do mini)")
    chats = _sand_chats(sn.rows)
    want = (target or "main").strip()
    if want.lower() == "main":
        pick = next((c for c in chats if "Main Bot" in c[1]), None)
    else:
        pick = next((c for c in chats if c[0] == want or c[0].startswith(want)), None)
    if not pick:
        raise RuntimeError(f"bot de destino '{want}' não encontrado na lista do Grok Bot")
    # NOTE: the sidebar "Working" tag is NOT used: it stays on after the bot has finished (seen stale at 19:27 while the
    # chat itself showed no "is working" text). The in-chat indicator below (sn.working) is the reliable signal.
    prev_heading = sn.heading
    switched = False
    if sn.heading != pick[0]:
        await ax(p, "press", "~" + pick[0])
        for _ in range(20):
            await asyncio.sleep(0.15)
            sn = await _sand_snap(p)
            if sn.heading == pick[0] and sn.has_box:
                break
        else:
            raise RuntimeError("não consegui abrir o bot de destino")
        switched = True
    try:
        if sn.working:
            raise RuntimeError(f"o bot '{pick[0]}' está trabalhando agora; não envio a pergunta (anti-loop)")
        if sn.draft:
            raise RuntimeError("há um rascunho em andamento no campo de mensagem do Grok Bot; não vou sobrescrever")
        base = (sn.n_you, sn.last_you[1] if sn.last_you else None)
        for _ in range(4):
            await ax(p, "setinput", query)
            rc, cur, _ = await ax(p, "getinput")
            if cur.strip() == query.strip():
                break
            await asyncio.sleep(0.2)
        else:
            raise RuntimeError("não consegui preencher o campo de mensagem")
        sent = False
        for _ in range(5):
            await ax(p, "press", *p["send"])
            for _ in range(8):
                await asyncio.sleep(0.25)
                sn = await _sand_snap(p)
                if sn.last_you and (sn.n_you, sn.last_you[1]) != base and sn.last_you[2].strip().startswith(query.strip()[:60]):
                    sent = True
                    break
            if sent:
                break
        if not sent:
            await ax(p, "setinput", "")          # do not leave our text sitting in the composer
            raise RuntimeError("a mensagem não foi enviada")
        last, stable, text = None, 0, None
        while time.monotonic() < deadline:
            sn = await _sand_snap(p)
            text = sn.text
            if text and not sn.working:
                stable = stable + 1 if text == last else 0
                if stable >= 3:
                    return text
            else:
                stable = 0
            last = text
            await asyncio.sleep(0.4)
        if text:
            return text + "\n\n[aviso: resposta pode estar incompleta — timeout]"
        raise RuntimeError("timeout esperando a resposta do Grok Bot")
    finally:
        if switched and prev_heading:
            with contextlib.suppress(Exception):
                await ax(p, "press", "~" + prev_heading)       # give the user back the chat they were looking at



def _same_text(a: str, b: str) -> bool:
    """Compare composer contents ignoring whitespace differences (apps re-flow line breaks)."""
    return " ".join((a or "").split()) == " ".join((b or "").split())


async def _deliver_sand(p, text: str, target: str | None) -> None:
    """Post `text` into the target chat of the Grok Bot app and confirm it shows up as a user message. Does not wait
    for a reply."""
    sn = await _sand_snap(p)
    if not sn.has_box:
        raise RuntimeError("não achei o campo de mensagem do Grok Bot (abra um bot na tela do mini)")
    chats = _sand_chats(sn.rows)
    want = (target or "main").strip()
    if want.lower() == "main":
        pick = next((c for c in chats if "Main Bot" in c[1]), None)
    else:
        pick = next((c for c in chats if c[0] == want or c[0].startswith(want)), None)
    if not pick:
        raise RuntimeError(f"bot de destino '{want}' não encontrado na lista do Grok Bot")
    prev_heading = sn.heading
    switched = False
    if sn.heading != pick[0]:
        await ax(p, "press", "~" + pick[0])
        for _ in range(20):
            await asyncio.sleep(0.15)
            sn = await _sand_snap(p)
            if sn.heading == pick[0] and sn.has_box:
                break
        else:
            raise RuntimeError("não consegui abrir o bot de destino")
        switched = True
    try:
        if sn.draft:
            raise RuntimeError("há um rascunho em andamento no campo de mensagem do Grok Bot; não vou sobrescrever")
        base = (sn.n_you, sn.last_you[1] if sn.last_you else None)
        for _ in range(4):
            await ax(p, "setinput", text)
            rc, cur, _ = await ax(p, "getinput")
            if cur.strip() == text.strip():
                break
            await asyncio.sleep(0.2)
        else:
            raise RuntimeError("não consegui preencher o campo de mensagem")
        for _ in range(5):
            await ax(p, "press", *p["send"])
            for _ in range(8):
                await asyncio.sleep(0.25)
                sn = await _sand_snap(p)
                if sn.last_you and (sn.n_you, sn.last_you[1]) != base and sn.last_you[2].strip().startswith(text.strip()[:60]):
                    return
        await ax(p, "setinput", "")
        raise RuntimeError("a mensagem não foi enviada")
    finally:
        if switched and prev_heading:
            with contextlib.suppress(Exception):
                await ax(p, "press", "~" + prev_heading)


async def deliver(name: str, text: str, target: str | None = None) -> None:
    """Post `text` into the CURRENT conversation of a desktop chat app (no new chat) and confirm it was sent.
    Unlike ask(), it does not wait for the app to answer."""
    p = PROFILES[name]
    lock = LOCKS.setdefault(name, asyncio.Lock())
    if p.get("lock_wait"):
        try:
            await asyncio.wait_for(lock.acquire(), p["lock_wait"])
        except asyncio.TimeoutError:
            raise RuntimeError("Grok Bot ocupado com outra consulta do Backroom (anti-loop)") from None
    else:
        await lock.acquire()
    try:
        focus = {"before": await front()}
        await ensure_window(p, focus)
        if p.get("kind") == "sand":
            return await _deliver_sand(p, text, target)
        sn = await snap(p)
        if not sn.has_box:
            raise RuntimeError("não achei o campo de mensagem")
        if sn.box and sn.box.strip():
            raise RuntimeError("há um rascunho no campo de mensagem; não vou sobrescrever")
        base_users = sn.users
        for _ in range(4):
            await ax(p, "setinput", text)
            rc, cur, _ = await ax(p, "getinput")
            if _same_text(cur, text):
                break
            await asyncio.sleep(0.2)
        else:
            raise RuntimeError("não consegui preencher o campo de mensagem")
        await _press_send(p, base_users)
    finally:
        lock.release()


async def ask(name: str, query: str, timeout: float = 120.0, last_focus: dict | None = None, target: str | None = None) -> str:
    p = PROFILES[name]
    lock = LOCKS.setdefault(name, asyncio.Lock())
    if p.get("lock_wait"):                  # apps that must never queue behind themselves (loop guard)
        try:
            await asyncio.wait_for(lock.acquire(), p["lock_wait"])
        except asyncio.TimeoutError:
            raise RuntimeError("Grok Bot ocupado com outra consulta do Backroom (anti-loop)") from None
    else:
        await lock.acquire()
    try:
        t0 = time.monotonic()
        deadline = t0 + timeout
        before = await front()
        seen = {before}
        focus = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "app": name, "before": before}

        async def sampler():                       # who is frontmost while we work? (cheap, off the critical path)
            while True:
                with contextlib.suppress(Exception):
                    seen.add(await front())
                await asyncio.sleep(0.25)
        sampling = asyncio.create_task(sampler())

        try:
            await ensure_window(p, focus)
            if p.get("kind") == "sand":
                return await _ask_sand(p, query, deadline, target)

            # 1) an empty conversation with a composer (press New chat only if the current one is not empty)
            sn = await snap(p)
            if not (sn.has_box and sn.users == 0):
                for attempt in range(10):
                    if time.monotonic() > deadline:
                        raise RuntimeError("timeout abrindo uma conversa nova")
                    rc, _, _ = await ax(p, "press", *p["new_chat"])
                    if rc not in (0, 1):
                        raise RuntimeError(f"não consegui abrir nova conversa (rc={rc})")
                    for _ in range(8):
                        await asyncio.sleep(0.15)
                        sn = await snap(p)
                        if sn.has_box and sn.users == 0:
                            break
                    if sn.has_box and sn.users == 0:
                        break
                else:
                    raise RuntimeError("a conversa nova não abriu")
            base_users = 0

            # 2) the query, exactly, in the composer
            for _ in range(4):
                await ax(p, "setinput", query)
                rc, cur, _ = await ax(p, "getinput")
                if cur.strip() == query.strip():
                    break
                await asyncio.sleep(0.2)
            else:
                raise RuntimeError("não consegui preencher o campo de mensagem")

            # 3) send, confirmed
            await _press_send(p, base_users)

            # 4) poll until the reply stopped streaming and is stable
            last, stable, text = None, 0, None
            while time.monotonic() < deadline:
                sn = await snap(p)
                text = sn.text
                if sn.users > base_users and text and not sn.streaming:
                    stable = stable + 1 if text == last else 0
                    if stable >= (1 if sn.done else 2):    # the action bar is a second "finished" signal
                        return text
                else:
                    stable = 0
                last = text
                await asyncio.sleep(0.15)
            if text:
                return text + "\n\n[aviso: resposta pode estar incompleta — timeout]"
            raise RuntimeError(f"timeout esperando a resposta ({p['path'].split('/')[-1]}; pode haver um pedido de aprovação na tela)")
        finally:
            sampling.cancel()
            after = await front()
            seen.add(after)
            focus["after"] = after
            focus["seen_during"] = sorted(seen)
            focus["target_ever_frontmost"] = p["bundle"] in seen and before != p["bundle"]
            if after != before and after == p["bundle"]:
                focus["restored"] = True
                await restore_front(before)
                focus["after_restore"] = await front()
            focus["ms"] = int((time.monotonic() - t0) * 1000)
            log_focus(focus)
            if last_focus is not None:
                last_focus.update(focus)
    finally:
        lock.release()
