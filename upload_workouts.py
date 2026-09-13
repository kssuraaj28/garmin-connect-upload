"""
Upload a Garmin Connect structured-workout JSON file using zendriver, then
send it to your device.

Usage:
    python upload_workouts.py path/to/workout.json

Opens a real Chrome window via zendriver, waits for you to finish logging in
to Garmin Connect, then POSTs the workout to the workout-service endpoint
from *inside* the authenticated page context. The request mirrors what the
"share-your-garmin-workout" Chrome extension does:

    POST /gc-api/workout-service/workout
    connect-csrf-token: <from meta[name="csrf-token"]>

Because the request runs in the page itself, it inherits cookies and session
state automatically.

After the upload, it opens the new workout's page and clicks through the
"Send to Device" dialog. If the dialog lists anything other than exactly one
device, it prints what it found and bails out without sending.
"""

import asyncio
import json
import sys
from pathlib import Path

import zendriver as zd

CONNECT_URL = "https://connect.garmin.com"
WORKOUTS_PAGE = f"{CONNECT_URL}/modern/workouts"
WORKOUT_ENDPOINT = "/gc-api/workout-service/workout"

# Persistent Chrome profile sits next to this script so Garmin cookies
# survive between runs. First run creates it empty; after you log in once,
# subsequent runs reuse the session.
PROFILE_DIR = Path(__file__).resolve().parent / ".profile"

# Garmin sets one of these on connect.garmin.com once SSO completes.
AUTH_COOKIES = {"SESSIONID", "GARMIN-SSO-GUID"}

# JS runs inside the authenticated page. Reads the CSRF token from the meta
# tag (same way the extension does) and POSTs the payload. Returns
# {ok, status, body} so Python can log success/failure.
POST_WORKOUT_JS = """
(async () => {
    const payload = %s;
    const meta = document.querySelector('meta[name="csrf-token"]');
    const csrf = meta ? meta.getAttribute('content') : null;
    if (!csrf) {
        return { ok: false, status: 0, body: 'missing csrf-token meta tag' };
    }
    const res = await fetch(%r, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json; charset=UTF-8',
            'Accept': 'application/json, text/javascript, */*; q=0.01',
            'cache-control': 'no-cache',
            'connect-csrf-token': csrf,
            'x-requested-with': 'XMLHttpRequest',
        },
        credentials: 'include',
        body: JSON.stringify(payload),
    });
    let body = null;
    try { body = await res.json(); } catch (e) { body = await res.text(); }
    return { ok: res.ok, status: res.status, body };
})()
"""

# Buttons are matched by visible text rather than Garmin's generated class
# names. Garmin keeps every dialog in the DOM and hides the closed ones, so
# only an unhidden, fully faded-in dialog counts as open. Elements Python
# needs to click get a data-zd attribute so zendriver can select them.
SEND_DIALOG_HELPERS_JS = """
    const LABEL = 'Send to Device';
    const buttonsLabelled = (root) => Array.from(root.querySelectorAll('button'))
        .filter(b => b.innerText.trim() === LABEL);
    const findSendDialog = () => Array.from(document.querySelectorAll('[role="dialog"]:not([hidden])'))
        .find(d => getComputedStyle(d).opacity === '1' && buttonsLabelled(d).length);
"""


def send_dialog_js(body: str) -> str:
    return "(() => {" + SEND_DIALOG_HELPERS_JS + body + "})()"


TAG_SEND_BUTTON_JS = send_dialog_js("""
    const btn = buttonsLabelled(document).find(b => !b.closest('[role="dialog"]'));
    if (!btn) return false;
    btn.setAttribute('data-zd', 'open-send-dialog');
    return true;
""")

TAG_SEND_DIALOG_JS = send_dialog_js("""
    const dialog = findSendDialog();
    if (!dialog) return null;
    buttonsLabelled(dialog)[0].setAttribute('data-zd', 'confirm-send');
    const launchGE = dialog.querySelector('#launchGE');
    if (launchGE) launchGE.setAttribute('data-zd', 'launch-garmin-express');
    return {
        devices: Array.from(dialog.querySelectorAll('[class*="deviceName"]'))
            .map(el => el.innerText.trim()),
        launchGarminExpress: !!(launchGE && launchGE.checked),
    };
""")

LAUNCH_GARMIN_EXPRESS_CHECKED_JS = (
    "document.querySelector('[data-zd=\"launch-garmin-express\"]').checked"
)

SEND_DIALOG_CLOSED_JS = send_dialog_js("return !findSendDialog();")

