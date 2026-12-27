# Corpus sources

Status: **development placeholder.** `manifest.json` currently lists three entries
for testing discovery. Their abstracts are short paraphrases, not the published text.
No PDFs are committed yet.

## Final layout

```text
corpus/
├── manifest.json   # one entry per paper, in the shape of researchos.contracts.Paper
├── SOURCES.md      # this file: provenance for every paper
└── pdfs/           # the 12 final PDFs, one per manifest entry
```

Each manifest entry has exactly these fields: `id`, `title`, `year`, `abstract`,
`source_url`, `pdf_path`. Use stable IDs (`P01` to `P12`), an integer year, a
versioned source URL (for example `https://arxiv.org/abs/1706.03762v7`) and a
`pdf_path` relative to `corpus/` (for example `pdfs/1706.03762v7.pdf`). Paths
outside `corpus/` are rejected. Duplicate IDs keep the first entry.

## Provenance table

Record one row per paper when the final PDFs are added.

| ID | Title | Version | Source URL | PDF file | SHA-256 | License |
|---|---|---|---|---|---|---|
| P01 | *to be added* | | | | | |
