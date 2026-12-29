# PS5 Save Region Converter

Changed the region of your game and your saves did not come along? This tool changes the title ID of decrypted PS5 saves so you can import them into the other region's version.

It has a simple window for GTA VI, in both directions:

- `PPSA01547` → `PPSA38500`
- `PPSA38500` → `PPSA01547`

![Screenshot](screenshot.png)

## Requirements

- A jailbroken PS5 running [Garlic SaveMgr](https://github.com/earthonion/garlic-savemgr)
- Python 3.8 or newer on your computer. Nothing else to install on Windows. On some Linux distributions, Tkinter is a separate package (`python3-tk`).

## How to use

1. In Garlic SaveMgr, export all saves of the game as a **decrypted** ZIP.
2. Run the converter:

   ```
   python save_region_converter.py
   ```

3. Click **Browse** and choose the ZIP. The direction is selected automatically.
4. Click **Convert** and choose where to save the new ZIP.
5. **Back up the saves you already have in the target version.** Importing replaces saves that use the same slot.
6. Close the game. In Garlic SaveMgr, open the **Import** tab and choose the new ZIP. Do not extract it, and do not use the Encrypt tab.
7. Start the game and load a save. Keep the original saves until you know everything works.

## Command line

```
python save_region_converter.py saves_dec.zip --to PPSA38500
python save_region_converter.py saves_dec.zip --to PPSA01547 -o converted.zip
```

The command line accepts any `PPSA` title ID, but other games are untested.

## What it changes

Only the title ID in each save's `param.sfo` and `chives.json`, and the folder name. Game progress is copied byte for byte, and your original ZIP is never modified.

## Troubleshooting

| Message | What to do |
| --- | --- |
| `No decrypted saves found in this ZIP` | The ZIP is encrypted. Export it again as decrypted. |
| `CoW encryption requires the original PS5IMAGE` (in Garlic) | You used the Encrypt tab. Use **Import** instead. |
| The game says the save is corrupted | Create a save in the target version first, close the game and import again. If it still fails, restore your backup. |

## Tested

`PPSA01547` → `PPSA38500` was confirmed on one console with GTA VI (15 saves). The opposite direction has only been checked on the computer: converting there and back gives the original files. Reports are welcome.

## Privacy

Save files contain account information. Do not attach your saves to public issues.

## Disclaimer

Unofficial project, not affiliated with Sony, Rockstar Games or Garlic SaveMgr. Use it with your own saves and at your own risk.