SEND_DIALOG_TEXT_JS = send_dialog_js(
    "const d = findSendDialog(); return d ? d.innerText : null;"
)


async def is_authenticated(browser) -> bool:
    cookies = await browser.cookies.get_all()
    names = {c.name for c in cookies if "garmin.com" in (c.domain or "")}
    return bool(AUTH_COOKIES & names)


async def wait_for_js(page, expression: str, what: str, timeout: float = 10.0):
    """Poll a JS expression until it returns something truthy, and return it."""
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        result = await page.evaluate(expression)
        if result:
            return result
        await asyncio.sleep(0.2)
    raise RuntimeError(f"timed out waiting for {what}")


async def wait_for_csrf_token(page) -> None:
    await wait_for_js(
        page,
        "!!document.querySelector('meta[name=\"csrf-token\"]')",
        "csrf-token meta tag",
    )


async def wait_for_login(browser, grace_period: float = 5.0) -> None:
    """Block until Garmin auth cookies are present.

    On a warm profile, Chrome re-establishes the session cookies during the
    initial page load, so we poll silently for a few seconds before deciding
    the user actually needs to log in."""
    deadline = asyncio.get_event_loop().time() + grace_period
    while asyncio.get_event_loop().time() < deadline:
        if await is_authenticated(browser):
            return
        await asyncio.sleep(0.5)

    print(">> Log in to Garmin Connect in the opened browser window.")
    print(">> Waiting for authenticated session...")
    while not await is_authenticated(browser):
        await asyncio.sleep(1)


async def click(page, data_zd: str) -> None:
    element = await page.select(f'[data-zd="{data_zd}"]')
    await element.click()


async def send_to_device(page, workout_id) -> bool:
    """Click through the workout page's Send to Device dialog."""
    print("navigating to workout page")
    await page.get(f"{CONNECT_URL}/modern/workout/{workout_id}")
    await wait_for_js(page, TAG_SEND_BUTTON_JS, "Send to Device button", timeout=30)
    await click(page, "open-send-dialog")

    dialog = await wait_for_js(page, TAG_SEND_DIALOG_JS, "Send to Device dialog")
    devices = dialog["devices"]
    if len(devices) != 1:
        print(f"[FAIL] expected exactly one device, found {len(devices)}:")
        for name in devices:
            print(f"  {name}")
        return False

    if dialog["launchGarminExpress"]:
        await click(page, "launch-garmin-express")
        if await page.evaluate(LAUNCH_GARMIN_EXPRESS_CHECKED_JS):
            print("[FAIL] could not untick Launch Garmin Express")
            return False

    print(f"Syncing to {devices[0]}")
    await click(page, "confirm-send")
    try:
        await wait_for_js(
            page, SEND_DIALOG_CLOSED_JS, "Send to Device dialog to close", timeout=30
        )
    except RuntimeError:
        print("[FAIL] Send to Device dialog did not close")
        print(f"  dialog: {await page.evaluate(SEND_DIALOG_TEXT_JS)!r}")
        return False
    return True


async def main(workout_file: Path) -> int:
    payload = json.loads(workout_file.read_text())

    PROFILE_DIR.mkdir(exist_ok=True)
    browser = await zd.start(headless=False, user_data_dir=str(PROFILE_DIR))
    page = None
    try:
        print("navigating to workouts page")
        page = await browser.get(WORKOUTS_PAGE)

        print("waiting for login")
        await wait_for_login(browser)

        # After login we may have been redirected through SSO; land back on
        # /modern/workouts so the csrf-token meta tag is guaranteed present.
        print("navigating back to workouts page")
        await page.get(WORKOUTS_PAGE)
        await wait_for_csrf_token(page)

        print("POSTing workout")
        js = POST_WORKOUT_JS % (json.dumps(payload), WORKOUT_ENDPOINT)
        result = await page.evaluate(js, await_promise=True, return_by_value=True)

        if not (isinstance(result, dict) and result.get("ok")):
            print(f"[FAIL] {workout_file.name}")
            print(f"  result: {result}")
            return 1

        body = result.get("body") or {}
        wid = body.get("workoutId") if isinstance(body, dict) else None
        print(f"[ OK ] status={result.get('status')} workoutId={wid}")
        if wid is None:
            print("[FAIL] no workoutId in response, can't send to device")
            return 1

        return 0 if await send_to_device(page, wid) else 1
    finally:
        print("stopping browser")
        if page is not None:
            await page.close()
        await browser.stop()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    path = Path(sys.argv[1])
    if not path.is_file():
        print(f"not a file: {path}", file=sys.stderr)
        sys.exit(2)
    sys.exit(asyncio.run(main(path)))
