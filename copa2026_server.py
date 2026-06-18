#!/usr/bin/env python3
"""
Servidor Copa 2026 — com análise histórica e proxy para API Anthropic
"""

import http.server, socketserver, subprocess, threading
import time, os, json, shutil, re, tempfile
from datetime import datetime
from collections import defaultdict
from urllib.request import urlopen, Request
from urllib.error import URLError, HTTPError
import urllib.parse

PORT      = int(os.environ.get("PORT", 8080))   # Railway/Render injetam a porta via env.
BASE_DIR  = os.path.dirname(os.path.abspath(__file__))
DATA_DIR  = os.path.join(BASE_DIR, "data")
INTERVAL  = 30 * 60

REPOS = {
    "worldcup":       ("https://github.com/openfootball/worldcup.json.git",  os.path.join(BASE_DIR, "repo_worldcup")),
    "internationals": ("https://github.com/openfootball/internationals.git", os.path.join(BASE_DIR, "repo_internationals")),
}

# ── Análise via Claude CLI (usa sua assinatura, não a API paga) ─────────────
# Resolve o binário do Claude Code. Tenta o PATH e cai no caminho padrão.
CLAUDE_BIN = shutil.which("claude") or r"C:\Users\gabri\.local\bin\claude.exe"
CLAUDE_MODEL = "sonnet"          # alias aceito pela CLI (sonnet | opus | haiku)
CLAUDE_TIMEOUT = 180             # segundos
# ──────────────────────────────────────────────────────────────────────────

os.makedirs(DATA_DIR, exist_ok=True)

def log(msg):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)

# ── GIT ────────────────────────────────────────────────────────────────────
def git_sync(name, url, repo_dir):
    if not os.path.isdir(os.path.join(repo_dir, ".git")):
        log(f"📥 Clonando {name}...")
        r = subprocess.run(["git", "clone", "--depth=1", url, repo_dir],
                           capture_output=True, text=True)
        if r.returncode != 0:
            log(f"❌ Erro ao clonar {name}: {r.stderr.strip()}")
            return False
        log(f"✅ {name} clonado.")
        return True
    else:
        before = subprocess.check_output(["git","-C",repo_dir,"rev-parse","HEAD"],text=True).strip()
        subprocess.run(["git","-C",repo_dir,"pull","origin","master","--ff-only"],
                       capture_output=True, text=True)
        after = subprocess.check_output(["git","-C",repo_dir,"rev-parse","HEAD"],text=True).strip()
        if before != after:
            log(f"🔄 {name} atualizado ({before[:7]}→{after[:7]})")
            return True
        return False

# ── PARSE .TXT ─────────────────────────────────────────────────────────────
# Os arquivos do openfootball/internationals usam cabeçalhos de data
# (ex.: "Sat Jan 18") seguidos das partidas indentadas; o ano vem do arquivo.
_MONTHS = {"Jan":1,"Feb":2,"Mar":3,"Apr":4,"May":5,"Jun":6,
           "Jul":7,"Aug":8,"Sep":9,"Oct":10,"Nov":11,"Dec":12}
_DATE_HDR  = re.compile(r'^[A-Z][a-z]{2}\s+([A-Z][a-z]{2})\s+(\d{1,2})$')
_MATCH_ROW = re.compile(r'^(.+?)\s+(\d+)-(\d+)\s+(.+?)(?:\s+@.*)?$')

def parse_internationals_txt(path):
    matches = []
    ym = re.search(r'(\d{4})', os.path.basename(path))
    year = ym.group(1) if ym else None
    if not year:
        return matches
    cur_date = None
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            for line in f:
                s = line.strip()
                if not s or s[0] in "#=":
                    continue
                hdr = _DATE_HDR.match(s)
                if hdr:
                    mon = _MONTHS.get(hdr.group(1))
                    if mon:
                        cur_date = f"{year}-{mon:02d}-{int(hdr.group(2)):02d}"
                    continue
                if not cur_date:
                    continue
                row = _MATCH_ROW.match(s)
                if row:
                    matches.append({
                        "date": cur_date,
                        "team1": row.group(1).strip(),
                        "score": {"ft": [int(row.group(2)), int(row.group(3))]},
                        "team2": row.group(4).strip(),
                    })
    except Exception:
        pass
    return matches

