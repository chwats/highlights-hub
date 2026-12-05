# Highlights Hub

A spoiler-free list of Premier League full-match highlights from NBC Sports, grouped by matchweek.

Live page: https://chwats.github.io/highlights-hub/

## How it works

- GitHub Actions runs `update.py` every 2 hours (see `.github/workflows/update.yml`).
- The script reads the public NBC Sports YouTube feed and keeps only videos whose titles contain
  "PREMIER LEAGUE HIGHLIGHTS" and show no score.
- It reads the matchweek number from each video's description and saves every video it has seen
  in `videos.json`, so older matchweeks stay on the page.
- It rebuilds `index.html`, which GitHub Pages serves. Each Watch button opens the video on YouTube.
- If a fetch fails, the page keeps its last version and the next run tries again.

## Everyday use

Nothing to do. To update right away, open the Actions tab, choose **Update highlights**, then **Run workflow**.

## Adding another channel

Add it to `CHANNELS` near the top of `update.py` with a name and the channel ID that starts with `UC`.
The feed for a channel is `https://www.youtube.com/feeds/videos.xml?channel_id=CHANNEL_ID`.

## Running it on your own computer

```
python3 update.py
```

Then open `index.html`. To rebuild from a saved copy of a feed, use
`python3 update.py --from-file feed.txt`.

## Things to know

- GitHub can pause scheduled workflows after about 60 days with no activity in the repository.
  If updates stop, re-enable the workflow in the Actions tab.
- YouTube sometimes refuses requests from GitHub's servers. A failed fetch is harmless.
- Videos open on YouTube, whose own page may show scores in related videos or comments.
