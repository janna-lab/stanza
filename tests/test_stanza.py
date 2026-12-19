"""python3 prove.py. Solo dati, interlocutori e protocolli simulati."""
from concurrent.futures import ThreadPoolExecutor
import http.client
import contextlib
import io
import json
import os
from pathlib import Path
import queue
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "stanza"))
import adattatori as ad  # noqa: E402
import configurazione  # noqa: E402
import fuori  # noqa: E402
import segreti  # noqa: E402
from stanza import Regia, Server, Richiesta, QUI  # noqa: E402

NOMI = ("Alfa", "Beta", "Gamma", "Delta")  # quattro finte: il motore regge anche più voci


class Finta:
    def __init__(self, risposta="Va bene."):
        self.risposta = risposta
        self.prompt = []
        self.arrivata = threading.Event()
        self.via = threading.Event()
        self.via.set()
        self.stop = threading.Event()
        self.conferma = threading.Event()
        self.conferma.set()
        self.chiusa = False

    def avvia(self):
        self.stop.clear()

    def parla(self, testo, su_pezzo, su_fine):
        self.prompt.append(testo)
        self.sessione = "abc"
        su_pezzo("Inizio è ")
        self.arrivata.set()
        if not self.via.wait(5):
            raise TimeoutError()
        if self.stop.is_set():
            self.conferma.wait(5)
            su_fine({"errore": "stop"})
        else:
            su_pezzo(self.risposta)
            su_fine({"ok": True, "token": dict(letti=50, cache=30, scritti=4)})

    def ferma(self):
        self.stop.set()
        self.via.set()

    def chiudi(self):
        self.chiusa = True


def finte():
    return {n: Finta() for n in NOMI}


def crolla(cartella):
    a = finte()
    a["Beta"].via.clear()
    r = Regia(cartella, a)
    r.invia("primo", "Beta", "Un esempio")
    os._exit(41 if a["Beta"].arrivata.wait(3) else 42)


def crolla_tavolo(cartella):
    a = finte()
    a["Delta"].via.clear()
    r = Regia(cartella, a)
    r.tavolo("t", "Vento", ["Beta", "Delta"], True)
    if not a["Delta"].arrivata.wait(3):
        os._exit(42)
    with r.cv:
        rif = r.q("SELECT id FROM messaggi WHERE da='Beta'").fetchone()[0]
        r.invia("q", "Beta", "Quanto?", rif=rif)
        os._exit(41)


class StanzaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.giro = Path(tempfile.mkdtemp(prefix="giro-prova-"))
        cls.addClassCleanup(shutil.rmtree, cls.giro, ignore_errors=True)

    def setUp(self):
        (self.giro / "stanza.sqlite").unlink(missing_ok=True)
        (self.giro / "dispositivi.sqlite").unlink(missing_ok=True)
        self.a = finte()

    def apri(self):
        self.r = Regia(self.giro, self.a)
        self.addCleanup(self.chiudi_regia, self.r)
        return self.r

    def chiudi_regia(self, regia):
        regia.chiudi()
        if regia.archivio:
            regia.archivio.db.close()

    def attendo(self, verifica):
        with self.r.cv:
            self.assertTrue(self.r.cv.wait_for(verifica, 4), "Attesa scaduta")

    def completo(self):
        self.attendo(lambda: not self.r.attive and not self.r.q(
            "SELECT 1 FROM consegne WHERE stato='in coda'").fetchone())

    def valore(self, sql):
        with self.r.cv:
            return self.r.q(sql).fetchone()[0]

    def stato(self):
        return json.loads(self.valore("""SELECT dati FROM eventi WHERE json_extract(dati,'$.tipo')='stato'
            ORDER BY n DESC LIMIT 1"""))

    def test_doppioni_responsabile_e_memoria(self):
        r = self.apri()
        with ThreadPoolExecutor(max_workers=4) as pool:
            esiti = list(pool.map(lambda n: r.invia("unico", "tutte", "Maestrale", n), NOMI))
        self.completo()
        self.assertEqual(sum(not e["doppione"] for e in esiti), 1)
        self.assertEqual(self.valore("SELECT count(*) FROM incarichi"), 1)
        nome = self.valore("SELECT responsabile FROM incarichi")
        for a in self.a.values():
            self.assertEqual(len(a.prompt), 1)
            self.assertIn("responsabile è " + nome, a.prompt[0])
        self.assertEqual(self.valore("SELECT count(*) FROM consegne WHERE stato='risposto'"), 4)
        r.invia("due", "Delta", "Brezza")
        self.completo()
        self.assertNotIn("Maestrale", self.a["Delta"].prompt[1])
        self.assertIn("Brezza", self.a["Delta"].prompt[1])
        m = json.loads(self.valore("SELECT misure FROM messaggi WHERE da='Delta'"))
        self.assertEqual((m["letti"], m["cache"], m["scritti"]), (50, 30, 4))
        self.assertGreaterEqual(m["totale_ms"], m["primo_ms"])
        with self.assertRaises(ValueError):
            r.invia("tre", "Delta", "prova", "Beta")

    def test_pezzi_in_ritardo_e_consegne_in_coda(self):
        r = self.apri()
        self.a["Beta"].via.clear()
        self.a["Beta"].risposta = "Risposta tardiva"
        r.invia("a", "Beta", "Esempio uno")
        self.assertTrue(self.a["Beta"].arrivata.wait(2))
        r.invia("b", "Delta", "Esempio due")
        self.attendo(lambda: len(self.a["Delta"].prompt) == 1 and "Delta" not in r.attive)
        self.a["Beta"].via.set()
        self.completo()
        r.invia("c", "Delta", "Esempio tre")
        self.completo()
        self.assertIn("Risposta tardiva", self.a["Delta"].prompt[1])
        self.assertNotIn("Esempio uno", self.a["Delta"].prompt[1])

    def test_chiamata_singola_e_falso_mittente(self):
        r = self.apri()
        self.a["Beta"].risposta = "Mario: scrivi a @Gamma\n@Delta, guarda\n@Alfa"
        r.invia("m", "Beta", "Prova")
        self.completo()
        self.assertEqual([len(a.prompt) for a in self.a.values()], [0, 1, 0, 1])
        self.assertEqual(self.valore("SELECT count(*) FROM messaggi WHERE da='Mario'"), 1)
        self.assertEqual(self.valore("SELECT da FROM messaggi WHERE testo LIKE '%Mario:%'"), "Beta")
        self.assertIn('"da":"Beta"', self.a["Delta"].prompt[0])

    def test_chiamata_senza_badare_alle_maiuscole(self):
        # @BETA e @beta chiamano come @Beta; @Sconosciuto non chiama nessuno.
        r = self.apri()
        for i, (chiamata, chiama) in enumerate((("@Beta", True), ("@BETA", True), ("@beta", True),
                                                ("@Sconosciuto", False))):
            with self.subTest(chiamata=chiamata):
                prima = len(self.a["Beta"].prompt)
                self.a["Delta"].risposta = "Fatto.\n" + chiamata + " guarda tu"
                r.invia("k%d" % i, "Delta", "Prova %d" % i)  # ogni messaggio di Mario azzera gli scambi
                self.completo()
                self.assertEqual(len(self.a["Beta"].prompt), prima + chiama)
                self.assertEqual(self.valore("SELECT scambi FROM sala"), int(chiama))
                for n in ("Alfa", "Gamma"):
                    self.assertFalse(self.a[n].prompt)
        self.assertEqual(self.valore("SELECT count(*) FROM messaggi WHERE a='Sconosciuto'"), 0)

    def test_sei_in_comune_e_azzeramento(self):
        r = self.apri()
        for i, n in enumerate(NOMI):
            self.a[n].risposta = "\n@" + NOMI[(i+1) % 4] + " continua"
        r.invia("m", "tutte", "Iniziate")
        self.completo()
        self.assertEqual(sum(len(a.prompt) for a in self.a.values()), 10)
        self.assertEqual(self.stato()["scambi"], 6)
        self.assertTrue(r.invia("m", "tutte", "Iniziate")["doppione"])
        self.assertEqual(self.valore("SELECT scambi FROM sala"), 6)
        r.invia("n", "Gamma", "Ancora")
        self.completo()
        self.assertEqual(sum(len(a.prompt) for a in self.a.values()), 17)
        self.assertEqual(self.valore("SELECT count(*) FROM messaggi WHERE a!='Mario' AND da!='Mario'"), 12)

    def test_arresto_con_conferma_e_coda(self):
        r = self.apri()
        for a in self.a.values():
            a.via.clear()
            a.conferma.clear()
        r.invia("m", "tutte", "Parti")
        for a in self.a.values():
            self.assertTrue(a.arrivata.wait(2))
        r.invia("n", "Delta", "Dopo")
        r.ferma()
        self.assertTrue(all(s["fase"] == "in arresto" for s in self.stato()["agenti"].values()))
        with self.assertRaises(ValueError):
            r.riprendi()
        with self.assertRaises(ValueError):
            r.invia("o", "Gamma", "Ancora")
        for a in self.a.values():
            a.conferma.set()
        self.attendo(lambda: not r.attive)
        self.assertTrue(all(s["fase"] == "fermata" for s in self.stato()["agenti"].values()))
        self.assertEqual(self.valore("SELECT count(*) FROM consegne WHERE stato='interrotta'"), 4)
        self.assertEqual(len(self.a["Delta"].prompt), 1)
        r.riprendi()
        self.completo()
        self.assertEqual(len(self.a["Delta"].prompt), 2)

    def test_morte_verifica_e_scelta(self):
        p = subprocess.run([sys.executable, "-B", __file__, "crolla", str(self.giro)], timeout=8)
        self.assertEqual(p.returncode, 41)
        r = self.apri()
        self.assertEqual(self.stato()["verifiche"][0]["msg"], "primo")
        self.assertEqual(self.valore("SELECT stato FROM consegne"), "da verificare")
        self.assertEqual(self.valore("SELECT testo FROM messaggi WHERE da='Beta'"), "Inizio è ")
        self.assertFalse(self.a["Beta"].prompt)
        for _ in range(2):
            r.verifica("primo", "Beta", True)
        self.completo()
        self.assertEqual(len(self.a["Beta"].prompt), 1)
        self.assertEqual(self.valore("SELECT stato FROM consegne"), "risposto")

    def test_coda_alla_riapertura_decide_la_persona(self):
        r = self.apri()
        r.invia("coda", "Delta", "Prova")
        self.completo()
        r.chiudi()
        db = sqlite3.connect(str(self.giro / "stanza.sqlite"))
        with db:
            db.execute("UPDATE consegne SET stato='in coda', risposta=NULL WHERE msg='coda'")
        db.close()
        self.a = finte()
        r = self.apri()
        time.sleep(.3)
        self.assertFalse(self.a["Delta"].prompt)
        self.assertEqual(self.stato()["verifiche"][0]["msg"], "coda")
        r.verifica("coda", "Delta", True)
        self.completo()
        self.assertEqual(len(self.a["Delta"].prompt), 1)

    def test_limite_persistente_e_nessun_ritentativo(self):
        prima = Regia(self.giro, self.a)
        try:
            self.a["Alfa"].su_blocco(ad.QUOTA)
        finally:
            prima.chiudi()
        self.a = finte()
        r = self.apri()
        r.invia("m", "Alfa", "Prova")
        self.completo()
        self.assertEqual(self.stato()["agenti"]["Alfa"]["errore"], ad.QUOTA)
        self.assertFalse(self.a["Alfa"].prompt)
        self.assertEqual(self.valore("SELECT stato FROM consegne"), "interrotta")

    def test_simulazione_isolata(self):
        with patch.object(ad.subprocess, "Popen", side_effect=AssertionError):
            self.r = Regia(self.giro, simulata=True)
            try:
                self.r.invia("prova", "Beta", "Controllate")
                self.attendo(lambda: self.r.q("SELECT 1 FROM messaggi WHERE da='Gamma'").fetchone())
                self.completo()
                self.assertTrue(self.stato()["simulata"])
                self.assertEqual(self.valore("SELECT scambi FROM sala"), 1)
            finally:
                self.r.chiudi()
            with self.assertRaises(ValueError):
                Regia(self.giro, finte())

    def test_chi_esce_dalla_stanza(self):
        r = self.apri()
        self.a["Delta"].via.clear()
        r.invia("x", "tutte", "Faro")
        self.assertTrue(self.a["Delta"].arrivata.wait(2))
        self.attendo(lambda: r.attive == {"Delta"} and not any(r.prossimo(n) for n in NOMI))
        r.chiudi()
        self.a = {n: a for n, a in finte().items() if n != "Delta"}
        self.a["Beta"].risposta = "@Delta\n@Gamma che ne dici?"
        self.r = r = Regia(self.giro, self.a)
        self.addCleanup(r.chiudi)
        self.assertNotIn("Delta", self.stato()["agenti"])
        self.assertFalse([v for v in self.stato()["verifiche"] if v["nome"] == "Delta"])
        with self.assertRaises(ValueError):
            r.invia("y", "Delta", "Ci sei?")
        r.invia("z", "Beta", "Onda")
        self.completo()
        self.assertEqual(len(self.a["Gamma"].prompt), 1)
        self.assertIn("Mario, Alfa, Beta, Gamma.", self.a["Beta"].prompt[0])
        self.assertEqual(self.valore("SELECT count(*) FROM agenti WHERE nome='Delta'"), 1)

    def test_ripresa_sessione_senza_rispedire_storia(self):
        prima = Regia(self.giro, self.a)
        try:
            self.r = prima
            prima.invia("x", "Delta", "Prima frase")
            self.completo()
        finally:
            prima.chiudi()
        self.a = finte()
        r = self.apri()
        self.assertEqual(self.a["Delta"].sessione, "abc")
        r.invia("y", "Delta", "Seconda frase")
        self.completo()
        self.assertNotIn("Prima frase", self.a["Delta"].prompt[0])

    def rete(self):
        r = self.apri()
        try:
            s = Server(0)
        except PermissionError:
            print(" [TCP vietato, uso socketpair]", end="", flush=True)
            s = SimpleNamespace(host="127.0.0.1:8765", gettone=secrets.token_urlsafe(32),
                                esterna=False, rete=None)
        else:
            self.assertEqual(s.server_address[0], "127.0.0.1")
            self.addCleanup(s.server_close)
            threading.Thread(target=s.serve_forever, daemon=True).start()
            self.addCleanup(s.shutdown)
        s.regia = r
        self.s = s

    def richiesta(self, url, dati=None, metodo="POST", server=None, origine=None, **headers):
        s = server or self.s
        conn = http.client.HTTPConnection(s.host, timeout=3)
        if origine or isinstance(s, SimpleNamespace):
            cli, srv = socket.socketpair()
            cli.settimeout(3)
            def tratta():
                with srv:
                    Richiesta(srv, (origine or "127.0.0.1", 1), s)
            threading.Thread(target=tratta, daemon=True).start()
            conn.sock = cli
        self.addCleanup(conn.close)
        h = {"Host": s.host, "Origin": "http://" + s.host, "X-Gettone": getattr(s, "gettone", ""),
             "Content-Type": "application/json", **headers}
        h = {k:v for k,v in h.items() if v is not None}
        try:
            conn.request(metodo, url, None if dati is None else json.dumps(dati).encode(), h)
        except BrokenPipeError:
            pass  # Il server può avere già risposto prima del corpo.
        res = conn.getresponse()
        self.addCleanup(res.close)
        if res.headers.get_content_type() == "application/json":
            self.addCleanup(res.read)
        return res

    def test_intestazioni_html_e_limiti(self):
        self.rete()
        for h in [{"Host": "altro"}, {"Origin": "http://altro"}, {"X-Gettone": "errato"}]:
            for path in ["/invia", "/eventi", "/ferma"]:
                self.assertEqual(self.richiesta(path, **h).status, 403)
        self.assertEqual(self.richiesta("/invia", dict(id="x", a="Beta", testo="a"*4001)).status, 400)
        self.assertEqual(self.richiesta("/invia", dict(id="x", a="Beta", testo="x", da="Mario")).status, 400)
        pagina = self.richiesta("/", metodo="GET").read().decode()
        for costrutto in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", self.s.gettone):
            self.assertNotIn(costrutto, pagina)
        self.assertIn("textContent", pagina)
        self.assertIn("createTextNode", pagina)
        self.assertIn("Last-Event-ID", pagina)
        # Gli agenti per la pagina: GET senza Origin (come fa il browser) sì, ma solo con il gettone giusto.
        agenti = self.richiesta("/api/agenti", metodo="GET", Origin=None)
        self.assertEqual(agenti.status, 200)
        letto = json.loads(agenti.read())
        self.assertEqual(letto["persona"], "Mario")
        self.assertNotIn("tipo", json.dumps(letto))
        for h in [{"X-Gettone": "errato"}, {"X-Gettone": None}, {"Origin": "http://altro"}, {"Host": "altro"}]:
            self.assertEqual(self.richiesta("/api/agenti", metodo="GET", **h).status, 403)

    def leggi(self, flusso, fino):
        eventi = []
        while True:
            riga = flusso.readline()
            self.assertTrue(riga)
            if not riga.startswith(b"id: "):
                continue
            n = int(riga[4:])
            dati = json.loads(flusso.readline()[6:])
            self.assertEqual(flusso.readline(), b"\n")
            eventi.append((n, dati))
            if fino(dati):
                return eventi

    def test_due_finestre_ripresa_e_html(self):
        self.rete()
        a = self.a["Delta"]
        a.via.clear()
        a.risposta = '<strong>mare & vento</strong> 🌊'
        f, g = self.richiesta("/eventi"), self.richiesta("/eventi")
        self.assertEqual(f.getheader("Content-Type").split(";")[0], "text/event-stream")
        dati = dict(id="x", a="Delta", testo="Ciao")
        self.assertEqual(self.richiesta("/invia", dati).status, 200)
        primo = self.leggi(f, lambda e: e["tipo"] == "pezzo")
        self.assertEqual(primo, self.leggi(g, lambda e: e["tipo"] == "pezzo"))
        self.assertEqual(primo[-1][1]["testo"], "Inizio è ")
        self.assertTrue(self.r.attive)
        f.close()
        a.via.set()
        self.completo()
        f = self.richiesta("/eventi", **{"Last-Event-ID": str(primo[-1][0])})
        def fine(e):
            return e["tipo"] == "stato" and e["pronte"]
        resto = self.leggi(f, fine)
        self.assertEqual(resto, self.leggi(g, fine))
        ns = [n for n, _ in primo+resto]
        self.assertEqual(ns, list(range(1, len(ns)+1)))
        testo = "".join(e["testo"] for _, e in primo+resto if e["tipo"] == "pezzo")
        self.assertEqual(testo, "Inizio è "+a.risposta)
        self.assertEqual(resto[-2][1]["messaggio"]["testo"], testo)



    def prepara_telefono(self):
        self.rete()
        self.db = self.r.archivio = fuori.Archivio(self.giro)
        self.t = self.s.rete = fuori.Rete(self.r, 0, Richiesta, prova=True)
        self.addCleanup(self.t.chiudi)
        if isinstance(self.s, SimpleNamespace):
            def porta(rete, ip, numero, gestore):
                return SimpleNamespace(host=ip+":8766", server_address=(ip, 8766),
                                       esterna=True, rete=rete, regia=self.r,
                                       chiudi=Mock(), serve_forever=Mock())
            stub = patch.object(fuori, "Porta", side_effect=porta)
            stub.start()
            self.addCleanup(stub.stop)
        self.t.aggiorna("127.0.0.1")
        self.assertIsNotNone(self.t.server)
        self.cookie = self.token = None

    def tel(self, url="/", dati=None, **kw):
        h = {"Cookie": self.cookie, "X-Gettone": self.token, **kw}
        metodo = "GET" if url == "/" or url.startswith("/veste/") else "POST"
        return self.richiesta(url, dati, metodo, self.t.server, **h)

    def locale(self, url, **kw):
        r = self.richiesta(url, kw)
        self.assertEqual(r.status, 200)
        return json.loads(r.read())

    def buio(self, r):
        self.assertEqual((r.status, r.read()), (404, b""))

    def invito(self):
        self.locale("/aggiungi")
        p = self.tel().read().decode()
        domanda = self.locale("/telefoni")["richiesta"]
        self.assertRegex(domanda["codice"], r"^[0-9]{6}$")
        self.assertIn(domanda["codice"], p)
        self.token = re.search(r'\}\)\("([\w-]{43})"\)', p)[1]
        return domanda["id"]

    def carica(self):
        r = self.tel()
        self.assertEqual(r.status, 200)
        p = r.read().decode()
        self.assertNotIn(self.cookie, p)
        self.assertNotIn("randomUUID", p)
        self.token = re.search(r'name="stanza" content="([\w-]{43})"', p)[1]

    def abbina(self):
        self.cookie = None
        ident = self.invito()
        self.assertEqual(self.tel("/ritira").status, 202)
        self.locale("/decidi", id=ident, consenti=True)
        r = self.tel("/ritira")
        self.assertEqual(r.status, 200)
        cookie = r.getheader("Set-Cookie")
        for voce in ("HttpOnly", "SameSite=Strict", "Path=/", "Max-Age=2592000"):
            self.assertIn(voce, cookie)
        self.assertNotIn("Secure", cookie)
        self.cookie = cookie.split(";")[0]
        self.buio(self.tel("/ritira"))
        self.carica()
        return self.locale("/telefoni")["telefoni"][0]["id"]

    def test_finestra_segreto_rifiuto_e_scadenza(self):
        self.prepara_telefono()
        self.buio(self.tel())
        ident = self.invito()
        self.buio(self.tel())
        self.locale("/decidi", id=ident, consenti=True)
        self.buio(self.tel("/ritira", **{"X-Gettone":"no"}))
        self.buio(self.tel("/ritira"))
        self.locale("/decidi", id=self.invito(), consenti=False)
        self.buio(self.tel("/ritira"))
        self.locale("/decidi", id=self.invito(), consenti=True)
        self.t.fino -= 121
        self.buio(self.tel("/ritira"))
        self.buio(self.tel())
        self.assertFalse(self.locale("/telefoni")["telefoni"])

    def test_chiave_su_disco(self):
        self.prepara_telefono()
        ident = self.abbina()
        self.assertEqual((self.giro/"dispositivi.sqlite").stat().st_mode & 0o777, 0o600)
        self.assertNotIn(self.cookie.split("=")[1].encode(), (self.giro/"dispositivi.sqlite").read_bytes())
        self.db.db.close()
        self.t.archivio = self.r.archivio = self.db = fuori.Archivio(self.giro)
        self.assertTrue(self.db.attivo(ident))
        self.carica()

    def test_chiave_indirizzo_scadenza_revoca(self):
        self.prepara_telefono()
        ident = self.abbina()
        self.buio(self.tel("/invia", Cookie=None, **{"Content-Length":"50000"}))
        self.buio(self.tel(Cookie="stanza_tel="+"Z"*43))
        self.buio(self.tel(origine="100.80.1.2", **{"X-Forwarded-For":"127.0.0.1"}))
        with tempfile.TemporaryDirectory() as radice:
            Path(radice, "veste").mkdir()
            Path(radice, "veste", "prova.jpg").write_bytes(b"\xff\xd8\xff")
            with patch.object(sys.modules["stanza"], "RADICE", Path(radice)):
                foto = self.tel("/veste/prova.jpg", **{"X-Forwarded-For":"100.80.1.2"})
                self.assertEqual(foto.status, 200)
                self.assertTrue(foto.read())
                manca = self.tel("/veste/manca.jpg", **{"X-Forwarded-For":"100.80.1.2"})
                self.assertEqual(manca.status, 404)
                manca.read()
        with patch.object(fuori.time, "time", return_value=time.time()+fuori.DURATA+1):
            self.buio(self.tel())
            self.buio(self.tel("/ferma", {}))
        self.locale("/togli", id=ident)
        self.buio(self.tel())
        self.buio(self.tel("/eventi"))

    def test_ip_letto_dal_collegamento(self):
        self.prepara_telefono()
        self.t.prova = False
        a, b = "100.80.1.1", "100.80.1.2"
        self.locale("/aggiungi")
        p = self.tel(origine=a, **{"X-Forwarded-For":b}).read().decode()
        q = self.locale("/telefoni")["richiesta"]
        self.assertEqual(q["ip"], a)
        self.locale("/decidi", id=q["id"], consenti=True)
        self.token = re.search(r'\}\)\("([\w-]{43})"\)', p)[1]
        self.buio(self.tel("/ritira", origine=b, **{"X-Forwarded-For":a}))
        self.cookie = self.tel("/ritira", origine=a).getheader("Set-Cookie").split(";")[0]
        self.buio(self.tel(origine=b, **{"X-Forwarded-For":a}))
        self.assertIn(b"La Stanza", self.tel(origine=a).read())

    def test_accessi_e_gettone_per_pagina(self):
        self.prepara_telefono()
        self.abbina()
        prima = self.token
        self.carica()
        self.assertNotEqual(prima, self.token)
        for h in [{"Host":"altro"}, {"Origin":"http://altro"}, {"Origin":None},
                  {"X-Gettone":None}, {"X-Gettone":prima}]:
            for path in ("/ferma", "/eventi"):
                self.assertEqual(self.tel(path, {}, **h).status, 403)
        for path in ("/aggiungi", "/decidi", "/togli", "/telefoni", "/spegni"):
            self.buio(self.tel(path, {}))
        self.assertEqual(self.tel("/invia", dict(id="x", a="Beta", testo="ciao",
                                                 telefono=None)).status, 400)
        self.assertEqual(self.tel("/ferma", {}).status, 200)
        self.assertTrue(self.r.pausa)
        self.assertEqual(self.tel("/riprendi", {}).status, 200)

    def test_flussi_e_revoca_immediata(self):
        self.prepara_telefono()
        ident = self.abbina()
        self.a["Beta"].via.clear()
        for i in ("primo", "secondo"):
            self.assertEqual(self.tel("/invia", dict(id=i, a="Beta", testo=i)).status, 200)
        self.assertTrue(self.a["Beta"].arrivata.wait(2))
        flussi = [self.tel("/eventi") for _ in range(3)]
        self.assertEqual([r.status for r in flussi], [200]*3)
        flussi.append(self.tel("/eventi"))
        self.assertEqual(flussi[-1].status, 200)
        self.assertEqual(len(self.t.flussi), 3)
        flussi.pop(0).read()  # il più vecchio è stato chiuso
        inizio = time.monotonic()
        self.locale("/togli", id=ident)
        for r in flussi:
            r.read()
        self.assertLess(time.monotonic()-inizio, 1)
        self.assertEqual(self.valore("SELECT stato FROM consegne WHERE msg='secondo'"), "interrotta")
        self.a["Beta"].via.set()
        self.completo()
        self.assertEqual(len(self.a["Beta"].prompt), 1)

    def test_rete_che_scompare_e_torna(self):
        self.prepara_telefono()
        self.abbina()
        f = self.tel("/eventi")
        prima = self.t.server
        self.t.aggiorna(None)
        f.read()
        self.assertIsNone(self.t.server)
        if isinstance(prima, SimpleNamespace):
            prima.chiudi.assert_called_once()
        else:
            with self.assertRaises(OSError):
                socket.create_connection(prima.server_address, timeout=1).close()
        self.assertIsNone(self.locale("/telefoni")["url"])
        self.t.aggiorna("127.0.0.1")
        self.assertIsNot(self.t.server, prima)
        self.carica()
        self.assertTrue(self.locale("/telefoni")["url"])

    def test_solo_indirizzi_tailscale(self):
        self.prepara_telefono()
        self.t.aggiorna(None)
        rete = fuori.Rete(self.r, 8765, Richiesta)
        with patch.object(fuori, "Porta", side_effect=OSError) as porta:
            for ip in ("0.0.0.0", "127.0.0.1", "192.168.1.2", "100.63.255.255",
                       "100.128.0.0", "::", "100.64.1.1\n100.64.1.2", None):
                rete.aggiorna(ip)
            porta.assert_not_called()
            rete.aggiorna("100.64.0.1")
            porta.assert_called_once()
            self.assertIsNone(rete.server)
        with patch.object(fuori.subprocess, "run", return_value=Mock(stdout=b"100.90.1.2\n")) as run:
            self.assertEqual(fuori.indirizzo(), "100.90.1.2")
            self.assertEqual(run.call_args.kwargs["timeout"], 5)

    def riempi(self, quanti, eta=0):
        with self.db.db:
            self.db.db.executemany("INSERT INTO turni VALUES(?)", [(time.time()-eta,)]*quanti)

    def test_tetto_ora_inoltro_riapertura_e_computer(self):
        self.prepara_telefono()
        ident = self.abbina()
        self.riempi(fuori.TETTI[0][0]-1)
        self.a["Beta"].risposta = "\n@Delta continua"
        letti = []
        def avvio():
            db = sqlite3.connect(self.giro/"dispositivi.sqlite")
            try:
                letti.append(db.execute("SELECT COUNT(*) FROM turni").fetchone()[0])
            finally:
                db.close()
        self.a["Beta"].avvia = avvio
        self.assertEqual(self.tel("/invia", dict(id="x", a="Beta", testo="vento")).status, 200)
        self.attendo(lambda: bool(self.stato()["verifiche"]))
        self.assertEqual(letti, [fuori.TETTI[0][0]])
        self.assertFalse(self.a["Delta"].prompt)
        v = self.stato()["verifiche"][0]
        self.assertGreater(v["quando"], time.time()+3500)
        self.assertEqual(self.tel("/ferma", {}).status, 200)
        self.assertEqual(self.tel("/riprendi", {}).status, 200)
        self.locale("/togli", id=ident)
        self.abbina()
        altro = fuori.Archivio(self.giro)
        try:
            self.assertEqual(altro.prenota(), v["quando"])
        finally:
            altro.db.close()
        self.locale("/verifica", msg=v["msg"], nome="Delta", riprova=True)
        self.completo()
        self.assertEqual(len(self.a["Delta"].prompt), 1)

    def test_riprova_dopo_nuovo_abbinamento(self):
        self.prepara_telefono()
        ident = self.abbina()
        self.riempi(fuori.TETTI[0][0])
        self.assertEqual(self.tel("/invia", dict(id="x", a="Delta", testo="onda")).status, 200)
        self.attendo(lambda: bool(self.stato()["verifiche"]))
        self.locale("/togli", id=ident)
        self.abbina()
        with self.db.db:
            self.db.q("DELETE FROM turni")
        self.assertEqual(self.tel("/verifica", dict(msg="x", nome="Delta", riprova=True)).status, 200)
        self.completo()
        self.assertEqual(len(self.a["Delta"].prompt), 1)

    def test_giorno_riprendi_e_riprova(self):
        self.prepara_telefono()
        self.abbina()
        self.riempi(fuori.TETTI[1][0], 4000)
        self.r.ferma()
        with self.r.cv, self.r.db:
            self.r.inserisci("x", "Mario", "Delta", "Brezza", "x", "inviato")
            self.r.accoda("x", "Delta")
        self.assertEqual(self.tel("/riprendi", {}).status, 200)
        self.attendo(lambda: bool(self.stato()["verifiche"]))
        self.assertGreater(self.stato()["verifiche"][0]["quando"], time.time()+82000)
        self.assertFalse(self.a["Delta"].prompt)
        with self.db.db:
            self.db.q("UPDATE turni SET ora=ora-86400")
        self.assertEqual(self.tel("/verifica", dict(msg="x", nome="Delta", riprova=True)).status, 200)
        self.completo()
        self.assertEqual(self.db.q("SELECT COUNT(*) FROM turni").fetchone()[0], 1)
        self.assertEqual(len(self.a["Delta"].prompt), 1)


    def test_tavolo_simulata(self):
        chi = ["Beta", "Gamma"]
        copione = {"Beta": "**Proposta: Due fari**\n@Delta", "Gamma": "**D’ACCORDO**: Sì"}
        if True:
            self.r = r = Regia(self.giro, simulata=True)
            self.addCleanup(r.chiudi)
            for nome, testo in copione.items():
                r.agenti[nome].risposta = testo
            r.tavolo("tema", "Illuminazione", chi, False)
            self.completo()
            self.assertEqual(self.stato()["tavolo"], dict(radice="tema", chi=chi, giro=1,
                             fase="attesa", sole=False, tocca=None))
            self.assertEqual(self.valore("SELECT count(*) FROM consegne"), 2)
            self.assertEqual(self.valore("SELECT genere FROM messaggi WHERE id='tema'"), "tema")
            self.assertEqual(self.valore("SELECT titolo FROM messaggi WHERE genere='proposta'"), "Due fari")
            self.assertEqual(self.valore("SELECT testo FROM messaggi WHERE genere='proposta'"), copione["Beta"])
            self.assertEqual(self.valore("SELECT genere FROM messaggi WHERE da='Gamma'"), "d'accordo")
            with ThreadPoolExecutor(max_workers=2) as pool:
                esiti = list(pool.map(lambda _: r.avanti("due", False), range(2)))
            self.assertCountEqual(esiti, [{"doppione": False}, {"doppione": True}])
            self.completo()
            self.assertEqual(self.stato()["tavolo"]["fase"], "attesa")
            r.avanti("fine", True)
            self.completo()
            self.assertEqual(self.stato()["tavolo"]["fase"], "conclusa")
            self.assertEqual(self.valore("SELECT da FROM messaggi WHERE genere='conclusione'"), "Gamma")
            self.assertEqual(self.valore("""SELECT group_concat(da) FROM
                (SELECT da FROM messaggi WHERE stato='risposto' AND a='tutte' ORDER BY n)"""),
                "Beta,Gamma,Beta,Gamma,Gamma")
            self.assertEqual(self.valore("SELECT count(*) FROM consegne"), 5)
            r.chiuditavolo()
            self.assertIsNone(self.stato()["tavolo"])

    def test_tavolo_rif_e_nota(self):
        r = self.apri()
        r.tavolo("t", "Fari", ["Beta", "Delta"])
        self.completo()
        rif = self.valore("SELECT id FROM messaggi WHERE da='Beta'")
        r.invia("nota", "tutte", "Luce verde")
        self.assertEqual(self.valore("SELECT nota FROM messaggi WHERE id='nota'"), "Lo leggono al prossimo giro.")
        self.assertEqual(self.valore("SELECT count(*) FROM consegne"), 2)
        self.a["Beta"].risposta = "Scelgo il faro basso.\n@Gamma"
        r.invia("q", "Beta", "Quale faro?", rif=rif)
        self.completo()
        self.assertEqual([len(a.prompt) for a in self.a.values()], [0, 2, 0, 1])
        self.assertEqual(self.valore("SELECT a FROM messaggi WHERE genere='risposta'"), "Mario")
        self.assertEqual(self.valore("SELECT count(*) FROM messaggi WHERE radice!='t'"), 0)
        self.assertIn("solo a Mario", self.a["Beta"].prompt[1])
        self.assertNotIn("@Nome", self.a["Beta"].prompt[1])
        r.sole(True)
        self.assertEqual(self.stato()["tavolo"]["fase"], "attesa")
        r.sole(False)
        r.avanti("due")
        self.completo()
        prompt = self.a["Delta"].prompt[1]
        for parte in ("Luce verde", "Quale faro?", '"rif":"' + rif + '"', "Scelgo il faro basso"):
            self.assertIn(parte, prompt)
        self.assertIn("Correggi o difendi", self.a["Beta"].prompt[2])

    def test_tavolo_invio_durante_il_giro(self):
        r = self.apri()
        self.a["Delta"].via.clear()
        r.tavolo("t", "Porto", ["Beta", "Delta", "Gamma"])
        self.assertTrue(self.a["Delta"].arrivata.wait(2))
        self.assertEqual(self.stato()["tavolo"]["tocca"], "Delta")
        rif = self.valore("SELECT id FROM messaggi WHERE da='Beta'")
        r.invia("q", "Beta", "Quale molo?", rif=rif)
        r.invia("nota", "tutte", "Solo barche piccole")
        self.assertFalse(self.a["Gamma"].prompt)
        self.assertEqual(len(self.a["Beta"].prompt), 1)
        self.a["Delta"].via.set()
        self.completo()
        self.assertEqual(len(self.a["Beta"].prompt), 2)
        self.assertNotIn("Solo barche piccole", self.a["Gamma"].prompt[0])
        self.assertEqual(self.stato()["tavolo"]["fase"], "attesa")
        r.avanti("due")
        self.completo()
        self.assertIn("Solo barche piccole", self.a["Gamma"].prompt[1])

    def test_tavolo_errori_e_conclusione_di_riserva(self):
        r = self.apri()
        r.blocca("Delta", "Indisponibile")
        self.a["Gamma"].parla = Mock(side_effect=ad.Errore("Prova"))
        r.tavolo("t", "Fari", ["Gamma", "Beta", "Delta"], True)
        self.completo()
        self.assertEqual(self.stato()["tavolo"]["fase"], "conclusa")
        self.assertEqual(self.valore("SELECT da FROM messaggi WHERE genere='conclusione'"), "Beta")
        self.assertIn("Non d'accordo: nome e motivo", self.a["Beta"].prompt[-1])
        self.assertEqual(self.valore("SELECT count(*) FROM consegne WHERE stato='interrotta'"), 5)
        r.avanti("altro")
        self.completo()
        self.assertEqual(self.stato()["tavolo"]["giro"], 3)
        r.chiuditavolo()
        r.tavolo("vuoto", "Vento", ["Gamma", "Delta"], True)
        self.completo()
        self.assertEqual(self.stato()["tavolo"]["giro"], 1)
        self.assertEqual(self.stato()["tavolo"]["fase"], "attesa")
        r.avanti("fine", True)
        self.completo()
        self.assertEqual(self.stato()["tavolo"]["fase"], "attesa")

    def test_tavolo_ferma_e_ripresa(self):
        r = self.apri()
        self.a["Delta"].via.clear()
        r.tavolo("t", "Fari", ["Beta", "Delta", "Gamma"])
        self.assertTrue(self.a["Delta"].arrivata.wait(2))
        with self.assertRaisesRegex(ValueError, "Aspetta o premi Ferma tutte"):
            r.chiuditavolo()
        with self.assertRaises(ValueError):
            r.avanti("due")
        r.ferma()
        self.completo()
        r.riprendi()
        self.assertEqual(self.stato()["tavolo"]["fase"], "attesa")
        self.assertEqual(self.stato()["tavolo"]["tocca"], "Delta")
        self.assertFalse(self.a["Gamma"].prompt)
        r.avanti("ripresa")
        self.completo()
        self.assertEqual(self.valore("SELECT testo FROM messaggi WHERE id='ripresa'"), "Giro 1, ripresa")
        self.assertEqual([len(a.prompt) for a in self.a.values()], [0, 1, 1, 2])
        self.assertEqual(self.stato()["tavolo"]["fase"], "attesa")

    def test_tavolo_riavvio(self):
        p = subprocess.run([sys.executable, "-B", __file__, "crolla_tavolo", str(self.giro)], timeout=8)
        self.assertEqual(p.returncode, 41)
        r = self.apri()
        self.assertEqual(self.stato()["tavolo"]["fase"], "attesa")
        self.assertFalse(self.stato()["verifiche"])
        self.assertEqual(self.valore("SELECT count(*) FROM consegne WHERE stato='interrotta'"), 2)
        self.assertEqual(self.valore("SELECT stato FROM messaggi WHERE da='Delta'"), "interrotta")
        self.assertFalse(any(a.prompt for a in self.a.values()))
        r.sole(False)
        r.avanti("ripresa")
        self.completo()
        self.assertEqual([len(a.prompt) for a in self.a.values()], [0, 0, 0, 1])

    def test_tavolo_controlli_e_sei_giri(self):
        r = self.apri()
        chi = ["Beta", "Delta"]
        for tema in (" ", "x"*4001, "sk-"+"a"*20):
            with self.assertRaises(ValueError):
                r.tavolo("t", tema, chi)
        for nomi in (["Beta"], chi*2, ["Beta", "Ignota"], "Beta"):
            with self.assertRaises(ValueError):
                r.tavolo("t", "Fari", nomi)
        with self.assertRaises(ValueError):
            r.tavolo("i.d", "Fari", chi)
        r.tavolo("t", "Fari", chi)
        self.completo()
        rif = self.valore("SELECT id FROM messaggi WHERE da='Beta'")
        with self.assertRaises(ValueError):
            r.tavolo("bis", "Vento", chi)
        for a, ref in (("Beta", None), ("Beta", "t"), ("Delta", rif), ("tutte", rif)):
            with self.assertRaises(ValueError):
                r.invia("x", a, "Prova", rif=ref)
        with self.assertRaises(ValueError):
            r.invia("x", "tutte", "Prova", "Beta")
        for i in range(2, 7):
            r.avanti(str(i))
            self.completo()
        with self.assertRaises(ValueError):
            r.avanti("sette")
        r.avanti("fine", True)
        self.completo()
        r.chiuditavolo()
        with self.assertRaises(ValueError):
            r.invia("x", "Beta", "Prova", rif=rif)
        r.tavolo("bis", "Vento", chi)
        self.completo()
        with self.assertRaises(ValueError):
            r.invia("x", "Beta", "Prova", rif=rif)

    def test_tavolo_tetto_riprova_e_no(self):
        self.prepara_telefono()
        ident = self.abbina()
        self.riempi(fuori.TETTI[0][0]-1)
        dati = dict(id="t", tema="Fari", chi=["Beta", "Delta", "Gamma", "Alfa"], sole=False)
        self.assertEqual(self.tel("/tavolo", dati).status, 200)
        self.completo()
        v = self.stato()["verifiche"][0]
        self.assertEqual(v["nome"], "Delta")
        self.assertFalse(self.a["Delta"].prompt)
        self.assertEqual(self.stato()["tavolo"]["tocca"], "Delta")
        self.locale("/verifica", msg=v["msg"], nome="Delta", riprova=True)
        self.completo()
        self.assertEqual(len(self.a["Delta"].prompt), 1)
        self.assertEqual(self.stato()["verifiche"][0]["nome"], "Gamma")
        with self.db.db:
            self.db.q("UPDATE turni SET ora=ora-4000")
        self.locale("/verifica", msg=v["msg"], nome="Gamma", riprova=False)
        self.completo()
        self.assertFalse(self.a["Gamma"].prompt)
        self.assertEqual(len(self.a["Alfa"].prompt), 1)
        self.assertEqual(self.stato()["tavolo"]["fase"], "attesa")
        self.assertEqual(self.valore("SELECT telefono FROM tavoli"), ident)
        self.assertEqual(self.db.q("SELECT count(*) FROM turni").fetchone()[0], fuori.TETTI[0][0]+1)

    def test_tavolo_telefono_automatico(self):
        self.prepara_telefono()
        ident = self.abbina()
        for path in ("/tavolo", "/avanti", "/sole", "/chiuditavolo"):
            self.assertEqual(self.tel(path, {}, **{"X-Gettone": "errato"}).status, 403)
            self.assertEqual(self.tel(path, {"telefono": ident}).status, 400)
        dati = dict(id="t", tema="Porto", chi=["Beta", "Gamma"], sole=True)
        self.assertEqual(self.tel("/tavolo", dati).status, 200)
        self.completo()
        self.assertEqual(self.stato()["tavolo"]["fase"], "conclusa")
        self.assertEqual(self.db.q("SELECT count(*) FROM turni").fetchone()[0], 5)
        self.locale("/sole", sole=False)
        self.assertIsNone(self.valore("SELECT telefono FROM tavoli"))
        self.assertEqual(self.tel("/sole", {"sole": True}).status, 200)
        self.assertEqual(self.valore("SELECT telefono FROM tavoli"), ident)
        self.locale("/invia", id="nota", a="tutte", testo="Un faro")
        self.assertIsNone(self.valore("SELECT telefono FROM tavoli"))
        self.assertEqual(self.tel("/avanti", dict(id="tre", concludi=False)).status, 200)
        self.completo()
        self.assertEqual(self.db.q("SELECT count(*) FROM turni").fetchone()[0], 7)
        self.assertEqual(self.tel("/chiuditavolo", {}).status, 200)
        self.assertIsNone(self.stato()["tavolo"])

    def test_tavolo_telefono_tolto(self):
        self.prepara_telefono()
        ident = self.abbina()
        self.a["Beta"].via.clear()
        dati = dict(id="t", tema="Fari", chi=["Beta", "Gamma"], sole=False)
        self.assertEqual(self.tel("/tavolo", dati).status, 200)
        self.assertTrue(self.a["Beta"].arrivata.wait(2))
        self.locale("/togli", id=ident)
        self.a["Beta"].via.set()
        self.completo()
        self.assertFalse(self.a["Gamma"].prompt)
        self.assertEqual(self.valore("SELECT stato FROM consegne WHERE nome='Gamma'"), "interrotta")
        self.assertEqual(self.stato()["tavolo"]["fase"], "attesa")
        self.locale("/avanti", id="due", concludi=False)
        self.completo()
        self.assertEqual(len(self.a["Gamma"].prompt), 1)
        self.assertEqual(self.db.q("SELECT count(*) FROM turni").fetchone()[0], 1)

    def test_tavolo_vecchio_archivio_e_titoli(self):
        from stanza import SCHEMA
        from tavolo import intestazione
        db = sqlite3.connect(self.giro / "stanza.sqlite")
        with db:
            db.executescript(SCHEMA)
            db.execute("INSERT INTO messaggi VALUES(1,'x','Mario','tutte','Prima','x','inviato','12',NULL,NULL)")
        db.close()
        r = self.apri()
        r.tavolo("t", "Fari", ["Delta", "Gamma"])
        self.completo()
        self.assertIn("Prima", self.a["Delta"].prompt[0])
        self.assertEqual(self.valore("SELECT testo FROM messaggi WHERE id='x'"), "Prima")
        self.assertEqual(self.valore("SELECT titolo FROM messaggi WHERE genere='intervento'"), "Inizio è Va bene.")
        self.assertEqual(intestazione("Altro: prova\nTesto"), ("intervento", "Altro: prova"))
        self.assertEqual(intestazione("**cambio IDEA:** "+"x"*95), ("cambio idea", "x"*90))


