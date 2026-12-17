# Accessibility

The web UI is built so the whole job can be done with a keyboard and a screen reader. It
targets **WCAG 2.2 AA**.

## How it's built

- **Server-rendered HTML** (FastAPI + Jinja2). Every page works without JavaScript; htmx
  only refreshes "now playing".
- **Native elements only.** Real `<button>`, `<a>`, `<label>`, `<table>` with header cells
  and captions, `<dl>`, and `<form>`. No clickable `<div>`s, no custom widgets.
- **Every page has:**
  - `lang`, a page title, and one `<h1>` with `<h2>` sections;
  - landmarks (header, nav, main, footer) and a "Skip to main content" link;
  - the current page marked with `aria-current`.
- **Results are read out.** After any action (sign in, start/stop/skip, upload, delete),
  the page reloads with the result message focused, so it's announced right away instead
  of focus silently starting over at the top. Error messages start with "Problem:".
- **Now playing** is a polite live region (`aria-live="polite"`, `aria-atomic`) that
  checks every 10 seconds.
  - It's only updated when the track **changes**: the server answers `204` otherwise.
    That way screen readers announce a new track once, and the region isn't re-read on
    every refresh.
  - The live region element is never replaced, only its contents, because screen readers
    often ignore live regions that are swapped out.
- **Buttons and links that repeat per row** carry hidden context, for example
  "Delete *Song A*" or "Stop *Station 1*", so a links or buttons list is meaningful.
- **Forms:** every field has a visible label. Hints and errors are tied to their fields
  with `aria-describedby`, and bad fields are marked `aria-invalid`. Autocomplete is set
  for username and password.
- **Visual:**
  - visible focus everywhere;
  - high contrast in both light and dark mode (follows the system setting);
  - colour never carries meaning on its own;
  - controls at least 44 px tall;
  - animation off with reduced motion.
- **Form problems are summarised first.** When a form can't be saved, the page comes back
  with what was typed kept, and a "There is a problem" box at the top that gets focus. Each
  problem in it is a link that moves focus to its field, and the field itself carries the
  same message (`aria-describedby`) and is marked `aria-invalid`. Optional fields say
  "(optional)" in their label; passwords are never sent back into the form.
- **Deleting asks first,** on its own page.

## Automated checks

- **On every CI run** (`backend/tests/web/`), every page is rendered for both an admin and
  a regular user and checked for: `lang`, `title`, one `h1`, labelled controls, named
  buttons and links, link names that don't collide, table headers, and unique ids.
- **In a real browser,** checked during development with axe-core 4.10 in Chromium, light
  and dark mode: **0 violations on every page**, both locally and against a real install
  through nginx. Keyboard checks also passed:
  - the skip link comes first and lands on the main content;
  - signing in works with the keyboard only;
  - focus moves to the result message after each action;
  - now playing updated in place after a skip (no reload), with `204` on unchanged polls.

Automated tools find only part of the problems. **Real screen reader use is the test
that counts.**

## Checklist for screen reader testers

Please try these and note anything confusing, slow or silent. Say which screen reader and
browser you used: NVDA, JAWS, VoiceOver or Orca, with Firefox, Chrome, Safari or Edge.

1. **Sign in.** Open the site. You should land on "Sign in". Fill in the station network,
   email and password, then press Enter. Try a wrong password once: is the problem
   announced, and is it clear which fields are wrong?
2. **Find your way around.** Use the skip link, landmarks and headings (H key or rotor) to
   reach the stations list. Is the table easy to read with table navigation?
3. **Open a station.** Is "Now playing" announced sensibly, and is it clear who and what
   is playing and how long is left?
4. **Wait for a track change** (or have someone skip). Is the new track announced once,
   without interrupting you too much? Is it ever announced when nothing changed?
5. **Stream controls** (admins): start, skip, stop. After each one, is the result read out
   straight away?
6. **Live DJ details** (admins): can you read and copy the server, port, user name and
   password?
7. **Library:** search for a track, then clear the search. Upload a track with the file
   picker. Is the result announced? Delete a track: is the confirmation page clear, and
   can you cancel?
8. **Add a station** (admins): from Stations, choose "Add a station". Submit the form empty
   once: is the problem box read out, and do its links take you to the right fields? Then
   fill it in properly. Open the station and choose "Edit station settings": is it clear
   which settings restart the stream?
9. **People** (admins): open People from the header. Add a person, edit them (make them an
   admin, set a new password), then delete them. Is the table clear about who is an admin and
   who can sign in? Are the "(you)" row and its "Your account" link clear?
10. **Your account:** change your name, then your password. Try a wrong current password
    once: is the problem announced on the right field?
11. **Sign out** from the header.

Anything that took more than one try is worth reporting.
