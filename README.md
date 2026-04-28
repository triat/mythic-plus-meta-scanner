# Mythic+ Meta Scanner

A simple Python script that scans [Raider.IO](https://raider.io) for the top Mythic+ runs in World of Warcraft and tells you which specs, classes, and group compositions are the most popular right now.

Useful if you want to know:
- Which healer/tank/DPS specs are currently dominating high keys?
- What are the most popular 5-player compositions this season?
- How does the meta look in your specific region (EU, US, etc.)?

---

## What you need before starting

1. **A computer** running Windows, macOS, or Linux.
2. **Python 3.8 or newer** installed. You can download it from [python.org](https://www.python.org/downloads/).
   - On Windows: during install, check the box **"Add Python to PATH"**.
   - To verify it worked, open a terminal (Command Prompt, PowerShell, or Terminal) and type:
     ```
     python --version
     ```
     You should see something like `Python 3.11.4`.
3. **An internet connection** (the script talks to the Raider.IO API).

That's it. No account needed, no database, no extra tools.

---

## Step 1 — Download the project

Option A — **Download the ZIP** (easiest):
1. Go to the repository page on GitHub.
2. Click the green **Code** button → **Download ZIP**.
3. Unzip it somewhere you can find, like your Desktop.

Option B — **Use git** (if you already have it):
```
git clone https://github.com/triat/mythic-plus-meta-scanner.git
cd mythic-plus-meta-scanner
```

---

## Step 2 — Install the one dependency

Open a terminal, navigate into the project folder, and run:

```
pip install requests
```

That's the only Python library the script needs.

> **Tip (optional, cleaner setup):** If you know about virtual environments, you can create one with `python -m venv .venv` and activate it before running `pip install`. If that sentence made no sense, ignore it — the plain `pip install requests` above works fine.

---

## Step 3 — Run the script

From the project folder, in your terminal:

```
python main.py
```

That's it. The script will:
1. Auto-detect the current Mythic+ season.
2. Download the latest top runs from Raider.IO.
3. Print popularity tables for healers, tanks, and DPS.
4. Print the top 20 most-played 5-player compositions.

The first run takes about 30 seconds to a minute, depending on your connection.

---

## Understanding the output

You will see three main sections:

```
HEALER popularity — season=season-tww-3, basis=runs, MIN_KEY=20, REGION=all
Preservation Evoker : 34.2 %
Mistweaver Monk     : 21.7 %
...
```
Each row = how often that spec shows up in the timed high-key runs the script scanned. Higher % = more popular.

Then a **Top 20 compositions** table showing the most common 5-player groups (tank | healer | dps | dps | dps).

---

## Customizing the scan

You can pass options on the command line. A few examples:

**Only look at EU runs:**
```
python main.py --region eu
```

**Only runs at key level 25 or higher:**
```
python main.py --min-key 25
```

**Scan fewer pages (faster, smaller sample):**
```
python main.py --pages 20
```

**Only runs from the last 7 days (e.g. after a balance patch):**
```
python main.py --max-age-days 7
```

**Combine options:**
```
python main.py --region us --min-key 22 --pages 50
```

Full list of options:

| Option | What it does | Default |
|---|---|---|
| `--season` | Force a specific season slug (e.g. `season-tww-3`) | auto-detect latest |
| `--min-key` | Minimum keystone level to include | `20` |
| `--pages` | How many pages of runs to fetch | `100` (unauthed) / `1000` (with API key) |
| `--region` | Filter by region: `eu`, `us`, `tw`, `kr`, `cn` | all regions |
| `--max-age-days` | Only runs completed within the last N days | no age filter |
| `--workers` | Number of parallel downloads | `8` |
| `--access-key` | Your Raider.IO API key (optional) | none |
| `--expansion-id` | Force a specific expansion ID | auto-detect |

See all options any time with:
```
python main.py --help
```

---

## Optional: using a Raider.IO API key

The script works fine without a key, but a key unlocks **10x more runs** per scan (1000 pages instead of 100) and a higher rate limit.

**How to get one:**
1. Go to [raider.io/settings/apikey](https://raider.io/settings/apikey) and log in.
2. Generate an API key and copy it.

**How to use it:**

Either pass it on the command line:
```
python main.py --access-key YOUR_KEY_HERE
```

Or create a `.env` file in the project folder (easier, so you don't paste the key every time):

1. Copy `.env.example` and rename the copy to `.env`.
2. Open `.env` in any text editor.
3. Fill in your key:
   ```
   RAIDERIO_ACCESS_KEY=your_key_here
   ```
4. Save. Now `python main.py` will pick it up automatically.

> The `.env` file is already listed in `.gitignore`, so your key will **not** be committed if you push this project somewhere. Still, never share your `.env` file.

The `.env` file can also set defaults for any other option (season, region, min key, etc.) — see the comments inside `.env.example`.

---

## Troubleshooting

**"python: command not found" / "pip: command not found"**
Python isn't installed or isn't on your PATH. Reinstall from [python.org](https://www.python.org/downloads/) and make sure to check **"Add Python to PATH"** during install. On macOS/Linux, try `python3` and `pip3` instead of `python` and `pip`.

**`ModuleNotFoundError: No module named 'requests'`**
You skipped Step 2. Run `pip install requests` (or `pip3 install requests`).

**`[WARN] --pages X > API ceiling Y; capping.`**
Not a real problem. You asked for more pages than the API allows, so the script capped it. Ignore, or add an API key to raise the ceiling.

**It's really slow / times out**
Try fewer pages: `python main.py --pages 20`. Or fewer workers: `--workers 4`.

**The numbers look weird / empty results**
Try lowering `--min-key` (e.g. `--min-key 15`) — very early in a season, there may not be many high keys yet.

---

## License & credits

This tool uses the public Raider.IO API. It is not affiliated with Raider.IO or Blizzard Entertainment. World of Warcraft is a trademark of Blizzard Entertainment.
