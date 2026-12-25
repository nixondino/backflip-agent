# Backflip

A Windows desktop agent. You will give it a voice or text command, and it will look at the screen and use the mouse and keyboard to do the job. The full design is in [PLAN.md](PLAN.md).

**Status: the first version is finished, and part 2 of the plan has started (phase 6 of 6: finding clients).** It follows typed and spoken commands using Gemini, with Groq as a backup. It can write in chats, attach files, and look things up.

## Set up

1. Install Python 3.12 from [python.org](https://www.python.org/downloads/).
2. Double-click `setup.bat`. It installs the libraries into this folder only.
3. Double-click `shortcut.bat`. It puts **Backflip** on your desktop.
4. Double-click **Backflip** on the desktop to open it. Keep this folder where it is, because the shortcut points here.

If Backflip says something is missing after an update, open it once with `start.bat`, which installs new libraries.

`build.bat` is optional. It makes a `Backflip.exe` in this folder. The program is not signed, so Windows Smart App Control may block it. Leave that protection on and use the shortcut instead.

API keys go in the `.env` file that `setup.bat` creates. Open it with Notepad and paste each key after its `=`. Never share or commit that file.

## Use it

Type a command, such as "Open Notepad and write a shopping list", and press Enter. Or click **Listen** once and just speak, in English or Tamil. It runs each command when you stop speaking, then listens for the next one. Click the button again, say "stop listening", or press `Ctrl+Alt+Q` to turn it off. It also turns itself off after 5 minutes without a command. To give only one command, hold `Ctrl+Alt+Space` while you say it. It shows what it understood and starts after 4 seconds, unless you press Cancel or Edit. If it isn't sure, it waits for you to press Run.

Backflip shrinks to the taskbar while it works and comes back with the result. `Ctrl+Alt+Q` stops it at any time.

### The window

- **Left:** your chats and projects. Right-click one to rename, move or delete it. A command goes into the chat that is open.
- **Middle:** the conversation, with the box to type in and the **Listen** button below it. The status at the top is Idle, Planning, Executing, Paused or Completed. Paused also means that it waits for your answer.
- **Right:** the current task and its steps, as they happen. **Pause** waits before the next step, and **Resume** goes on. **Stop** ends the task. The small bar at the top of the screen has the same buttons and shows the current step while the window is out of the way.

If the new window cannot open, Backflip uses its first, simpler window. To choose that one yourself, set `window: classic` in `config.yaml`.

### Bigger commands

For a command with several jobs, such as "Find today's weather in Chennai, save it in a text file on my desktop, and then open Notepad", a team works on it:

- The **planner** splits it into tasks, and the window shows the plan on the right.
- The **research** agent finds facts on the web, the **files** agent works with folders and files, the **browser** agent works inside websites, and the **computer** agent does everything on the screen. Later tasks can use the results of earlier ones.
- The **clients** agent finds businesses that could become your clients, and makes the Excel file and the report.
- The **verifier** checks at the end that nothing was forgotten. When a task fails or something is missing, the planner makes a new plan for the rest, at most twice. A task that is done is not done again.

Every task follows the same rules and asks the same questions. When you say no, it stops there. A clear single job, such as "open Notepad", skips the planner, so it stays fast. Planning and the last check use about 2 extra AI requests.

You can also refer to what was just said in the same chat, such as "now close it". Then your last few messages and answers from the past hour go to the AI, so that it knows what you mean.

The files agent can write new `.txt` and `.md` files. It never changes or replaces a file that is there.

### Talking with it

Click **Listen** and have a conversation. Backflip listens, does or answers what you said, says the answer aloud, and listens again. You can go on from the last answer, such as "What's the weather in Chennai?", then "And tomorrow?", then "Save that in a file". It also just talks: ask what it did, what it can do, or have something explained.

- **Voice: on / off** next to the box turns the spoken answers on or off, also for typed commands. Long answers are cut short, and the rest is on the screen.
- `Ctrl+Alt+Space` skips what it is saying. `Ctrl+Alt+Q` stops everything.
- While it speaks, the microphone is ignored. So it can never take its own voice for your "yes".
- Talk that is not meant for Backflip is ignored. In the 45 seconds after an answer or after you press **Listen**, and when you say something again, it asks "Was that for me?" instead. Say yes or no.
- When Groq's web search fails, it tries again, and then uses its own browser window. If that fails too, it says so, and the task is not shown as Completed.
- With **Listen** on, it starts 2 seconds after it shows what it heard, instead of 4 (`conversation_seconds` in `config.yaml`).
- The voices are the ones in Windows, and the sound is made on your PC. To choose one, put a part of its name in `voice: speaker`. More voices: Windows Settings > Time & language > Speech.

### Words in pictures

Some apps and games tools do not tell Windows what is on their buttons. Then Backflip reads the words from the screen with the text reader of Windows, so that it can click on them exactly. It also reads scanned PDFs, photos and screenshots: "What is the total in bill.jpg?". This happens on your PC. It reads the languages that Windows has a text reader for, which is English for most PCs in India, and not Tamil.

### Websites

For a command such as "Collect the 10 newest stories from news.ycombinator.com with their points, and save them as a table on my desktop", the browser agent opens a window of its own. It uses your Chrome, or Edge if Chrome does not open, with an empty profile in `data/browser`. So it is not signed in to your accounts, and your own browser stays as it is.

- It reads the page itself, not a picture, so it does not need the mouse. You can go on working. The text of each page goes to Google, or to Groq as the backup.
- Facts for a table are only accepted when they are really on the open page, and each row gets the address of its page. The table is saved as an Excel file, or as a `.csv` file if you ask for one. It never replaces a file.
- It fills in forms with what you gave it, and shows you everything before it sends one. It never fills in passwords, codes, ID, card or bank numbers, never pays or orders, and never downloads files.
- When a site asks if you are a robot, it does not answer. For searches it then uses Bing instead of Google. If a site needs you to sign in, you can do that yourself in its window. The window remembers it, so sign out there if you do not want that.
- It follows links on pages. It asks before it opens an address that you did not name and that was not on a page. Sites on the blocked list are left at once, unread.

To only open a website or see search results, such as "open YouTube", it still uses your normal browser. The settings are under `browser` in `config.yaml`.

### Finding clients

"Research 20 potential clients for my AI automation freelancing business, organize their details in Excel, and prepare a report". If you did not say which kinds of businesses and which place, it asks. You can also answer "you choose".

- It searches the web in its own browser window, opens the website of each business, and keeps those that fit and show an email address or phone number. This takes about half a minute for each website, so 20 clients can take 10 to 20 minutes and about 60 of the free AI requests. You can go on working, and `Ctrl+Alt+Q` stops it.
- The name, place, email address and phone number are compared with the text of the website by code. The sentence "From their website" is too. The idea for them and the score (1 to 5) are the AI's opinion.
- The Excel file and the Word report go in Documents, or in the folder you name. The report is written from the same rows, and both are read back to check that they agree.
- When it finds fewer than you asked for, it says so. The most it does at once is 50.
- If Google and Bing both ask if you are a robot, it does not answer that. It uses the search of Groq, and if that does not work either, you can do the check yourself in its window.
- It never writes to a business and never fills in a contact form for this. Read a website yourself before you write to somebody.

### Files and documents

| Say, for example | What happens |
|---|---|
| "Organise my Downloads folder" | It shows how many files go in which folder, and asks. Folders that are there, shortcuts and unfinished downloads stay. "By month" and folders of your own work too |
| "Undo the sorting" | The files of the last sorting go back |
| "Find the document about the bus trip" | It looks inside PDF, Word, Excel, PowerPoint and text files, not only at names |
| "How much is the rent in lease.pdf?" | It reads the document and answers |
| "Make an Excel file of ..." | A new file with real numbers, formulas and totals |
| "Sort sales.xlsx by amount, without double rows" | A tidy copy. Your file stays as it is |
| "Add Tea, 3, 20 to Shopping.xlsx" | It asks first, and keeps a copy of the old file in `data/backup` |
| "Write a report about sales.xlsx" | A Word report with headings and the table from the file |

- It only works in the folders in `config.yaml`, never replaces a file, and only deletes after your yes, to the Recycle Bin.
- Counts, sums and averages are worked out by code. When it writes from documents or from the web, a value that is not in them is refused.
- **The text of a document that it reads goes to Google, or to Groq as the backup.** Lines that look like passwords, codes or card numbers are left out first. Do not ask it about papers that you want to keep fully private.
- It reads up to 40 scanned pages of a PDF. It cannot read files with a password, or the old `.doc`, `.xls` and `.ppt` kinds.
- It does not add to Excel files with charts, pictures or macros, because saving could damage them.

### Preferences

Click **Preferences** to tell Backflip your name, your city, the app you like to write in and the folder for new files. It also counts which apps it opens for you, and uses that when a command is unclear. This is saved in `data/backflip.db`, and goes to the AI with each command. For how to do things, use `Remember: ...` instead.

### What it saves

Chats, projects, tasks and their results are in `data/backflip.db` on this PC, which is never committed. Your commands are saved as you gave them, so a message you asked it to send is in there too. A command or answer that looks like a password, code or card number is left out. Of each step it saves only the kind, such as "Clicked" or "Typed text", and nothing from the screen. Deleting a chat removes its messages and steps for good.

While it works, Backflip sends Google (or Groq, when Gemini's free limit runs out) your command, a picture of the active window, its title and the names of its buttons. On the free tier, Google may use that to improve its products. Apps on the blocked list are never captured. The microphone is only on while you hold the keys or while **Listen** is on. Your PC waits for speech by itself, and then the recording of what was said goes to Google to be understood, or to Groq as the backup. With **Listen** on, that includes other people talking nearby. Talk that is not a command is ignored and not written down. To send recordings only to Groq, set `voice: engine` to `groq` in `config.yaml`.

The small text at the bottom right shows how many free AI requests are left. Groq reports its own numbers, so they are exact after the first request. Google does not report them, so the Gemini numbers say "about": Backflip counts its own requests and takes them off the limits in `config.yaml` (`daily_limits`). Requests from other programs that use the same key are not counted. Your real Gemini limits are at https://aistudio.google.com/rate-limit.

### When it is not sure

Backflip should do what you asked and nothing more. In a chat app it stops after 3 clicks of its own that were not enough, and it never right-clicks there by itself. When a step goes wrong, it asks a smarter model (`smart` in `config.yaml`, about 20 free requests a day). `thinking` sets how long the AI thinks before each step: `low` is faster, `high` is more careful.

### Direct commands

Some jobs are done straight away, without the mouse, which is much faster: making folders, renaming, moving, opening and deleting files or folders, opening a website, searching Google, Images, YouTube or Maps, and changing the volume. For everything else it uses the mouse and keyboard.

It is a fixed list in `src/commands.py`, so the AI can't run commands of its own. Files are only touched inside the folders listed under `files` in `config.yaml`. It never replaces a file. Deleting asks first and uses the Recycle Bin. It only opens common file types such as documents, pictures and videos, never programs. It asks before opening a website that you did not name.

### Chats and files

For a chat it always does the same thing: it finds the person in the list of chats, checks the name at the top, types, and asks you. "My own chat" is the one marked "(You)". It asks before it sends anything, and shows you the message and the file first. It finds files by name in the folders listed under `files` in `config.yaml`. Only matching file and folder names go to the AI while it searches, and names that look secret, such as `.env` or anything with "password", are skipped.

To delete one message, say whose chat and which message, for example "delete my last message to Asha" or "delete the message about the party in Asha's chat for everyone". The message has to be on the screen. It shows you the message and asks first. Without "for everyone" it is only deleted for you.

### Answering somebody for you

Say or type who it is and what the chat is about, for example: "Reply to Asha for me. She is asking about Saturday's party, and I can come at six." Backflip opens that chat and stays in it. For each new message it writes a reply, shows you the message and the reply, and sends it only after your yes. If it needs a fact from you, it asks. It ends when you say "stop" at a question, press `Ctrl+Alt+Q`, or after 30 minutes without a new message (`reply_minutes`).

- Keep the chat in front. While another window or another chat is in front, it pauses and reads nothing.
- It works in the chat app itself, such as WhatsApp for Windows, not in a chat inside the browser.
- Each new message uses about one AI request. Waiting uses none. The picture of the chat goes to Google, or to Groq as the backup.

When Backflip asks before sending in any chat, you can click, or say "yes", "send it" or "no" in English. While Backflip answers for you, you can also say "say that I'm late" to change the reply, or "stop". The microphone is on while that question is open, and what it hears goes to Groq. It can't tell whose voice it is, so a "yes" from somebody else or from a video could also send the message.

Every other question listens too:

- Deleting, closing apps and other steps that may be hard to undo need a fuller answer, such as "yes, delete it", "yes, close it" or "yes, do it". The pop-up tells you what to say. A plain "yes" is not enough, so a stray word does not delete anything.
- For small steps, such as opening a website, "yes" or "no" is enough. The same goes for the card that shows what it heard.

### Answering its questions

When Backflip needs more than a yes or no, such as "Which Asha do you mean?", say your answer in English or Tamil, or type it. What it heard appears in the box. If it was clear, it is used after 4 seconds. Say it again to change it, click it to edit, or say "cancel". If it was not clear, it waits for a "yes" or Enter. The microphone is on until you answer or start typing, and the recording goes to Google, or to Groq as the backup.

### Using it from your phone

You need the Telegram app on the phone. This is done once:

1. In Telegram, open **@BotFather** (it has a blue tick), send `/newbot`, and choose a name and a username. It answers with a token.
2. In Backflip on the PC, click **Phone** and paste the token there. Treat it like a password: never put it in a chat or a screenshot. It is saved in `.env`.
3. Backflip shows a link and a six-digit code. Open the link on your phone, press **Start**, and send the code.

After that, send the bot what you want done, as text or as a voice message. The answer comes back in the same chat. Before it sends, deletes or closes anything, it asks on the phone, with buttons, and on the PC. The first answer counts, and no answer within 3 minutes means no. Send `/stop` to stop it. Click **Phone** again to disconnect.

- The PC must be on, awake and unlocked, with Backflip open.
- Only the Telegram account that sent the code is listened to. Anybody who can open Telegram on your phone or in your account can use Backflip too, so keep a lock on it.
- Commands, questions and answers pass through Telegram, and a bot chat is not end-to-end encrypted. A question can contain the text of a message you are about to send. Pictures of the screen are never sent.
- Messages that arrive while Backflip is closed, or more than 2 minutes late, are not carried out.

### Looking things up

It searches the web through Groq, and saves each answer as a note in the `vault` folder. To browse the notes, choose **Open folder as vault** in Obsidian and pick that folder. It reads its own notes before searching again. The vault stays on your PC and is never committed.

### Teaching it

Start a command with "Remember", typed or spoken, and it keeps your words for every later command:

- `Remember: to open my homework, open Documents first`
- `What have I taught you?` lists the lessons
- `Forget about my homework` removes one, after asking you

Lessons are saved in `vault/Taught`, and go to the AI together with your commands. It does not save anything that looks like a password, code or card number. A lesson cannot switch off the questions it asks before sending, deleting and other risky steps.

### Saved shortcuts

Give a few commands a name, then say, type or text only that name to run them all:

- `New shortcut "start work": open Chrome; open Obsidian; set the volume to 30`
- `When I say "good night", close Chrome and mute the sound` does the same in other words
- `Show my shortcuts` lists them. On the phone, `/shortcuts` works too
- `Change the shortcut "start work": open Notepad` replaces its steps
- `Delete the shortcut "start work"` removes it

It shows you the steps before it saves or removes a shortcut. Use `;` or "then" between steps. If a step contains a message to send, put a `;` after it. The steps run in order, and it stops at the first one that does not work or that you say no to. It still asks before every send, delete and close, each time. A shortcut has up to 10 steps, and cannot run another shortcut. Each step uses about 2 to 5 of the free AI requests (an estimate).

Shortcuts are notes in `vault/Shortcuts`, so you can also edit the steps in Obsidian. Their names go to Google with your voice recordings, so that it recognises them.

## Test it

| Do this | You should see |
|---|---|
| Click **Tests**, then **Test the stop key**, then press `Ctrl+Alt+Q` | The mouse stops circling at once |
| Click **Tests**, then **Test the stop key**, then push your mouse suddenly | The mouse stops |
| Click **Tests**, then **Test a question**, then answer | Your answer appears in the window. Escape means No |
| Click **Tests**, then **Test the blocked apps**, then click another window within 4 seconds | It says whether that app is blocked |
| Click **Tests**, then **Test mouse and keyboard**, then leave the mouse alone | It opens an empty note in Notepad, types a line and opens menus |
| Click **Tests**, then **Repeat the test tasks**, then leave the PC alone | It repeats six test tasks up to 10 times each and counts how many worked. It answers No to every question itself. `Ctrl+Alt+Q` stops, and the button goes on from there later |
| Click **Tests**, then **Test the Groq backup** | It sends a plain blue picture to Groq and says whether the backup works |

A bar at the top of the screen shows whenever the agent is active.

## Settings

Edit `config.yaml` to change the stop key or the blocked apps. Chat apps are allowed, and the agent asks before each send. To limit them, change `chats: allowed`.

## Run the tests

```
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest
```
