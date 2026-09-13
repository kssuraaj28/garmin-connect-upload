# garmin-connect-upload

A command-line tool for uploading structured-workout JSON files to
[Garmin Connect](https://connect.garmin.com) and sending them to your Garmin
device. Mirrors the behaviour of the
[share-your-garmin-workout](https://github.com/fulippo/share-your-garmin-workout)
Chrome extension's import feature, but from the terminal.

It drives a real Chrome window via [zendriver](https://zendriver.dev/) so it
inherits your normal Garmin login (SSO, CAPTCHA, MFA — all of it) without
reimplementing any of Garmin's auth flow. The upload `fetch` runs from
*inside* the authenticated page, so cookies and the CSRF token are picked up
automatically.

## Setup

Requires Python 3.10+ and a working Chrome/Chromium install.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Usage

```sh
.venv/bin/python upload_workouts.py path/to/workout.json
```

The script uploads exactly one workout file per run.

To upload a workout whose JSON is on the clipboard (macOS, uses `pbpaste`):

```sh
./upload_from_clipboard.sh
```

On the **first** run, a Chrome window opens to `connect.garmin.com` and waits
for you to log in. Once the session cookies are set, the script POSTs the
workout to `/gc-api/workout-service/workout` and prints the resulting workout
ID.

It then sends the workout to your device and prints `Syncing to <device>`.
The workout reaches the device on its next sync. If your account has more
than one device, the script lists them and exits with an error without
sending.

On subsequent runs, the login step is skipped — see the next section.

## Persistent browser profile

The Chrome profile is stored at `./.profile/` next to the script. This is
where Garmin cookies live between runs, so you only need to log in once per
session (or whenever Garmin's session expires, usually after a few days).

If you ever want a clean state, just delete the `.profile/` directory.

## How it works (briefly)

1. Launch Chrome via zendriver with `user_data_dir=./.profile`.
2. Navigate to `https://connect.garmin.com/modern/workouts` and wait for the
   auth cookies (`SESSIONID` / `GARMIN-SSO-GUID`) to appear.
3. Navigate back to the workouts page (login may have redirected through SSO)
   and wait for the `<meta name="csrf-token">` tag to be present.
4. `page.evaluate()` a `fetch()` POST to `/gc-api/workout-service/workout`
   with the `connect-csrf-token` header read from the meta tag. The workout
   JSON is sent exactly as exported — Garmin accepts it without stripping
   server-generated fields or nulling `stepId`s.
5. Log the resulting workout ID (or the full error response and stop).
6. Open the new workout's page and click **Send to Device**. In the dialog,
   check that exactly one device is listed, untick **Launch Garmin Express**,
   click **Send to Device** and wait for the dialog to close. Buttons are
   found by their visible text, not Garmin's generated CSS class names.
7. Close the tab and stop the browser.

## AI-generated code notice

This project — including the script, this README, and the approach used —
was written by Claude (Anthropic's Claude Code CLI) in collaboration with a
human operator. The workout-upload logic is based on the
`GarminImport` class from the open-source
[share-your-garmin-workout](https://github.com/fulippo/share-your-garmin-workout)
Chrome extension by @fulippo. Review the code before running it against
your own Garmin account.
