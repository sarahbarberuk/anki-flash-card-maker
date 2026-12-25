# Phase 5 spec: the web app

Approved 2026-12-25. Decisions and reasons: D48–D54 in [`decisions.md`](decisions.md).

A page on the owner's computer that turns pasted Russian text into an Anki deck. For now only that computer can
open it. Later the learner will use it on their own phone or laptop, so it is designed for that from the start.

## Rules

- **Private:** it listens only on this computer. A password is required before anyone else can reach it.
- **No bills:** at most $1 a month for Anthropic and 400,000 characters a month for Azure. On by default,
  enforced by the app, and not changeable from the page.
- **No silent decks:** a deck with missing sound is made only if the user agrees to it for that deck.
- **Keys** never reach the browser.
- **Plain words:** the page works on a phone and makes sense to someone who isn't technical, errors included.

## What the user sees and does

1. The owner runs `ankimaker web` and opens the page in a browser (Windows browser, app in WSL). The top shows
   this month's usage and whether sound is working.
2. Paste Russian text and name the deck.
3. Press **Check**. This is free and sends nothing. It shows the words found, the words with no dictionary entry, the most this
   deck could use, roughly how long it takes, and what is left this month.
4. Press **Make deck**. It first checks that the voice service answers, before paying for any AI.
5. Watch the progress. The page can be closed and reopened: the work goes on, and the progress or finished deck is there.
   **Cancel** stops it, keeps the finished clips and counts what was used.
6. Download the deck, with a summary of anything missing.

If some sound can't be made, it stops and says why. The user can try again, or choose **Make it without the missing sound**,
which warns that importing the deck removes existing sound from those cards.

## Messages

Each says what happened, whether anything is lost, and what to do next, with no codes or service jargon. For example:

| Situation | Message |
|---|---|
| Voice service stopped | "Sound isn't working right now, so the deck hasn't been made. Your text is still here. Try again later, or make the deck without sound." |
| Monthly limit reached | "This month's limit has been reached. You can make more decks from 1 February." |
| No Russian found | "I couldn't find any Russian words in that text." |
| Another deck in progress | "A deck is already being made. Here's how it's going." |

Technical details go to the terminal, never with a key in them.

## What it reuses

- **Unchanged:** finding words, the dictionary, AI sentences, card design, caches, and importing into Anki without losing
  review progress.
- **Moved:** the deck-making steps come out of the command line code, so both use the same path.
- **New:** the page, the monthly usage record, and the replaceable voice layer.

## How it could fail without anyone noticing

| Risk | Protection |
|---|---|
| The command line bypasses the monthly limits | One usage record for both |
| A crash or failed call loses track of usage | The most it could use is recorded before sending, then corrected |
| Hidden retries aren't counted | The library's own retries are turned off; ours are counted |
| The usage record is damaged | Nothing is sent |
| The usage record is deleted | The app can't tell: the owner sets limits at the providers too (README reminder) |
| A price or model changes | A model with no known price is refused; the date prices were checked is shown |
| Two tabs or a double click | One deck at a time |
| Another website makes the browser use the app | Only requests from its own page and address are accepted |
| Someone on the network opens it | It listens on 127.0.0.1 only |
| A new voice stresses words wrongly | Tests can't hear this: a Russian speaker must listen (#6, #8) |
| The computer sleeps or restarts mid-deck | Finished clips are cached; the page says the deck wasn't finished |

## Test cases

- **Limits:** on by default; stop just before the limit; count retries, failures and cancelled runs; survive a restart;
  start again each month; shared with the command line; no request to the page can change them.
- **Estimate:** sends nothing, and actual usage never passes the most it showed.
- **Sound:** expired key, service off, some clips cached, failure halfway: no deck without the user's agreement.
- **Voice swap:** a second, fake service works without changing deck making; Azure's cached clips are still reused.
- **Close and come back:** progress and the finished deck are there. Cancel keeps clips and counts usage.
- **Access:** other devices and other websites are refused. No key appears in any page, reply or log.
- **Phone:** the whole journey at phone size, by touch, with nothing cut off.
- **Messages:** every failure shows a plain message, with no error code or traceback.
- **Whole journey in a browser:** paste, check, make, download, import into Anki with review progress kept.
- **From Windows:** the page opens in a Windows browser while the app runs in WSL. CI has no Windows, so this is
  checked on the owner's computer and reported as such.
- **Break it on purpose:** remove each limit, the missing-sound stop and the access checks, and show the tests fail.

## Parts, each its own branch and PR

1. **Tests for the existing guards** (issue #5): key redirects, output format, pacing, rate limit, default cap, stress warning.
2. **Monthly limits,** for the command line too, with the README reminder about provider settings (D55).
3. **Replaceable voice layer,** and no deck with missing sound without agreement (D57). No new voice yet: that is issue #8, due by
   15 January 2027.
4. **The page.**
5. **Letting the learner in safely.** Not to be built yet; compared below.

Part 3 should be merged before 15 January so issue #8 has something to plug into. If no voice is chosen by the time Azure
stops, the app says sound isn't available and offers decks without it.

## Part 5: letting the learner in (compared, not built)

Prices and limits were looked up on 2026-12-25 and should be checked again before deciding.

| | Private connection (Tailscale) | Small rented server | Vercel Hobby |
|---|---|---|---|
| **How it works** | The app stays on the owner's computer; only devices they approve can reach it | The app runs online all the time | The app runs online on request |
| **Cost** | Free for personal use, reported as up to 6 users | A monthly fee, usually a few dollars, for as long as it runs | Free, non-commercial use only |
| **Who can try to get in** | Only approved devices | Anyone on the internet | Anyone on the internet |
| **If the password leaks** | A stranger still can't connect | A stranger can use up the monthly limits and see the texts | The same |
| **Where the keys are** | On the owner's computer | On the rented server | In Vercel's settings |
| **Works when the owner's computer is off** | No | Yes | Yes |
| **Setup for the learner** | Install an app and sign in once | None, just a link | None, just a link |
| **Upkeep** | Little | Security updates and backups | Little, but needs rework: a full deck takes longer than the 300-second limit, and files don't persist |
| **An offline voice (#8)** | Runs on the owner's computer | Needs a bigger, dearer server | May not fit |

**Recommendation: Tailscale plus a password.** It costs nothing, the app is never open to the internet, and nothing needs
rebuilding. Its weakness is that the owner's computer must be on. If that proves annoying, move to a small server. Never
use Tailscale's Funnel option, which does open the app to the internet.

With any of them, before the learner gets in: a password with a limit on guesses, an encrypted (https) connection, the monthly
limits still enforced, and tests that every address refuses someone who isn't signed in.

Sources: [Tailscale plan limits](https://www.vpnsmith.com/en/blog/is-tailscale-free) (a third-party page; check Tailscale's own),
[Tailscale Serve and Funnel](https://www.ssdnodes.com/learn/tailscale-serve-vs-funnel),
[Vercel Hobby](https://vercel.com/docs/plans/hobby), [Vercel function limits](https://vercel.com/docs/functions/limitations).
The rented server's cost is an estimate, not a quote.
