# Football Highlights Hub

A spoiler-free list of full-match football highlights, with one tab for each competition.

Live page: https://chwats.github.io/highlights-hub/

## What is on the page

| Tab | Source channel | Grouped by |
|---|---|---|
| Premier League | NBC Sports | Matchweek |
| FA Cup | ESPN FC | Day |
| La Liga | ESPN FC | Day |
| Serie A | CBS Sports Golazo | Day |
| EFL Championship | CBS Sports Golazo | Day |
| UEFA Champions League, Europa League, Conference League, Carabao Cup and others | CBS Sports Golazo | Day |

- Tabs for competitions without any videos yet are not shown. A new tab appears by itself the first time its highlights
  are posted. The Champions League tab will appear with the next Champions League highlights from Golazo.
- Each tab has its own link, for example `https://chwats.github.io/highlights-hub/#serie-a`.
- Not covered yet: Bundesliga and Ligue 1. No source channel with score-free titles has been set up for them.
- Every team name has a small shield badge in front of it. These are original icons in each club's colours, with no
  letters on them, not the official crests, which are trademarked. Clubs not in the list in `update.py` (the `CLUBS`
  table) get a badge with a colour made from the club name.
- Scores are never shown. Videos whose titles contain a score, and clips or talk shows, are skipped.

## How it works

- GitHub Actions runs `update.py` about every 15 minutes (see `.github/workflows/update.yml`).
- The script reads each channel's public YouTube feed and keeps full-match highlights only.
  - NBC Sports titles must contain "PREMIER LEAGUE HIGHLIGHTS". The matchweek number comes from the video description.
  - ESPN FC titles must look like "Team vs. Team | LALIGA Highlights | ESPN FC" (La Liga) or "FA Cup 2nd Round: Team vs. Team |
    Full Highlights | ESPN FC" (FA Cup). Only those are used, so its talk shows and other competitions are ignored.
  - CBS Sports Golazo titles must look like "Team vs. Team: Extended Highlights | Competition | CBS Sports Golazo".
    The competition name in the middle becomes the tab. Names with a stage on the end, such as "UCL League Phase MD 5", and short names such as UCL are mapped to the full competition name (UEFA Champions League).
- Every video it has seen is saved in `videos.json`, so older videos stay on the page.
- It rebuilds `index.html`, which GitHub Pages serves. Each Watch button opens the video on YouTube.
- A YouTube feed only holds a channel's latest 15 or so videos. Running about every 15 minutes, plus the extra searches described in the 2026-12-28 change-log entry, keeps up with that.
- If a fetch fails, the page keeps its last version and the next run tries again.

## Table position and form

Under each team name the page can show its league position, points, a zone label (for example Top 4 or Relegation zone) and its last
five results as small dots. It covers the Premier League, La Liga, Serie A, EFL Championship and Champions League tabs.

- Everything is worked out as it stood **before kickoff**, so it never hints at the result. Scores are used only to build the table
  and are never shown. Ties on points are split by goal difference, then goals scored, so a few positions may differ slightly
  from the official table.
- The data comes from football-data.org. It needs a free API key stored as a GitHub secret named `FOOTBALL_DATA_KEY`
  (repository **Settings > Secrets and variables > Actions > New repository secret**). Never put the key in a file, because the
  repository is public. Without the key the page works as before and simply leaves the table line off.
- The workflow passes the secret to `update.py`, which adds a `ctx` entry to each video in `videos.json`.
- There is no table line on the FA Cup tab, or for a club the data cannot match by name. If a club is missing, add its short
  name to `NAME_FIX` in `update.py` (for example `"wolves"` maps to `"wolverhampton wanderers"`).

## The page refreshes itself

While the page is open it re-reads `videos.json` every 30 minutes, and again when you switch back to its tab after more than
10 minutes away. If there is anything new it redraws the list in place, keeping your tab and scroll position. You do not need to reload.
It can only show what is already in `videos.json`, so the 30-minute check on GitHub (above) still has to run first.

## Watched checkboxes

Each match has a **Watched** checkbox beside the Watch button. Ticking it fades the card and remembers the choice in your browser (local storage, key `hh-watched`), so it is still there when you come back or when the page refreshes itself. Ticks are per browser and per device, and clearing site data removes them. Entries for videos that have left the feed are dropped automatically.

## Syncing watched games across devices

The page has a **Sign in with Google** button under the title. Signing in keeps your Watched ticks in your own record in Firebase (project `game-highlights-hub`, Firestore collection `users`, one document per Google account). Without signing in, ticks stay in this browser, as before.

