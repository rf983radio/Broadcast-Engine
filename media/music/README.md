# RF983 RADIO music library

This is the repository-side **library scaffold**, not a collection of audio
recordings. It is ready for us to populate together as we find tracks and
verify their permissions.

## Language catalogue

| Folder | Language | Rotation role | Era coverage |
| Folder | Language | Rotation role | Era coverage |
|---|---|---|---|
| `ml` | Malayalam | Primary / largest share | Old, mid-era, new |
| `ta` | Tamil | Secondary | Old, mid-era, new |
| `hi` | Hindi | Secondary | Old, mid-era, new |
| `en` | English | Secondary | Old, mid-era, new |
| `te` | Telugu | Secondary | Old, mid-era, new |
|---|---|---|
| `ml` | Malayalam | Primary / largest share |
| `ta` | Tamil | Secondary |
| `hi` | Hindi | Secondary |
| `en` | English | Secondary |
| `te` | Telugu | Secondary |

Each language is divided first by era (`old`, `mid`, `new`) and can then be tagged by genre/category in the catalogue. We will agree the year ranges together rather than hard-code arbitrary cut-offs. Each language uses this layout:

```text
music/
  ml/  ta/  hi/  en/  te/
    film/
    independent/
    devotional/
    folk/
    classical/
    other/
```

Create these directories under the configured RF983 media root when preparing
the actual host. Git does not preserve empty directories. Do not put music
recordings or private licence agreements in this repository; the production
media root is separately managed and backed up by RF983. The folder names and
catalogue paths use the relative form
`music/<language>/<category>/<filename>`.

## Adding a song together

For every candidate, we will:
1. Identify title, artist, language and category from a reliable source.
2. Locate the original artist/rightsholder source and the actual recording.
3. Verify that the grant covers India and internet radio broadcasting /
   streaming, including any commercial-use, attribution and reporting terms.
4. Record the permission/evidence reference and the exact recording's SHA-256.
5. Add the metadata to the production catalogue only after human rights review.
6. Run the full audio decode and catalogue/rights preflights.

A search result, streaming subscription, download link, “free” label or
Creative Commons badge alone is not sufficient permission. Licences differ
by track; exclude terms that do not cover RF983's actual broadcast use.
Unknown or pending rights means **not approved for playout**.

## Catalogue template

Start with `catalogue-template.csv`. It is intentionally empty: no artists,
songs, rights, durations or audio files have been invented. The production
SQLite catalogue and Part 5 rights/content-governance records remain
authoritative; this CSV is a collection/research worksheet, not a replacement
database or an approval mechanism.

## Current status

- Library structure: scaffolded for all five languages.
- Tracks collected: 0.
- Tracks with verified broadcast rights: 0.
- Approved for production playout: 0.
