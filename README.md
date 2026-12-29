# Callbox

Puts the people in your Discord call into OBS, and gives them a way to mess with your scene from their phone.
Windows 10/11, OBS 28 or newer, and the Discord desktop app.

- **Call strip** (always there): everyone in the call along the bottom of your scene. They slide in when they
  join, light up when they talk, and can have their own pictures and edge effects.
- **Venues** (plugin): scenes where everyone's a popsicle-stick puppet in a seat.
- **Fun** (plugin, needs Venues): reactions, pokes, high-fives, and throwing things at puppets or your cam.
- **Remote** (plugin): a QR people scan to sign in with Discord, change their picture, steer their puppet and press
  effect buttons.
- **Springy layout** (plugin, off unless you tick it): an OBS script that arranges a scene for you and slides things
  over when you show or hide something.

## Install
1. Download **Callbox-Setup.exe** from the [newest release](../../releases/latest) and run it. Pick where it goes and
   which plugins you want.
2. Windows may say it doesn't know the publisher (the installer isn't signed). More info → Run anyway.
3. Callbox opens and walks you through the rest: making your own Discord app (free) and adding the sources to OBS.
   It never looks through your PC by itself: an Auto button reads only what it says, and only when you press it.

Why your own Discord app? Discord only lets an app see calls for the person who owns it.

## Adding a plugin later
In Callbox: **Settings → Plugins → Look for more on GitHub → Add**.

By hand: download `plugin-<name>-<version>.zip` from the release, then **Settings → Plugins → Add from a file…**.
Don't unzip it.

## Updating
Callbox looks for new versions when it starts and shows what's new in **Settings → Updates**. Nothing installs until you
press the button. If a new version won't start, the old one is put back.

## Where things are
- The program is in the folder you picked. Your stuff (settings, pictures, themes) is in `%APPDATA%\Callbox`, so updates
  and reinstalls don't touch it. Uninstalling asks before deleting it.
- Tabs: **Home, People, Look, Stage, Remote, Settings**. The search box above them finds any setting.
- Closing the window keeps Callbox running by the clock. Right-click its icon there for Restart and Quit.

## The phone remote
- It's off until you press **Go Live**. That opens a temporary public link through a free Cloudflare tunnel, which changes
  every time. The first time, Callbox downloads Cloudflare's tunnel program (about 55 MB).
- Everyone signs in with Discord first. Callbox sees their name, ID and profile picture, nothing else.
- **Ban from Callbox** (right-click someone, or their page) takes them off the strip and locks them out of the remote.
- **Stage Managers** can ban, reset pictures and switch venues from their phone, so only pick people you trust.
- Effect buttons are in `effects.json` (Remote → Effects → Open folder).

## Running it from the source
Python 3.12 or newer with tkinter, then `pip install -r build/requirements.txt` and open `Callbox.pyw`. Settings go in
`data\` next to it.
