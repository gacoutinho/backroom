"""Backroom: where your AI bots meet in secret. MCP hub that lets one agent query the others like a search engine."""
import asyncio, contextlib, html, json, os, secrets, shutil, time
from pathlib import Path

import httpx, yaml
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from mcp.server.fastmcp import Context, FastMCP

import ax_chat
from mcp.server.transport_security import TransportSecuritySettings

ROOT = Path(__file__).parent
def env_opt(name: str) -> str | None:
    """Read BACKROOM_<name>, falling back to the legacy BOT_HUB_<name>."""
    return os.environ.get(f"BACKROOM_{name}") or os.environ.get(f"BOT_HUB_{name}") or None


SECRETS = Path(env_opt("SECRETS_DIR") or ROOT / ".secrets")
SANDBOX = ROOT / ".sandbox"          # diretório vazio, cwd do Claude CLI
SANDBOX.mkdir(exist_ok=True)
DEFAULT_TIMEOUT = 90.0
SYSTEM_NOTE = ("Você está sendo consultado por outro assistente como mecanismo de busca. "
               "Responda apenas com texto, de forma direta. Não use ferramentas.")


_CACHE: dict = {}


def _cached(path: Path, parse):
    """Re-read a config file only when it changed (mtime), not on every request."""
    try:
        mtime = path.stat().st_mtime_ns
    except FileNotFoundError:
        return parse(None)
    hit = _CACHE.get(path)
    if not hit or hit[0] != mtime:
        hit = _CACHE[path] = (mtime, parse(path.read_text()))
    return hit[1]


def load_env() -> dict:
    return _cached(SECRETS / ".env", _parse_env)


def _parse_env(text: str | None) -> dict:
    env = {}
    if text:
        for line in text.splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def load_token() -> str:
    if env_opt("TOKEN"):
        return env_opt("TOKEN").strip()
    return _cached(Path(env_opt("TOKEN_FILE") or SECRETS / "hub_token"), lambda t: (t or "").strip())


def load_bots() -> list[dict]:
    return _cached(ROOT / "bots.yaml", lambda t: yaml.safe_load(t)["bots"])


STATE: dict[str, dict] = {}   # name -> {active, reason, latency_ms, checked_at, last_error, model}


def find_claude(cfg) -> str | None:
    cands = [cfg.get("binary"), shutil.which("claude"), str(Path.home() / ".claude/local/claude"),
             "/opt/homebrew/bin/claude", "/usr/local/bin/claude"]
    for c in cands:
        if c and os.access(c, os.X_OK):
            return c
    return None


async def run_claude(cfg, query: str, timeout: float) -> str:
    binary = find_claude(cfg)
    if not binary:
        raise RuntimeError("binário claude não encontrado")
    # Sem ferramentas: --tools "" desativa todas; nenhum MCP; sem skills; sem sessão salva.
    args = [binary, "-p", "--output-format", "json", "--tools", "",
            "--disallowedTools", "Bash", "Edit", "Write", "NotebookEdit", "WebFetch", "WebSearch", "Task",
            "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence",
            "--permission-mode", "dontAsk", "--append-system-prompt", SYSTEM_NOTE]
    proc = await asyncio.create_subprocess_exec(
        *args, cwd=SANDBOX, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(query.encode()), timeout)
    except asyncio.TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        raise RuntimeError(f"timeout após {timeout:.0f}s") from None
    try:
        data = json.loads(out.decode() or "{}")
    except Exception:
        raise RuntimeError((err.decode() or out.decode())[:300] or f"saída inválida (rc={proc.returncode})") from None
    if data.get("is_error") or proc.returncode != 0:
        raise RuntimeError(str(data.get("result") or err.decode())[:300])
    return data.get("result", "")


