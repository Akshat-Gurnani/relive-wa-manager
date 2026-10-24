# Relive WhatsApp Campaign Manager

A desktop app that sends personalised WhatsApp Web messages (with optional `.mp4`, `.jpg`, `.png`, `.pdf` attachments) to leads from an Excel sheet.

## For users (Windows)

1. Install **Google Chrome** (or Microsoft Edge). The app uses your own browser, so videos work out of the box.
2. Download `ReliveWAManager.exe` (see "Getting the .exe" below) and double-click it.
3. Prepare your lead sheet (`.xlsx`). Generate an example with `python generate_sample_excel.py`. Columns:

   | Column | Required | Notes |
   |---|---|---|
   | Phone | yes | Any format: `+91 98765 43210`, `09876543210`, `9876543210`. |
   | Name | no | Use `{Name}` in a message to insert it. Any column works the same way. |
   | Message | no | Falls back to the default message in the app. `{Hi\|Hello}` picks one at random. |
   | Status / Sent At | auto | Filled in by the app. |

4. Attach a file (video, image or PDF) in the dashboard if you want one sent to everyone; it is not part of the Excel sheet. The app opens a **dashboard in your browser** (http://127.0.0.1:8765, local to your PC only). Choose the sheet, check the settings, and press **Start**. Use **Download results** to get the sheet with Status filled in, and **Quit app** to close everything.
5. On the first run, scan the QR code in the Chrome window with your phone (WhatsApp > Linked devices). The login is remembered afterwards.
6. Use **Pause** / **Stop** at any time. Re-running skips rows already marked `Sent`.

Tips:
- Keep the Chrome window open and don't use it while a campaign runs.
- If Excel has the sheet open, results are saved to `<name>_results.xlsx` instead. Close Excel to avoid this.
- Keep delays at 20 s or more and use batch breaks. Sending bulk unsolicited messages can get a number banned; only message people who expect to hear from you.
- Logs are in `%USERPROFILE%\.relive_wa_manager\logs`.

## Getting the .exe (GitHub Actions)

1. Push this repo to GitHub.
2. Open the **Actions** tab > **Build Windows EXE** > **Run workflow** (it also runs on every push to `main`).
3. When it finishes, open the run and download the **ReliveWAManager-windows** artifact.
4. To publish a release, push a tag such as `v1.0.0`; the `.exe` is attached to the release automatically.

## For developers (macOS / Linux)

```bash
./build_mac.sh            # venv + install + tests
python -m src.main        # run the browser dashboard
python -m src.main --desktop   # old Tk window instead
pytest tests -q           # tests only (need pandas, openpyxl, pytest)
```

How it works:
- `src/engine/browser_worker.py` opens Chrome (fallback: Edge) with a persistent profile and loads `web.whatsapp.com` **once**. Chats are switched by clicking an injected `<a href=".../send?phone=...">`, never by reloading the page.
- `src/engine/humanizer.py` types character by character with 25-95 ms Gaussian latency, pauses on punctuation and uses `Shift+Enter` for newlines. No clipboard paste.
- `src/engine/selectors.py` holds every DOM selector with fallbacks. If WhatsApp changes its layout, fix it there.