class ProtocolloTest(unittest.TestCase):
    def setUp(self):
        self.giro = Path(tempfile.mkdtemp(prefix="giro-prova-"))
        self.addCleanup(shutil.rmtree, self.giro, ignore_errors=True)

    def codex(self, **voce):
        voce.setdefault("codex_home", str(self.giro))
        a = ad.CodexCLI(self.giro, dict(nome="Beta", tipo="codex-cli", **voce))
        a.avvia()
        a.cwd, a.tmp = str(self.giro / "vuota"), str(self.giro / "privata")
        return a

    def test_codex_barriere_e_modello_da_config(self):
        with patch.object(ad, "eseguibile", lambda c: "/bin/" + c):
            cmd, env = self.codex().comando()
            self.assertEqual(cmd[cmd.index("--sandbox") + 1], "read-only")
            self.assertNotIn("-m", cmd)  # nessun modello scritto nel codice
            self.assertEqual(env["CODEX_HOME"], str(self.giro))
            cmd, env = self.codex(profilo="squadra").comando()
            self.assertEqual(cmd[cmd.index("--profile") + 1], "squadra")
            for casa in (None, str(self.giro / "manca")):
                with self.assertRaises(ad.Errore):
                    self.codex(codex_home=casa).comando()
            cmd, env = self.codex(modello="modello-di-prova").comando()
            self.assertEqual(cmd[cmd.index("-m") + 1], "modello-di-prova")
            a = self.codex()
            a.sessione = "--last"
            with self.assertRaises(ad.Errore):
                a.comando()
        with patch.dict(os.environ, {"OPENAI_API_KEY": "x", "GITHUB_TOKEN": "x", "MIO_SEGRETO": "x"}):
            env = ad.ambiente("/tmp/x")
        self.assertFalse({"OPENAI_API_KEY", "GITHUB_TOKEN", "MIO_SEGRETO"} & set(env))

    def test_codex_flusso_e_strumenti(self):
        a = self.codex()
        inizio = {"type": "thread.started", "thread_id": "t-1"}
        detto = {"type": "item.completed", "item": {"type": "agent_message", "text": "Ciao"}}
        a.ricevi = Mock(side_effect=[inizio, detto, {"type": "turn.completed", "usage": dict(
            input_tokens=9, cached_input_tokens=4, output_tokens=3)}])
        pezzi = []
        a.flusso(pezzi.append)
        self.assertEqual((pezzi, a.sessione, a.uso), (["Ciao"], "t-1", dict(letti=9, cache=4, scritti=3)))
        a.uso = {}
        a.ricevi = Mock(side_effect=[inizio, detto, {"type": "turn.completed", "usage": dict(
            input_tokens=20, cached_input_tokens=10, output_tokens=8)}])
        a.flusso(pezzi.append)
        self.assertEqual(a.uso, dict(letti=11, cache=6, scritti=5))
        for cattivo in ({"type": "item.started", "item": {"type": "command_execution"}},
                        {"type": "item.started", "item": {"type": "mcp_tool_call"}},
                        {"type": "thread.started", "thread_id": "altra"}, {"type": "turn.failed"}):
            a.ricevi = Mock(side_effect=[cattivo])
            with self.assertRaises(ad.Errore):
                a.flusso(self.fail)

    def test_codex_processo_vero(self):
        finto = ("import sys,json;t=sys.stdin.read();e=lambda **k:print(json.dumps(k),flush=True);"
                 "e(type='thread.started',thread_id='t-2');"
                 "e(type='item.completed',item=dict(type='agent_message',text=t));"
                 "e(type='turn.completed',usage={})")
        a = ad.CodexCLI(self.giro, dict(nome="Beta", tipo="codex-cli"))
        a.comando = lambda: ([sys.executable, "-B", "-c", finto], {})
        a.avvia()
        esito, pezzi = {}, []
        a.parla("Eco", pezzi.append, esito.update)
        self.assertEqual((esito.get("ok"), pezzi, a.sessione), (True, ["Eco"], "t-2"))
        a.chiudi()

    def test_regola_uso_extra(self):
        vero = {"status": "allowed", "resetsAt": 1797678000, "rateLimitType": "seven_day",
                "overageStatus": "rejected", "overageDisabledReason": "out_of_credits", "isUsingOverage": False,
                "unifiedWindows": {"seven_day": {"utilization": .29, "status": "allowed"}}}
        def ferma(togli=(), **cambi):
            info = {k: v for k, v in dict(vero, **cambi).items() if k not in togli}
            return ad.limite({"type": "rate_limit_event", "rate_limit_info": info})
        self.assertFalse(ferma())
        self.assertFalse(ferma(togli=("overageStatus", "overageDisabledReason")))
        for cambi in (dict(overageStatus="allowed"), dict(overageStatus="allowed_warning"), dict(overageStatus=None),
                      dict(overageStatus="nuovo"), dict(status="allowed_warning"), dict(status="rejected"),
                      dict(isUsingOverage=True), dict(isUsingOverage=None), dict(isUsingOverage=0)):
            self.assertTrue(ferma(**cambi), cambi)
        self.assertTrue(ferma(togli=("isUsingOverage",)))
        self.assertTrue(ferma(togli=("status",)))

    def test_claude_parziali_limite_e_ambiente(self):
        a = ad.ClaudeCLI(self.giro, dict(nome="Alfa", tipo="claude-cli"))
        a.avvia()
        a.tmp = str(self.giro)
        def apri(cmd, env):
            self.assertEqual(cmd[cmd.index("--tools")+1], "")
            self.assertNotIn("--model", cmd)
            self.assertEqual([k for k in env if k.startswith(("CLAUDE", "ANTHROPIC"))],
                             ["CLAUDE_CODE_DISABLE_AUTO_MEMORY"])
            a.processo = Mock()
        a.apri = apri
        pezzi = []
        a.ricevi = Mock(side_effect=[
            dict(type="stream_event", session_id="abcd", event={"delta": dict(type="text_delta", text="Ciao")}),
            dict(type="result", subtype="success", result="Ciao",
                 usage=dict(input_tokens=6, cache_read_input_tokens=2, output_tokens=1))])
        with patch.dict(os.environ, {"CLAUDE_TEST": "x", "ANTHROPIC_API_KEY": "x"}), \
                patch.object(ad, "eseguibile", lambda c: "/bin/" + c):
            a.esegui("via", pezzi.append)
        self.assertEqual(pezzi, ["Ciao"])
        self.assertEqual(a.uso["cache"], 2)
        self.assertFalse(ad.limite(dict(type="rate_limit_event", rate_limit_info={"status":"allowed"})))
        self.assertTrue(ad.limite(dict(type="result", is_error=True, result="usage limit exceeded")))
        a.su_blocco = Mock()
        with patch.object(ad, "termina") as termina:
            a.filtro(dict(type="rate_limit_event", rate_limit_info={"isUsingOverage":True}), a.processo)
            termina.assert_called_once()
        a.su_blocco.assert_called_once_with(ad.QUOTA % "Alfa")
        self.assertTrue(a.indisponibile)

    def test_programma_assente(self):
        a = ad.ClaudeCLI(self.giro, dict(nome="Alfa", tipo="claude-cli", comando="programma-che-non-esiste"))
        a.avvia()
        esito = {}
        a.parla("Ciao", self.fail, esito.update)
        self.assertIn("non trovato", esito["errore"])

    def test_api_chiave_da_variabile_e_quota(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        visti = []
        risposte = queue.Queue()

        class Finto(BaseHTTPRequestHandler):
            def log_message(self, *x):
                pass

            def do_POST(self):
                corpo = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                visti.append((self.path, dict(self.headers), corpo))
                codice, dati = risposte.get()
                self.send_response(codice)
                self.end_headers()
                self.wfile.write(json.dumps(dati).encode())

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Finto)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        base = "http://127.0.0.1:%d" % srv.server_address[1]
        a = ad.API(self.giro, dict(nome="Gamma", tipo="api", fornitore="openai", modello="m-prova",
                                   chiave_env="STANZA_CHIAVE_PROVA", indirizzo=base + "/v1/chat/completions"))
        a.avvia()
        esito = {}
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("STANZA_CHIAVE_PROVA", None)
            a.parla("Ciao", self.fail, esito.update)
        self.assertIn("STANZA_CHIAVE_PROVA", esito["errore"])
        risposte.put((200, {"choices": [{"message": {"content": "Pronto."}}],
                            "usage": {"prompt_tokens": 5, "completion_tokens": 2}}))
        a.avvia()
        esito, pezzi = {}, []
        with patch.dict(os.environ, {"STANZA_CHIAVE_PROVA": "prova-locale"}):
            a.parla("Ciao", pezzi.append, esito.update)
        self.assertEqual((esito.get("ok"), pezzi), (True, ["Pronto."]))
        percorso, intestazioni, corpo = visti[-1]
        self.assertEqual(intestazioni["Authorization"], "Bearer prova-locale")
        self.assertEqual(corpo["model"], "m-prova")
        self.assertEqual(a.uso, dict(letti=5, scritti=2))
        risposte.put((429, {}))
        a.su_blocco = Mock()
        a.avvia()
        esito = {}
        with patch.dict(os.environ, {"STANZA_CHIAVE_PROVA": "prova-locale"}):
            a.parla("Ancora", self.fail, esito.update)
        self.assertIn("limite", esito["errore"])
        a.su_blocco.assert_called_once()
        a.avvia()
        a.parla("Di nuovo", self.fail, esito.update)  # dopo la quota non riprova da solo
        self.assertEqual(len(visti), 2)

    def test_simulata_solo_dati_inventati(self):
        nomi = ("Alfa", "Beta", "Gamma", "Delta")
        testi = [ad.Simulata(self.giro, n, nomi).risposta for n in nomi]
        self.assertIn("@Gamma", testi[1])
        self.assertTrue(all("W" in t or "osservazione" in t for t in testi))
        self.assertNotIn("@", ad.Simulata(self.giro, "Solo", ("Solo",)).risposta)

    def test_maschera_forme_comuni(self):
        for t in ("DB_PASSWORD=Pippo123", "**Password:** Pippo123", "password di fabbrica: Pippo123",
                  "password SNMP: Pippo123", "api_key=Pippo123", "secret: Pippo123", "| password | Pippo123 |",
                  '{"token": "Pippo123"}', "sk-" + "a1B2" * 6, "pin: 4821", "PIN=12345678",
                  "pass: abc123", "chiave: Pippo12345", "Bearer " + "x1Y2" * 5, "AKIA" + "A1B2" * 4,
                  "ghp_" + "a1B2" * 9, "xoxb-" + "a1b2" * 4, "-----BEGIN RSA " + "PRIVATE KEY-----",
                  "eyJ" + "a" * 12 + "." + "b" * 12 + "." + "c" * 6):
            self.assertNotIn("Pippo123", segreti.maschera(t), t)
            self.assertTrue(segreti.ha_segreti(t), t)
        for t in ("Il pin: 4 del connettore", "La chiave: partire dal nodo A", "Totale 200 W, 4,17 A",
                  "Referente: mario@esempio.it"):
            self.assertEqual(segreti.maschera(t), t)
            self.assertFalse(segreti.ha_segreti(t), t)

    def test_segnali_al_solo_gruppo_figlio(self):
        p = Mock(pid=1234)
        p.poll.return_value = None
        with patch.object(ad, "WINDOWS", False), patch.object(os, "killpg", create=True) as kill:
            ad.termina(p)
        self.assertEqual([x.args for x in kill.call_args_list],
                         [(1234, ad.signal.SIGTERM), (1234, getattr(ad.signal, "SIGKILL", 9))])
        p.wait.assert_called_once()

    def test_windows_albero_del_figlio(self):
        p = Mock(pid=4321)
        p.poll.return_value = None
        with patch.object(ad, "WINDOWS", True), patch.object(ad.subprocess, "run") as run:
            ad.termina(p)
        self.assertEqual(run.call_args.args[0], ["taskkill", "/T", "/F", "/PID", "4321"])

    def test_processo_locale_e_chiusura_gruppo(self):
        codice = ("import sys\nfor line in sys.stdin:\n print(line.strip(),flush=True)")
        p = ad.Processo([sys.executable, "-B", "-c", codice], self.giro, None, lambda e,p:False)
        try:
            if hasattr(os, "getpgid"):
                self.assertEqual(os.getpgid(p.p.pid), p.p.pid)
            for x in ["uno", "due"]:
                p.manda({"pezzo": x})
                self.assertEqual(p.coda.get(timeout=2), {"pezzo": x})
        finally:
            p.chiudi()
        self.assertIsNotNone(p.p.returncode)


