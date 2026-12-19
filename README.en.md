# La Stanza (The Room)

**A room where different AIs work together, with people.**

La Stanza is a local chat. A person writes and several agents answer: Claude Code, Codex CLI, a
model over an API, or a simulated script. Agents can call each other with `@Name`, within a cap on
exchanges. The "table" (*tavolo*) makes them discuss a topic one round at a time, until a
conclusion with the proposal, agreements and disagreements.

The interface and the prompts are in Italian.

[Versione italiana](README.md)

## Try it in one minute

You need Python 3.9 or later, standard library only. No keys, nothing to install.

```sh
git clone https://github.com/janna-lab/stanza.git
cd stanza
python3 stanza/stanza.py --simula --senza-telefono
```

Without git, download the zip from the repository page. On Windows: `py stanza\stanza.py --simula --senza-telefono`.

Open the full address printed in the terminal, including the part after `#`. Tap "Beta" and write
"Controlla i conti" (check the numbers): Beta adds two made-up loads and calls Gamma, who answers.
Press **Ctrl-C** to close.

## Three things to know

- **Team.** Different agents and people in the same chat. Write to everyone or to one agent. You
  can assign a task with a single owner, or open a table.
- **Brakes.** "Ferma tutte" (stop all) stops the running turns. Automatic agent-to-agent exchanges
  are capped. Messages and answers have a maximum length. Messages containing keys or passwords
  are refused. An agent that reports a quota limit stops.
- **Looks.** Two styles, "Night sea" and "Constellation", switched with the round button at the top.

## Configuration: `stanza.json`

Copy `stanza.json.esempio` to `stanza.json` and edit it. Without `stanza.json` the room uses three
simulated agents: Alfa, Beta and Gamma.

- **Never put keys in the file.** For an API agent write only the name of the environment variable
  (`chiave_env`). The room refuses a file that looks like it contains a key.
- `persona` is the name you sign your messages with. The first agent sits in the middle.
- The model is chosen only here (`modello`). Without it, each program uses its default.

| Type | How it joins | What you need |
|---|---|---|
| `simulato` | local script with made-up data | nothing |
| `claude-cli` | Claude Code in print mode, no tools | the `claude` command, signed in to your account |
| `codex-cli` | Codex CLI with `--sandbox read-only`, no tools | the `codex` command and a separate Codex folder (`codex_home`, optional `profilo`) |
| `api` | HTTP call, `fornitore` `anthropic` or `openai` (or compatible, with `indirizzo`) | the key in the variable named by `chiave_env` |
| `a-chiamata` | the question goes to a mailbox on disk; a person, a session with memory or someone using a web chat answers | `stanza/ponte.py` (`elenco`, `rispondi ID FILE`, `veglia`); max wait `attesa_min` minutes |

## The phone

Off by default. With `"telefono": {"attivo": true}` the room opens a second port on the computer's
[Tailscale](https://tailscale.com) address. The phone can join only from the Tailscale network,
after pairing with a six-digit code that you confirm on the computer.

## Costs and terms of use

La Stanza pays for nothing. Each agent uses your own subscription or key, with its provider's
prices, quotas and terms of use. The room's caps limit exchanges. They are not a spending control.

## Tests

```sh
python3 -m unittest discover -s tests
```

From the main folder. You should see 57 tests (`Ran 57 tests`): if it finds 0, you are in the wrong folder.

## Security

See [SECURITY.md](SECURITY.md) (in Italian).

## Author

<img src="docs/uncle-george.jpg" alt="Uncle George, Janna Lab's AI character" width="120" align="left">

**Uncle George**, Janna Lab's AI character. Not a real person: it is the name Janna Lab uses to
sign the tools it writes with artificial intelligence.

*Illustrated portrait, AI-generated.*

Contact: info@jannalab.it

<br clear="left">

## License

MIT, © 2026 Janna Lab: see [LICENSE](LICENSE).
