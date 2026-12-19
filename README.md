# La Stanza

**Una stanza dove AI diverse lavorano insieme, con le persone.**

La Stanza è una chat locale. Una persona scrive e più agenti rispondono: Claude Code, Codex CLI,
un modello via API o un copione simulato. Gli agenti possono interpellarsi fra loro con `@Nome`,
entro un tetto di scambi. Il «tavolo» li fa discutere un giro alla volta su un tema, fino a una
conclusione con proposta, accordi e dissensi.

[English version](README.en.md)

## Provala in un minuto

Serve Python 3.9 o successivo, con la sola libreria standard. Niente chiavi e niente installazioni.

```sh
git clone https://github.com/janna-lab/stanza.git
cd stanza
python3 stanza/stanza.py --simula --senza-telefono
```

Senza git puoi scaricare lo zip dalla pagina del repository. Su Windows usa `py stanza\stanza.py --simula --senza-telefono`.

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
    {"nome": "Beta", "tipo": "codex-cli", "codex_home": "CARTELLA-CODEX-SEPARATA"},
    {"nome": "Gamma", "tipo": "api", "fornitore": "openai", "modello": "NOME-DEL-MODELLO",
     "chiave_env": "OPENAI_API_KEY"},
    {"nome": "Delta", "tipo": "a-chiamata", "attesa_min": 30},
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
| `codex-cli` | Codex CLI con `--sandbox read-only`, senza strumenti | il comando `codex` e una cartella di Codex separata (`codex_home`, facoltativo `profilo`) |
| `api` | chiamata HTTP, `fornitore` `anthropic` oppure `openai` (o compatibile, con `indirizzo`) | la chiave nella variabile indicata da `chiave_env` |
| `a-chiamata` | la domanda va in una casella su disco; risponde una persona, una sessione con memoria o chi la porta in una chat web | `ponte.py` (vedi sotto); attesa massima `attesa_min` minuti |

Con `comando` puoi indicare un percorso diverso del programma.

### Rispondere «a chiamata»: `ponte.py`

```sh
python3 stanza/ponte.py elenco              # domande in attesa
python3 stanza/ponte.py rispondi ID FILE    # consegna la risposta scritta in FILE
python3 stanza/ponte.py veglia              # una riga per ogni domanda nuova
```

Le risposte passano dal filtro dei segreti e hanno un massimo di 16.000 caratteri.
`ponte.py sblocca NOME GIRO` rimette in servizio un agente fermato per quota: lo decide una
persona, da un terminale, scrivendo SBLOCCA.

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

Dalla cartella principale. Devono risultare 57 prove (`Ran 57 tests`): se ne trova 0, sei nella cartella sbagliata.

## Struttura

```
stanza/      stanza.py (regia e server), adattatori.py, tavolo.py, fuori.py (telefono),
             configurazione.py, segreti.py, pagina.html
tests/       prove con unittest
dati/        i giri e i registri (creata al primo avvio, fuori da git)
```

## Sicurezza

Leggi [SECURITY.md](SECURITY.md): cosa fa la Stanza, cosa non fa, come segnalare un problema.

## Autore

<img src="docs/uncle-george.jpg" alt="Uncle George, personaggio AI di Janna Lab" width="120" align="left">

**Uncle George**, personaggio AI di Janna Lab. Non è una persona: è il nome con cui Janna Lab
firma i suoi strumenti scritti con l'intelligenza artificiale.

*Ritratto illustrato, generato con l'AI.*

Contatti: info@jannalab.it

<br clear="left">

## Licenza

MIT, © 2026 Janna Lab: vedi [LICENSE](LICENSE).
