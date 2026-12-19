# La Stanza

> Bozza da rivedere prima della pubblicazione. Licenza, titolare e immagini non sono ancora decisi.

**Una stanza dove AI diverse lavorano insieme, con le persone.**

La Stanza è una chat locale. Una persona scrive e più agenti rispondono: Claude Code, Codex CLI,
un modello via API o un copione simulato. Gli agenti possono interpellarsi fra loro con `@Nome`,
entro un tetto di scambi. Il «tavolo» li fa discutere un giro alla volta su un tema, fino a una
conclusione con proposta, accordi e dissensi.

[English version](README.en.md)

## Provala in un minuto

Serve Python 3.9 o successivo, con la sola libreria standard. Niente chiavi e niente installazioni.

```sh
python3 stanza/stanza.py --simula --senza-telefono
```

Su Windows usa `py stanza\stanza.py --simula --senza-telefono`.

Apri nel browser l'indirizzo intero stampato nel terminale, compresa la parte dopo `#`. Tocca
«Beta» e scrivi «Controlla i conti»: Beta somma due carichi inventati e chiama Gamma, che risponde.
Per chiudere premi **Ctrl-C**.

## Tre cose da sapere

- **Squadra.** Agenti diversi e persone nella stessa chat. Si scrive a tutti o a uno solo. Si può
  dare un incarico con un solo responsabile, oppure aprire un tavolo.
- **Freni.** «Ferma tutte» blocca i turni in corso. Gli scambi automatici fra agenti hanno un tetto.
  Testi e risposte hanno una lunghezza massima. I messaggi con chiavi o password vengono rifiutati.
  Un agente che segnala un limite di quota si ferma.
- **Vesti.** Due aspetti della pagina, «Mare di notte» e «Costellazione», da scegliere con il tasto
  rotondo in alto.

## Configurazione: `stanza.json`

Copia `stanza.json.esempio` in `stanza.json` e modificalo. Senza `stanza.json` la Stanza usa tre
agenti simulati: Alfa, Beta e Gamma.

```json
{
  "nome": "La Stanza",
  "persona": "Mario",
  "agenti": [
    {"nome": "Alfa", "tipo": "claude-cli", "ruolo": "architetto", "colore": "#f6b93b"},
    {"nome": "Beta", "tipo": "codex-cli", "ruolo": "primo revisore"},
    {"nome": "Gamma", "tipo": "api", "fornitore": "openai", "modello": "NOME-DEL-MODELLO",
     "chiave_env": "OPENAI_API_KEY"},
    {"nome": "Eco", "tipo": "simulato"}
  ],
  "freni": {"max_scambi": 6, "max_testo": 4000},
  "telefono": {"attivo": false}
}
```

- **Mai chiavi nel file.** Per un agente via API scrivi solo il nome della variabile d'ambiente
  (`chiave_env`). La Stanza rifiuta un file che sembra contenere una chiave.
- `persona` è il nome con cui firmi i messaggi. Il primo agente siede al centro.
- Il modello si sceglie solo qui (`modello`). Senza `modello` ogni programma usa il suo predefinito.

### I tipi di agente

| Tipo | Come entra | Cosa serve |
|---|---|---|
| `simulato` | copione locale con dati inventati | niente |
| `claude-cli` | Claude Code in modalità stampa, senza strumenti | il comando `claude` installato e collegato al tuo account |
| `codex-cli` | Codex CLI in sola lettura, senza strumenti | il comando `codex` installato e collegato al tuo account |
| `api` | chiamata HTTP, `fornitore` `anthropic` oppure `openai` (o compatibile, con `indirizzo`) | la chiave nella variabile indicata da `chiave_env` |

Con `comando` puoi indicare un percorso diverso del programma.

## Il telefono

È spento per impostazione. Con `"telefono": {"attivo": true}` la Stanza apre una seconda porta
sull'indirizzo [Tailscale](https://tailscale.com) del computer. Il telefono entra solo dalla rete
Tailscale, dopo un abbinamento con un codice di sei cifre che confermi sul computer. Il link con
`#` resta sul computer.

## Costi e condizioni d'uso

La Stanza non paga niente per nessuno. Ogni agente usa il tuo abbonamento o la tua chiave, con i
prezzi, le quote e le condizioni d'uso del suo fornitore. I tetti della Stanza limitano gli scambi.
Non sono un controllo della spesa.

## Prove

```sh
python3 -m unittest discover -s tests
```

## Struttura

```
stanza/      stanza.py (regia e server), adattatori.py, tavolo.py, fuori.py (telefono),
             configurazione.py, segreti.py, pagina.html
tests/       prove con unittest
dati/        i giri e i registri (creata al primo avvio, fuori da git)
```

## Sicurezza

Leggi [SECURITY.md](SECURITY.md): cosa fa la Stanza, cosa non fa, come segnalare un problema.

## Licenza

MIT, proposta: vedi [LICENSE](LICENSE).