def build_team_history(repo_int):
    log("📊 Processando histórico de partidas internacionais...")
    team_matches = defaultdict(list)
    all_intl = []
    cutoff = "2020-01-01"
    for root, dirs, files in os.walk(repo_int):
        for fname in files:
            if not fname.endswith(".txt"): continue
            # Pula arquivos cujo ano no nome é anterior a 2020 (otimização).
            ym = re.search(r'(\d{4})', fname)
            if ym and int(ym.group(1)) < 2020:
                continue
            for m in parse_internationals_txt(os.path.join(root, fname)):
                if m["date"] >= cutoff:
                    team_matches[m["team1"]].append(m)
                    team_matches[m["team2"]].append(m)
                    all_intl.append(m)
    result = {}
    for team, ms in team_matches.items():
        ms.sort(key=lambda x: x["date"], reverse=True)
        result[team] = ms[:30]
    log(f"✅ Histórico processado: {len(result)} seleções")
    return result, all_intl

def build_worldcup_history(repo_wc):
    log("🏆 Processando histórico de Copas do Mundo...")
    wc_history = defaultdict(list)
    wc_agg = defaultdict(lambda: {"goal_types": {"normal": 0, "penalty": 0, "owngoal": 0},
                                  "goals_by_half": {"first": 0, "second": 0}})
    wc_raw = []
    for entry in os.scandir(repo_wc):
        if not entry.is_dir(): continue
        wc_json = os.path.join(entry.path, "worldcup.json")
        if not os.path.exists(wc_json): continue
        try:
            with open(wc_json, encoding="utf-8") as f:
                data = json.load(f)
            for m in (data.get("matches") or []):
                t1, t2 = m.get("team1",""), m.get("team2","")
                score = m.get("score", {}) or {}
                sc = score.get("ft")
                if not (t1 and t2 and sc): continue
                date, rnd = m.get("date",""), m.get("round","")
                wc_history[t1].append({"year":entry.name,"opponent":t2,"scored":sc[0],"conceded":sc[1],"date":date,"round":rnd})
                wc_history[t2].append({"year":entry.name,"opponent":t1,"scored":sc[1],"conceded":sc[0],"date":date,"round":rnd})
                wc_raw.append({"d":date,"a":t1,"b":t2,"s":[sc[0],sc[1]],"c":"wc","y":entry.name})
                # Gols por tempo (derivado de ht/ft) — dado real.
                ht = score.get("ht")
                if ht and len(ht) == 2:
                    for team, idx in ((t1,0),(t2,1)):
                        wc_agg[team]["goals_by_half"]["first"]  += max(ht[idx], 0)
                        wc_agg[team]["goals_by_half"]["second"] += max(sc[idx]-ht[idx], 0)
                # Tipos de gol (derivado de goals1/goals2) — dado real.
                for team, gkey in ((t1,"goals1"),(t2,"goals2")):
                    for g in (m.get(gkey) or []):
                        if g.get("penalty"):   wc_agg[team]["goal_types"]["penalty"] += 1
                        elif g.get("owngoal"): wc_agg[team]["goal_types"]["owngoal"] += 1
                        else:                  wc_agg[team]["goal_types"]["normal"]  += 1
        except Exception as e:
            log(f"  ⚠️ erro em {wc_json}: {e}")
    log(f"✅ Histórico de Copas: {len(wc_history)} seleções")
    return dict(wc_history), dict(wc_agg), wc_raw

