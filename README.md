# Backflip

A Windows desktop agent. You will give it a voice or text command, and it will look at the screen and use the mouse and keyboard to do the job. The full design is in [PLAN.md](PLAN.md).

**Status: phase 2 of 7.** It can read a window and use the mouse and keyboard safely. It cannot follow commands yet.

## Set up

1. Install Python 3.12 from [python.org](https://www.python.org/downloads/).
2. Double-click `setup.bat`. It installs the libraries into this folder only.
3. Double-click `start.bat` to open Backflip. After an update, it installs any new libraries by itself.

API keys are not needed until phase 3. They go in the `.env` file that `setup.bat` creates. Open it with Notepad and paste each key after its `=`. Never share or commit that file.

## Test it

| Do this | You should see |
|---|---|
| Click **Test stop key**, then press `Ctrl+Alt+Q` | The mouse stops circling at once |
| Click **Test stop key**, then push your mouse suddenly | The mouse stops |
| Click **Test confirm**, then answer | Your answer appears in the window. Escape means No |
| Click **Test blocklist**, then click another window within 4 seconds | It says whether that app is blocked |
| Click **Test control**, then leave the mouse alone | It opens an empty note in Notepad, types a line and opens menus |

A pop-up at the top of the screen shows whenever the agent is active.

## Settings

Edit `config.yaml` to change the stop key or the blocked apps. Chat apps are allowed, and the agent asks before each send. To limit them, change `chats: allowed`.

## Run the tests

```
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest
```
