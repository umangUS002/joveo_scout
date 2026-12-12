# Sample runs

Each folder holds one real run against the live Adzuna API:

| File | Contents |
|---|---|
| `brief.json` | The structured brief (`MarketBrief` schema), including run notes and the evidence list |
| `brief.md` | The same brief as readable Markdown |
| `transcript.md` | Questions asked and answers given, plus the node-by-node trace |
| `questions.json` | The clarifying Q&A on its own (empty for the clear request) |

| Folder | Request | What it shows |
|---|---|---|
| `01_clear_data_analyst_bangalore/` | `Data Analyst, Bangalore` | Clear request: no pause, straight through |
| `02_ambiguous_engineer_texas/` | `Engineer, Texas` | Ambiguous request: triggers the clarifying pause, then resumes with the answers |

## Regenerate

```bash
python -m scout "Data Analyst, Bangalore" --out samples/01_clear_data_analyst_bangalore
python -m scout "Engineer, Texas" --out samples/02_ambiguous_engineer_texas
#   answer the questions in the terminal, e.g. "Software engineer" and "Austin"
#   (or non-interactively: --answer "Software engineer" --answer "Austin")
```