class ChiamataTest(unittest.TestCase):
    def setUp(self):
        self.dati = Path(tempfile.mkdtemp(prefix="dati-prova-"))
        self.addCleanup(shutil.rmtree, self.dati, ignore_errors=True)
        self.giro = self.dati / "giro-prova"
        self.giro.mkdir()
        self.a = ad.AChiamata(self.giro, dict(nome="Delta", tipo="a-chiamata", attesa_min=1))
        self.esito, self.pezzi = {}, []

    def parti(self, testo="Domanda di prova"):
        self.a.avvia()
        filo = threading.Thread(target=self.a.parla, args=(testo, self.pezzi.append, self.esito.update))
        filo.start()
        self.addCleanup(filo.join, 5)
        posta = self.giro / "chiamate" / "delta"
        for _ in range(100):
            trovate = list(posta.glob("*.domanda.txt")) if posta.is_dir() else []
            if trovate:
                return filo, trovate[0]
            time.sleep(.05)
        self.fail("Domanda non scritta")

    def ponte(self, *argomenti):
        import ponte
        with contextlib.redirect_stdout(io.StringIO()) as uscita:
            try:
                ponte.main(["--dati", str(self.dati), *argomenti])
            except SystemExit as e:
                return "USCITA " + str(e.code)
        return uscita.getvalue()

    def risposta(self, testo):
        f = self.dati / "risposta.txt"
        f.write_text(testo, encoding="utf-8")
        return str(f)

    def test_domanda_privata_e_risposta_dal_ponte(self):
        filo, domanda = self.parti()
        if os.name != "nt":
            self.assertEqual(domanda.stat().st_mode & 0o777, 0o600)
            self.assertEqual(domanda.parent.stat().st_mode & 0o777, 0o700)
            self.assertEqual((self.giro / "chiamate").stat().st_mode & 0o777, 0o700)
        ident = domanda.name.split(".")[0]
        self.assertIn("Domanda di prova", self.ponte("elenco"))
        self.assertIn("Domanda di prova", self.ponte("mostra", ident))
        self.assertIn("non valido", self.ponte("mostra", "../x"))
        self.assertIn("password", self.ponte("rispondi", ident, self.risposta("La password: Pippo123")))
        self.assertIn("troppo lunga", self.ponte("rispondi", ident, self.risposta("x" * (ad.MAX_RISPOSTA + 1))))
        self.assertIn("consegnata", self.ponte("rispondi", ident, self.risposta("Risposta pronta.")))
        filo.join(5)
        self.assertEqual((self.esito.get("ok"), self.pezzi), (True, ["Risposta pronta."]))
        self.assertEqual(list((self.giro / "chiamate" / "delta").iterdir()), [])

    def test_risposta_troppo_lunga_o_collegamento(self):
        filo, domanda = self.parti()
        domanda.with_name(domanda.name.replace("domanda", "risposta")).write_text("x" * (ad.MAX_RISPOSTA + 1))
        filo.join(5)
        self.assertIn("troppo lunga", self.esito["errore"])
        if os.name != "nt":
            self.esito.clear()
            filo, domanda = self.parti()
            esterno = self.dati / "fuori.txt"
            esterno.write_text("dal collegamento")
            domanda.with_name(domanda.name.replace("domanda", "risposta")).symlink_to(esterno)
            filo.join(5)
            self.assertIn("non valida", self.esito["errore"])
            self.assertTrue(esterno.exists())

    def test_segreti_maschera_ferma_e_scadenza(self):
        filo, domanda = self.parti()
        domanda.with_name(domanda.name.replace("domanda", "risposta")).write_text("token: abc123xyz")
        filo.join(5)
        self.assertEqual(self.pezzi, ["token: [nascosto]"])
        esito = {}
        self.a.avvia()
        self.a.parla("Ecco sk-" + "a1B2" * 6, self.fail, esito.update)
        self.assertIn("chiave", esito["errore"])
        self.esito.clear()
        filo, domanda = self.parti()
        self.a.ferma()
        filo.join(5)
        self.assertEqual(self.esito["errore"], "Interrotto.")
        self.esito.clear()
        filo, domanda = self.parti()
        self.a.scadenza = time.monotonic()
        filo.join(5)
        self.assertIn("entro 1 minuti", self.esito["errore"])

    def test_casella_su_collegamento_rifiutata(self):
        if os.name == "nt":
            self.skipTest("collegamenti simbolici su Windows")
        altrove = self.dati / "altrove"
        altrove.mkdir()
        (self.giro / "chiamate").symlink_to(altrove)
        esito = {}
        self.a.avvia()
        self.a.parla("Ciao", self.fail, esito.update)
        self.assertIn("non valida", esito["errore"])
        self.assertEqual(list(altrove.iterdir()), [])

    def test_sblocca_solo_da_una_persona(self):
        import ponte
        Regia(self.giro, {"Delta": Finta()}).chiudi()
        with sqlite3.connect(self.giro / "stanza.sqlite") as c:
            c.execute("UPDATE agenti SET bloccata=1, errore='quota' WHERE nome='Delta'")
        with patch.object(sys.stdin, "isatty", return_value=False):
            self.assertIn("persona", self.ponte("sblocca", "Delta", "giro-prova"))
        with patch.object(sys.stdin, "isatty", return_value=True), self.assertRaises(SystemExit):
            ponte.sblocca(self.dati, "Delta", "giro-prova", conferma=lambda _: "si")
        with patch.object(sys.stdin, "isatty", return_value=True), \
                contextlib.redirect_stdout(io.StringIO()):
            ponte.sblocca(self.dati, "Delta", "giro-prova", conferma=lambda _: "SBLOCCA")
        with sqlite3.connect(self.giro / "stanza.sqlite") as c:
            self.assertEqual(c.execute("SELECT bloccata FROM agenti WHERE nome='Delta'").fetchone()[0], 0)


