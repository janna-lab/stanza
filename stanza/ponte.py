"""Ponte per gli agenti «a chiamata»: chi risponde legge la domanda e consegna la risposta.

  python3 stanza/ponte.py elenco                  domande in attesa, con il testo
  python3 stanza/ponte.py mostra ID               il testo di una sola domanda
  python3 stanza/ponte.py rispondi ID FILE        consegna come risposta il contenuto di FILE
  python3 stanza/ponte.py aspetta [SECONDI]       esce appena compare una domanda nuova
  python3 stanza/ponte.py veglia                  una riga per ogni domanda nuova
  python3 stanza/ponte.py sblocca NOME GIRO       rimette in servizio un agente fermato

Opzione --dati CARTELLA se i giri non sono in dati/ accanto alla cartella stanza/.
«sblocca» si usa solo per decisione di una persona, a Stanza spenta: chiede conferma scritta.
"""
import argparse
from pathlib import Path
import os
import re
import sqlite3
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adattatori as ad  # noqa: E402
import segreti  # noqa: E402

ID = re.compile(r"[0-9a-f]{32}")
GIRO = re.compile(r"giro-[a-zA-Z0-9_-]+")
NOME = re.compile(r"[A-Za-z][A-Za-z0-9]{0,19}")


def domande(dati):
    """Le domande in attesa, dalla più vecchia; mai collegamenti simbolici."""
    trovate = []
    for p in dati.glob("giro-*/chiamate/*/*.domanda.txt"):
        if any(x.is_symlink() for x in (p, p.parent, p.parent.parent, p.parent.parent.parent)):
            continue
        try:
            trovate.append((p.stat().st_mtime, p))
        except OSError:
            pass
    return [p for _, p in sorted(trovate)]


def cerca(dati, ident):
    if not ID.fullmatch(ident):
        sys.exit("ID non valido.")
    trovate = [p for p in domande(dati) if p.name == ident + ".domanda.txt"]
    if len(trovate) != 1:
        sys.exit("Domanda non trovata: forse è scaduta o è stata fermata.")
    return trovate[0]


def testo_domanda(p):
    testo = ad.leggi_limitato(p, ad.MAX_PROMPT)
    return "[domanda troppo lunga]" if testo is None else testo


def elenco(dati):
    d = domande(dati)
    if not d:
        print("Nessuna domanda in attesa.")
    for p in d:
        print("=" * 70)
        print("ID", p.name.split(".")[0], "· per", p.parent.name, "·", p.parent.parent.parent.name)
        print(testo_domanda(p))


def mostra(dati, ident):
    print(testo_domanda(cerca(dati, ident)))


def rispondi(dati, ident, file):
    p = cerca(dati, ident)
    sorgente = Path(file)
    if sorgente.is_symlink() or not sorgente.is_file():
        sys.exit("File della risposta non valido.")
    testo = ad.leggi_limitato(sorgente)
    if testo is None:
        sys.exit("Risposta troppo lunga: massimo %d caratteri." % ad.MAX_RISPOSTA)
    testo = testo.strip()
    if not testo:
        sys.exit("Risposta vuota.")
    if segreti.ha_segreti(testo):
        sys.exit("Possibile password o chiave nella risposta. Non consegnata.")
    destinazione = p.with_name(ident + ".risposta.txt")
    if os.path.lexists(destinazione):
        sys.exit("Risposta già consegnata.")
    ad.scrivi_privato(destinazione, testo)
    print("Risposta consegnata a", p.parent.name, "(%d caratteri)." % len(testo))


def aspetta(dati, secondi):
    viste = {p.name for p in domande(dati)}
    fine = time.monotonic() + secondi
    while time.monotonic() < fine:
        nuove = [p for p in domande(dati) if p.name not in viste]
        if nuove:
            print("NUOVA DOMANDA per", nuove[0].parent.name, "ID", nuove[0].name.split(".")[0])
            return
        time.sleep(2)
    print("Nessuna domanda nuova.")


def veglia(dati):
    viste = set()
    while True:
        presenti = domande(dati)
        for p in presenti:
            if p.name not in viste:
                viste.add(p.name)
                print("DOMANDA per", p.parent.name, "ID", p.name.split(".")[0], flush=True)
        viste &= {p.name for p in presenti}
        time.sleep(2)


def sblocca(dati, nome, giro, conferma=input):
    """Solo una persona decide: serve un terminale e la parola SBLOCCA scritta a mano."""
    if not NOME.fullmatch(nome) or not GIRO.fullmatch(giro):
        sys.exit("Nome o giro non validi.")
    db = dati / giro / "stanza.sqlite"
    if (dati / giro).is_symlink() or not db.is_file() or db.is_symlink():
        sys.exit("Giro non trovato.")
    if not sys.stdin.isatty():
        sys.exit("«sblocca» si usa solo da un terminale, per decisione di una persona.")
    if conferma("Sblocchi %s in %s? Scrivi SBLOCCA per confermare: " % (nome, giro)).strip() != "SBLOCCA":
        sys.exit("Niente di fatto.")
    with sqlite3.connect(db) as c:
        n = c.execute("UPDATE agenti SET bloccata=0, errore=NULL WHERE nome=?", (nome,)).rowcount
    print(nome, "sbloccato." if n else "non c'è in questo giro.", "Riapri la Stanza.")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Ponte per gli agenti a chiamata della Stanza",
                                     epilog=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dati", help="cartella dei giri")
    parser.add_argument("comando", choices=("elenco", "mostra", "rispondi", "aspetta", "veglia", "sblocca"))
    parser.add_argument("argomenti", nargs="*")
    args = parser.parse_args(argv)
    dati = Path(args.dati) if args.dati else Path(__file__).resolve().parent.parent / "dati"
    a = args.argomenti
    attesi = {"elenco": (0,), "mostra": (1,), "rispondi": (2,), "aspetta": (0, 1), "veglia": (0,), "sblocca": (2,)}
    if len(a) not in attesi[args.comando]:
        parser.error("Argomenti sbagliati per «%s»." % args.comando)
    if args.comando == "elenco":
        elenco(dati)
    elif args.comando == "mostra":
        mostra(dati, a[0])
    elif args.comando == "rispondi":
        rispondi(dati, a[0], a[1])
    elif args.comando == "aspetta":
        aspetta(dati, int(a[0]) if a else 3600)
    elif args.comando == "veglia":
        veglia(dati)
    else:
        sblocca(dati, a[0], a[1])


if __name__ == "__main__":
    main()
