"""La configurazione della Stanza: stanza.json, con chi siede al tavolo e i freni.

Nel file non vanno mai chiavi o password: per un agente via API si scrive solo il NOME della
variabile d'ambiente che contiene la chiave («chiave_env»). Senza stanza.json la Stanza usa tre
agenti simulati d'esempio, senza modelli e senza costi.
"""
import json
import re

import segreti

TIPI = ("simulato", "claude-cli", "codex-cli", "api", "a-chiamata")
NOME = re.compile(r"[A-Za-z][A-Za-z0-9]{0,19}")
COLORE = re.compile(r"#[0-9a-fA-F]{6}")
VARIABILE = re.compile(r"[A-Z][A-Z0-9_]{1,63}")
RISERVATI = {"tutte", "tutti", "tavolo"}
COLORI = ("#f6b93b", "#3ee8ff", "#b7a0ff", "#ff7a3d", "#3dffa8", "#4d8bff")

# Campi ammessi per ogni agente, con il loro tipo.
CAMPI = {"nome": str, "tipo": str, "ruolo": str, "colore": str, "modello": str, "comando": str,
         "fornitore": str, "indirizzo": str, "chiave_env": str, "attesa_min": int,
         "codex_home": str, "profilo": str}
FRENI = {"max_scambi": (6, 1, 20), "max_testo": (4000, 100, 20000), "max_risposta": (64000, 1000, 200000),
         "turni_ora": (120, 1, 1000), "turni_giorno": (300, 1, 5000)}
PREDEFINITA = {
    "nome": "La Stanza",
    "persona": "Mario",
    "agenti": [
        {"nome": "Alfa", "tipo": "simulato", "ruolo": "apre e propone"},
        {"nome": "Beta", "tipo": "simulato", "ruolo": "fa i conti"},
        {"nome": "Gamma", "tipo": "simulato", "ruolo": "controlla"},
    ],
}


