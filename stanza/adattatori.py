"""Adattatori sincroni: un solo chiamante per agente, ferma() è concorrente.

Ogni tipo di stanza.json ha la sua classe:
  simulato   copione locale, nessun modello e nessun costo
  claude-cli Claude Code da riga di comando, senza strumenti
  codex-cli  Codex CLI da riga di comando, in sola lettura e senza strumenti
  api        chiamata HTTP (fornitore anthropic oppure openai), chiave da una variabile d'ambiente
  a-chiamata la domanda va in una casella su disco, una persona o una sessione risponde con ponte.py
Funziona su macOS, Linux e Windows con la sola libreria standard.
"""
import json
import os
from pathlib import Path
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid

import segreti

WINDOWS = sys.platform == "win32"
MAX_PROMPT = 200 * 1024
MAX_RISPOSTA = 16000  # caratteri accettati da una risposta «a chiamata»
QUOTA = "%s fermato per limite di uso o quota. Nessun nuovo tentativo."
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}")
# Variabili d'ambiente che passano ai programmi: niente chiavi, token o credenziali.
AMBIENTE = ("HOME", "PATH", "USER", "LOGNAME", "LANG", "LC_ALL", "SHELL",
            "USERPROFILE", "APPDATA", "LOCALAPPDATA", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR",
            "PATHEXT", "COMSPEC", "HOMEDRIVE", "HOMEPATH", "PROGRAMFILES", "PROGRAMDATA")


class Errore(Exception):
    """Solo messaggi fissi, adatti alla pagina."""


def token(uso, chiavi):
    return {nome: uso[k] for nome, k in zip(("letti", "cache", "scritti"), chiavi)
            if type(uso.get(k)) is int and uso[k] >= 0}


def ambiente(tmp, extra=()):
    env = {k: os.environ[k] for k in AMBIENTE + tuple(extra) if k in os.environ}
    for k in ("TMPDIR", "TEMP", "TMP"):
        env[k] = tmp
    return env


def eseguibile(comando):
    """Percorso del programma (su Windows anche .cmd ed .exe), o errore leggibile."""
    trovato = shutil.which(comando)
    if not trovato:
        raise Errore("Programma «%s» non trovato." % os.path.basename(comando)[:40])
    return trovato


def avvio_separato():
    """Il figlio in un gruppo suo: si ferma lui e quello che ha lanciato, mai altro."""
    if WINDOWS:
        # Gruppo proprio e nessuna finestra della console per ogni turno.
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {"start_new_session": True}


def termina(p):
    # Mai PID letti dal disco o dal modello: solo il figlio creato qui.
    if p.poll() is not None:
        return
    if WINDOWS:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
        return
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(p.pid, sig)
        except ProcessLookupError:
            break
        except PermissionError:
            # macOS risponde EPERM anche quando nel gruppo restano solo processi
            # già finiti. Se il figlio non esce, la chiusura non è confermata.
            if p.stdin and not p.stdin.closed:
                p.stdin.close()
            try:
                p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                raise PermissionError("Chiusura non confermata.")
            break
        if sig == signal.SIGTERM:
            time.sleep(.12)
    p.wait()


