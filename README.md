# Primer

**Turn any YouTube video, and the GitHub repository that comes with it, into a step-by-step course with an AI teacher.**

Paste a link. Primer reads the video's captions, designs a short course, and teaches each lesson from zero, in plain
English, with timestamps, animated diagrams, quizzes and a question box. It is free to run: you use your own free
Gemini API key, and everything is saved on your computer.

![A lesson built from a podcast](docs/screenshot-podcast.png)

## What it does

Primer adapts to the kind of video you give it:

| Video type | What you get |
| --- | --- |
| **Tutorials and lectures** | Lessons that explain every idea from zero, with analogies, small examples, a diagram and a quiz. If a GitHub repository is attached, the lesson walks through the code the speaker mentions (file and function names are matched), and a Project map shows every file. You can also learn from a repository alone. |
| **Exam preparation** (aptitude, reasoning, quantitative) | Core concepts, shortcuts and tricks, worked examples, common traps, and practice questions with answers. |
| **Podcasts, talks and productivity videos** | The main ideas with timestamps, how to apply them in your own life, a 7-day plan, and a critical look at which claims are solid. |

Every lesson card can be explained at beginner, intermediate or advanced level, and you can ask the teacher follow-up
questions about the lesson you are reading.

![An animated diagram inside a lesson](docs/screenshot-diagram.png)

## Install (Windows)

1. Click **Code > Download ZIP** at the top of this page.
2. Right-click the downloaded file, choose **Extract All**, and extract it to a permanent place such as `Documents`.
   Do not run it from inside the ZIP.
3. Open the extracted folder and double-click **Install Primer.bat**.
   - If Windows shows "Windows protected your PC", click **More info**, then **Run anyway**. Windows does this for
     every unsigned program downloaded from the internet. The whole source code is in this repository.
   - If Python is missing, the setup opens the download page. Install **Python 3.12**, tick **Add python.exe to PATH**,
     and run the setup again.
4. When setup finishes, Primer opens and a **Primer** icon appears on your Desktop and in the Start Menu.
   Right-click the Start Menu entry and choose **Pin to taskbar** if you like.

If you move the folder later, run **Install Primer.bat** again so the icon points to the new place.

## First start: your free API key

Primer asks for a Gemini API key once.

1. Open [aistudio.google.com/apikey](https://aistudio.google.com/apikey) and sign in with a Google account.
2. Click **Create API key** and copy it.
3. Paste it into Primer and click **Save key**. Primer checks it with Google before saving.

The key is stored in `%APPDATA%\Primer\.env`, outside the project folder, so it cannot be uploaded to GitHub by
accident and it survives updates. Use the **API key** button at the top to change it.

Google changes which models free keys may use. Primer finds a working model for your key automatically.

## Using Primer

1. Paste a YouTube link. If the video comes with code, also paste the GitHub link (or a folder on your PC).
2. Click **Build my course**. A long video takes a few minutes the first time and opens instantly afterwards.
3. Work through the lesson cards, answer the questions, and ask the teacher when something is unclear.

Your courses and progress are saved in `%APPDATA%\Primer\data`.

## Updating

Download the new ZIP, extract it over the old folder, choose **Replace files**, and run **Install Primer.bat** again.
Your key and courses are not touched.

## Privacy

- Your API key and courses stay on your computer.
- To write lessons, Primer sends the video's captions (and the repository files you attach) to Google's Gemini API,
  using your own key. Nothing is sent anywhere else.
- Primer is a personal learning tool. Use it in line with the terms of YouTube and of the Gemini API.

## Limitations and troubleshooting

- The video needs captions (manual or automatic). Videos without any captions cannot be turned into a course.
- YouTube sometimes limits requests from one network, especially after many requests or on a VPN. Primer tries two
  different methods automatically. To see what happens for one video, open a terminal in the Primer folder and run:
  `.venv\Scripts\python.exe -m primer check-video <youtube-link>`
  If both methods say "blocked", wait about an hour or switch networks. Courses you already built keep working.
- The free Gemini quota is limited per day. If you reach it, Primer tells you and you can continue later.

## For developers

- Run the window from source: `python -m primer gui`. Command line: `python -m primer learn <url> [--repo <url>]`,
  `python -m primer doctor --fix`, `python -m primer check-video <url>`.
- Tests: `pip install -r requirements-dev.txt`, then `python -m pytest`.
  UI test: `cd tests/ui && npm install && node ui.test.mjs`.
- Architecture and roadmap: see [PROJECT_BRIEF.md](PROJECT_BRIEF.md).

## License

[MIT](LICENSE)
