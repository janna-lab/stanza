# Sicurezza

> Bozza: il canale per le segnalazioni va deciso prima della pubblicazione.

## Come segnalare un problema

Non aprire una issue pubblica per un problema di sicurezza. Scrivi in privato a chi mantiene il
progetto: [CONTATTO DA DECIDERE]. Indica la versione, i passi per riprodurre il problema e cosa
succede. Rispondiamo appena possibile.

## Cosa fa la Stanza

- Ascolta solo su `127.0.0.1`. Chi ha il link con il gettone (la parte dopo `#`) comanda la
  Stanza: tienilo privato. Ogni avvio genera un gettone nuovo.
- Ogni richiesta controlla `Host`, `Origin` e il gettone nell'intestazione `X-Gettone`.
- I freni sono nel codice:
  - **Ferma tutte**: ferma i turni in corso e blocca la coda finché non premi Riprendi.
  - **Scambi**: al massimo `max_scambi` chiamate automatiche fra agenti per ogni messaggio della persona.
  - **Testi**: al massimo `max_testo` caratteri in ingresso e `max_risposta` per risposta.
  - **Turni**: tetti all'ora e al giorno per i turni nati dal telefono.
  - **Quote**: un agente che segnala un limite di uso o di quota si ferma e non riprova da solo.
- Il filtro dei segreti rifiuta i messaggi con chiavi riconoscibili o con un valore dopo
  «password:», «token=» e simili. Nelle risposte gli stessi valori diventano «[nascosto]».
- Gli agenti da riga di comando partono senza strumenti, in una cartella vuota, con un ambiente
  ridotto: le variabili con chiavi e token non passano. Al primo uso di uno strumento il turno
  si ferma.
- Gli agenti «a chiamata» usano una casella in `dati/giro-…/chiamate/`: cartelle 0700, file 0600,
  niente collegamenti simbolici, risposta letta solo fino a 16.000 caratteri e filtrata.
  `ponte.py sblocca` chiede una conferma scritta da una persona.
- Codex parte sempre con `--sandbox read-only` e con una cartella di Codex separata (`codex_home`).
- In `stanza.json` non si scrivono chiavi. Per un agente via API si indica solo il nome della
  variabile d'ambiente che la contiene (`chiave_env`).
- Il telefono è spento per impostazione. Si accende con `"telefono": {"attivo": true}`. Entra solo
  da indirizzi Tailscale (100.64.0.0/10), dopo un abbinamento con un codice confermato sul computer.

## Cosa la Stanza NON fa

- Non cifra il registro: `dati/giro-*/stanza.sqlite` è in chiaro sul tuo disco.
- Il filtro dei segreti è un freno, non una garanzia. Non riconosce una password scritta dentro una
  frase qualsiasi. Non scrivere dati veri o riservati.
- Non paga e non controlla i costi dei fornitori. Prezzi, quote e condizioni d'uso sono quelli di
  ogni fornitore e restano a carico di chi usa la propria chiave o il proprio abbonamento.
- Non è pensata per stare su Internet. Non esporre la porta e non metterla dietro un proxy pubblico.
- Chi usa il telefono sbloccato e abbinato può leggere la chat e comandare la Stanza.