class Processo:
    """Lettura anche tra due turni per intercettare richieste e limiti tardivi."""
    def __init__(self, cmd, cwd, env, filtro):
        self.coda = queue.Queue()
        self.scrittura = threading.Lock()
        self.p = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  **avvio_separato())
        self.filo = threading.Thread(target=self.leggi, args=(filtro,), daemon=True)
        self.filo.start()

    def leggi(self, filtro):
        try:
            while True:
                riga = self.p.stdout.readline(4 * 1024 * 1024)
                if not riga:
                    break
                if not riga.strip():
                    continue
                ev = json.loads(riga)
                if not isinstance(ev, dict):
                    raise ValueError()
                if not filtro(ev, self):
                    self.coda.put(ev)
        except Exception:
            self.coda.put(Errore("Flusso non valido."))
        finally:
            self.coda.put(None)

    def scrivi(self, dati, attesa, chiudi=False):
        """Scrittura in un filo a parte: funziona anche dove select non regge le pipe (Windows)."""
        esito = []

        def scrittore():
            try:
                self.p.stdin.write(dati)
                self.p.stdin.flush()
                if chiudi:
                    self.p.stdin.close()
                esito.append(True)
            except (OSError, ValueError):
                esito.append(False)

        with self.scrittura:
            filo = threading.Thread(target=scrittore, daemon=True)
            filo.start()
            filo.join(attesa)
            if not esito or not esito[0]:
                raise Errore("Il programma non legge i messaggi.")

    def manda(self, messaggio):
        self.scrivi((json.dumps(messaggio, ensure_ascii=False) + "\n").encode(), 3)

    def manda_tutto(self, testo):
        """Testo intero e fine dell'ingresso, per i programmi da un turno."""
        self.scrivi(testo.encode(), 15, chiudi=True)

    def chiudi(self):
        try:
            termina(self.p)
        finally:
            self.filo.join(5)
            for f in (self.p.stdin, self.p.stdout):
                try:
                    f.close()
                except OSError:
                    pass


class Adattatore:
    sessione = None
    indisponibile = None
    processo = None
    cwd = None
    tmp = None

    def __init__(self, giro, voce=None):
        self.giro = giro
        self.voce = voce or {}
        self.nome = self.voce.get("nome", "")
        self.stop = threading.Event()
        self.su_blocco = lambda motivo: None

    def avvia(self):
        # Non blocca la regia durante la creazione del processo.
        self.stop.clear()
        self.uso = {}
        self.scadenza = time.monotonic() + 330

    def filtro(self, ev, processo):
        return False

    def controlla(self):
        if self.stop.is_set():
            raise Errore("Interrotto.")
        if time.monotonic() > self.scadenza:
            raise Errore("Tempo scaduto.")

    def apri(self, cmd, env):
        self.controlla()
        self.processo = Processo(cmd, self.cwd, env, self.filtro)

    def cartella(self):
        return tempfile.mkdtemp(prefix="vuota-", dir=self.giro)

    def ricevi(self):
        while True:
            self.controlla()
            try:
                ev = self.processo.coda.get(timeout=.08)
            except queue.Empty:
                continue
            if isinstance(ev, Exception):
                raise ev
            if ev is None:
                raise Errore("Processo terminato senza conferma.")
            return ev

    def parla(self, testo, su_pezzo, su_fine):
        esito = {"token": self.uso}
        try:
            self.controlla()
            if self.indisponibile:
                raise Errore(self.indisponibile)
            if len(testo.encode()) > MAX_PROMPT or segreti.ha_segreti(testo):
                raise Errore("Contesto troppo lungo o possibile chiave. Invio annullato.")
            if not self.cwd:
                self.cwd = self.cartella()
                self.tmp = tempfile.mkdtemp(prefix="privata-", dir=self.giro)
            if os.listdir(self.cwd):
                raise Errore("La cartella di lavoro deve essere vuota.")
            self.esegui(testo, su_pezzo)
            esito["ok"] = True
        except Exception as e:
            self.chiudi()
            esito["errore"] = str(e) if isinstance(e, Errore) else "Programma assente o protocollo inatteso."
        su_fine(esito)

    def ferma(self):
        self.stop.set()

    def blocca(self, processo=None):
        """Limite o quota: l'agente si ferma e non riprova da solo."""
        self.indisponibile = QUOTA % (self.nome or "Agente")
        self.stop.set()
        if processo:
            try:
                termina(processo.p)
            except OSError:
                pass
        self.su_blocco(self.indisponibile)

    def chiudi(self):
        if self.processo:
            processo = self.processo
            self.processo = None
            processo.chiudi()
        for d in (self.cwd, self.tmp):
            if d:
                shutil.rmtree(d, ignore_errors=True)
        self.cwd = self.tmp = None


