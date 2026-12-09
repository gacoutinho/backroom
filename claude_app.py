"""Adapter for the installed Claude desktop app (macOS).

How it works (no private APIs, no cookies): it drives the app's own UI.
  1. Opens a fresh chat with the app's deep link  claude://claude.ai/new?q=<query>
     (the app pre-fills the prompt box; nothing is sent yet).
  2. Makes sure the prompt box holds exactly the query, then presses the app's "Send" button
     through the macOS Accessibility API (helper/claude_ax).
  3. Waits until the "Stop response" button is gone and the reply is stable.
  4. Reads the last reply from the accessibility tree and returns it as text.

It never presses anything except "Send" (and reads the screen), so any tool or computer-action
approval inside Claude stays with the human. Requests are serialized: there is one UI.
"""
import asyncio, contextlib, os, re, subprocess, tempfile, time, urllib.parse, uuid
from pathlib import Path

ROOT = Path(__file__).parent
# The helper runs as its own app ("Backroom Helper.app", launched with `open`), so macOS asks
# for Accessibility permission for that app only, not for Python as a whole.
APP = ROOT / "helper" / "app" / "Backroom Helper.app"
BUILD = ROOT / "helper" / "build.sh"
LOCK = asyncio.Lock()

SEND = ["Enviar mensagem", "Send message", "Send Message"]
STOP = ["Interromper resposta", "Stop response", "Stop Response", "Parar resposta"]
REPLY_PREFIXES = ("O Claude respondeu:", "Claude responded:", "Claude said:")
USER_PREFIXES = ("Você disse:", "You said:")
NOISE = {"agora", "now", "O Claude é uma IA e pode cometer erros.", "Claude is AI and can make mistakes."}


def ensure_helper() -> Path:
    # Build once only: macOS ties the Accessibility grant to this exact build.
    if not (APP / "Contents" / "MacOS" / "claude_ax").exists():
        subprocess.run([str(BUILD)], check=True, capture_output=True, timeout=300)
    return APP


async def ax(*args, timeout=20) -> tuple[int, str, str]:
    out_path = Path(tempfile.gettempdir()) / f"backroom-ax-{uuid.uuid4().hex}"
    proc = await asyncio.create_subprocess_exec(
        "open", "-g", "-n", "-W", "-a", str(ensure_helper()), "--args", *args, "--out", str(out_path),
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
    try:
        _, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        return 124, "", "ax helper timeout"
    try:
        rc = int((out_path.with_name(out_path.name + ".rc")).read_text().strip() or 1)
        out = out_path.read_text(errors="replace")
        e = out_path.with_name(out_path.name + ".err").read_text(errors="replace")
    except FileNotFoundError:
        return 1, "", "helper não rodou: " + err.decode(errors="replace")[:200]
    finally:
        for suffix in ("", ".rc", ".err"):
            with contextlib.suppress(FileNotFoundError):
                out_path.with_name(out_path.name + suffix).unlink()
    return rc, out, e


def parse(dump: str) -> list[tuple[int, str, str, str]]:
    rows = []
    for line in dump.splitlines():
        p = line.split("\t")
        if len(p) >= 4 and p[0].isdigit():
            rows.append((int(p[0]), p[1], p[2], "\t".join(p[3:]).replace("\\n", "\n")))
    return rows


def last_reply(rows) -> tuple[int, str | None]:
    """(number of user messages, text of the last Claude reply or None)."""
    users = sum(1 for d, r, l, v in rows if r == "AXHeading" and l.startswith(USER_PREFIXES))
    idx = [i for i, (d, r, l, v) in enumerate(rows) if r == "AXHeading" and l.startswith(REPLY_PREFIXES)]
    if not idx:
        return users, None
    i = idx[-1]
    depth, heading = rows[i][0], rows[i][2]
    parts = []
    for d, r, l, v in rows[i + 1:]:
        if d <= depth or (r == "AXToolbar"):
            break
        if r == "AXStaticText" and v.strip() and v.strip() not in NOISE and not v.startswith(REPLY_PREFIXES):
            parts.append(v)
    text = join_parts(parts)
    head_text = heading.split(":", 1)[1].strip() if ":" in heading else ""
    if len(head_text) > len(text):  # the heading carries the whole reply as one string
        text = head_text
    return users, text.strip() or None


def join_parts(parts: list[str]) -> str:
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


_PROMPTED = False


async def health() -> tuple[bool, str]:
    global _PROMPTED
    if not Path("/Applications/Claude.app").exists():
        return False, "Claude.app não instalado"
    rc, out, err = await ax("main", timeout=10)
    if rc == 2:
        return False, "Claude.app não está aberto"
    if rc == 3:
        if "trusted" in err:
            if not _PROMPTED:  # ask macOS once to show the Accessibility permission prompt
                _PROMPTED = True
                await ax("trusted", timeout=10)
            return False, "sem permissão de Acessibilidade (Ajustes > Privacidade e Segurança > Acessibilidade)"
        return True, ""  # running and controllable; the deep link opens a window when asked
    if rc != 0:
        return False, f"helper falhou (rc={rc}) {err.strip()[:80]}"
    return True, ""


async def ask(query: str, timeout: float = 120.0, project: str | None = None, conversation: str | None = None) -> str:
    async with LOCK:
        deadline = time.monotonic() + timeout
        q = urllib.parse.quote(query, safe="")
        if conversation:
            url = f"claude://claude.ai/chat/{urllib.parse.quote(conversation)}?q={q}"
        elif project:
            url = f"claude://claude.ai/project/{urllib.parse.quote(project)}?q={q}"
        else:
            url = f"claude://claude.ai/new?q={q}"
        base_users = None
        subprocess.run(["open", "-g", url], check=True, timeout=15)

        # 1) wait for the conversation page, then put exactly the query in the prompt box
        #    (the deep link appends to any leftover draft, so we overwrite it via Accessibility)
        fresh = not (conversation or project)
        await asyncio.sleep(1.0)
        while True:
            if time.monotonic() > deadline:
                raise RuntimeError("timeout esperando o Claude.app abrir a conversa")
            rc, out, err = await ax("main")
            rows = parse(out)
            users, _ = last_reply(rows)
            box = [v for d, r, l, v in rows if r == "AXTextArea"]
            if box and (not fresh or users == 0):
                if box[0].strip() != query.strip():
                    await ax("setinput", query)
                    await asyncio.sleep(0.4)
                    continue
                base_users = users
                break
            await asyncio.sleep(0.5)

        # 2) send
        for _ in range(10):
            rc, out, err = await ax("press", *SEND)
            if rc == 0:
                break
            await asyncio.sleep(0.5)
        else:
            raise RuntimeError("não consegui apertar Enviar no Claude.app")

        # 3) wait for the reply to finish streaming
        last, stable, text = None, 0, None
        await asyncio.sleep(1.5)
        while time.monotonic() < deadline:
            rc_stop, _, _ = await ax("has", *STOP)
            rc, out, err = await ax("main")
            users, text = last_reply(parse(out))
            if users > (base_users or 0) and text and rc_stop != 0:
                stable = stable + 1 if text == last else 0
                if stable >= 2:
                    return text
            last = text
            await asyncio.sleep(1.0)
        if text:
            return text + "\n\n[aviso: resposta pode estar incompleta — timeout]"
        raise RuntimeError("timeout esperando a resposta do Claude.app (pode estar pedindo aprovação na tela)")
