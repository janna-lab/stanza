"""Filtro dei segreti: chiavi riconoscibili e valori dopo «password:», «token=» e simili.

Il filtro riconosce alcuni formati comuni. Non distingue un dato vero da uno inventato e non
riconosce una password scritta dentro una frase qualsiasi: è un freno, non una garanzia.
"""
import re

# Formati ad alta confidenza: nel testo in uscita = invio rifiutato, nell'archivio = oscurati.
CHIAVI = [
    re.compile(r"sk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{16,}", re.I),
    re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]

# Valore dopo un'etichetta: «password: x», «api_key = x», «token: x», «pin: 1234», «chiave: x».
VALORE = re.compile(r"""(
  (?:password|passwd|passphrase|passw|psw|pwd|secret|api[_-]?key)\w*(?:[ \t]+[\w./-]+){0,3}["'*_`]*\s*[:=|][\s"'*_`]*
 |token["'*_`]*\s*[:=|][\s"'*_`]*(?![\d.,]+(?:\s|$))
 |\bpin["'*_`]*\s*[:=|][\s"'*_`]*(?=\d{4,8}\b)
 |\bpass["'*_`]*\s*[:=|][\s"'*_`]*(?=[^\s"'`*|]*\d)(?=[^\s"'`*|]{6})
 |\b(?:chiave|key)["'*_`]*\s*[:=|][\s"'*_`]*(?=[^\s"'`*|]*\d)(?=[^\s"'`*|]{8})
)([^\s"'`*|]+)""", re.I | re.X)

NASCOSTO = "[nascosto]"


def ha_segreti(testo):
    """Vero se il testo contiene una chiave riconoscibile o un valore dopo un'etichetta di segreto."""
    return any(rx.search(testo) for rx in CHIAVI) or bool(VALORE.search(testo))


def maschera(testo):
    """Sostituisce chiavi e valori riconosciuti con «[nascosto]»."""
    for rx in CHIAVI:
        testo = rx.sub(NASCOSTO, testo)
    return VALORE.sub(r"\1" + NASCOSTO, testo)