- Each tick or untick is saved with the time it was made, and the newest choice wins, so two devices never undo each other. Open pages update live when another device changes something.
- Signing in on a device merges the ticks already in that browser into your account.
- The Firebase web config in `update.py` (`FB_CONFIG`) is not a secret. What protects the data is the Firestore rule below, which lets each person read and write only their own document.
- Needed in the Firebase console: Authentication > Sign-in method > Google enabled; Authentication > Settings > Authorized domains includes `chwats.github.io`; Firestore database created, with these rules:

```
rules_version = '2';
service cloud.firestore {
  match /databases/{database}/documents {
    match /users/{uid} {
      allow read, write: if request.auth != null && request.auth.uid == uid;
    }
  }
}
```

## Everyday use

Nothing to do. To update right away, open the Actions tab, choose **Update highlights**, then **Run workflow**.

## Adding a channel or competition

Add the channel to `CHANNELS` near the top of `update.py` with a name, its channel ID (starts with `UC`) and a parser function
that recognises its highlight titles. The feed for a channel is
`https://www.youtube.com/feeds/videos.xml?channel_id=CHANNEL_ID`. To place a new tab in a set position, add its name to `LEAGUE_ORDER`.

## Running it on your own computer

```
python3 update.py
```

Then open `index.html`. To rebuild from a saved copy of a feed, use
`python3 update.py --from-file feed.txt --channel "NBC Sports"`.

## Things to know

- GitHub can pause scheduled workflows after about 60 days with no activity in the repository.
  If updates stop, re-enable the workflow in the Actions tab.
- YouTube sometimes refuses requests from GitHub's servers. A failed fetch is harmless.
- Videos open on YouTube, whose own page may show scores in related videos or comments.

## Change log