class ConfigurazioneTest(unittest.TestCase):
    def leggi(self, dati):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d, "stanza.json")
            f.write_text(json.dumps(dati))
            return configurazione.leggi(f)

    def test_predefinita_ed_esempio(self):
        c = configurazione.leggi(None)
        self.assertEqual((c.persona, c.nomi), ("Mario", ("Alfa", "Beta", "Gamma")))
        self.assertTrue(all(a["tipo"] == "simulato" for a in c.agenti))
        esempio = Path(__file__).resolve().parent.parent / "stanza.json.esempio"
        c = configurazione.leggi(esempio)
        self.assertEqual(c.freni["max_scambi"], 6)
        pubblica = json.dumps(c.pubblica())
        for vietato in ("chiave_env", "comando", "modello", "_KEY"):
            self.assertNotIn(vietato, pubblica)

    def test_chiavi_mai_nel_file(self):
        base = {"agenti": [{"nome": "Alfa", "tipo": "simulato"}]}
        for cattivo in ({"nome": "Alfa", "tipo": "api", "fornitore": "openai", "modello": "m",
                         "chiave_env": "sk-" + "a1B2" * 6},
                        {"nome": "Alfa", "tipo": "api", "fornitore": "openai", "modello": "m", "chiave": "x"},
                        {"nome": "Alfa", "tipo": "simulato", "ruolo": "password: Pippo123"},
                        {"nome": "Alfa", "tipo": "api", "fornitore": "openai", "modello": "m",
                         "chiave_env": "MIA_KEY", "indirizzo": "http://esempio.it/v1"}):
            with self.assertRaises(ValueError, msg=cattivo):
                self.leggi({"agenti": [cattivo]})
        self.leggi(base)

    def test_nomi_tipi_e_freni(self):
        for cattivo in ({"agenti": []}, {"agenti": [{"nome": "tutte", "tipo": "simulato"}]},
                        {"agenti": [{"nome": "Alfa", "tipo": "sconosciuto"}]},
                        {"agenti": [{"nome": "Alfa", "tipo": "simulato"}, {"nome": "ALFA", "tipo": "simulato"}]},
                        {"persona": "Alfa", "agenti": [{"nome": "Alfa", "tipo": "simulato"}]},
                        {"agenti": [{"nome": "<b>", "tipo": "simulato"}]},
                        {"agenti": [{"nome": "Alfa", "tipo": "simulato", "colore": "red"}]},
                        {"agenti": [{"nome": "Alfa", "tipo": "simulato"}], "freni": {"max_scambi": 0}},
                        {"agenti": [{"nome": "Alfa", "tipo": "simulato"}], "altro": 1},
                        {"agenti": [{"nome": "Alfa", "tipo": "codex-cli"}]},
                        {"agenti": [{"nome": "Alfa", "tipo": "a-chiamata", "attesa_min": 0}]}):
            with self.assertRaises(ValueError, msg=cattivo):
                self.leggi(cattivo)
        c = self.leggi({"agenti": [{"nome": "Alfa", "tipo": "simulato"}], "freni": {"max_scambi": 3}})
        self.assertEqual(c.freni["max_scambi"], 3)

    def test_freni_dalla_configurazione_nella_regia(self):
        c = self.leggi({"persona": "Anna", "agenti": [{"nome": "Alfa", "tipo": "simulato"},
                                                      {"nome": "Beta", "tipo": "simulato"}],
                        "freni": {"max_scambi": 2, "max_testo": 100}})
        giro = Path(tempfile.mkdtemp(prefix="giro-prova-"))
        self.addCleanup(shutil.rmtree, giro, ignore_errors=True)
        r = Regia(giro, {n: Finta() for n in c.nomi}, config=c)
        self.addCleanup(r.chiudi)
        with self.assertRaises(ValueError):
            r.invia("lungo", "Alfa", "x" * 101)
        r.invia("uno", "Alfa", "Ciao")
        with r.cv:
            self.assertTrue(r.cv.wait_for(lambda: not r.attive and r.q(
                "SELECT 1 FROM messaggi WHERE da='Alfa' AND stato='risposto'").fetchone(), 4))
            self.assertEqual(r.q("SELECT da FROM messaggi WHERE id='uno'").fetchone()[0], "Anna")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "crolla":
        crolla(Path(sys.argv[2]))
    elif len(sys.argv) == 3 and sys.argv[1] == "crolla_tavolo":
        crolla_tavolo(Path(sys.argv[2]))
    else:
        unittest.main(verbosity=2)
