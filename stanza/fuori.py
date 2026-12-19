"""Accesso dal telefono. Stato protetto dalla stessa Condition della regia."""
import hashlib
from http.server import ThreadingHTTPServer
import ipaddress
import os
import re
import secrets
import shutil
import socket
import socketserver
import sqlite3
import subprocess
import sys
import threading
import time

RETE = ipaddress.IPv4Network("100.64.0.0/10")
DURATA = 30 * 86400
NOME = "stanza_tel"
TETTI = ((120, 3600), (300, 86400))  # risposte nate dal telefono: ora, giorno
PAGINA = """<!doctype html><html lang="it"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Entra nella Stanza</title>
<style>body{background:#080e20;color:#f4f7ff;text-align:center;padding:15vh 1em;
font:18px/1.5 system-ui}strong{display:block;color:#f6b93b;font-size:42px;letter-spacing:.1em}</style>
<h1>La Stanza</h1><p id="avviso">Controlla sul computer che il codice sia lo stesso, poi conferma.
<strong>CODICE</strong></p>
<script>
(async segreto=>{
  const avviso=document.getElementById("avviso");
  try{
    for(;;){
      await new Promise(r=>setTimeout(r,1500));
      const r=await fetch("/ritira",{method:"POST",headers:{"X-Gettone":segreto}});
      if(r.status===200){location.replace("/");return}
      if(r.status!==202)break;
    }
  }catch(e){}
  avviso.textContent="Abbinamento interrotto. Ricomincia dal computer.";
})("SEGRETO");
document.currentScript.remove();
</script></html>"""