class Configurazione:
    def __init__(self, dati):
        if not isinstance(dati, dict):
            raise ValueError("stanza.json: serve un oggetto JSON.")
        estranei = set(dati) - {"nome", "persona", "agenti", "freni", "telefono"}
        if estranei:
            raise ValueError("stanza.json: campo sconosciuto «%s»." % sorted(estranei)[0])
        self.titolo = testo(dati.get("nome", "La Stanza"), "nome", 40)
        self.persona = dati.get("persona", "Mario")
        if not isinstance(self.persona, str) or not NOME.fullmatch(self.persona):
            raise ValueError("stanza.json: «persona» deve essere un nome semplice, per esempio Mario.")
        agenti = dati.get("agenti")
        if not isinstance(agenti, list) or not 1 <= len(agenti) <= 6:
            raise ValueError("stanza.json: «agenti» deve avere da 1 a 6 voci.")
        self.agenti = [self.agente(a, i) for i, a in enumerate(agenti)]
        nomi = [a["nome"].casefold() for a in self.agenti] + [self.persona.casefold()]
        if len(set(nomi)) != len(nomi):
            raise ValueError("stanza.json: i nomi di agenti e persona devono essere diversi.")
        freni = dati.get("freni", {})
        if not isinstance(freni, dict) or set(freni) - set(FRENI):
            raise ValueError("stanza.json: «freni» ammette solo " + ", ".join(FRENI) + ".")
        self.freni = {}
        for k, (base, minimo, massimo) in FRENI.items():
            v = freni.get(k, base)
            if type(v) is not int or not minimo <= v <= massimo:
                raise ValueError("stanza.json: «%s» deve essere un intero fra %d e %d." % (k, minimo, massimo))
            self.freni[k] = v
        telefono = dati.get("telefono", {"attivo": False})
        if not isinstance(telefono, dict) or set(telefono) - {"attivo"} or type(telefono.get("attivo", False)) is not bool:
            raise ValueError("stanza.json: «telefono» ammette solo {\"attivo\": true|false}.")
        self.telefono = telefono.get("attivo", False)

    def agente(self, a, i):
        if not isinstance(a, dict):
            raise ValueError("stanza.json: ogni agente è un oggetto.")
        for k, v in a.items():
            if k not in CAMPI or type(v) is not CAMPI[k]:
                raise ValueError("stanza.json: campo «%s» non ammesso o del tipo sbagliato." % k)
            if isinstance(v, str) and (segreti.ha_segreti(v) or len(v) > 300):
                raise ValueError("stanza.json: «%s» sembra contenere una chiave. Scrivi solo il nome "
                                 "della variabile d'ambiente in «chiave_env»." % k)
        nome = a.get("nome")
        if not isinstance(nome, str) or not NOME.fullmatch(nome) or nome.casefold() in RISERVATI:
            raise ValueError("stanza.json: nome di agente non valido (lettere e cifre, massimo 20).")
        if a.get("tipo") not in TIPI:
            raise ValueError("stanza.json: «tipo» di %s deve essere uno fra %s." % (nome, ", ".join(TIPI)))
        if "colore" in a and not COLORE.fullmatch(a["colore"]):
            raise ValueError("stanza.json: colore di %s nel formato #rrggbb." % nome)
        if "chiave_env" in a and not VARIABILE.fullmatch(a["chiave_env"]):
            raise ValueError("stanza.json: «chiave_env» è il NOME di una variabile, per esempio MIA_API_KEY.")
        if a["tipo"] == "api":
            if a.get("fornitore") not in ("anthropic", "openai"):
                raise ValueError("stanza.json: per %s «fornitore» deve essere anthropic oppure openai." % nome)
            if "chiave_env" not in a or "modello" not in a:
                raise ValueError("stanza.json: per %s servono «chiave_env» e «modello»." % nome)
            if "indirizzo" in a and not re.fullmatch(r"https://[^\s/]+(/[^\s]*)?|http://(127\.0\.0\.1|localhost)(:\d+)?(/[^\s]*)?",
                                                     a["indirizzo"]):
                raise ValueError("stanza.json: «indirizzo» di %s deve essere https (o locale)." % nome)
        if a["tipo"] == "codex-cli" and not a.get("codex_home"):
            raise ValueError("stanza.json: per %s serve «codex_home», una cartella di Codex separata." % nome)
        if "profilo" in a and not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", a["profilo"]):
            raise ValueError("stanza.json: «profilo» di %s: lettere, cifre, - e _." % nome)
        if "attesa_min" in a and not 1 <= a["attesa_min"] <= 120:
            raise ValueError("stanza.json: «attesa_min» di %s fra 1 e 120." % nome)
        voce = dict(a)
        voce.setdefault("colore", COLORI[i % len(COLORI)])
        voce.setdefault("ruolo", "")
        voce["ruolo"] = testo(voce["ruolo"], "ruolo", 120)
        return voce

    @property
    def nomi(self):
        return tuple(a["nome"] for a in self.agenti)

    def pubblica(self):
        """Quello che la pagina può sapere: niente comandi, modelli o variabili."""
        return {"nome": self.titolo, "persona": self.persona,
                "agenti": [{"nome": a["nome"], "ruolo": a["ruolo"], "colore": a["colore"], "posto": i}
                           for i, a in enumerate(self.agenti)],
                "max_testo": self.freni["max_testo"], "max_scambi": self.freni["max_scambi"]}


def testo(v, campo, lunghezza):
    if not isinstance(v, str) or len(v) > lunghezza or any(c in v for c in "<>\0"):
        raise ValueError("stanza.json: «%s» deve essere un testo breve, senza < o >." % campo)
    return v


def leggi(percorso=None):
    """Legge stanza.json; senza file, la configurazione d'esempio con agenti simulati."""
    if percorso is None or not percorso.exists():
        return Configurazione(PREDEFINITA)
    try:
        dati = json.loads(percorso.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise ValueError("stanza.json non leggibile o non valido.")
    return Configurazione(dati)