def calc_team_stats(team, recent_matches, wc_history, wc_agg):
    recent = recent_matches.get(team, [])[:10]
    wins = draws = losses = goals_f = goals_a = 0
    for m in recent:
        sc = m["score"]["ft"]
        is_home = m["team1"] == team
        gf = sc[0] if is_home else sc[1]
        ga = sc[1] if is_home else sc[0]
        goals_f += gf; goals_a += ga
        if gf > ga: wins += 1
        elif gf == ga: draws += 1
        else: losses += 1
    n = len(recent) or 1
    wc = wc_history.get(team, [])
    # Ordena do mais recente para o mais antigo (por ano e data da partida).
    wc_sorted = sorted(wc, key=lambda m: (m.get("year",""), m.get("date","")), reverse=True)
    agg = wc_agg.get(team, {})
    wc_wins = sum(1 for m in wc if m["scored"]>m["conceded"])
    wc_draws = sum(1 for m in wc if m["scored"]==m["conceded"])
    return {
        "team": team,
        "recent_form": {"W":wins,"D":draws,"L":losses,"games":len(recent),
                        "avg_scored":round(goals_f/n,2),"avg_conceded":round(goals_a/n,2)},
        "wc_history": {"games":len(wc),"wins":wc_wins,"draws":wc_draws,"losses":len(wc)-wc_wins-wc_draws,
                       "last_wcs":wc_sorted[:6]},
        "goal_types": agg.get("goal_types", {"normal":0,"penalty":0,"owngoal":0}),
        "goals_by_half": agg.get("goals_by_half", {"first":0,"second":0}),
        "last_5": [
            {"date":m["date"],
             "opponent":m["team2"] if m["team1"]==team else m["team1"],
             "result":"W" if (m["score"]["ft"][0] if m["team1"]==team else m["score"]["ft"][1])>(m["score"]["ft"][1] if m["team1"]==team else m["score"]["ft"][0]) else "D" if m["score"]["ft"][0]==m["score"]["ft"][1] else "L",
             "score":f"{m['score']['ft'][0]}-{m['score']['ft'][1]}"}
            for m in recent[:5]
        ]
    }

def build_data():
    repo_wc  = REPOS["worldcup"][1]
    repo_int = REPOS["internationals"][1]
    wc26 = {}
    for fname in ["worldcup.json","worldcup.groups.json","worldcup.teams.json","worldcup.squads.json"]:
        src = os.path.join(repo_wc, "2026", fname)
        dst = os.path.join(DATA_DIR, fname)
        if os.path.exists(src):
            shutil.copy2(src, dst)
            if fname == "worldcup.json":
                with open(src, encoding="utf-8") as f:
                    wc26 = json.load(f)
    wc_hist, wc_agg, wc_raw = build_worldcup_history(repo_wc)
    recent, intl_raw = build_team_history(repo_int) if os.path.isdir(repo_int) else ({}, [])
    all_teams = set()
    for m in wc26.get("matches", []):
        if m.get("team1"): all_teams.add(m["team1"])
        if m.get("team2"): all_teams.add(m["team2"])
    team_stats = {team: calc_team_stats(team, recent, wc_hist, wc_agg) for team in all_teams}
    with open(os.path.join(DATA_DIR, "team_stats.json"), "w", encoding="utf-8") as f:
        json.dump(team_stats, f, ensure_ascii=False, indent=2)

    # Índice de confrontos diretos (head-to-head) entre seleções da Copa 2026.
    matches = [x for x in wc_raw if x["a"] in all_teams and x["b"] in all_teams]
    for m in intl_raw:
        a, b = m["team1"], m["team2"]
        if a in all_teams and b in all_teams:
            ft = m["score"]["ft"]
            matches.append({"d":m["date"],"a":a,"b":b,"s":[ft[0],ft[1]],"c":"intl"})
    matches.sort(key=lambda x: x["d"])
    with open(os.path.join(DATA_DIR, "matches.json"), "w", encoding="utf-8") as f:
        json.dump(matches, f, ensure_ascii=False)
    log(f"✅ Head-to-head: {len(matches)} confrontos entre seleções da Copa")
    meta = {
        "last_updated": datetime.now().isoformat(),
        "teams_processed": len(team_stats),
        "internationals_loaded": sum(len(v) for v in recent.values()),
        "wc_history_loaded": sum(len(v) for v in wc_hist.values()),
    }
    with open(os.path.join(DATA_DIR, "meta.json"), "w") as f:
        json.dump(meta, f, indent=2)
    log(f"✅ Dados prontos — {len(team_stats)} seleções processadas")

def sync_all():
    changed = False
    for name, (url, repo_dir) in REPOS.items():
        if git_sync(name, url, repo_dir):
            changed = True
    if changed or not os.path.exists(os.path.join(DATA_DIR, "worldcup.json")):
        build_data()
    else:
        log("ℹ️  Sem novidades nos repositórios.")

def sync_loop():
    sync_all()
    while True:
        time.sleep(INTERVAL)
        log("⏰ Verificando atualizações...")
        sync_all()

