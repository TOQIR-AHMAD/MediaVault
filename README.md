# MediaVault

Paste a social media link and download its photos, reels and videos in bulk.

- A **profile** link lists its posts. Tick the ones you want and download them as one ZIP or as separate files.
- A **single post, reel or video** link shows that item's details (author, date, caption, views, likes) with a download button.

Supported: Instagram, TikTok, YouTube, X / Twitter, Facebook, Pinterest, Reddit, Tumblr, Bluesky, Vimeo and Flickr. The listing and downloading are done by [gallery-dl](https://github.com/mikf/gallery-dl) and [yt-dlp](https://github.com/yt-dlp/yt-dlp).

## Run it (Windows)

Double-click `run.bat`. The first run creates a Python virtual environment and installs the requirements. The site then opens at http://127.0.0.1:8000.

You need Python 3.10 or newer on PATH. Two optional tools are used when found:

- **ffmpeg** merges YouTube's separate video and audio streams into one MP4. Without it, downloads fall back to lower-quality single-file formats.
- **Deno or Node.js** lets yt-dlp solve YouTube's JavaScript challenges.

Sites change often and the downloaders follow quickly. If a platform stops working, run `update.bat` to update gallery-dl and yt-dlp.

## Instagram, X and Facebook

Without any login, single public posts work: reels and video posts on Instagram, video posts on X, and videos and reels on Facebook. Whole profiles, private accounts and photo posts on Instagram and X are only shown to logged-in visitors.

For a public site, leave it at that: don't add a login, so there's no account to get banned.

For your own use, you can add an account's cookies to load whole profiles too. The site then uses them for every visitor.

1. Log in to the site in your browser.
2. Export its cookies in Netscape format with an extension such as "Get cookies.txt LOCALLY".
3. Save the file in the `cookies` folder as `instagram.txt`, `x.txt` or `facebook.txt`. A single `cookies.txt` is used for any platform without its own file.

Instead of files, you can set `COOKIES_FROM_BROWSER` to read cookies straight from a browser on the server (for example `firefox` or `chrome`).

Cookies work like a password for that account. Use a spare account, and never share or commit the `cookies` folder (it is in `.gitignore`).

## Settings

Environment variables, all optional:

| Variable | Default | What it does |
| --- | --- | --- |
| `DATA_DIR` | `data` | Where downloads are prepared. Files are deleted after one hour. |
| `COOKIES_DIR` | `cookies` | Where the cookie files are read from. |
| `COOKIES_FROM_BROWSER` | (empty) | Read cookies from this browser instead of files. |
| `CONTACT_EMAIL` | (empty) | Where owners send removal requests. Shown on the Terms & copyright page. |
| `BLOCKLIST_FILE` | `blocklist.txt` | The takedown list (see below). |

## Removal requests

The Terms & copyright page (`/terms.html`, linked in the footer) tells owners to email `CONTACT_EMAIL` with the link they want removed. To honour a request, add the link or the account to `blocklist.txt`:

```
https://www.instagram.com/someone/
tiktok:someone
```

A link blocks itself and every page under it. An account entry also blocks links to that account's single posts. Blocked items get a "the owner asked us not to make this downloadable" message. The file is re-read when it changes, so no restart is needed.

## Hosting it for other people

- Instagram and some other sites block requests from data-centre IP addresses. Listing those platforms works best from a home connection or a residential proxy.
- Don't add login cookies to a public site. Every visitor would share them, and heavy use can get that account rate-limited or banned.
- Check the terms of each site before offering the service publicly.

## Credits

- Hero animation: "Social Media Customers" by Web Hub, from [LottieFiles](https://lottiefiles.com/free-animation/social-media-customers-wNUb28WN8O), free under the Lottie Simple License. The copy in `static/anim` has its white backdrop removed and its floor layers tagged for the dark theme.
- [Poppins](https://github.com/itfoundry/Poppins) by Indian Type Foundry is the site's font, under the SIL Open Font License 1.1 (`static/fonts/OFL.txt`).
- [lottie-web](https://github.com/airbnb/lottie-web) plays the animation, and [Lenis](https://github.com/darkroomengineering/lenis) does the smooth scrolling. Both are MIT licensed; their licenses are in `static/vendor`.
