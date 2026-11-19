# Neon Harbor poster (cloud)

Posts the @neonharbor.girls schedule to Instagram from GitHub Actions.

- `06_Posting/schedule.json` - every post: date, time (Ulaanbaatar time), format, files, caption
- `06_Posting/posted_log.json` - what has been posted (the poster updates this itself)
- `06_Posting/log.txt` - run log
- `01_Posts/` - the pictures (carousel slides in `01_Posts/carousel/`)

The Instagram token is the repository secret `IG_TOKEN` (Settings -> Secrets and variables -> Actions). It is never stored in the files.

Run by hand: Actions tab -> "Neon Harbor poster" -> Run workflow (normal / check / dry).