# ── HTTP HANDLER ──────────────────────────────────────────────────────────
class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=BASE_DIR, **kwargs)

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(200)
        self.end_headers()

    def _send_json(self, status, payload):
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        # Gera a análise via Claude CLI (assinatura), não pela API paga.
        if self.path == "/api/analyze":
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length)

            # Extrai o prompt do corpo enviado pelo frontend
            # ({messages:[{role:'user',content:'...'}]}).
            try:
                payload = json.loads(body or b"{}")
                messages = payload.get("messages", [])
                prompt = next(
                    (m.get("content", "") for m in reversed(messages)
                     if m.get("role") == "user"),
                    ""
                )
            except Exception as e:
                self._send_json(400, {"error": {"message": f"Corpo inválido: {e}"}})
                return

            if not prompt.strip():
                self._send_json(400, {"error": {"message": "Prompt vazio."}})
                return

            try:
                # Roda em diretório neutro para não carregar CLAUDE.md do projeto.
                proc = subprocess.run(
                    [CLAUDE_BIN, "-p", "--output-format", "json", "--model", CLAUDE_MODEL],
                    input=prompt,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=CLAUDE_TIMEOUT,
                    cwd=tempfile.gettempdir(),
                )
            except subprocess.TimeoutExpired:
                log("❌ Claude CLI: timeout")
                self._send_json(504, {"error": {"message": f"Claude CLI excedeu {CLAUDE_TIMEOUT}s."}})
                return
            except FileNotFoundError:
                log(f"❌ Claude CLI não encontrado em {CLAUDE_BIN}")
                self._send_json(500, {"error": {"message": f"Claude CLI não encontrado ({CLAUDE_BIN})."}})
                return

            if proc.returncode != 0:
                err = (proc.stderr or proc.stdout or "erro desconhecido").strip()
                log(f"❌ Claude CLI (rc={proc.returncode}): {err[:300]}")
                self._send_json(502, {"error": {"message": f"Claude CLI falhou: {err[:500]}"}})
                return

            # A CLI retorna JSON com o texto no campo "result".
            try:
                cli = json.loads(proc.stdout)
            except Exception:
                self._send_json(502, {"error": {"message": "Saída inesperada da Claude CLI."}})
                return

            if cli.get("is_error"):
                self._send_json(502, {"error": {"message": cli.get("result", "Erro na análise.")}})
                return

            text = cli.get("result", "")
            # Repassa no formato que o frontend já espera (content[0].text).
            self._send_json(200, {"content": [{"type": "text", "text": text}]})
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, fmt, *args):
        if args and ("/data/" in str(args[0]) or "/api/" in str(args[0])):
            log(f"  {args[0]}")

if __name__ == "__main__":
    if not os.path.exists(CLAUDE_BIN) and not shutil.which("claude"):
        print(f"""
⚠️  ATENÇÃO: Claude CLI não encontrado ({CLAUDE_BIN}).
   A análise de jogos não funcionará.

   Instale o Claude Code e faça login (claude login),
   ou ajuste CLAUDE_BIN no topo do server.py.
""")
    else:
        print(f"🤖 Análise via Claude CLI: {CLAUDE_BIN} (modelo: {CLAUDE_MODEL})")

    # Diagnóstico de autenticação (mascarado — nunca imprime o valor real).
    _oat = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", "")
    _key = os.environ.get("ANTHROPIC_API_KEY", "")
    print(f"🔑 CLAUDE_CODE_OAUTH_TOKEN: {'presente (len=' + str(len(_oat)) + ')' if _oat else 'AUSENTE'}")
    print(f"🔑 ANTHROPIC_API_KEY: {'PRESENTE (len=' + str(len(_key)) + ') — vai ter prioridade!' if _key else 'ausente (ok)'}")

    t = threading.Thread(target=sync_loop, daemon=True)
    t.start()

    with socketserver.TCPServer(("", PORT), Handler) as httpd:
        print(f"""
╔═══════════════════════════════════════════════════════╗
║  🏆  Copa 2026 — Servidor com Análise Histórica       ║
╠═══════════════════════════════════════════════════════╣
║  Painel:  http://localhost:{PORT}                        ║
║  Proxy:   http://localhost:{PORT}/api/analyze            ║
║                                                       ║
║  Repos clonados automaticamente:                      ║
║  • openfootball/worldcup.json  (Copa 2026 + passadas) ║
║  • openfootball/internationals (47k+ jogos)           ║
╚═══════════════════════════════════════════════════════╝
Ctrl+C para parar.
""", flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\n👋 Servidor encerrado.")