def limite(ev):
    tipo = ev.get("type")
    if tipo == "stream_event" and isinstance(ev.get("event"), dict):
        return limite(ev["event"])
    if tipo in ("rate_limit_event", "rate_limit", "rate_limit_error"):
        dati = ev.get("rate_limit_info") or ev.get("rateLimitInfo") or ev
        # «rejected» è il caso buono (niente crediti extra) solo con status «allowed»
        # e uso extra esplicitamente falso. Ogni altro valore, «allowed» compreso,
        # vuol dire che si potrebbe spendere oltre il piano.
        chiavi = [k for k in ("overageStatus", "overage_status") if k in dati]
        usa = dati.get("isUsingOverage", dati.get("is_using_overage"))
        senza_crediti = dati.get("status") == "allowed" and usa is False
        return (tipo == "rate_limit_error" or dati.get("status") in ("rejected", "blocked", "denied")
                or any(dati.get(k) for k in ("isUsingOverage", "is_using_overage",
                                             "isOverage", "is_overage",
                                             "isUsingExtraUsage", "is_using_extra_usage",
                                             "usingOverage", "using_overage"))
                or any(dati[k] != "rejected" or not senza_crediti for k in chiavi)
                or bool(dati.get("error")))
    if (tipo == "error" or ev.get("error") or ev.get("is_error") or
            (tipo == "result" and ev.get("subtype") != "success") or
            (tipo == "system" and ev.get("subtype") == "api_retry")):
        return bool(re.search(r"limit|quota|overage|extra[_ ]usage|429|billing|credit",
                              json.dumps(ev), re.I))
    return False


class ClaudeCLI(Adattatore):
    """Claude Code in modalità stampa, conversazione continua, nessuno strumento."""
    def cartella(self):
        # Claude associa le sessioni al percorso del progetto. Anche dopo
        # un riavvio deve ritrovare lo stesso percorso, sempre vuoto.
        d = self.giro / ("vuota-" + self.nome.lower())
        d.mkdir(mode=0o700, exist_ok=True)
        if d.is_symlink() or (not WINDOWS and d.stat().st_mode & 0o077) or any(d.iterdir()):
            raise Errore("Cartella di lavoro non vuota o non privata.")
        return str(d)

    def filtro(self, ev, processo):
        if limite(ev):
            self.blocca(processo)
            return True
        return False

    def comando(self):
        cmd = [eseguibile(self.voce.get("comando", "claude")), "-p", "--verbose",
               "--input-format", "stream-json", "--output-format", "stream-json",
               "--include-partial-messages", "--tools", "", "--setting-sources", "",
               "--strict-mcp-config"]
        if self.voce.get("modello"):
            cmd.extend(["--model", self.voce["modello"]])
        if self.sessione:
            cmd.extend(["--resume", self.sessione])
        env = ambiente(self.tmp)
        env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
        return cmd, env

    def esegui(self, testo, pezzo):
        if not self.processo:
            self.apri(*self.comando())
        self.controlla()
        self.processo.manda({"type": "user", "message": {"role": "user", "content": testo}})
        parziale = False
        while True:
            ev = self.ricevi()
            if ev.get("error") or ev.get("is_error") or ev.get("type") == "error":
                raise Errore("Errore di " + self.nome + ".")
            if ev.get("session_id"):
                if not ID.fullmatch(ev["session_id"]) or self.sessione not in (None, ev["session_id"]):
                    raise Errore("Sessione inattesa.")
                self.sessione = ev["session_id"]
            if ev.get("type") == "stream_event" and isinstance(ev.get("event"), dict):
                delta = ev["event"].get("delta", {})
                if delta.get("type") == "text_delta" and delta.get("text"):
                    pezzo(delta["text"])
                    parziale = True
            if ev.get("type") == "result":
                if ev.get("subtype") != "success" or not self.sessione:
                    raise Errore("Turno non confermato.")
                if not parziale:
                    pezzo(ev.get("result", ""))
                self.uso.update(token(ev.get("usage", {}), (
                    "input_tokens", "cache_read_input_tokens", "output_tokens")))
                return


