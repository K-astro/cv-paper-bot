# CV paper bot

Collects papers about cataclysmic variables, every weekday morning:

- new papers on **arXiv** (astro-ph), and
- papers published in **journals**, including those that never appeared on arXiv.

**The list: https://k-astro.github.io/cv-paper-bot/** (web page with a search box). The same list as a
table for Excel, Python or TOPCAT: [docs/papers.csv](docs/papers.csv).

It runs on GitHub, needs no account or password for any other service, and uses no AI.

## What is stored

| Column | Meaning |
|---|---|
| `date` | day it appeared on arXiv, or was registered by the journal |
| `title`, `first_author` | name of the paper and its first author |
| `doi` | journal DOI; until there is one, the arXiv DOI (`10.48550/arXiv...`) |
| `source` | `arXiv`, or `journal only` if no arXiv version was found |
| `journal`, `arxiv_id` | where known |
| `found_in` | whether the CV words are in the `title` or only in the `abstract` |

An arXiv paper gets its journal DOI when it is published. A "journal only" paper changes to
`arXiv` if it is posted there later. Each paper is listed once; if a conference paper and a journal
article describe the same work, both are listed.

## Everyday use

- **Web page:** made from `page_template.html` and shown by GitHub Pages (Settings, Pages: branch `main`,
  folder `/docs`). It updates a minute or two after each run.
- **Run it now:** Actions tab, "Find papers", "Run workflow".
- **Look further back:** the same button, with a date such as `2025-01-01` in the box. One year takes
  roughly half an hour; go back at most about five years at a time.
- **Change what it looks for:** open `settings.yaml`, click the pencil, edit, "Commit changes".
  Classical and recurrent novae are switched off; delete the `#` in front of those lines to include them.
  New terms apply to the last 30 days; to get older papers, use "Look further back" once.
- **Remove a wrong paper:** add its DOI under `exclude:` at the end of `settings.yaml`. It disappears at
  the next run and stays away. Editing the web page itself does not work, because the bot writes it
  anew each time.
- **Stop it:** Actions tab, "Find papers", the `...` menu, "Disable workflow".

**Excel:** use Data, "From Text/CSV" and choose UTF-8, so that names with accents are shown correctly.

If a run fails, GitHub sends you an email. One failure usually means that arXiv was busy; the next run
looks at the last 30 days again, so nothing is lost. If it fails every day after you edited
`settings.yaml`, undo that edit.

## What it can miss

- Some publishers (Elsevier, Springer, Nature) do not share abstracts. Their papers are found only if the
  title contains one of the terms, e.g. "dwarf nova", unless the paper is also on arXiv.
- The word "polar" alone is not enough, because it has other meanings. "Polars" counts together with words
  such as "white dwarf", and "polar" counts when a star name follows, as in "the polar AR UMa".
- *Acta Astronomica* and *JAAVSO* were not found in the journal database (Crossref), so their papers
  appear only if they are on arXiv.
- "Journal only" is the result of a search by author and title. If the title changed a lot between arXiv
  and the journal, the paper can be marked wrongly or be listed twice.

## On your own computer

    pip install -r requirements.txt
    python find_papers.py                       # last 30 days
    python find_papers.py --since 2026-01-01

Sources: [arXiv API](https://info.arxiv.org/help/api/index.html) and [Crossref](https://www.crossref.org/).
Thank you to arXiv for use of its open access interoperability.
