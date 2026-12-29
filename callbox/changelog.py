"""Callbox core changes, newest first. Each plugin keeps its own list in its PLUGIN.changelog.
Add an entry here with every core update."""

CORE_CHANGES = [
    ("1.3.1", "2026-12-29", [
        "Shorter setup: an Auto button connects to OBS with the password OBS already saved, Paste buttons, and a "
        "button that opens your Discord app's right page.",
        "Setup never reads anything by itself. Each Auto button says what it reads and only runs when you press it.",
        "The remote's extra Discord step waits until the first time you go live.",
    ]),
    ("1.3.0", "2026-12-29", [
        "Callbox can update itself: Settings → Updates shows what's new and installs it with one button. It looks on "
        "GitHub when it starts (you can switch that off) and never installs anything on its own.",
        "If a new version won't start, Callbox puts the old one back by itself.",
        "Get plugins from inside Callbox: Settings → Plugins → Look for more on GitHub, or add one from a file.",
        "Setup window for new people: makes the Discord app step by step, checks the ID and secret, and adds the "
        "sources to an OBS scene. Settings → App → Run setup again opens it any time.",
        "There's an installer now, with a choice of plugins.",
        "Uploading a broken picture no longer deletes the one you had.",
    ]),
    ("1.2.1", "2026-11-30", [
        "Rounded buttons, text boxes, dropdowns and jump chips, for a more app-like look.",
        "Back and forward like Discord and browsers: mouse side buttons, tilting the wheel, or Alt+←/→.",
        "Double-click someone (People list or the call list) to open their page; right-click for the menu, "
        "which has Open their page too.",
        "Override and Stage Manager things are their own collapsed sections: Calm + spotlight on Home, Motion "
        "override on Look and on each person's page, Moderation (ban + gifts), Kisses and Remote cooldowns.",
        "The Call tile on Home lost its Go to → (it was already on Home).",
    ]),
    ("1.2.0", "2026-11-30", [
        "New layout: 6 tabs (Home, People, Look, Stage, Remote, Settings) instead of 15. Each tab is one "
        "scrolling page with jump chips at the top.",
        "Fits beside Discord: the window starts about 480 px wide and reflows down to 340 px (one column of "
        "tiles, controls under their labels, icon-only tabs). Nothing scrolls sideways.",
        "Home: tiles for the call (Calm mode, spotlight, strip on/off), the Remote, the Stage, People and "
        "Connections, each with Go to →. Under them: the call list, Test people and the Log.",
        "Each person has their own page (People, or click a name in the call): nickname, role, group, "
        "priority, pictures, framing, motion override, gifts, kisses and remote cooldowns, all in one place.",
        "Search settings: type in the box at the top and every matching setting shows up, from any tab.",
        "Settings are cards with a one-line hint, sliders with their value, ⓘ tips, an Advanced toggle for "
        "the rarely used ones, and a dot on anything changed from the default (click it to reset).",
        "One ban: \"Ban from Callbox\" takes people off the strip and venues and locks them out of the "
        "remote too. People the remote had blocked are banned from Callbox now.",
        "Settings → OBS lists every browser source address with a Copy button.",
        "Desktop notifications (Settings → App → Advanced): a Stage Manager banning someone, the remote's "
        "link being ready, or the remote failing to start.",
        "The mouse wheel over a dropdown scrolls the page instead of changing the setting.",
    ]),
    ("1.1.2", "2026-11-29", [
        "Callbox remembers where you left its window (size, spot, maximized) and comes back there on start "
        "and after a restart. If that screen is gone, it just keeps the size.",
        "The \"baking…\" label is sized to the puppet again (it was huge on venue pages).",
        "Restart and Quit no longer freeze (\"Not responding\"). The Discord link let go of its pipe in a "
        "way that could hang; and if any part is ever stuck, Callbox gives up on it after 5 s, notes it in "
        "data/shutdown.log, and closes anyway.",
    ]),
    ("1.1.1", "2026-11-29", [
        "New edge shape: No border, open to everyone, for art that already has its own outline.",
        "While a new look bakes, the old picture stays up with a \"baking…\" label instead of vanishing.",
        "The strip shows reactions, pokes, high-fives, hugs and kisses too (Fun works outside venues now).",
    ]),
    ("1.1.0", "2026-11-29", [
        "Edge effects: people pick a motion (still / edge boil), an edge shape (clean, torn paper, crayon, double "
        "outline, pixel), a color (white, their color, two-color, RGB, glow) and extras (pulse on talk, sparkles, "
        "holo sheen) on the remote. Only the edge changes, never the picture.",
        "New Effects tab: switch any effect off, set what unlocks it (hours in VC with you / days on the remote), "
        "and gift effects to people. You always have everything.",
        "Personal motion: everyone sets their own float, sway, talk hop and turning on the remote (with a Defaults "
        "button). Overrides from you or a Stage Manager always win (Users tab → Motion override, or for everyone "
        "in the Effects tab).",
        "Mic bounce: people can switch it on in the remote so their puppet bounces with how loud they are. Only a "
        "loudness number is sent. Off while muted/deafened; normal hop comes back if levels stop for 2 s.",
        "Calm mode (Call tab or a Stage Manager's phone) pauses every fun thing. Spotlight (right-click someone) "
        "dims everyone else. AFK droop: quiet people slump with a Zzz (Puppets tab sets the minutes).",
        "Outfits: people save up to 4 effect + motion combos and switch with one tap.",
    ]),
    ("1.0.0", "2026-11-29", [
        "Callbox: Call Strip and Cam Remote in one app, built as a core plus plugins.",
        "Core: Discord, the reactive strip, pictures, Users/Groups/Looks, OBS, the Call Log page, tray, themes.",
        "Plugins tab: turn Venues, Fun and Remote on or off (Callbox restarts to apply).",
        "Your settings, people, pictures, venues and remote setup were copied over from Call Strip and "
        "Cam Remote. The old apps are untouched.",
        "Same addresses as before, so your OBS browser sources keep working. Run Callbox or the old apps, "
        "not both at once.",
    ]),
]