class CodexCLI(Adattatore):
    """Un processo per turno, la conversazione si riprende con exec resume.

    Sola lettura, nessuna approvazione, niente ricerca in rete né server MCP. Al primo evento
    di uno strumento il turno si ferma. Il testo arriva intero a fine messaggio.
    """
    AMMESSI = ("agent_message", "reasoning")
    totale = None

    def comando(self):
        barriere = ["--json", "--skip-git-repo-check", "--sandbox", "read-only",
                    "-c", 'approval_policy="never"', "-c", 'web_search="disabled"',
                    "-c", "mcp_servers={}"]
        if self.voce.get("modello"):
            barriere.extend(["-m", self.voce["modello"]])
        if self.voce.get("profilo"):
            barriere.extend(["--profile", self.voce["profilo"]])
        cmd = [eseguibile(self.voce.get("comando", "codex")), "exec", "-C", self.cwd]
        if self.sessione:
            if not ID.fullmatch(self.sessione):
                raise Errore("Sessione non valida.")
            cmd.append("resume")
        cmd.extend(barriere)
        if self.sessione:
            cmd.append(self.sessione)
        # Sempre una cartella di Codex separata, indicata in stanza.json: mai quella di tutti i giorni.
        casa = self.voce.get("codex_home")
        if not casa or not os.path.isdir(casa) or os.path.islink(casa):
            raise Errore("Serve «codex_home»: una cartella di Codex separata, già esistente.")
        env = ambiente(self.tmp)
        env["CODEX_HOME"] = casa
        return cmd + ["-"], env

    def esegui(self, testo, pezzo):
        if self.sessione and self.totale is None:
            self.totale = False  # giro riaperto: il totale precedente non è noto
        self.apri(*self.comando())
        try:
            self.processo.manda_tutto(testo)
            self.flusso(pezzo)
        finally:
            processo, self.processo = self.processo, None
            if processo:
                processo.chiudi()

    def filtro(self, ev, processo):
        if limite(ev):
            self.blocca(processo)
            return True
        return False

    def flusso(self, pezzo):
        scritto = False
        while True:
            ev = self.ricevi()
            tipo, voce = ev.get("type"), ev.get("item") or {}
            if tipo == "thread.started":
                nuova = ev.get("thread_id") or ""
                if not ID.fullmatch(nuova) or self.sessione not in (None, nuova):
                    raise Errore("Sessione inattesa.")
                self.sessione = nuova
            elif tipo in ("turn.failed", "error"):
                raise Errore("Errore di " + self.nome + ".")
            elif tipo in ("item.started", "item.updated", "item.completed"):
                if voce.get("type") not in self.AMMESSI:
                    raise Errore(self.nome + " ha provato a usare uno strumento. Turno fermato.")
                if tipo == "item.completed" and voce["type"] == "agent_message" and voce.get("text"):
                    pezzo(("\n" if scritto else "") + voce["text"])
                    scritto = True
            elif tipo == "turn.completed":
                if not self.sessione:
                    raise Errore("Sessione mancante.")
                # Codex dà il totale della conversazione: qui serve il solo turno.
                totale = token(ev.get("usage") or {}, (
                    "input_tokens", "cached_input_tokens", "output_tokens"))
                if self.totale:
                    self.uso.update({k: v - self.totale.get(k, 0) for k, v in totale.items()
                                     if v >= self.totale.get(k, 0)})
                elif self.totale is None:
                    self.uso.update(totale)
                self.totale = totale
                return