- 2026-12-07: The page now refreshes its own list while it is open (every 30 minutes, and when you return to the tab), so a manual
- 2026-12-07: Added a Watched checkbox on every match; ticks are saved in the browser and watched matches are faded.
- 2026-12-07: Club shields now line up with the club name (they scale with the text and sit level with it, not centred on the name plus table line).
- 2026-12-09: Champions League videos from CBS Sports Golazo with the newer title style (`Team vs. Team | <headline> | UCL League Phase`) are now picked up. The headline can reveal the result, so the card shows a neutral title instead. Tactical breakdowns, previews, reactions and shows are still skipped.
- 2026-12-09: No more duplicate cards. If a channel posts two videos of the same match within 48 hours (for example a short and a long version), only the latest is kept (`dedupe()` in `update.py`).
- 2026-12-14: Added back nine Premier League videos (Matchweek 14 and 15) that had dropped out of NBC's 15-item YouTube feed before the page saw them. The feed only lists the latest 15 uploads, so a long gap between runs can lose videos; if that happens, add them to `videos.json` by hand or ask for a backfill.
- 2026-12-14: Videos can no longer be lost when GitHub skips runs. Every run now also reads each channel's YouTube search page, which reaches back much further than the 15-video feed, and adds any full-match highlight from the last ten days that the feed no longer shows (`search_extra()` in `update.py`, search terms in `SEARCHES`). Times for these videos are approximate (the search page only says '17h ago') until the feed shows them, and exact times win when the same match appears twice. If the search page ever stops working, the run log says `search ... failed` and the feed keeps working as before.
- 2026-12-31: The watched-match exit animation is now a paper fold. While the card waits (about a second) it no longer dims; it gets a green outline instead, so the tick is obvious. Then it folds up from its top edge as if hinged there, shrinking and fading, and the space it leaves closes right after (about 0.9 seconds in total). Unticking during the pause still cancels it, and 'reduce motion' still gives no animation. The change is a few CSS lines (`.match.fading`, `.match.leaving`) and one line in `fadeOut()` in `update.py`.
- 2026-12-30: Ticking a match as watched while 'Hide watched matches' is on no longer makes it vanish under your finger. The card now stays visible for about a second (greyed, so you can see the tick and untick it if you slipped), then fades out and its space closes smoothly over about half a second; the competition tab counts update when it is gone. Unticking during the pause cancels the hide. A sync from another device cannot remove the card early. With 'reduce motion' turned on in the device settings there is no animation, just the short pause. The change is in the card's tick handler (`fadeOut()`) and a few CSS lines in `update.py`.
- 2026-12-29: The site can now be installed on a phone ('Add to Home Screen'). `update.py` writes `manifest.webmanifest` and three icons (`icon-192.png`, `icon-512.png`, `apple-touch-icon.png`) next to `index.html`, and the page head links to them (`manifest`, `apple-touch-icon`, `theme-color`). The icons are drawn by the script itself (`write_app_files()`), using the same shield as the browser tab icon on the page's green, so no image has to be uploaded. An icon is only drawn if its file is missing: delete the file and run the update to redraw it. The workflow now also saves these four files. The app opens full screen with no browser bar, and the green is used for the phone's status bar. There is no offline mode on purpose, so the list is never out of date. On iPhone, Google sign-in inside the installed app can be blocked by Safari rules; if so, sign in once in the normal browser.
- 2026-12-29: The page title 'Football Highlights Hub' is now a link to the home page (it reloads the page without a competition in the address, so you land on the first tab). It keeps the heading's look, with no underline.
- 2026-12-28: Three additions. (1) Club search: a box above the tabs. Typing a club name (accents and capitals do not matter, several words must all match) lists matching videos from every competition, grouped by competition. It respects 'Hide watched matches' and the high-scoring flag. Choosing a tab or clearing the box goes back to the tabs. It matches the club names in the match, so 'Man Utd' will not find 'Manchester United'. (2) Title spoiler check: `HINT_WORDS` in `update.py` lists words that hint at how a match went (hat-trick, winner, comeback, late, red card, thriller and so on). A video whose title has one now shows a plain title, 'A vs. B: Highlights | channel', instead. `clean_titles()` also fixes videos saved earlier, and the run log says how many titles were replaced. Add or remove words in `HINT_WORDS` if it is too strict or too loose. (3) 'Updated ... ago' under the page heading: the page asks GitHub for the time of the last successful run of the update job (public API, no sign-in; nothing is committed for it), refreshes the wording every minute, and adds a warning if the last run is more than 3 hours old. If GitHub does not answer, the line is simply hidden.
- 2026-12-28: Better handling of missing videos. (1) The check now runs about every 15 minutes (cron `4,19,34,49`) instead of every 30, because GitHub often skips some runs. (2) Each channel's search page is searched with more queries (Serie A, Championship, Europa League, Carabao Cup, Coppa Italia, 'Full Highlights'), see `SEARCHES` in `update.py`. (3) New `find_gaps()`: football-data.org lists the finished matches, and any Premier League, La Liga, Serie A or Champions League match that finished more than 4 hours ago (up to 5 days) and has no video is searched for by team names on the channel that normally covers it (`GAP_CHANNEL`). Matches older than a day and a half are searched only about every six hours, and at most 6 searches run per update. The run log shows 'no video yet: ...' lines and a 'Missing-video check' summary. The Championship is left out because Golazo only posts some of its matches. The page footer text was updated to match.
- 2026-12-28: The high-scoring label now sits on the right of the green header panel of the card, beside the club names, as a light pill with dark text. On narrow phone screens it moves under the club names.
- 2026-12-28: Added a 'Flag high-scoring games' checkbox under the tabs. It is off by default and remembered in this browser. When ticked, matches with four or more goals in total get a small 'High-scoring game' label. The label never shows the score or the number of goals. The goal limit is `GOAL_LIMIT` in `update.py`. `add_goals()` reads finished results from football-data.org (Premier League, Championship, La Liga, Serie A, Champions League) and stores only a yes/no `hs` in `videos.json`, never the score. Extra time counts and penalty shootout kicks do not. A match that is not found yet is retried every six hours for up to 30 days. Cup competitions, the Europa League and other leagues are not covered, so their cards never get a label. Note that because the box is optional, a card without a label is not a promise that the game had fewer than four goals.
- 2026-12-24: Champions League and Europa League cards now always show a standing for each club. The Champions League table position is used when it is known. When it is not, the card shows the club's national league and its current position there, as on the cup cards. The Champions League table lookup now accepts matches up to 48 hours before the video was posted (it was 6 hours, which missed videos uploaded the next day). The national league labels now also cover the Bundesliga, Ligue 1, Eredivisie and Primeira Liga (`EXTRA_FD` in `update.py`). Clubs from other countries get no label.
- 2026-12-24: Added a 'Hide watched matches' checkbox under the tabs. When ticked, matches you have ticked as Watched are hidden and the tab counts show only unwatched matches. The choice is remembered in this browser (it is not synced between devices). A match you tick while the box is on stays visible until the list is next redrawn (switching tab, toggling the box or a refresh), so a mis-click can be undone.
- 2026-12-21: Knockout cup cards now show the round in small capitals above the club names, for example 'Second round'. FA Cup rounds come from the ESPN FC video title ('2nd Round: ...'). Carabao Cup, Coppa Italia and Copa del Rey rounds are found by looking for both clubs in the round sections of the competition's Wikipedia page (see `ROUND_PAGES` and `add_rounds()` in `update.py`). Champions League and Europa League cards show the round when the Golazo title names a knockout stage. The lookup is retried every six hours for three weeks, and a card with no round found simply shows none.
- 2026-12-20: Each Premier League, Championship, La Liga, Serie A and Champions League card now has a collapsible 'Previous five matches' box with each club's last five matches in that competition: score (own goals first, coloured green, grey or red for a win, draw or loss), opponent, home or away, and date. Unlike the rest of the page this DOES show scores, at the owner's request, so a score can give away another match listed here. The page footer says so. The data comes from the same football-data.org results as the form dots. Cards added earlier are filled in once on the next run. Cup cards do not get the box, because the free plan has no cup or lower-league results.
- 2026-12-20: The separator between the two clubs on each card now reads 'vs.' in lower case instead of 'V'.
- 2026-12-19: Cup cards (FA Cup, Carabao Cup, Coppa Italia, Copa del Rey) now show each club's league and table position under its name, for example 'EFL League One · 15th'. Premier League, Championship, La Liga and Serie A clubs come from football-data.org. Lower leagues (League One and Two, the National League and the step 3 and 4 leagues, Serie B, Segunda División) are read from Wikipedia's season tables, because the free football-data.org plan does not cover them. The league and position are taken when the video is first added and are not updated afterwards. A club that is in none of these tables (for example a Welsh club) shows no label, and the lookup is retried every six hours for two weeks. To cover another league, add its Wikipedia page and its table labels to `WIKI_LEAGUES` in `update.py`.
- 2026-12-15: Watched games no longer fade the whole box (which let the football background show through). The box keeps its solid background and only its contents fade.
- 2026-12-15: Added a faint tiled football background to the page (a lighter version in dark mode and a green one in light mode). The tile is drawn by `tile()` in `update.py`, so the opacity can be changed there (`.08` light, `.05` dark). The tab buttons and the sign-in button now have a solid background so the footballs do not show through them.
- 2026-12-15: Added optional Google sign-in (Firebase) so Watched ticks sync between your devices. Ticks now store the time they were made; ticks saved earlier in a browser are kept.
  reload is no longer needed to see new matches.