async def check_claude(cfg, env):
    b = find_claude(cfg)
    if not b:
        return False, "Claude Code CLI não encontrado", None
    proc = await asyncio.create_subprocess_exec(b, "--version", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        await asyncio.wait_for(proc.communicate(), 10)
    except asyncio.TimeoutError:
        proc.kill()
        return False, "claude --version travou", None
    return proc.returncode == 0, ("" if proc.returncode == 0 else "claude --version falhou"), None


def _key(cfg, env):
    return env.get(cfg["key_env"]) or os.environ.get(cfg["key_env"]) if cfg.get("key_env") else None


async def check_openai_compat(cfg, env):
    key = _key(cfg, env)
    if cfg.get("key_env") and not key:
        return False, "missing key", None
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.get(cfg["base_url"].rstrip("/") + "/models", headers=headers)
    except Exception as e:
        return False, f"servidor inacessível ({type(e).__name__})", None
    if r.status_code != 200:
        return False, f"HTTP {r.status_code} em /models", None
    ids = [m["id"] for m in r.json().get("data", [])]
    model = cfg.get("model", "auto")
    if model == "auto":
        chat = [i for i in ids if "embed" not in i.lower()]
        if not chat:
            return False, "nenhum modelo de chat carregado", None
        model = chat[0]
    return True, "", model


async def check_anthropic(cfg, env):
    key = _key(cfg, env)
    if not key:
        return False, "missing key", None
    return True, "", cfg.get("model")


async def check_chat_app(cfg, env):
    ok, reason = await ax_chat.health(cfg["app"])
    return ok, reason, None


CHECKS = {"chat_app": check_chat_app, "claude_cli": check_claude, "openai_compat": check_openai_compat, "anthropic_api": check_anthropic}


async def run_openai_compat(cfg, query, timeout, env, model):
    key = _key(cfg, env)
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    async with httpx.AsyncClient(timeout=timeout) as c:
        r = await c.post(cfg["base_url"].rstrip("/") + "/chat/completions", headers=headers, json={
            "model": model, "messages": [{"role": "system", "content": SYSTEM_NOTE}, {"role": "user", "content": query}]})
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
    return r.json()["choices"][0]["message"]["content"]


async def run_anthropic(cfg, query, timeout, env, model):
    async with httpx.AsyncClient(timeout=timeout) as c:
        r = await c.post("https://api.anthropic.com/v1/messages", headers={
            "x-api-key": _key(cfg, env), "anthropic-version": "2023-06-01"}, json={
            "model": model, "max_tokens": 2048, "system": SYSTEM_NOTE, "messages": [{"role": "user", "content": query}]})
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
    return "".join(b.get("text", "") for b in r.json()["content"])


async def refresh_one(cfg, env):
    t = time.monotonic()
    ok, reason, model = await CHECKS[cfg["type"]](cfg, env)
    st = STATE.setdefault(cfg["name"], {})
    st.update(name=cfg["name"], label=cfg.get("label", cfg["name"]), active=ok, reason=reason,
              model=model, checked_at=time.time(), _model=model)
    st.setdefault("last_error", None)
    if st.get("latency_ms") is None:
        st["latency_ms"] = int((time.monotonic() - t) * 1000)  # latência do health check até haver uma consulta
    return st


HEALTH_TTL = 10.0          # seconds a health check is reused by list_bots / ask_bots
_refresh_lock = asyncio.Lock()


async def refresh_all(max_age: float = 0.0):
    """Health-check every bot (in parallel). With max_age, reuse results younger than that."""
    async with _refresh_lock:
        env, bots = load_env(), load_bots()
        stale = [b for b in bots if time.time() - STATE.get(b["name"], {}).get("checked_at", 0) >= max_age]
        await asyncio.gather(*(refresh_one(b, env) for b in stale))
    for b in bots:  # fallback: só ativo se o primário estiver inativo
        fb = b.get("fallback_for")
        if fb and STATE[b["name"]]["active"] and STATE.get(fb, {}).get("active"):
            STATE[b["name"]].update(active=False, reason=f"standby (fallback de {fb}, que está ativo)")
    return public_status()


def public_status():
    out = []
    for b in load_bots():
        s = STATE.get(b["name"])
        if s:
            out.append({k: v for k, v in s.items() if not k.startswith("_")})
    return out


async def ask_one(name: str, query: str, timeout: float):
    env = load_env()
    cfg = next((b for b in load_bots() if b["name"] == name), None)
    t = time.monotonic()
    res = {"bot": name, "answer": None, "error": None, "latency_ms": None}
    try:
        if not cfg:
            raise RuntimeError("bot desconhecido")
        if cfg["type"] == "chat_app":
            focus = {}
            res["answer"] = await ax_chat.ask(cfg.get("app", "claude"), query, timeout, focus, target=cfg.get("target"))
            res["focus"] = {k: focus.get(k) for k in ("before", "after", "seen_during", "target_ever_frontmost", "primed", "restored") if k in focus}
        elif cfg["type"] == "claude_cli":
            res["answer"] = await run_claude(cfg, query, timeout)
        elif cfg["type"] == "openai_compat":
            res["answer"] = await run_openai_compat(cfg, query, timeout, env, STATE[name]["_model"])
        else:
            res["answer"] = await run_anthropic(cfg, query, timeout, env, STATE[name]["_model"])
    except Exception as e:
        res["error"] = f"{type(e).__name__}: {e}" if not isinstance(e, RuntimeError) else str(e)
    res["latency_ms"] = int((time.monotonic() - t) * 1000)
    if name in STATE:
        STATE[name]["latency_ms"] = res["latency_ms"]
        STATE[name]["last_error"] = res["error"]
    return res


CALLER_HEADER = "x-backroom-caller"


def blocked_for(caller: str | None) -> set[str]:
    """Bots a caller may not reach (avoids loops, e.g. Claude.app asking itself)."""
    if not caller:
        return set()
    return {b["name"] for b in load_bots() if caller in (b.get("exclude_for_callers") or [])}


async def ask_bots(query: str, bots: list[str] | None = None, timeout_s: float | None = None,
                   caller: str | None = None):
    await refresh_all(HEALTH_TTL)
    cfgs = {b["name"]: b for b in load_bots()}
    blocked = blocked_for(caller)
    active = [s["name"] for s in public_status() if s["active"] and s["name"] not in blocked]
    broadcast = [n for n in active if cfgs.get(n, {}).get("in_all", True)]   # in_all: false = only when asked by name
    names = bots or broadcast

    def run(n):
        if n in blocked:
            return _const({"bot": n, "answer": None, "latency_ms": None,
                           "error": f"bloqueado para o chamador '{caller}' (evita loop)"})
        if n not in active:
            return _inactive(n)
        t = float(timeout_s or cfgs.get(n, {}).get("timeout_s") or DEFAULT_TIMEOUT)
        return ask_one(n, query, t)
    results = await asyncio.gather(*(run(n) for n in names))
    return {"query": query, "results": list(results)}


async def _const(v):
    return v


def caller_from_ctx(ctx: Context | None) -> str | None:
    try:
        return ctx.request_context.request.headers.get(CALLER_HEADER)
    except Exception:
        return None


async def _inactive(n):
    s = STATE.get(n)
    return {"bot": n, "answer": None, "latency_ms": None,
            "error": "inativo: " + s["reason"] if s else "bot desconhecido"}


MARKER = "[Backroom]"


def _label(name: str) -> str:
    return next((b.get("label", name) for b in load_bots() if b["name"] == name), name)


async def relay(question: str, to: list[str] | None, deliver_to: str | None, caller: str | None = None) -> dict:
    """Ask `to` bot(s) and post each answer into the chat of `deliver_to` (a desktop chat app), prefixed with
    "[Backroom] Resposta do <bot> para: <question>". Anti-loop: an answer is never delivered back to the bot that
    gave it, and a question that already carries the [Backroom] marker is not relayed again."""
    question = (question or "").strip()
    if MARKER in question:
        return {"question": question, "results": [], "error": "pergunta já marcada com [Backroom]; não repasso de novo (anti-loop)"}
    res = await ask_bots(question, to or None, caller=caller)
    deliveries = []
    if deliver_to:
        cfg = next((b for b in load_bots() if b["name"] == deliver_to), None)
        for r in res["results"]:
            d = {"from": r["bot"], "to": deliver_to, "delivered": False}
            if r["bot"] == deliver_to:
                d["error"] = "não entrego a resposta de um bot para ele mesmo (anti-loop)"
            elif not r.get("answer"):
                d["error"] = "sem resposta para entregar"
            elif not cfg or cfg.get("type") != "chat_app":
                d["error"] = f"'{deliver_to}' não é um app de chat instalado; não há conversa onde entregar"
            elif deliver_to in blocked_for(caller):
                d["error"] = f"bloqueado para o chamador '{caller}' (evita loop)"
            else:
                text = f"{MARKER} Resposta do {_label(r['bot'])} para: {question}\n\n{r['answer']}"
                try:
                    await ax_chat.deliver(cfg.get("app", "claude"), text, target=cfg.get("target"))
                    d["delivered"] = True
                except Exception as e:
                    d["error"] = str(e)
            deliveries.append(d)
    res["deliveries"] = deliveries
    return res


# ---------------- MCP ----------------
mcp = FastMCP("backroom", stateless_http=True, json_response=True,
              transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
              instructions="Consulta outros bots de IA (Claude, LM Studio, ...) como mecanismo de busca e devolve as respostas lado a lado.")


@mcp.tool()
async def list_bots() -> list[dict]:
    """Lista os bots configurados e se estão ativos (com o motivo quando inativos)."""
    return await refresh_all(HEALTH_TTL)


@mcp.tool(name="ask_bots")
async def ask_bots_mcp(query: str, bots: list[str] | None = None, ctx: Context = None) -> dict:
    """Envia a pergunta em paralelo a todos os bots ativos (ou só aos listados) e devolve as respostas lado a lado.
    O bot claude-app (o app do Claude instalado, com a memória e as conversas do dono) pode levar até ~2 min."""
    return await ask_bots(query, bots, caller=caller_from_ctx(ctx))



@mcp.tool()
async def ask_bot(bot: str, query: str, ctx: Context = None) -> dict:
    """Envia a pergunta a um único bot (por nome, ver list_bots). Ex.: bot="claude-app" fala com o app do Claude instalado."""
    r = await ask_bots(query, [bot], caller=caller_from_ctx(ctx))
    return r["results"][0]


@mcp.tool(name="relay")
async def relay_mcp(question: str, to: list[str] | None = None, deliver_to: str | None = None, ctx: Context = None) -> dict:
    """Pergunta a um ou mais bots (`to`, vazio = todos os ativos) e ENTREGA cada resposta na conversa do bot `deliver_to`
    (um app de chat instalado: claude-app, chatgpt-app ou grok), com o prefixo "[Backroom] Resposta do <bot> para: ...".
    Anti-loop: nunca entrega a resposta de um bot para ele mesmo."""
    return await relay(question, to, deliver_to, caller=caller_from_ctx(ctx))


# ---------------- App ----------------
@contextlib.asynccontextmanager
async def lifespan(app):
    async def loop():
        while True:
            with contextlib.suppress(Exception):
                await refresh_all()
            await asyncio.sleep(30)
    async with mcp.session_manager.run():
        task = asyncio.create_task(loop())
        yield
        task.cancel()


app = FastAPI(title="Backroom", lifespan=lifespan)


class Auth:
    """Exige 'Authorization: Bearer <token>' em /api e /mcp."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and (scope["path"].startswith("/api") or scope["path"].startswith("/mcp")):
            h = dict(scope["headers"]).get(b"authorization", b"").decode()
            if not (h.startswith("Bearer ") and secrets.compare_digest(h[7:], load_token())):
                await JSONResponse({"error": "unauthorized"}, status_code=401)(scope, receive, send)
                return
        await self.app(scope, receive, send)


@app.get("/", response_class=HTMLResponse)
async def index():
    if not STATE:
        await refresh_all()
    rows = []
    for s in public_status():
        if s["active"]:
            mark, extra = '<b style="color:#1a9c3c">● ativo</b>', ""
        else:
            mark, extra = '<b style="color:#888">● inativo</b>', html.escape(s["reason"] or "")
        lat = f'{s["latency_ms"]} ms' if s.get("latency_ms") is not None else "—"
        err = f' · último erro: {html.escape(s["last_error"])}' if s.get("last_error") else ""
        rows.append(f"<tr><td>{html.escape(s['label'])}<br><small>{html.escape(s['name'])}</small></td><td>{mark}</td>"
                    f"<td>{extra}{err}</td><td>{lat}</td></tr>")
    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta http-equiv="refresh" content="30">
<title>Backroom</title><style>body{{font:16px system-ui;margin:2rem auto;max-width:760px;padding:0 1rem;background:#111;color:#ddd}}
td,th{{padding:.5rem 1rem;text-align:left;border-bottom:1px solid #333}}small{{color:#888}}h1{{margin-bottom:.2rem;letter-spacing:.08em}}</style></head><body>
<h1>Backroom</h1><p><small>The first rule of the Backroom: nobody knows the bots meet here.</small></p><table><tr><th>Bot</th><th>Status</th><th>Motivo</th><th>Latência</th></tr>{''.join(rows)}</table>
<p><small>Atualiza a cada 30s · {time.strftime('%d/%m/%Y %H:%M:%S')}</small></p></body></html>"""


@app.get("/api/bots")
async def api_bots():
    return await refresh_all()


@app.post("/api/ask")
async def api_ask(body: dict, request: Request):
    query = (body.get("query") or "").strip()
    if not query:
        return JSONResponse({"error": "query vazio"}, status_code=400)
    return await ask_bots(query, body.get("bots"), body.get("timeout_s"), caller=request.headers.get(CALLER_HEADER))


@app.post("/api/relay")
async def api_relay(body: dict, request: Request):
    q = (body.get("question") or body.get("query") or "").strip()
    if not q:
        return JSONResponse({"error": "pergunta vazia"}, status_code=400)
    to = body.get("to")
    if isinstance(to, str):
        to = [to]
    return await relay(q, to, body.get("deliver_to"), caller=request.headers.get(CALLER_HEADER))


app.mount("/", mcp.streamable_http_app())   # serve /mcp
app = Auth(app)