class API(Adattatore):
    """Chiamata HTTP senza streaming. La chiave si legge dalla variabile d'ambiente
    indicata in «chiave_env» al momento della chiamata e non viene mai salvata."""
    INDIRIZZI = {"anthropic": "https://api.anthropic.com/v1/messages",
                 "openai": "https://api.openai.com/v1/chat/completions"}
    MAX_STORIA = 120 * 1024
    MAX_USCITA = 2000

    def __init__(self, giro, voce):
        super().__init__(giro, voce)
        self.storia = []

    def cartella(self):
        return tempfile.mkdtemp(prefix="vuota-", dir=self.giro)

    def richiesta(self, messaggi):
        chiave = os.environ.get(self.voce["chiave_env"], "")
        if not chiave:
            raise Errore("Manca la variabile d'ambiente " + self.voce["chiave_env"] + ".")
        fornitore = self.voce["fornitore"]
        corpo = {"model": self.voce["modello"], "max_tokens": self.MAX_USCITA, "messages": messaggi}
        intestazioni = {"Content-Type": "application/json"}
        if fornitore == "anthropic":
            intestazioni.update({"x-api-key": chiave, "anthropic-version": "2023-06-01"})
        else:
            intestazioni["Authorization"] = "Bearer " + chiave
        return urllib.request.Request(self.voce.get("indirizzo") or self.INDIRIZZI[fornitore],
                                      data=json.dumps(corpo).encode(), headers=intestazioni, method="POST")

    def esegui(self, testo, pezzo):
        messaggi = self.storia + [{"role": "user", "content": testo}]
        while len(json.dumps(messaggi).encode()) > self.MAX_STORIA and len(messaggi) > 2:
            messaggi = messaggi[2:]  # si dimentica lo scambio più vecchio
        richiesta = self.richiesta(messaggi)
        esito = queue.Queue()

        def chiama():
            try:
                with urllib.request.urlopen(richiesta, timeout=300) as r:
                    esito.put((r.status, r.read(4 * 1024 * 1024)))
            except urllib.error.HTTPError as e:
                esito.put((e.code, b""))
            except (OSError, ValueError):
                esito.put((None, b""))

        threading.Thread(target=chiama, daemon=True).start()
        while True:
            self.controlla()  # «Ferma tutte» non aspetta la risposta del fornitore
            try:
                stato, dati = esito.get(timeout=.1)
                break
            except queue.Empty:
                continue
        if stato in (402, 429):
            self.blocca()
            raise Errore(self.indisponibile)
        if stato in (401, 403):
            raise Errore("Chiave rifiutata dal fornitore.")
        if stato != 200:
            raise Errore("Il fornitore non ha risposto." if stato is None else "Errore del fornitore (%d)." % stato)
        try:
            r = json.loads(dati)
            if self.voce["fornitore"] == "anthropic":
                risposta = "".join(b["text"] for b in r["content"] if b.get("type") == "text")
                self.uso.update(token(r.get("usage") or {}, ("input_tokens", "cache_read_input_tokens", "output_tokens")))
            else:
                risposta = r["choices"][0]["message"]["content"]
                self.uso.update(token(r.get("usage") or {}, ("prompt_tokens", "cached_tokens", "completion_tokens")))
        except (ValueError, KeyError, IndexError, TypeError):
            raise Errore("Risposta del fornitore non valida.")
        if not isinstance(risposta, str):
            raise Errore("Risposta del fornitore non valida.")
        pezzo(risposta)
        self.storia = messaggi + [{"role": "assistant", "content": risposta}]


class Simulata(Adattatore):
    """Copione locale con dati inventati, per provare la pagina senza modelli né costi."""
    def __init__(self, giro, nome, nomi=()):
        super().__init__(giro, {"nome": nome})
        nomi = list(nomi) or [nome]
        posto = nomi.index(nome) if nome in nomi else 0
        dopo = nomi[(posto + 1) % len(nomi)]
        copione = [
            "Ho letto la scheda di prova. Il totale indicato è 210 W.",
            "Sommo 120 W e 80 W. Ottengo 200 W." + ("\n@%s, controlli la corrente a 48 V?" % dopo
                                                     if dopo != nome else ""),
            "Confermo. Dividendo 200 W per 48 V ottengo circa 4,17 A.",
        ]
        self.risposta = copione[posto] if posto < len(copione) else "Nessuna osservazione in più sulla scheda."

    def parla(self, testo, su_pezzo, su_fine):
        for parola in re.findall(r"\S+\s*", self.risposta):
            if self.stop.wait(.13):
                su_fine({"errore": "Interrotto."})
                return
            su_pezzo(parola)
        su_fine({"ok": True})


def cartella_privata(d):
    """Crea la cartella 0o700 dove il sistema lo permette; mai un collegamento simbolico."""
    if os.path.islink(d):
        raise Errore("Casella non valida.")
    os.makedirs(d, mode=0o700, exist_ok=True)
    if os.path.islink(d) or not os.path.isdir(d):
        raise Errore("Casella non valida.")
    if not WINDOWS:
        os.chmod(d, 0o700)


