# Post Scheduler

Schedule posts (text, images or both) for Mastodon (Fosstodon, me.dm or any other server, one or
several accounts), Bluesky, Tumblr and Threads from a page in your browser.
It runs quietly on your Windows PC and publishes each post at the time you picked.

## Install (once, about 15 minutes)

1. **Install Python** from <https://www.python.org/downloads/>.
   On the first installer screen, tick **"Add python.exe to PATH"**.
2. **Put this folder somewhere permanent**, for example `C:\Users\<you>\PostScheduler`.
   (Don't run it from Downloads or a zip file. Windows will need to find it at every log on.)
3. **Double-click `setup.bat`.** It installs what the app needs, sets it to start whenever you
   log on to Windows, and opens the Settings page.
   If Windows says "access denied" while creating the startup task, right-click `setup.bat` and
   choose **Run as administrator**.
4. **Add your logins in Settings**, and click **Test connection** for each site:
   - **Fosstodon (or any Mastodon server):** Preferences → Development → New application. Tick only
     `read:accounts`, `read:statuses`, `write:media` and `write:statuses`. Copy "Your access token".
   - **More Mastodon accounts, such as me.dm:** click **Add another Mastodon account**, enter the
     server address (`https://me.dm`), and create an access token on that server the same way
     (on me.dm: Preferences → Development → New application). Each account gets its own
     checkbox in the post editor, so one post can go to Fosstodon and me.dm at the same time.
   - **Bluesky:** Settings → Privacy and security → App passwords → Add. Use that app password,
     not your main password.
   - **Tumblr:** see [Setting up Tumblr](#setting-up-tumblr) below (about 5 minutes).
   - **Threads:** see [Setting up Threads](#setting-up-threads) below (about 15 minutes).
5. Bookmark **<http://localhost:8080>**.

## Setting up Tumblr

Tumblr needs a free "app" of your own, registered once. There's no review or waiting.

1. Sign in to Tumblr, open <https://www.tumblr.com/oauth/apps> and click **Register application**.
2. Fill in the form:
   - **Application name:** Post Scheduler
   - **Application website** and **Administrative contact email:** any website and email of yours.
   - **Default callback URL:** `http://localhost:8080/settings/tumblr/callback`
     (if you changed the port in Settings, use that number instead of 8080; the Settings page shows
     the exact address to use).
   - **OAuth2 redirect URLs:** if the form asks for one, enter the same address. The app signs in
     with Tumblr's older OAuth 1.0a keys, which don't expire, so this box isn't used, but Tumblr
     may not let you save the form without it.
   - Leave the other boxes as they are, tick the reCAPTCHA and click **Register**.
3. Copy the **OAuth Consumer Key** and the **Secret Key** shown for the new app into
   Settings → **Tumblr**, then click **Connect Tumblr**.
4. Tumblr's own page opens. Click **Allow**. You come back to Settings, connected.
5. If you have more than one blog, pick the one to post to under **Post to this blog** and click
   **Save settings**.

The keys are saved in Windows Credential Manager and don't expire, so this is a one-time step.

What a Tumblr post looks like:

- Each line of your text becomes a paragraph, and web addresses become links.
- `#hashtags` in the text are also added as the post's Tumblr tags, so people can find it by tag.
- An image goes at the top of the post, with your image description as its alt text.
- Each paragraph can be up to 4,096 characters. Tumblr allows about 250 posts a day.

## Setting up Threads

Threads needs two free things, each made once: a Meta developer app (for posting) and an ImgBB
key (for images). Meta changes its developer pages now and then, so the names below may be
slightly different on screen.

**The Meta app and access token**

1. Open <https://developers.facebook.com/apps> and sign in with the Meta account linked to your
   Threads profile. If asked, register as a developer (free).
2. Click **Create app**. When asked for a use case, pick **Access the Threads API**. Name it
   Post Scheduler. No business portfolio is needed.
3. In the app, open **Use cases → Access the Threads API → Customize** (or **Permissions**) and
   click **Add** next to `threads_content_publish`. (`threads_basic` is already there.)
4. Open **App roles → Roles**, click **Add People**, choose **Threads Tester** and enter your
   Threads username.
5. In the Threads app or on threads.com, accept the invite: **Settings → Account → Website
   permissions → Invites**.
6. Back in the developer app, open the Threads use case's **Settings** and find the
   **User Token Generator**. Click **Generate access token** next to your account, allow it, and
   copy the token.
7. In Post Scheduler: Settings → **Threads**, paste it into **Access token** and click
   **Test connection**.

The token lasts 60 days, and the app renews it automatically once a week while it's running,
so you shouldn't need to do this again. If the PC is off for two months in a row, the token runs
out: Settings will say so, and you generate a new one in step 6.
(If your token turns out to last only an hour, paste the **Threads app secret** from the use
case's Settings under **Advanced** and click Test connection again: the app swaps it for a 60-day
token.)

**Images (ImgBB)**

Threads can't receive an image file directly. It only takes the web address of an image, and makes
its own copy when the post goes out. So for each Threads post with an image, the app:

1. re-saves the image as a JPG or PNG (this also removes hidden details such as GPS location),
2. uploads it to ImgBB, set to **delete itself after one hour**,
3. gives Threads the address, and Threads copies the image into your post.

Anyone who had the ImgBB address could see the image during that hour, but the address is random
and isn't published anywhere. To get the key: sign up at <https://api.imgbb.com> (free), click
**Get API key**, and paste it into Settings → Threads → **ImgBB API key**.
Text-only Threads posts work without it.

What a Threads post looks like:

- Up to 500 characters, with one image. Animated GIFs post as their first frame.
- Your image description becomes the image's alt text.
- Threads can't hold scheduled posts for the app, so **the PC needs to be on at posting time**,
  as with Bluesky.

## Day to day

- **Calendar** shows a week at a time, like Outlook. **Click an empty time slot** to start a post at
  that date and time, **drag a blue (scheduled) post** to move it, or **click a post** to edit it.
  Colors: blue = scheduled, green = sent, red = failed, orange = skipped.
  Hover over a post to see its full text and its status on each site. **Day** shows one day at a time
  (and is the default on narrow screens). Times snap to 15 minutes when dragging.
- **To delete a scheduled post,** click it on the calendar and use **Delete** at the bottom of the page.
- **List** shows the same posts as a list, with Post now, Copy, Retry and Delete.
- The calendar is the first page you see at <http://localhost:8080>.
- **New post** → pick the date and time → write the text and/or attach an image → **Schedule post**.
- **Repeat weekly:** on a new post, tick **Repeat weekly** and set the number of weeks (2 to 52, counting
  the first). Each week becomes its own post, marked ↻, that you can edit, move or delete by itself.
  To stop a series, use **Delete remaining** on any of its posts (in the List, or after clicking one on
  the calendar). It removes every post in the series that hasn't gone out yet.
- The counters under the text box show how close you are to each site's limit
  (Bluesky 300; Threads 500; Tumblr 4,096 per paragraph; each Mastodon server's own limit, which the app reads
  from the server when you change its address or click **Test connection**).
- Add an **image description** so people using screen readers get the joke too.
- On the main page you can **Edit**, **Post now**, **Copy** (to reuse an old post) or **Delete**.
- Each post shows its status on each site. "sent ↗" links to the published post.
  If something fails, the error is shown with a **Retry** button.

## Keeping the PC ready

- **The PC needs to be on, awake and logged in** at posting time for Bluesky and Threads posts.
  You can lock the screen; just don't sign out.
  - Settings → System → Power: set **Sleep** to **Never** (at least when plugged in).
  - Settings → Windows Update → Advanced options → **Active hours**: cover your posting times so
    updates don't restart the PC then.
- **Mastodon (Fosstodon, me.dm...) and Tumblr posts scheduled at least 6 minutes ahead are handed
  to the site itself**, so they go out on time even if your PC is off. On Tumblr they appear in
  your blog's queue as scheduled posts until then. If you edit, move or delete the post in this
  app, the app updates Tumblr's copy for you.
- **Missed posts:** if the PC was off, missed posts go out as soon as it's back on (marked "sent late").
  You can switch this to "skip" in Settings.
- **Temporary problems** (site down, no internet) are retried automatically after 1, 5 and 15 minutes.
  The app guards against duplicates when it retries.

## Files

| File | What it is |
|---|---|
| `setup.bat` | Installs or updates the app and starts it |
| `uninstall.bat` | Stops the app and removes it from startup (your posts are kept) |
| `start-with-console.bat` | Runs the app in a window so you can see what it's doing (troubleshooting) |
| `data\` | Your posts, images, settings and `app.log` (created on first run) |

Passwords and tokens are kept in Windows Credential Manager, not in the data folder.

**Back up** with Settings → Download backup (see below), or copy the `data` folder while the app is stopped.

**Updating:** run `uninstall.bat`, replace the app files with the new ones (keep your `data` folder),
then run `setup.bat` again.

## Backup, and moving to another PC

**Settings → Backup and restore.**

- **Download backup** saves your posts, images and settings in one `.zip` file.
  To include your Bluesky app password, Mastodon tokens, Tumblr keys and Threads and ImgBB keys, enter a passphrase. They're encrypted
  with it, so the file is safe to keep on a USB stick or in OneDrive. Without a passphrase, the
  backup has no passwords in it.
- **Restore backup** replaces everything on this PC with the backup's contents. A copy of what was
  there is saved first in `data\backups\` (the last 5 are kept), so a restore can be undone by
  restoring that copy.

**Moving to a new PC**

1. On the old PC: **Download backup** with a passphrase, then stop the app there
   (`schtasks /end /tn "Post Scheduler"` and `schtasks /delete /tn "Post Scheduler" /f`).
2. On the new PC: install Python, unzip the app, run `setup.bat`.
3. Settings → **Restore backup**, choose the file and enter the passphrase.

Posts whose time already passed when you restore are marked **Skipped** rather than sent, in case the
old PC already sent them. Use **Send now** on any that didn't go out.

## Troubleshooting

- **The page won't open:** run `start-with-console.bat` and read the messages, or open `data\app.log`.
- **"Port 8080 is in use":** another program is using that port. Change the port in Settings,
  then restart the PC.
- **Bluesky "login was rejected":** create a new app password and enter it in Settings.
- **Fosstodon or me.dm "login was rejected":** check that account's access token and the four scopes
  listed above.
- **Tumblr "login was rejected":** click **Connect again** under Tumblr in Settings. If that fails,
  check the consumer key and secret key at <https://www.tumblr.com/oauth/apps>.
- **Tumblr says the callback URL is wrong, or Connect Tumblr ends on an error page:** make sure
  the app's **Default callback URL** at <https://www.tumblr.com/oauth/apps> is exactly the address
  shown under Tumblr in Settings, and that you opened Settings at `http://localhost:8080`.
- **Removing a Mastodon account:** tick **Remove this account when I save** under it. If it still has
  scheduled posts, untick it in those posts first.

## For later: adding X or Threads

Each site is one file in `app/platforms/`. A new site is a new class with `publish()`
(and optionally `schedule_remote()`), listed in `all_platforms()` in `app/platforms/__init__.py`.
Mastodon accounts are numbered: the first uses the `mastodon_...` settings, extra ones use
`mastodon2_...`, `mastodon3_...` and so on.
The pages and scheduler pick it up automatically.

## Credits

The calendar uses [FullCalendar](https://fullcalendar.io) 6.1 (MIT license), included in
`app/static/fullcalendar/` so the app works without an internet connection.

## Running the tests

```
.venv\Scripts\python.exe -m pip install pytest
.venv\Scripts\python.exe -m pytest tests
```
