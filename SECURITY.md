# Security and data rules

## No customer data in this repository

A lab works on case data, so the rule here is strict: nothing from a real case enters this repository or a release. No case number, customer name, host name, e-mail address, log line, diagnostic or credential, and no colleague name. Test data is synthetic (`01234567`, `example.com`, `zz9-` prefixes).

Before every commit and every release, run the leak check from the repository root:

```sh
python3 build-release --check
```

It fails on a home folder path, an e-mail address outside the example domains, a case number, a file that is not in `release-manifest.txt`, and on any hit of the skill's own leak scanner that is not a reviewed line in `release-allowlist.txt`. Put names it should also catch (customers, colleagues) in `~/.config/elastic-lab/leak-names.txt`, one per line; that file stays on your machine. A pattern check cannot see a name nobody listed, so read your diff as well.

## When you use the skill

- Lab output (`report.html`, `reading.md`, `results/`, `drafts/`) stays in the lab folder. Do not attach it to an issue here.
- Never put a real deployment credential into a lab config.
- Lab services run without TLS, on 127.0.0.1, with a random password per lab. Do not publish their ports on another interface.
- Never edit files inside the installed skill folder, and never share a zip of it: share only an archive that `build-release` produced.

## Reporting a problem

Open an issue in this repository with the output of `python3 -I ~/.claude/skills/lab/templates/run_lab.py doctor`. Read it first and remove anything private. For a security problem, use the repository's private vulnerability reporting instead of a public issue.