def tailscale():
    """Il programma di Tailscale: nel PATH, oppure dove lo mette l'installazione di macOS o Windows."""
    for candidato in ("tailscale", "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
                      os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Tailscale", "tailscale.exe")):
        trovato = shutil.which(candidato) or (os.path.isfile(candidato) and candidato)
        if trovato:
            return trovato
    return None


def indirizzo():
    programma = tailscale()
    if not programma:
        return None
    try:
        return subprocess.run(
            [programma, "ip", "-4"],
            timeout=5, capture_output=True, check=True).stdout.decode("ascii").strip().splitlines()[0]
    except (OSError, UnicodeError, IndexError, subprocess.SubprocessError):
        return None


def valido(ip):
    try:
        return isinstance(ip, str) and str(ipaddress.IPv4Address(ip)) == ip and (
            ipaddress.IPv4Address(ip) in RETE)
    except ValueError:
        return False


def impronta(valore):
    return hashlib.sha256(valore.encode()).digest()


def spegni(conn):
    try:
        conn.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


class Archivio:
    def __init__(self, cartella, tetti=TETTI):
        self.tetti = tetti
        file = cartella / "dispositivi.sqlite"
        # O_NOFOLLOW e fchmod non esistono su Windows: lì valgono i permessi della cartella utente.
        fd = os.open(file, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
        self.db = sqlite3.connect(file, check_same_thread=False)
        self.q = self.db.execute
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS telefoni(
                id TEXT PRIMARY KEY, ip TEXT UNIQUE, chiave BLOB, scade REAL);
            CREATE TABLE IF NOT EXISTS turni(ora REAL);
        """)
        self.gettoni = {}

    def registra(self, ip):
        chiave = secrets.token_urlsafe(32)
        with self.db:
            self.q("INSERT OR REPLACE INTO telefoni VALUES(?,?,?,?)",
                   (secrets.token_hex(16), ip, impronta(chiave), time.time()+DURATA))
        return f"{NOME}={chiave}; HttpOnly; SameSite=Strict; Path=/; Max-Age={DURATA}"

    def riconosci(self, ip, headers):
        valori = [v.strip().partition("=")[2] for h in headers.get_all("Cookie", [])
                  for v in h.split(";") if v.strip().partition("=")[0] == NOME]
        if len(valori) != 1 or not re.fullmatch("[a-zA-Z0-9_-]{43}", valori[0]):
            return None
        r = self.q("SELECT id,chiave FROM telefoni WHERE ip=? AND scade>?",
                   (ip, time.time())).fetchone()
        if r and secrets.compare_digest(r[1], impronta(valori[0])):
            return r[0]

    def attivo(self, ident):
        return self.q("SELECT 1 FROM telefoni WHERE id=? AND scade>?",
                      (ident, time.time())).fetchone() is not None

    def pagina(self, ident):
        token = secrets.token_urlsafe(32)
        self.gettoni[ident] = impronta(token)
        return token

    def corretto(self, ident, token):
        return ident in self.gettoni and secrets.compare_digest(
            self.gettoni[ident], impronta(token))

    def prenota(self):
        # Serializza anche giri diversi. Il commit precede l'avvio del turno.
        with self.db:
            self.q("BEGIN IMMEDIATE")
            ora = time.time()
            self.q("DELETE FROM turni WHERE ora<=?", (ora-86400,))
            tempi = [r[0] for r in self.q("SELECT ora FROM turni ORDER BY ora DESC")]
            soglia = max((tempi[n-1]+periodo for n, periodo in self.tetti
                          if len(tempi) >= n), default=0)
            if soglia > ora:
                return soglia
            self.q("INSERT INTO turni VALUES(?)", (ora,))


class Porta(ThreadingHTTPServer):
    esterna = True

    def server_bind(self):
        # HTTPServer farebbe anche una ricerca inversa del nome.
        socketserver.TCPServer.server_bind(self)

    def __init__(self, rete, ip, porta, gestore):
        self.rete = rete
        self.regia = rete.regia
        self.connessioni = set()
        self.lock = threading.Lock()
        super().__init__((ip, porta), gestore)
        self.host = "%s:%d" % self.server_address

    def get_request(self):
        conn, origine = super().get_request()
        conn.settimeout(10)
        with self.lock:
            self.connessioni.add(conn)
        return conn, origine

    def close_request(self, conn):
        with self.lock:
            self.connessioni.discard(conn)
        super().close_request(conn)

    def handle_error(self, conn, origine):
        # Una linea caduta è normale: niente errori lunghi nel Terminale.
        if not isinstance(sys.exc_info()[1], OSError):
            super().handle_error(conn, origine)

    def chiudi(self):
        self.shutdown()
        self.server_close()
        with self.lock:
            for conn in self.connessioni:
                spegni(conn)


class Rete:
    def __init__(self, regia, porta, gestore, sorgente=indirizzo, prova=False):
        self.regia, self.porta, self.gestore = regia, porta, gestore
        self.archivio = regia.archivio
        self.sorgente, self.prova = sorgente, prova
        self.server = self.richiesta = None
        self.fino = 0
        self.flussi = {}
        self.fine = threading.Event()
        self.filo = threading.Thread(target=self.sorveglia, daemon=True)

    def sorveglia(self):
        while not self.fine.is_set():
            self.aggiorna(self.sorgente())
            self.fine.wait(15)

    def aggiorna(self, ip):
        if not (ip == "127.0.0.1" if self.prova else valido(ip)):
            ip = None
        with self.regia.cv:
            prima = self.server
            if prima and prima.server_address[0] == ip:
                return
            self.server = self.richiesta = None
            self.fino = 0
            self.flussi.clear()
            self.regia.cv.notify_all()
        if prima:
            prima.chiudi()
        if ip:
            try:
                nuovo = Porta(self, ip, self.porta, self.gestore)
            except OSError:
                return
            with self.regia.cv:
                self.server = nuovo
                threading.Thread(target=nuovo.serve_forever, args=(.1,), daemon=True).start()

    def chiudi(self):
        self.fine.set()
        if self.filo.ident is not None:
            self.filo.join()
        self.aggiorna(None)

    def stato(self):
        aperta = self.fino > time.monotonic()
        richiesta = None
        if aperta and self.richiesta:
            richiesta = {k: self.richiesta[k] for k in ("id", "ip", "codice", "accettata")}
        telefoni = [dict(id=i, ip=ip, scade=t) for i, ip, t in self.archivio.q(
            "SELECT id,ip,scade FROM telefoni WHERE scade>?", (time.time(),))]
        return dict(url="http://"+self.server.host+"/" if self.server else None,
                    aperta=aperta, richiesta=richiesta, telefoni=telefoni)

    def aggiungi(self):
        if not self.server or self.fino > time.monotonic():
            raise ValueError("Abbinamento non disponibile.")
        self.richiesta = None
        self.fino = time.monotonic()+120

    def presenta(self, ip):
        if self.richiesta or self.fino <= time.monotonic():
            return None
        codice, segreto = "%06d" % secrets.randbelow(1000000), secrets.token_urlsafe(32)
        self.richiesta = dict(id=secrets.token_hex(16), ip=ip, codice=codice,
                              segreto=impronta(segreto), accettata=False)
        return PAGINA.replace("CODICE", codice).replace("SEGRETO", segreto)

    def decidi(self, id, consenti):
        r = self.richiesta
        if (not r or r["id"] != id or r["accettata"] or type(consenti) is not bool
                or self.fino <= time.monotonic()):
            raise ValueError("Richiesta non più disponibile.")
        if consenti:
            r["accettata"] = True
        else:
            self.fino, self.richiesta = 0, None

    def ritira(self, ip, token):
        r = self.richiesta
        if not r or r["ip"] != ip or self.fino <= time.monotonic():
            return 404, None
        valido = secrets.compare_digest(r["segreto"], impronta(token))
        if valido and not r["accettata"]:
            return 202, None
        self.fino, self.richiesta = 0, None
        if not valido:
            return 404, None
        return 200, self.archivio.registra(ip)

    def togli(self, id):
        with self.archivio.db:
            self.archivio.q("DELETE FROM telefoni WHERE id=?", (id,))
        self.archivio.gettoni.pop(id, None)
        for conn, ident in list(self.flussi.items()):
            if ident == id:
                spegni(conn)
                del self.flussi[conn]
        self.regia.revoca(id)