- 2026-12-05: GitHub's schedule was not firing (no automatic run for almost four hours), so the page fell behind. The check now runs
  about every 30 minutes instead of every 2 hours, to give GitHub more chances to run it. GitHub can still delay or skip scheduled
  runs, so if the page looks behind, run **Update highlights** by hand from the Actions tab.
- 2026-12-05: Table lines now work for Wolves (name fix). Table data confirmed working for the Premier League, La Liga, Serie A
  and EFL Championship tabs.
- 2026-12-05: Added table position, points, zone and recent form under each team name, calculated as of before kickoff so it does not
  reveal results. Needs the `FOOTBALL_DATA_KEY` secret (see above).
- 2026-12-05: Added a favicon (browser tab icon): a white shield with a play button on a green tile. It is an inline SVG in the
  page template in `update.py`, so there is no separate image file.
- 2026-12-05: Page title is now "Football Highlights Hub". The intro line is shortened to name the three channels used (NBC Sports,
  CBS Sports Golazo and ESPN FC).
- 2026-12-05: Removed the row of YouTube channel links at the bottom of the page.
- 2026-12-05: Champions League highlights from CBS Sports Golazo (titles like "Team vs. Team: Extended Highlights | UCL League Phase MD 5 |
  CBS Sports Golazo") now go to one UEFA Champions League tab, whatever the stage. Same for Europa and Conference League.
  Added badge colours for more Champions League clubs.
- 2026-12-05: Added an FA Cup tab from the ESPN FC channel.
- 2026-12-05: Added a La Liga tab from the ESPN FC channel. Added badge colours for La Liga clubs.
- 2026-12-05: Removed the three-letter codes from the club badges. They are now plain two-tone shields.
- 2026-12-05: Added club badges in front of team names: original shields in club colours
  (not official crests). Unknown clubs get an automatic colour. Add or fix a club in the `CLUBS` table in `update.py`.
- 2026-12-05: Added tabs for each competition and the CBS Sports Golazo channel (Serie A, EFL Championship and
  UEFA competitions). Page now rendered in the browser from the saved list. README updated.
- 2026-12-05: Added this README.
- 2026-12-05: First version, Premier League highlights from NBC Sports grouped by matchweek, updated about every 30 minutes.