def leggi_limitato(percorso, massimo=MAX_RISPOSTA):
    """Legge al massimo «massimo» caratteri, senza seguire collegamenti simbolici.
    None se il testo è più lungo: non si legge mai tutto un file grande."""
    fd = os.open(percorso, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, "rb") as f:
        dati = f.read(massimo * 4 + 1)  # UTF-8: al massimo 4 byte per carattere
    testo = dati.decode("utf-8", errors="replace")
    return None if len(testo) > massimo or len(dati) > massimo * 4 else testo


def scrivi_privato(percorso, testo):
    """Scrittura atomica: file nuovo 0o600 accanto, poi rinomina."""
    tmp = percorso.with_name(percorso.name + "." + uuid.uuid4().hex[:8] + ".tmp")
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(testo)
    os.replace(tmp, percorso)


class AChiamata(Adattatore):
    """Chiunque può rispondere: una persona, una sessione con memoria, una chat web portata a mano.

    La Stanza scrive dati/giro-…/chiamate/<nome>/<id>.domanda.txt e aspetta <id>.risposta.txt,
    che si consegna con ponte.py. Nessun processo e nessuna rete. Il filtro dei segreti vale in
    uscita (domanda) e in entrata (risposta). «Ferma tutte» e l'attesa massima chiudono il turno.
    """
    def avvia(self):
        super().avvia()
        self.scadenza = time.monotonic() + 60 * self.voce.get("attesa_min", 30)

    def casella(self):
        chiamate = os.path.join(self.giro, "chiamate")
        cartella_privata(chiamate)
        posta = os.path.join(chiamate, self.nome.lower())
        cartella_privata(posta)
        return Path(posta)

    def parla(self, testo, su_pezzo, su_fine):
        esito = {"token": {}}
        domanda = risposta = None
        try:
            self.controlla()
            if len(testo.encode()) > MAX_PROMPT or segreti.ha_segreti(testo):
                raise Errore("Contesto troppo lungo o possibile chiave. Chiamata annullata.")
            posta = self.casella()
            n = uuid.uuid4().hex
            domanda, risposta = posta / (n + ".domanda.txt"), posta / (n + ".risposta.txt")
            scrivi_privato(domanda, testo)
            while not (os.path.lexists(risposta)):
                self.controlla()
                time.sleep(.5)
            if os.path.islink(risposta):
                raise Errore("Risposta non valida.")
            corpo = leggi_limitato(risposta)
            if corpo is None:
                raise Errore("Risposta troppo lunga (massimo %d caratteri)." % MAX_RISPOSTA)
            corpo = segreti.maschera(corpo.strip())
            if not corpo:
                raise Errore("Risposta vuota.")
            su_pezzo(corpo)
            esito["ok"] = True
        except Errore as e:
            esito["errore"] = ("Nessuna risposta di %s entro %d minuti." % (self.nome, self.voce.get("attesa_min", 30))
                               if str(e) == "Tempo scaduto." else str(e))
        except OSError:
            esito["errore"] = "Chiamata non riuscita."
        finally:
            for f in (domanda, risposta):
                if f:
                    try:
                        os.unlink(f)
                    except OSError:
                        pass
        su_fine(esito)

    def chiudi(self):
        pass


def crea(giro, config):
    """Un adattatore per ogni agente di stanza.json."""
    agenti = {}
    for voce in config.agenti:
        tipo = voce["tipo"]
        if tipo == "simulato":
            agenti[voce["nome"]] = Simulata(giro, voce["nome"], config.nomi)
        elif tipo == "claude-cli":
            agenti[voce["nome"]] = ClaudeCLI(giro, voce)
        elif tipo == "codex-cli":
            agenti[voce["nome"]] = CodexCLI(giro, voce)
        elif tipo == "api":
            agenti[voce["nome"]] = API(giro, voce)
        elif tipo == "a-chiamata":
            agenti[voce["nome"]] = AChiamata(giro, voce)
    return agenti
