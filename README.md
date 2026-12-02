# youtube-outliers

Every day, finds YouTube videos published in the last 48 hours that get far more views than their channel's size, for the keywords in `config.yaml`. Results go to `data/<channel>/latest.json` and `latest.csv`, plus one dated file per day.

## Setup (once)
1. Create a YouTube Data API v3 key in Google Cloud Console.
2. In this repo: Settings → Secrets and variables → Actions → New repository secret. Name: `YOUTUBE_API_KEY`, value: the key.
3. Actions tab → Daily outliers → Run workflow, to test.

## Rules
A video is kept only if it passes every minimum in `config.yaml` (subscribers, views, views per hour, views/subscribers, likes/views). Shorts (3 minutes or less) and long videos are separated by `format`. Ranking: `views_to_subs × log10(views_per_hour + 10)`.

## Quota
Each keyword costs about 100 units; the free daily quota is 10,000 units.
