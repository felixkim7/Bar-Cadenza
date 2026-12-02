# Bar Cadenza

A narrative bartending game for Windows, in Korean and English. Talk to your guests by typing freely while you measure, shake, stir and serve their drinks.

- [Play the game](#play-the-game)
- [Share it with other people](#share-it-with-other-people)
- [Good to know](#good-to-know)

## Play the game

You need Windows 10 or 11 (64-bit). Python is not needed.

1. Download `BarCadenza-windows.zip` from the link you were given and choose **Extract All**. Keep the extracted folder together.
2. Open `BarCadenza.exe`. The game is not signed, so if Windows shows "Windows protected your PC", choose **More info → Run anyway**.
3. Wait about 15 seconds for it to load, longer the first time.
4. If you have a playtest code, copy it (Ctrl+C), press **Paste code** in the main menu and wait for "Code accepted". You do this once per Windows account.
5. Choose **New game**, then Korean or English, then **Open the bar**. Next time, choose **Continue**.

Without a code or internet, skip step 4: the guests speak from their scripts and the rest of the game is the same.

With a code, the guests answer live. What you type to a guest, and that guest's notes in your save, are sent to the game's AI service and to OpenAI to write the reply, so don't type personal information. If a reply fails, choose **Retry**, **Let the script answer** or **Play offline**.

Controls, saves and known limitations, in English and Korean (한국어 안내): [tools/PLAYER_GUIDE.txt](tools/PLAYER_GUIDE.txt), also in the zip as `README.txt`.

## Share it with other people

For the person who runs the game's backend on Render ([docs/RENDER_SETUP.md](docs/RENDER_SETUP.md)). Players need none of this.

### 1. Make a code

In PowerShell, in the repository folder:

```powershell
cd backend
uv run python -m app.access alice --days 14
```

`alice` is a label for the player or group: letters, digits, `_` or `-`. Making a code costs nothing. The command prints two things:

- **the code**, like `ABCD-EFGH-IJKL-MNOP`, for the player. Copy it now; it is not stored anywhere.
- **the entry**, like `alice:2026-12-16:9f2c…`, for Render.

### 2. Add the entry to Render

1. Open the [Render Dashboard](https://dashboard.render.com) → **bar-cadenza-ai** → **Environment**.
2. Edit `PLAYTEST_CODES`, or add it if it is not there. Paste the entry, not the code. Separate entries with commas: `alice:2026-12-16:9f2c…,bob:2026-12-16:77ab…`
3. Save and let the service redeploy. This resets the day's spending count, so add all your codes at once.
4. Open <https://bar-cadenza-ai.onrender.com/readyz> and check for `"ready": true, "mode": "live"`.

### 3. Send the game

Upload `BarCadenza-windows.zip` (about 230 MB) to Google Drive, OneDrive or similar and share the link. Send the code separately, in a private message.

To revoke a code, delete its entry in Render and redeploy.

## Good to know

- **One code can serve a whole class.** It works on any number of PCs, but they share its $1 a day (roughly 500 replies). All codes and the developer's own play share $5 a day.
- **Only two replies run at once.** If several people talk at the same moment, some will need to press **Retry**.
- **Saves survive updates.** They are in `%LOCALAPPDATA%\BarCadenza`, outside the game folder. An older version of the game cannot open a newer version's saves.

Running from source, building the package and the repository map: [docs/DEVELOPER_README.md](docs/DEVELOPER_README.md).
