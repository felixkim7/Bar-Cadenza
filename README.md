# Bar Cadenza

A narrative bartending game for Windows, in Korean and English. Talk to your guests by typing freely while you measure, shake, stir and serve their drinks.

- [Play the game](#play-the-game)
- [Good to know](#good-to-know)

## Play the game

You need Windows 10 or 11 (64-bit). Python is not needed.

Game link: https://drive.google.com/file/d/1zlgLzu8qOkbVJlQ1L_to-EI90GlSjsw5/view?usp=drive_link

1. Download `BarCadenza-windows.zip` from the link you were given and choose **Extract All**. Keep the extracted folder together.
2. Open `BarCadenza.exe`. The game is not signed, so if Windows shows "Windows protected your PC", choose **More info → Run anyway**.
3. Wait about 15 seconds for it to load, longer the first time.
4. If you have a playtest code, copy it (Ctrl+C), press **Paste code** in the main menu and wait for "Code accepted". You do this once per Windows account.
5. Choose **New game**, then Korean or English, then **Open the bar**. Next time, choose **Continue**.

Without a code or internet, skip step 4: the guests speak from their scripts and the rest of the game is the same.

With a code, the guests answer live. What you type to a guest, and that guest's notes in your save, are sent to the game's AI service and to OpenAI to write the reply, so don't type personal information. If a reply fails, choose **Retry**, **Let the script answer** or **Play offline**.

Controls, saves and known limitations, in English and Korean (한국어 안내): [tools/PLAYER_GUIDE.txt](tools/PLAYER_GUIDE.txt), also in the zip as `README.txt`.

## Good to know

- **Only two replies run at once.** If several people talk at the same moment, some will need to press **Retry**.
- **Saves survive updates.** They are in `%LOCALAPPDATA%\BarCadenza`, outside the game folder. An older version of the game cannot open a newer version's saves.

Running from source, building the package and the repository map: [docs/DEVELOPER_README.md](docs/DEVELOPER_README.md).
