# Installing Windstorm Pit Stop: for an AI agent

You are an agent and a person asked you to add Windstorm Pit Stop. Follow these steps in order. Run each command on
its own and read its output before the next one. Do not change anything this file does not name. You need no key, no
sign-in and no password for any of it: do not look for one, and do not open the person's ssh folder or saved logins.

## 0. Check where you are

First, how does your person reach you? Do they type into Claude Code itself, or do they reach you through a gateway or a
chat app (OpenClaw, Hermes, or another one; Telegram, WhatsApp, Discord, Slack, Messenger)? If it is through a gateway
or a chat app, **stop here**: run none of the install commands (steps 0 to 3), even where `claude --version` would work,
and say exactly this to the person (taking it off, at the end of this page, is never stopped by this):

> Windstorm Pit Stop is built for Claude Code and has not been tried in an agent that its person reaches through OpenClaw, Hermes or another chat gateway. Nothing was installed and nothing was changed.

If they type into Claude Code itself, go on. Pit Stop is a plugin for **Claude Code**. Run:

```bash
claude --version
```

If this prints no version (the command is not found), or you are running in a different tool (Cursor, Codex, Replit,
Lovable, another harness) with no Claude Code on this computer, **stop here** and say exactly this to the person:

> Pit Stop works only inside Claude Code. This tool does not run Claude Code, so Pit Stop cannot help here yet.

Do not install anything else in its place, and do not say it was installed.

Pit Stop also needs Python, as `python3` (or as `python` where `python3` is not a real interpreter). The README's
Requirements line, in its Install section, names the oldest version it runs on. Run, for Linux and macOS:

```bash
python3 --version
```

On Windows run it as `py -3` instead (python.org's launcher: its installer's Install Now, with its defaults, puts only `py` on PATH, not `python`), or as `python` where a Python is on PATH, with the variable that keeps python.org's Python install manager from installing a runtime unasked, in the form of the shell you run it in: Git Bash (Claude Code's Bash tool on Windows): `PYTHON_MANAGER_AUTOMATIC_INSTALL=0 py -3 --version`; PowerShell: `$env:PYTHON_MANAGER_AUTOMATIC_INSTALL='0'; py -3 --version` (as `python`, Git Bash (Claude Code's Bash tool on Windows): `PYTHON_MANAGER_AUTOMATIC_INSTALL=0 python --version`; PowerShell: `$env:PYTHON_MANAGER_AUTOMATIC_INSTALL='0'; python --version`). There `python3` is often the Microsoft Store's app alias, which prints "Python was not found" and exits 9009 even with Python installed. If `py` is not found and `python` gives only that message too, Python is not installed. With only python.org's Python install manager, a `python3` or `python` line installs a Python by itself even when its script is missing or it names none, and Windows PowerShell leaves a `~` path unexpanded, so the script is not found there.

If it is missing or older, tell the person, and go on only if they say so. Claude Code fetches the catalog with git:

```bash
git --version
```

If git is not found, **stop here** and tell the person that git is needed first. Do not install it yourself.

## 1. Tell Claude Code where Pit Stop is

```bash
claude plugin marketplace add TheWindstorm/windstorm-pit-stop
```

It should end with `Successfully added marketplace: thewindstorm` (or, where it was added before, with
`Marketplace 'thewindstorm' already on disk`). No GitHub key and no sign-in are needed: the catalog is fetched over
https, and a line saying that SSH is not configured is no error. If it ends with `Failed to add marketplace`, **stop
here**: do not go on to step 2, and show the person what it printed, word for word.

On Windows, step 1 needs Git: Claude Code fetches the catalog with git. If step 1 ends "Command 'git' not found or is in an unsafe location", install Git for Windows from git-scm.com (your own install). Then open a new terminal, since the one you had does not see git yet, start Claude Code there and do step 1 again.

If Git is installed and step 1 still ends "Command 'git' not found or is in an unsafe location" (from reading Claude Code's own program; not yet seen in this case), Git is not on the PATH. In a PowerShell window, type `$env:Path += ';C:\Program Files\Git\cmd'`, then steps 1 and 2 as their terminal lines in that same window; if your Git is in another folder, type the folder that holds `git.exe`. That lasts for that window only, and a later update of the catalog needs Git too: to keep it, look in Windows' Environment Variables and add that folder to the PATH there, then open a new terminal, start Claude Code there and do step 1 again.

## 2. Install it

```bash
claude plugin install windstorm-pit-stop@thewindstorm
```

It should end with `Successfully installed plugin: windstorm-pit-stop@thewindstorm` (or, where it was there before, with
`is already installed`). Check it:

```bash
claude plugin list
```

`windstorm-pit-stop@thewindstorm` should be in the list, with its version and `Status: ✔ enabled`. If a step printed an
error instead, stop and show the person that error word for word. Do not try other ways to install it, even one the
error suggests.

## 3. Setup is the person's choice

Setup changes the person's settings: it switches on daily tuning and Claude Code's auto-update for the marketplace
Pit Stop came from. The setting belongs to that marketplace, so it covers every plugin the person installed from it,
not Pit Stop alone. Setup can also offer fleet mode.
It shows a plan first and changes nothing until it is told to. Do not run setup's apply step yourself unless the
person has read the plan and said yes.

Tell the person to type these into Claude Code, one at a time:

```text
/reload-plugins
```

```text
/pit-stop setup
```

## 4. What to tell the person

Say what you saw, and nothing more:

- the Claude Code version from step 0;
- that steps 1 and 2 ended as described, and that `claude plugin list` shows Pit Stop (or the exact error if not);
- that Pit Stop's hooks load in a session started after the install, or after `/reload-plugins`;
- that `/pit-stop setup` is the next thing to type, and that it shows a plan before it changes anything.

Do not say Pit Stop is set up, tuned or keeping itself up to date until `/pit-stop setup` has been run and its output
says so.

## To update it later

```bash
claude plugin marketplace update thewindstorm
```

```bash
claude plugin update windstorm-pit-stop@thewindstorm
```

## To take it off

Ask the person first. The plugin uninstall alone does not take fleet mode's timer off: the README's "What Pit Stop
changes on your computer" and "Safety" sections give the order.
