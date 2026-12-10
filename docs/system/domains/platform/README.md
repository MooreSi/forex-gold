# Platform

**Living file — update when this domain teaches you something.**
Covers: `backend/src/config/` (settings, secrets, licence),
`services/cluster/`, `backend/src/controllers/`, `run.py`, `installer/`.

## What it is

Everything that gets the app running and keeps two machines coordinated:
config loading and user-data paths, at-rest secret encryption, offline HMAC
licensing plus a hub-and-spoke admin/update server, the 1:1 Mac↔VPS sync
cluster, the `run.py` launcher (logging, port freeing, MT5 bridge
subprocess, config migration), and the Inno Setup Windows installer. The
controller layer sits here too, as the single narrow API the frontend is
allowed to call.

## Where the code lives

- `run.py` — launcher: rotating file logging into `USER_DATA_DIR/data`, `_free_port`, `_start_mt5_bridge`, `_migrate_config_yaml`, server startup
- `backend/src/utils/single_instance.py` — one-app-per-data-directory OS advisory lock, claimed by `run.main()` before the config is read
- `backend/src/config/__init__.py` — YAML config + env overrides, `USER_DATA_DIR`/`DATA_DIR`/`SESSIONS_DIR`/`DB_PATH`, port defaults, Wine paths, Claude model alias resolution; all access via `config.get()`
- `backend/src/config/secrets.py` — Fernet at-rest encryption (`enc:v1:` prefix), key in the OS keychain
- `backend/src/config/licence/` — `guard.py` (offline HMAC enforcement at startup), `keygen.py`, `fingerprint.py`, `client.py` (cert-pinned HTTP to the auth server), `store.py`
- `backend/src/config/edition.py` — the two build gates (licence key, dashboard password), both off for the open-source build; read by `run.py` and, through `auth_controller`, by `/api/auth/session`
- `services/cluster/node.py`, `node_roles.py` — node identity, sync token, which paired node owns which job
- `services/cluster/sync/` — Mac client / VPS server for the 1:1 link, settings mirroring, STAND_DOWN/RESUME, the consolidated closed-trade ledger, remote stats facades, one-shot ML model transfer
- `services/cluster/remote/` — hub-and-spoke admin/licence/update channel (wss to the admin server)
- `backend/src/services/positions/core_app_update.py` — the other update mechanism: client-initiated, `git fetch`/`checkout` straight from `origin` -- `https://github.com/MooreSi/forex-gold` for this checkout since 2026-09-21 -- no admin server involved. Lives under `services/positions/` despite having nothing to do with trade positions.
- `backend/src/controllers/__init__.py` — the controller contract; one flat `<page>_controller.py` per page
- `installer/FOREX_Trader_Setup.iss` + `BUILD_INSTALLER.md` — Inno Setup 6 Windows installer

## Constraints / must not change

- All user data (config, DBs, sessions, logs) lives **outside** the project tree; every downstream path derives from `USER_DATA_DIR`.
- **This checkout DOES use the `ForexTrader` folder, and that is now correct.** The fork-era isolation (`ForexTrader-Refactor2`) was reverted upstream in 212fd87 and taken in the 2026-08-25 merge, because every launcher and the installer's `[Dirs]` section still said `ForexTrader` while the code wrote to `ForexTrader-Refactor2`, stranding a `config.yaml` on the Windows client. This line said the opposite until 2026-09-19; the code is the fact. `run.py`'s log dir must still match `backend.src.config.USER_DATA_DIR` exactly.
- **`~/Forex-Update` (the original NiceGUI app) and `~/Forex-Gold` therefore share one `USER_DATA_DIR`** — one `config.yaml`, one `forex_trader_<env>.db`, one `reversal_engine.db`, one bridge port. Deliberate: it is what lets the owner switch between the two apps and keep one history. Only one may run at a time, and the version number is per-checkout. Both rules in [../../rules/80-two-checkouts-one-data-dir.md](../../rules/80-two-checkouts-one-data-dir.md).
- **The licence gate and the dashboard login are both OFF in this build, and neither is deleted.** Owner, 2026-09-22: the repo is going open source, and a clone that demands an activation code from an issuer only he runs is a clone nobody can start. `backend/src/config/edition.py` is the only place that decides, and `run.py` is the only place that acts on it — it calls `_licence_enforce()` only under `edition.licence_required()`, and passes `edition.authentication_required()` to `build_app`'s `install_auth_gate`. `/api/auth/session` reports `auto_login: true` when there is no login, because `App.tsx` reads that to decide whether to draw the login page; a server with the gate off and a client still drawing the form is a password prompt with nothing behind it. **Re-enabling is one constant** — `LICENCE_REQUIRED` or `AUTHENTICATION_REQUIRED` — or `FOREX_REQUIRE_LICENCE=1` / `FOREX_REQUIRE_LOGIN=1` for a single run. The env override can only turn a gate **on**: one that could turn a licence check off would travel with every build made from this tree, which is the bypass the rules forbid. Pinned by `tests/config/test_edition.py`, `tests/licence/test_the_open_build_skips_the_gates.py` and `tests/api/test_open_build_needs_no_login.py`.
- `config/licence/` itself is untouched and still fully tested (`tests/licence/`): the guard, the activation screen, the fingerprint, the issuer, the admin console and the remote self-heal push all still work, and a build that turns the gate back on gets exactly the behaviour it had before.
- The licence auth server URL is hardcoded and cert-pinned; `guard.enforce()` runs at startup before the server starts; `keygen.py`'s `_SERVER_SECRET` must match the admin tools.
- `node_roles.py`'s two mutual-exclusion checks **fail open** — an unpaired install has no counterpart, and an error must not silently kill trading or bot control. That choice is load-bearing.
- `cluster/sync` and `cluster/remote` are deliberately separate protocols with separate certs so the two channels can never interfere.
- Controller shape rules: flat file, ≤200 lines, one service per operation, no `backend.src.db` import, no repo import, no loops/merges/formatting/fallbacks, no NiceGUI import. Enforced at zero.
- The admin server is started by the composition root in `backend/src/app.py`, never by a page; `remote_controller.py` exposes only the customer-install side.
- Model training is deliberately **not** synced continuously; transfer is a one-shot, user-triggered copy.
  Since 2026-10-22 there is also a one-shot **training-data merge** (Settings > Remote > Merge training data,
  docs/todo/026): rows, not model files, into `ml_imported_rows`; see the engines domain file.

## Known things & gotchas

- **`os_utils.shutdown_ui()` is the only place the backend stops the NiceGUI server.** `no-nicegui-in-the-backend` counts source units, not calls, and `restart_app` plus `services/telegram/bot_infra._delayed_app_shutdown` were doing the identical `nicegui.app.shutdown()` in two of them -- one unit over baseline for no behavioural reason. It never raises: callers are mid-restart with the relaunch subprocess already spawned, so an exception there would abort the relaunch and leave nothing running. Headless mode does not call it at all -- there is no server to stop, and the relaunch was spawned separately.


- **Only the EA bridge port is offset from the live app: 9111 against 9000. The UI port is 8888 in both** (`config/__init__.py:174`) — this line claimed 8890 until 2026-09-19 and was wrong. So the two checkouts collide on the dashboard port as well as on the database.
- **`_free_port()` kills whatever is listening before starting, and `single_instance` now runs first so that it cannot.** The kill was written for a wedged instance of the SAME app; with two checkouts on one machine it meant launching the second app terminated the first mid-trade, silently. `run.main()` takes the lock before the config is read, so a live rival is refused rather than shot; by the time `_free_port()` runs, this process holds the lock and anything on the port is an orphan.
- On native Windows the app imports `MetaTrader5` in-process and skips the bridge subprocess; on macOS the bridge runs under Wine Python.
- `run.py` must set `BRIDGE_CREDS_PATH` for the bridge subprocess — without it every cold boot connects with no credentials, masked as a normal startup delay because the watchdog's restart path sets it correctly.
- `_migrate_config_yaml()` rewrites stale Claude model IDs before any module reads config, so old files on remote machines can't crash the app.
- **`config.save_to_yaml()` can persist a key that `config.load()` then throws away.** `load()` rebuilds the in-memory `_cfg` from one literal dict of named keys, and `save_to_yaml()` calls `reload()` at the end — so a setting whose key is not named in `load()` is written to `config.yaml` correctly and is gone from `config.get()` immediately, on the same call that saved it. The file on disk is right; every reader sees the default. Found 2026-09-04 when Settings > Security's "Log in automatically" never stuck. Two sets of keys were affected and both are now declared in `load()`: `auto_login_enabled`, and the four `news_blackout_*` keys Settings > News writes, which `news_calendar.get_blackout_settings()` had been reading back as its own defaults — so the blackout ran permanently ON (its default is True) while the owner's saved choice of OFF sat in the file doing nothing. **Any new `save_config()` key must be added to `load()` in the same change.**

- **Do not resolve a config default through `_e()` when the value can legitimately be falsy.** `_e()` is `os.environ.get(K) or base.get(k) or default`, so a saved `False`, `0` or `""` is skipped and the default wins — the same silent-revert symptom as an undeclared key, with the declaration present and looking correct. The `news_blackout_*` block reads env-then-yaml-then-default by hand for exactly this reason (`enabled` defaults True, `minutes_before` accepts a real 0). Its defaults duplicate `news_calendar._DEF_*` because `backend.src.config` imports nothing; clamping stays in `news_calendar`.

- **The owner's blackout setting was restored to `true` in `config.yaml` before the fix landed** (2026-09-04, their call), so switching the keys on changed no live behaviour that day. Had it been fixed with the file left at `false`, the fix alone would have opened automated entries inside news windows that had been blocked for months.
- `secrets.decrypt()` passes non-prefixed values through unchanged — legacy plaintext keeps working and upgrades opportunistically on next read. No keychain (headless/Wine) → 0600 key file fallback.
- The hardware fingerprint deliberately excludes MAC address and boot-volume UUID (macOS) / hostname and NIC MAC (Windows) because those change across OS updates.
- The sync ledger records locally first, then forwards over whichever sync role is active — engines never need to know which.
- STAND_DOWN records which engines it stopped, so RESUME only restarts what sync itself paused.
- Remote users can run normally when the admin server is offline; only updates are unavailable.
- **The Windows installer is a bootstrapper and ships no app files (2026-09-25, owner: "i dont want to have to keep on compiling the iss and reshipping it").** It installs the VC++ runtime, puts portable Git in `%LOCALAPPDATA%\Programs\PortableGit` (the launcher's build and folder), checks out `main` of `MooreSi/forex-gold` with `--depth=1` into `%LOCALAPPDATA%\FOREX Trader`, adds the 8888/9000 firewall rules, and runs `Setup & Start FOREX.bat`, which installs Python, the venv and `requirements.txt`. The embedded-Python path and `installer/install_deps.py` are gone. `InstallerVersion` is decoupled from `VERSION`, and "already installed" now means "has a `.git` and a venv" rather than a version match, so app releases never need a new .exe. The uninstaller deletes the install folder whole (git files are not in its log), which is why `DisableDirPage=yes` and `UsePreviousAppDir=no` pin that folder. Every install being a checkout from the start makes `link_checkout()` a fallback for copied installs (macOS zips, pre-2.0 Windows installs), not the normal path. Git steps run on the Ready page's Install press, so a failure leaves the wizard there to retry rather than a half-install. Pinned by `tests/refactor/test_installer_is_a_bootstrapper.py`. **Not yet run on Windows** as of this entry.
- **The app installs its own git on Windows (2026-10-24, spec 027).** Two clients (10_0_0_3, EV-156MMIO7U6F) failed every admin-console push with "git not found on PATH - cannot bootstrap a checkout". 10_0_0_3's log ran the app from `C:\Users\Administrator\Desktop\FOREX_Trader_WindowsServer_含环境_20261018\.runtime\Python313\`: a third-party repackaged zip with its own Python and a prebuilt `.venv`. Nothing here makes a `.runtime` folder, and neither our installer nor the .bat ran on it, so it never got PortableGit. EV-156MMIO7U6F is assumed to be the same bundle, not confirmed from its log. `core_git_install.ensure_git()` now runs at startup, before `link_checkout()` and off the loop: on Windows with no git it downloads the pinned PortableGit, checks its SHA-256 (a mismatch is deleted, never run), extracts it to `%LOCALAPPDATA%\Programs\PortableGit` where `core_git_exe` already looks, and clears `core_app_update`'s remembered git version so the heartbeat reports it without a restart. Any failure is one WARNING and startup carries on. The .bat now forces TLS 1.2 for both downloads (PowerShell 5.1 on older Windows Server offers less, which GitHub refuses) and checks the same hash. **Machines already on a bundle without this code cannot get it by updating**: put PortableGit in that folder by hand once, then push. A machine that cannot reach GitHub still cannot update with git. The .iss still downloads git without a hash check (left alone: the owner does not want it rebuilt). Pinned by `tests/positions/test_git_self_install.py`. **Not yet run on Windows.**
- **"Update Available" means BEHIND origin, not merely different from it (2026-09-04, reported live).** `check_for_update` decided availability with `local_sha != remote_sha`, which is equally true when the checkout is AHEAD of `origin/main` or has diverged. One unpushed local commit therefore made the header badge flash permanently and offer to check out an OLDER tree, while `git log <local>..<remote>` -- empty in that direction -- left the popup with no commits to list and no digest to summarise, so it said "The commit list for this update could not be read." Availability is now `rc != 0 or bool(commits)`: a range that is genuinely empty is nothing to pull, while a log that could not be READ still assumes an update, because knowing one exists matters more than being able to list it. Pinned by `tests/positions/test_app_update.py::TestOnlyBeingBEHINDOriginIsAnUpdate`, including the invariant that the badge and the popup can never disagree.
- **The remote-admin channel is authenticated, and the boot warning that said otherwise outlived the fix by three days (2026-09-05).** `remote/tls.py` is two paths, not one: `is_ca_verified(host)` is true only for `SERVER_HOST` in a build that bundles an authority, and that path gets `CERT_REQUIRED` + `check_hostname` against `ca_cert.pem`; everything else -- LAN, localhost -- keeps `CERT_NONE` and is checked at the application layer by `peer_is_acceptable()` -> `sync.tls_util.verify_or_pin()`, trust-on-first-use. `remote/client.py:520` runs that check **before** the hello carrying the licence token, machine UUID and hostname, which is the whole point: a pin verified after the token leaves is worth nothing. The residual exposure is TOFU's FIRST LAN connection, and only that one. **The trap this left:** `app.py::_remote_client_enabled` still logged "certificate verification DISABLED and no certificate pinning ... certificate pinning is the tracked fix" on every boot, and `docs/todo/security/010` still read "not started", both false from 2026-09-02 -- while `docs/todo/bugs/014` correctly recorded the fix. Two trackers described the same channel and only one was updated by the change that closed it. The warning's own docstring argues that naming a dead risk trains people to ignore warnings, so it had become the failure it was written to prevent. Pinned by `tests/controllers/test_remote_client_default.py`, whose guards are deliberately **absences** ("verification disabled", "no certificate pinning", "pinning is the tracked fix") because the thing being caught is text that survives the fix it describes.
- **A client reports its `git` version as well as its commit (2026-09-04).** `COMMIT_NO_CHECKOUT` ("no git checkout" in the admin console) is a fact about the absence of `.git` and says nothing about the binary, so a machine that had simply never self-updated and one that *cannot* (no usable `git` at all) arrived looking identical -- and every update is a `git fetch`/`git pull`. `core_app_update.get_git_version()` parses `git --version` ("git version 2.39.5 (Apple Git-154)" -> "2.39.5", "" for a missing binary, a CLT stub that exits non-zero, or output that is not a version line) and it rides on both the HELLO and the `MSG_STATUS` heartbeat as `git_version`. **It is probed once per process and the answer -- including a failure -- is remembered**: on a Mac without the Xcode Command Line Tools every `git` invocation can raise the "install the developer tools" dialog, and the heartbeat runs every ~60s. The trade is that installing git while the app runs is not noticed until restart. On the server the heartbeat's defaults are the HELLO's own answers, so an older client that sends no `git_version` does not blank the one the console already shows. `_remember_build()` does NOT persist it, so an offline client shows no git version. Pinned by `tests/remote/test_git_version_reporting.py`.
- **The admin console's "N trades open" is the broker's position count, not the database's open rows (2026-09-28, reported live on the VPS).** It was `COUNT(*) ... WHERE status='open'` from the client's own database, so it read "2 trades open" on a VPS whose MT5 held no positions: two EA Template placeholder rows (ticket 0, entry 0) that never filled, waiting out `placeholder_no_fill_expiry_s` (24h default). `remote/_broker_positions.broker_position_count()` now reads `bridge.get_positions()` (5s timeout; the trading symbol only, as every bridge read is) and the `MSG_STATUS` heartbeat sends that as `trades_open`. **None means unknown and is sent as null, never 0**: a failed read, a timeout, no engine yet, or an empty list from a bridge whose health says not connected (the same ambiguity `position_sync` guards against before closing anything). The admin console (`~/forex-admin`, `core/client_rules.py` `"trades_open": ... or 0`) still turns that null into "0 trades open" until it is changed to show "unknown"; the legacy NiceGUI consoles would print "None trades open". Read only: nothing on this path can place, close or modify. Pinned by `tests/remote/test_trades_open_is_broker_positions.py`.
- **A KeyGen folder on disk was, on its own, the whole admin-console authorisation (2026-09-06, reported live).** `app.py::_find_admin_open_fn()` looked for `KeyGen/forex_admin.py` beside the app or in `~/Documents`, and its comment justified that with "Remote users don't have that directory" -- untrue the moment `~/Documents` is iCloud-synced or the folder is copied with the app. A remote Mac on the LAN showed the admin button while the console listed it as an ordinary client, so the console's own Grant/Remove Admin could not take it away: it was never a grant. The KeyGen path is now refused whenever `remote/is_remote_client` exists -- a marker `remote/client.py` writes on `MSG_WELCOME`, i.e. on positive proof that ANOTHER machine's admin server accepts this one. The grant path (`is_remote_admin` -> `KeyGen/admin_panel.py`) is untouched and is the only route on a client. **The marker is deliberately not written on a machine that has its own `remote/admin_password.hash`**: when the admin Mac loses its licence the activation screen makes it dial its OWN server (`config/licence/guard.py`), and that welcome must not hide the console needed to re-issue the licence. It is read via `_REMOTE_DIR`, not `auth._HASH_FILE`, so a test pointing `_REMOTE_DIR` at a tmp dir cannot be answered by the developer's real hash file. Recovery for a machine marked wrongly is deleting that one file. `LOCAL_ADMIN_AVAILABLE` (KeyGen path only) now gates `_should_start_remote_server()`, so a granted remote admin gets a console without ever becoming a server. Pinned by `tests/licence/test_admin_console_default_off.py` and `tests/remote/test_client_connect_loop.py::TestTheRemoteClientMarker`.
- **A fresh install could see the update feature but never reach it (2026-09-06, reported live).** `check_for_update()` returned a bare `"not a git checkout"` for a missing `.git`, and the Update card only ever drew its button when an update was *available* -- which that state can never be. So the machine that most needs the bootstrap `apply_update()` has done since 2026-09-03 was the one machine that could not trigger it; the only way out was an admin-console push. The check now distinguishes the two causes with `shutil.which("git")`: no binary returns `bootstrap: False` and says to install git (macOS `xcode-select --install`, Windows re-run the .bat), while a missing checkout on a machine that HAS git returns `bootstrap: True` and the card offers **Set Up Updates**, which runs the same `apply_update()`. The button choice lives in the free function `update_panel._update_action()` precisely so it can be tested without rendering NiceGUI. Both launchers now test `git --version` rather than `command -v git` / `where git`, because a macOS Command Line Tools stub exists and is executable while failing every invocation, and `FOREX Start.command` runs `xcode-select --install` itself when Homebrew is absent instead of printing an instruction into a Terminal window nobody reads.
- **A failed pip install on macOS marked setup complete and bricked the install (2026-09-24, reported live).** `FOREX Start.command` ran the requirements `pip install` as a bare line, so a fresh download on a full disk (`[Errno 28] No space left on device`) printed "Done.", wrote `.venv/.setup_complete` with the current requirements hash, and launched into `No module named 'cryptography'`. Because the hash matched, every later launch skipped setup and crashed the same way. The install is now `if ! pip install ...; then ... exit 1`, before the marker write, matching the errorlevel check `Setup & Start FOREX.bat` always had. Pinned by `tests/core/test_mac_start_stops_when_pip_fails.py`. An install already bricked this way still has the marker: delete `.venv` and relaunch.
- **`core_app_update.py`'s `_REPO_ROOT` was a fixed `.parent.parent.parent` count, silently wrong after the module moved to `services/positions/`** (2026-09-03) — the sixth instance of the class of bug `os_utils.repo_root()`'s docstring already describes for four other modules. It made every check on Settings > Update and the header's update badge fail with "not a git checkout" even though the checkout and `origin` remote were fine. Fixed by importing `os_utils.repo_root()` instead of re-deriving it; `tests/positions/test_app_update.py::test_repo_root_resolves_to_the_actual_checkout_root` pins it directly, since every other test in that file monkeypatches `_REPO_ROOT` and would never catch this. A fresh install (no prior `.git`) is a separate, verified-working path: `apply_update()` bootstraps with `git init` + `remote add origin` + `checkout -B main --track origin/main -f`, and force-checkout overwrites untracked files that pre-exist from the installer's plain file copy without erroring, confirmed by direct testing against a real git repo.
- **A copied install links itself to GitHub at the commit it ALREADY is, and moves no files doing it (2026-09-12).** The installers copy, they never clone, so a fresh download has no `.git`; the 2026-09-06 answer was a manual **Set Up Updates** button that ran `apply_update()`, which force-checkouts origin's HEAD over the working tree -- pressing it on a machine three commits old is a silent code update on a machine that may be trading. `core_app_update.link_checkout()` instead does `init` + `remote add` + `fetch`, stages with `add -A` (so `.gitignore` keeps `.venv`, the config and the databases out), and walks the newest `_LINK_SEARCH_DEPTH` (50) commits of `origin/main` comparing `ls-tree -r` against `ls-files -s` **with the file mode dropped on both sides** -- unzipping a GitHub archive can land the `.command` launchers 100644 where the tree has 100755, and comparing modes makes a byte-identical download match nothing. On a hit it sets the branch with `update-ref` + `symbolic-ref` + `reset --mixed` (never `checkout`), so HEAD is truthful and the tree is untouched. On a miss it **deletes the `.git` it just made**: a repository with an unborn HEAD is worse than none, because `check_for_update()` then stops offering the bootstrap and fails on `rev-parse HEAD` instead. Called fire-and-forget from `app.startup()`. Pinned by `tests/positions/test_checkout_linking.py`, which includes two real-git passes because the whole claim is that `ls-files -s` and `ls-tree -r` agree. **Corrected 2026-09-25: the comparison is now a subset, not an equality** -- see the next entry.
- **No Windows installer install had ever linked, and one left a `.git` that broke updates and the admin console for good (2026-09-25, reported live on a VPS).** Three faults stacked. (1) The installer ships only part of the tree (no `tests/`, no `docs/`, no `.gitignore`), so the whole-tree equality above could never hold for it; the tests passed because every one of them shipped the full tree plus a `.gitignore`, which no real install has. (2) With no `.gitignore`, `add -A` staged `.venv/` and the downloaded `python_embed/` as well. (3) On the miss, `_discard_new_git_dir()` hit git's read-only object files, which Windows will not delete, logged a warning and left a `.git` with an unborn HEAD. From then on every start said "already-linked", Settings > Update said "could not resolve local HEAD", and the admin console said "commit unreadable". Now: every installed file must be in the commit with the same blob, but the commit may hold files the install does not (the newest such commit wins); `_INSTALL_LOCAL_PATHS` is written to `.git/info/exclude` before staging; rmtree retries after making the path writable; and `_is_abandoned_link()` spots a leftover (symbolic HEAD, not one local branch, loose or packed) by reading files, never by running git, and rebuilds it. A repository with any branch of its own is never treated as a leftover. A machine already holding a leftover repairs itself on the first start of the fixed code, but only if the installer actually reinstalls, which needs a new `AppVersion` (see `InitializeSetup`). Pinned by `tests/positions/test_checkout_linking.py::TestAgainstRealGit` (installer-shaped copies) and `::test_the_clean_up_removes_what_git_made_read_only`.
- **A client with v0.612 still said "commit unreadable", and re-running the installer did nothing (2026-10-02, a client's Windows machine).** Two gaps left the bugs/067 repair unreachable. (1) The installer puts PortableGit in `%LOCALAPPDATA%\Programs\PortableGit` but never on the machine's PATH; only "Setup & Start FOREX.bat" adds it, for the session it starts. An app restarted any other way saw no git, and `link_checkout()` answered "already-linked" for the broken `.git`. Every git call and PATH check in `core_app_update.py` now goes through `core_git_exe.git_exe()` (PATH first, then PortableGit `cmd`/`bin`). (2) The installer's smart-launch (`InitializeSetup`) relaunches any install that has a `.git`, so re-running the .exe never repairs one. That is left alone on purpose: the owner does not want the .exe changed or rebuilt, and it does not need to be. The .exe hands over to "Setup & Start FOREX.bat", the app starts, and `link_checkout()` (now finding PortableGit) rebuilds the leftover. Repairs belong in the app or the .bat, which ship through an update. Pinned by `tests/positions/test_git_found_off_path.py`. A client already stuck gets the fix by updating the app, with no new .exe. The cause on that machine was inferred from the code, not confirmed from its log.
- **A VPS must accept TCP 8765 (the sync server) and nothing else FOREX-specific; a main PC must accept nothing (2026-09-25).** The original app left opening it as a manual step on its About page. For a few hours on 2026-09-25 the installer opened it on every Windows machine; the owner reversed that the same day, because many people run the app on their main Windows PC with no VPS. **Settings > Remote node > "Make this node a VPS"** (`POST /api/remote/make-vps`) now does the whole setup in one press: a pairing token if there is none (returned once; an existing one is kept, since a new one would silently unpair the other machine), the rule `FOREX Trader Sync (port <n>)` inbound on **every** profile (a VPS's network is almost always Public; the 8888/9000 rules are Private-only and open nothing there), and the listener started. "Stop being a VPS" (`POST /api/remote/stop-vps`) stops it and deletes the rule, keeping the token; the uninstaller deletes the rule too. Adding a rule needs admin: `reachability._change` tries `netsh` plainly first (a VPS usually runs as the built-in Administrator) and then through `Start-Process -Verb RunAs` via `-EncodedCommand`, which shows the operator the UAC prompt; a declined prompt is reported ("declined"), never raised, and the listener still starts. `netsh` is called with ONE command-line string, not a list: on Windows a list is re-quoted as `"name=..."`. On the VPS the tab also shows this machine's IPv4 addresses (outbound interface first), a warning when they are all private (behind the provider's NAT), the rule's status (cached 60s; the tab polls every 3s, and a change clears the cache) with an "Open port" button and the manual command, and what secures the link. `services/cluster/sync/reachability.py`; pinned by `tests/core/test_vps_firewall.py`, `tests/core/test_sync_reachability.py`, `tests/api/routers/test_remote.py::TestMakingThisNodeAVps` and `tests/refactor/test_installer_prepares_a_vps.py`. **Not yet run on Windows** as of this entry.
- **v0.611 (first numbered v6.11) still said "Not linked": one build cache in the installer (2026-09-25, reported live).** The .exe is built from a developer's working tree, and `[Files]` copied `frontend/tsconfig.tsbuildinfo` (a TypeScript build cache git ignores). No commit has it, so the subset match found nothing. Reproduced by copying the installer's exact file list from `HEAD` and running `link_checkout()` against GitHub: `no-matching-commit` with that file, linked to the right commit without it. Now the installer excludes `*.tsbuildinfo` and `.DS_Store` and ships the repo's `.gitignore`, and `_INSTALL_LOCAL_PATHS` covers both, so an install built before this change also links once it runs the new code. Checked: every shipped file is committed with LF endings, so Git for Windows' `autocrlf` cannot change a blob. An install that is already "Not linked" gets out by **Update to latest**, which pulls, links and restarts. Pinned by `test_checkout_linking.py::...::test_a_build_cache_the_installer_copied_does_not_stop_it_linking` and `test_installer_prepares_a_vps.py`.
- **Update stashes uncommitted edits before its force-checkout (2026-10-11, owner).** `apply_update()` ends in `checkout -f`, which resets every tracked file. On a client that is the point; on the owner's Mac, pressing Update at 07:05 discarded three sessions of uncommitted work (the wider equity curve, the dashboard's 1D/1W/30D/All window, the trading-clock day). New files survived, so the components were on disk but nothing used them, which looked like a partial revert. It was rebuilt from the session transcripts. `core_update_set_aside.set_aside()` now runs between the fetch and the checkout: tracked edits go into `git stash` (message "Set aside by Update <time>", logged at WARNING) and the update still lands; if the stash fails the update stops and changes nothing; if `git status` cannot be read it proceeds as before. Untracked files are not stashed. **To get edits back after an update: `git stash list`, then `git stash pop`.** Still: commit before pressing Update on a checkout you develop in. Pinned by `tests/positions/test_update_keeps_local_edits.py` (real git, local origin).
- **An unlinked install never showed UPDATE AVAILABLE, so it never heard of an update (2026-09-28, reported live on LAPTOP-255S7SSI).** A v6.11 installer copy (the build that shipped `tsconfig.tsbuildinfo`, entry above) cannot link with its own code, so its admin console row reads "no git checkout" for good. Its fix is in later code, which it only gets by updating once -- and nothing told it to: `check_for_update()` answers an unlinked install with `available: False, bootstrap: True` (no HEAD, no commit count), and the header badge read `available` alone. The header now shows the badge for `bootstrap` too: the install matched none of origin's newest 50 commits, so it is behind, and the popup's Update now is `apply_update()`, which links it. The popup shows the not-linked reason instead of "the commit list could not be read". No git (`bootstrap: False`) still shows nothing, since no button would work. **Installs already on v6.11 code do not get this until they update once**: push an update from the admin console, or press Update to Latest in their Settings > Update. Bootstrapper installs (2026-09-25 onward) are checkouts from the start and never reach this state. Pinned by `tests/api/routers/test_header_update_badge.py` and `UpdateBadge.test.tsx`.
- **A second sync-server start failed with `[Errno 10048]` while the first kept listening (2026-09-25, reported live).** `sync/server.py::init()` replaces `_instance` without stopping the old one, and the app starts a server at boot when `sync_server_enabled` is on, so "Make this node a VPS" on a machine already listening bound the port twice; the failure then stored the setting as off beside a live listener. `SyncServer.start()` now stops the server recorded in `_listening` first, and `stop()` cancels its heartbeat, stats and liveness loops (a stopped server could still send "Mac unreachable" alerts) and clears `_server_obj`. **`get_instance()` is deliberately NOT cleared on stop**: `sync_repo.should_generate_signals_here`, `orb_execute`, `open_trade`'s stand-down check and `remote_stats_facade` read "an instance exists" as "this is the VPS", and changing when that flips changes which node generates signals. `sync_controller.server_is_running()` now means "bound to the port" (`_server.is_listening()`), not "an instance was built". Pinned by `tests/core/test_sync_server_restart.py`.
- **"bad token": a kept token nobody could see, and a new one the running server ignored (2026-09-25, reported live).** The VPS kept its v0.61-era token (Make this node a VPS keeps an existing one so a paired machine is not unpaired), so no token was shown, and the certificate fingerprint went into the other machine's token box. Generating a new token under Node & updates would not have helped: `SyncServer` compares against the token it STARTED with (`self._token`), so a new one was refused until a restart. `cluster/node.generate_sync_token()` now hands the new token to the running server (`SyncServer.set_token`), which also makes a new token revoke the old one at once. The VPS section has a **New pairing token** button, the make-VPS note says when an existing token was kept, and the fingerprint is labelled as not the token (the client pins it by itself, TOFU). Pinned by `tests/core/test_pairing_token_reaches_the_server.py`.
- **Reconnecting the client reuses the stored token (owner, 2026-09-25).** `PUT /api/remote/client` with a blank token uses the one already stored (encrypted, `sync_remote_token_enc`), so Disconnect then Save and connect needs no re-paste. It used to refuse a blank token on the grounds that a stale one would look like a network failure; since the VPS's rejection reason reaches `last_error`, that no longer holds. Same host and port: `start()` only, NOT `configure()`, because `configure()` clears the certificate pin and a reconnect is not a re-pair. A new address saves it with the stored token. No stored token: still refused. Pinned by `tests/api/routers/test_remote.py::TestConnectingOut`.
- **Every risk setting syncs except a named per-node list (owner, 2026-09-25).** `_SYNCED_SETTINGS_KEYS` (now in `services/cluster/sync/synced_settings.py`, re-exported by `server.py`) had been grown one found gap at a time and was missing ~65 of ~118 columns; the Mac had 38 changes queued that the VPS silently dropped (setforget_lot_size, the give-back guard, every `lk_*` parsing switch, the HTF/entry-trigger/meta-label gates). The list is now complete and `PER_NODE_SETTINGS` holds the exceptions with reasons (only `trading_clock_offset_min`). It stays an explicit list because it is also the gate between a network proposal and SQL column names. `tests/core/test_sync_covers_every_setting.py` fails on any column in neither list, so the next new setting cannot be forgotten. The VPS now names the keys it will not apply (`MSG_SETTINGS_REJECTED.keys`) and the Mac drops exactly those from its queue; a reject without a list (older VPS, database error) keeps the queue. **Both nodes need this version**: an older VPS still drops the new keys. When the VPS runs it, the Mac's queued changes apply on the next reconnect, and the Mac then mirrors the VPS's values for every synced key it has no pending change for.
- **Expert Tunables now sync (2026-09-25).** `expert_params._forward_over_sync()` had called `propose_expert_params` since 2026-08-03 behind a `hasattr` guard, and no client or server ever had it, so tunables never left the node they were set on. `sync/_expert_params_sync.py` adds both halves in the Strategy Parameters shape (`MSG_EXPERT_PARAMS_PROPOSE` / `_STATE`, full snapshot, pending persisted as `sync_pending_expert_params`, carried in the welcome). Pinned by `tests/core/test_expert_params_sync.py`.
- **On every connect the Mac's settings win; they used to be overwritten by the VPS's (owner, 2026-10-14, reported live).** The Mac had been the active node, the VPS was reconnected, and the VPS did not take the Mac's settings (the trading schedule and strategies among them). `SyncClient._connect_once` mirrored the whole welcome snapshot DOWN over the Mac's database, and the only shield was the `_pending_*` queue, which holds only a change that went through a `propose_*` call and is not yet confirmed. A change that reached the database any other way, or whose queue was lost, was replaced by the VPS's older value, and the nodes then agreed on the wrong one. `_reconnect_baseline.ClientBaselineMixin._adopt_peer_state` now compares the Mac's own settings, channel strategy overrides, trading schedule, strategy parameters and expert tunables with the welcome snapshot, queues every difference as an ordinary pending proposal (held, persisted, re-sent until the VPS's snapshot equals it), and only then mirrors down, which skips what is queued. A connect that finds no difference queues nothing. **Two things stay VPS-to-Mac**, because only the node that trades can know them: `circuit_breaker_active_until` / `circuit_breaker_consec_losses`, and the schedule's `daily_target_resumed_day` (sent blank it would re-arm a goal the operator resumed past). **An empty local schedule, parameter or tunable snapshot is never sent**, so an install with nothing configured cannot blank a configured VPS. **Consequence the owner accepted:** an edit made on the VPS's own dashboard is replaced by the Mac's value at the next reconnect; change settings on the Mac. EA templates, channel setup and MT5 accounts were already pushed from the Mac on connect. Found on the live pair the same day: the Mac held `auto_regime_min_dwell_ticks` = 1 that the VPS lacked. Pinned by `tests/core/test_sync_reconnect_baseline.py`. **Not yet watched through a real reconnect.**
- **Still not synced, found 2026-09-25:** (1) ~~VPS-originated changes never reach the Mac.~~ Fixed 2026-09-28, see the next entry. (2) ~~A channel strategy of `template:<name>` names a template the VPS may not have.~~ EA templates sync Mac -> VPS since 2026-09-29, see "EA templates reach the VPS". The strategy-parameter preset library (`strategy_param_templates`) is still per-node.
- **The VPS reported the commit it had checked out, not the one it was running (2026-09-28, reported live).** The sync heartbeat's `commit` is `get_local_commit_sha()`, read from disk on every beat, so a VPS that pulled 949a7228 and never restarted reported 949a7228 while running the morning's code. The Mac's Remote tab said "in sync", and the badge said "VPS Status Unknown ... update it if this persists" about a VPS that was already updated: its old code sent no `trading_status`. The heartbeat now also carries `running_commit` (`_update_sync.running_commit()`, read on the first beat and kept for the life of the process; an unreadable first read is not cached), and `version_report` compares against it when present. A pulled-but-unrestarted VPS is therefore "not in sync", `restart_pending` is True, and Upgrade VPS (pull, then restart) is what clears it. A VPS that sends no `running_commit` is compared on `commit` as before. The unknown-status message now names a restart. Both nodes need this version before the check can see it. Why the VPS did not restart after its update was not known then: see the 2026-09-29 headless entry below. Pinned by `tests/core/test_vps_reports_the_commit_it_runs.py`.
- **A circuit breaker tripped on the VPS and the Mac's header said "Trading Active" (2026-09-28, reported live).** Two faults. (1) The badge (`risk/trading_status.badge`) read only the Mac's own database, and on REMOTE the Mac places no orders. (2) VPS-originated changes never reached the Mac: every `_forward_*_over_sync` asked `client.get_instance()` first, which never returns None, so on the VPS a breaker trip (a synced risk setting, `circuit_breaker_active_until`) was queued on a client that never connects. Now: the five forwarders ask `cluster/sync/role.listening_server()` first (a LISTENING server only, so a Mac that once pressed "Make this node a VPS" and stopped it still proposes); the VPS heartbeat carries `trading_status` (its own badge, read on the DB thread, null if unreadable); and on a node that hands its orders to the VPS (`open_trade`'s own test: `sync_remote_host` set and active trader REMOTE) the badge is the VPS's, labelled "VPS: ", with the pause time re-written in this node's clock. Link down or a VPS that sends no status is `unknown`, never the Mac's own state. `trading_controller.trading_pause_status` (header `pause`, the Dashboard's halt line, `/api/trading/halt`'s reason) follows the same rule, `source` "VPS". The dialog offers no Pause or Resume in that mode: both write the Mac's database, and a forwarded order goes out before the Mac's own pause check in `open_trade`. With the breaker now mirrored, the Mac's Settings > Diagnostics shows it and its reset proposes the cleared state to the VPS. **Both nodes need this version.** Not yet through a demo session. Pinned by `tests/risk/test_trading_status_on_a_paired_mac.py`, `tests/core/test_vps_edits_reach_the_mac.py` and `TradingStatusDialogVps.test.tsx`.
- **A paired Mac could be trapped on REMOTE with nothing trading; it can now take over without the VPS (owner's decision, 2026-09-25).** The VPS became unreachable; the header's LOCAL/REMOTE button is disabled while the link is down, and `take_over_locally` rightly refuses a paired peer it cannot reach (it may still be trading). So the Mac, view-only, could not be made to trade at all. The owner chose, from three options, an explicit forced take-over: `handover.take_over_without_peer()` (`PUT /api/node/active-trader` with `without_peer: true`), offered by the header ONLY when this node is REMOTE and the link is down, behind a checkbox confirming the VPS is off or its MT5 is closed. It is refused while the link is up, never a fallback inside `take_over_locally`, and there is no forced hand-back. The guarantee that closes the gap: **whenever this node is LOCAL and the sync link connects, `SyncClient.stand_down_peer_if_local()` stands the VPS down first**, alerting on Telegram if it will not. On the VPS, a repeated STAND_DOWN now merges into `stood_down_engines` instead of overwriting it with an empty list, or a later RESUME would restart nothing. **Residual risk, accepted by the owner:** a VPS that is running but unreachable (network cut, not powered off) trades alongside the Mac until it reconnects. Pinned by `test_handover.py::TestTakingOverWithoutThePeer`, `test_sync_client_stands_down_the_vps_on_reconnect.py` and `test_node.py`. **Not yet through a demo session.**
- **An update on Windows "just stopped" instead of restarting (2026-09-26, reported live).** `os_utils.restart_app` spawned a hidden, detached relaunch and exited 0, and `Setup & Start FOREX.bat` reads 0 as the user stopping the app: its window said "FOREX Trader has stopped", and the only way back was a copy with no window, no crash protection and its output in `restart.log`. Now the bat sets `FOREX_LAUNCHER=bat`, and a restart under it spawns nothing: it stops the server gracefully, `run.py` exits with `LAUNCHER_RESTART_EXIT_CODE` (42), and the bat relaunches in its own window with its five-crashes guard. Any other launch keeps the detached relaunch. The admin console's update path (`cluster/remote/_update._do_restart`) already exited 42 and still also spawns a detached copy; the single-instance lock settles that race. Pinned by `tests/utils/test_restart_under_the_launcher.py`.
- **A database holding both "GD Copy Engine" and "Reversal Engine" rows crash-looped startup (2026-09-26, reported live on the VPS).** `backfills._rebrand_source_names` renames the old name on every boot, and three of its tables (`channel_performance`, `channel_parser_config`, `channel_strategy_rec`) are keyed by that name, so the rename hit `UNIQUE constraint failed` -- an `IntegrityError`, which `execute_tolerant`'s fail-closed policy rightly does not swallow. It is now `UPDATE OR IGNORE`, and where the new name was taken the old row is then deleted in those three config tables only (owner, same day: remove the duplicate; trade history renames cleanly and is not touched). **How it came to hold both (found later the same day):** the Mac's channel-strategy sync sends a `'GD Copy Engine'` entry (the Mac's own database still carries the old name), and the VPS applies it -- `[SyncServer] applied channel strategy from Mac: {'GD Copy Engine': ...}` in the VPS log at 11:40:02. It was not a row at all: it sat in the Mac's resend queue (`sync_pending_channel_strategy`) from before the rebrand and was re-sent on every reconnect. `_pending_store._load_pending_channel_strategy` now drops a `'GD Copy Engine'` entry and saves the cleaned queue -- dropped, not renamed, because its stale 'conservative' would overwrite Reversal Engine's real strategy. Pinned by `tests/core/test_pending_channel_strategy_drops_the_old_name.py`. Pinned by `tests/migrations/test_backfills.py::test_a_database_holding_both_names_still_starts`.
- **The Mac's resend queue still held two channel-strategy entries the VPS could never confirm (2026-09-26, 22:29).** `'Gold Diggers 2.0'` (the pre-rename name of GOLD DIGGERS INSTITUTIONAL) and `'Gold Diggers Scalping'` (the Mac's third Telegram slot; the VPS has two). The Mac clears an entry only when the VPS's `MSG_CHANNEL_STRATEGY_STATE` echoes it, and the VPS builds that snapshot from its own configured channels, so neither was ever echoed: re-sent and re-applied on every reconnect. `_pending_store._settle_pending_channel_strategy` now also drops an entry for a channel the snapshot does not list at all (logged); one the VPS lists with a different value is still held. Pinned by `tests/core/test_pending_channel_strategy_the_vps_does_not_have.py`.
- **The app watchdog restarted engines a STAND_DOWN had stopped (VPS log, 2026-09-26).** Four stand-downs that day, each followed within 12 s to 5 min by `[AppWatchdog] Breakout engine not running — auto-restarting`, so RESUME found nothing to restart. `open_trade`'s gate still refused the trades. `app._signal_engine_watchdog_pass` now skips anything in `sync_stood_down_engines`. Pinned by `tests/runtime/test_app_watchdog_respects_stand_down.py`.
- **Two MSG_GIT_UPDATEs 3 s apart ran two updates at once on the VPS (2026-09-26, 22:27:57 and 22:28:00).** One's pycache sweep deleted a `.venv` cache the other was walking (`[WinError 3]`), and that exception skipped the EA deploy after it. `_update._apply_git_update` now ignores a repeat while one is in progress; `core_app_update._clear_pycache` skips `.venv`/`.git`/`node_modules`/`.claude` and tolerates a vanishing directory; the three post-update steps fail independently. Pinned by `tests/remote/test_update_runs_once_at_a_time.py` and `tests/positions/test_app_update_pycache_sweep.py`.
- **The nightly 22:00 event-loop stall was LoopMonitor's own asyncio debug mode (2026-09-26).** Debug mode builds a source traceback (an `os.stat` per frame's file, via `linecache.checkcache`) for every Handle and Task; each stat drops the GIL, and while a CPU-bound worker thread runs (the 22:00 Reversal Engine study's sweep) the loop waits for it back every time. Measured: 162 loop iterations in 3 s with debug off against 3 with it on; 15x slower even with no thread. Every sampled stall that night was in `linecache.py checkcache`. `loop_monitor.start()` no longer calls `set_debug(True)`; the sampler thread still names the blocking line, but asyncio's own "Executing <Task> took N s" lines are gone with it. Pinned by `tests/utils/test_loop_monitor_leaves_debug_mode_off.py`.
- **Latency timings read 0 on Windows (CI, 2026-09-26/27).** Python 3.11 on Windows (the VPS, the CI runner) backs `time.monotonic()` with GetTickCount64, ~15.6 ms steps, so a 2 ms trace gap and a 10 ms EA ping both measured 0.0, and Settings > Latency on the VPS would show every short hop as 0. `utils/latency_trace` and `ea_bridge/_link_probe` time with `time.perf_counter()`. Pinned on any platform (a frozen `monotonic`) by `tests/utils/test_latency_clock_resolution.py`. Use `perf_counter` for any interval under ~50 ms. **That fix missed three (2026-09-28, CI run 36343576570):** the VPS round trip (`cluster/sync/_latency_sync.probe_peer`, which measured 10 ms as 0.0), Telegram's round trip (`telegram/reader.api_round_trip`, the same) and `diagnostics/latency._timed`/`_loop_lag`. All now use `perf_counter`, and the same file pins each. The two tests that went red on CI were right and are unchanged: their fakes' `asyncio.sleep(0.01)` does spend ~10 ms of real time (the loop waits the full select timeout even when its clock resolution is 15.6 ms; checked by setting `_clock_resolution` on this Mac), so the 0.0 was the coarse clock and nothing else. They failed only on some runs because a 10 ms wait on a 15.6 ms clock sometimes straddles a tick.
- **The Mac's MT5 accounts and its demo/live choice reach the VPS, which switches to match (owner, 2026-09-26).** Found that day: the VPS's bridge was set up for demo account *480 while its MetaTrader and the Mac were on *592, because nothing had ever carried the Mac's accounts across -- the settings sync deliberately never carries credentials. `sync/_mt5_accounts_sync.py` adds `MSG_MT5_ACCOUNTS` (Mac -> VPS): login, password and server for each account the Mac has COMPLETE, plus `environment`; never the terminal path, which is per machine. Sent on every connect, after every credentials save (`PUT /api/settings/mt5`) and after a demo/live switch, before the Mac restarts. The VPS stores them first (`environment.switch` refuses an account with no saved credentials), then: on another environment it runs the same guarded `environment.switch` and restarts (Telegram alert); on the same one it rewrites the bridge file and `align_bridge`s the running bridge. A refusal comes back in `MSG_MT5_ACCOUNTS_ACK` and is alerted on the Mac. **Owner's choice for a mismatch found on reconnect (e.g. the Mac switched while the VPS was offline): the VPS switches to match**, including onto live. Its open positions on the account it leaves keep their broker-held SL/TP but are no longer managed by it. Pinned by `tests/core/test_mt5_accounts_sync.py`. **The live half needs the owner's own session.**
- **Every restart path now comes back under the Windows launcher (2026-09-26).** The Restart button, `/restartapp` and the demo/live switch go through `telegram/bot_infra.cmd_restart_app`, which had its own relaunch: under the launcher it exited 0 ("stopped"), and its hidden relaunch never ran -- `restart.log`: "ERROR: Input redirection is not supported", Windows' `timeout` refusing to run without a console, with the relaunch chained on it by `&&`. It now calls `os_utils.ask_launcher_to_relaunch()` (exit 42) under the launcher, headless mode exits with the requested code, and `delayed_relaunch_cmd` waits with `ping -n N 127.0.0.1` instead of `timeout` for the launches that still need a detached relaunch. Pinned by `tests/utils/test_restart_under_the_launcher.py`.
- **The header poll ran the Windows hardware fingerprint on the event loop, twice every five seconds (2026-12-10, admin console diagnostics).** `/api/system/header` reads `feedback_done` and `feedback_unread` (added with aa777af), and both call `is_licence_issuer_machine()`, which called `get_fingerprint()`: on Windows up to six `wmic` / PowerShell `Get-CimInstance` subprocesses (6-8 s timeouts each), run synchronously inside an `async def` route. Of the 9 clients online that day, 7 logged LoopMonitor stalls; on the three worst (DESKTOP-G0CFJDB, DESKTOP-2ISRLQ0, MSI) about 315 sampled stalls had the stack `_cim_field`/`_wmic_field < _compute_hash < get_fingerprint < is_licence_issuer_machine < completed_notices`, up to 41 s sampled and 94 s unsampled. **In the open build no licence is checked, so the only run-time job the fingerprint still has is "is this the admin server?"** -- the startup choice that keeps every other machine a client reporting to the console. `issuer._read_fingerprint()` now uses `fingerprint.machine_fingerprint()`, read once per process and never retried, so the header poll always agrees with startup and never shells out. An incomplete read is kept too: retrying it would bring the stall back on VPSes with a blank board serial. `get_fingerprint()` still reads fresh, for registration (`machine_id`, which the server signs licences with; pinned by `test_registration_carries_the_machine_id`) and a pushed licence. Pinned by `tests/licence/test_issuer_check_reads_hardware_once.py`.
- **Three smaller event-loop stalls from the same diagnostics, fixed the same day.** (1) The remote client's 60 s heartbeat called `_build_status()` inline in `_connect_loop`; it runs `git rev-parse` and, on the HTTP bridge, a blocking `urlopen(/health)` (up to 1.9 s). It is now `await asyncio.to_thread(_build_status, ...)`; pinned by `tests/remote/test_status_heartbeat_runs_off_the_loop.py`. (2) Every Telegram alert built a new `httpx.AsyncClient()`, which loads certifi into a fresh SSL context (up to 0.8 s). `utils/tls_context.py` builds one context, on a worker thread, and `alerts.py` passes it as `verify=`; verification is unchanged. Other `httpx.AsyncClient(` sites (AI provider, email, IP check, evidence runtime) still build their own and were not seen stalling; they can adopt it the same way. Pinned by `tests/telegram/test_alert_tls_context_is_built_once.py`. (3) The Reversal Engine's `pro_profile` stall is recorded in the engines domain.
- **The first start after an install opens the browser even on a VPS (2026-09-25).** Every Remote-role start skips it on purpose (event-loop stalls), and that rule is unchanged for restarts, updates and the keep-alive task. The installer writes `{app}\open_browser_once`; `run.py::_should_open_browser` honours it once, over both `--no-browser` and the VPS rule, and deletes it. Pinned by `tests/test_browser_after_install.py`.

- **The admin console's Up to date / Outdated badge was comparing clients against THIS Mac, not GitHub (2026-09-12, reported live).** A MacBook running the exact tip of `origin/main` was badged Outdated while its own header correctly showed no update. Two faults in `KeyGen/forex_admin.py::_build_updates_card`, neither in this repo: `remote_full = result.get("remote_sha") or local_full` substituted this Mac's own commit whenever `check_for_update()` returned an error dict (which carries neither sha), and `_last_github_sha` was set by `ui.timer(0.1, _refresh, once=True)` -- once per panel open -- while the client cards below it re-render every 15s and badge themselves against it, so a console left open across a push kept contradicting them. Fixed locally to `or ""` (an unknown head suppresses the badge rather than inventing one) plus a 120s refresh. **KeyGen is outside this repo and cannot be committed or pushed**, so that fix lives only on the owner's Mac -- see `forex-keygen-outside-the-repo`.

- **The admin-server/client decision is made from two filesystem facts, and a synced folder can flip a client into a server (2026-09-12, reported live).** `app.py::startup()` is `if _should_start_remote_server(): … elif _remote_client_enabled(config): …` -- server wins, so a machine that promotes itself never starts the client and can never appear in the console. `_should_start_remote_server()` is `LOCAL_ADMIN_AVAILABLE and password_is_set()`: the presence of `~/Documents/KeyGen/forex_admin.py` and a non-empty `USER_DATA_DIR/remote/admin_password.hash`, nothing more. `~/Documents` is inside the iCloud Drive container on the owner's Apple ID (Desktop & Documents syncing), so KeyGen lands on every Mac he signs into. A client MacBook was found listening on 8443 with its own `remote/tls.py`-shaped certificate (`CN=217.155.25.160`, SAN IP-then-localhost, generated 2026-09-09) while the console showed it offline; its dashboard port 8888 was closed only because `run.py::_resolve_bind_host` binds loopback. **The 2026-09-06 `is_remote_client` guard does not close this**: that marker is written on `MSG_WELCOME`, by the very code path the promotion stops from running, so a machine promoted before its first welcome can never write it. **Fixed the same day** by pinning the issuer to hardware: `config/licence/issuer.py::is_licence_issuer_machine()` compares `get_fingerprint()` against `ADMIN_MACHINE_FINGERPRINT` (the owner's Mac mini, `FOREX-349E9267-…`), overridable with `FOREX_ADMIN_MACHINE_FINGERPRINT` so a replaced admin Mac is recoverable. It leads BOTH definitions of "admin machine" -- `app.py::_find_admin_open_fn()` (and so `LOCAL_ADMIN_AVAILABLE`, and so the server) and `config/licence/guard.py::_this_is_the_admin_machine()` (the activation screen) -- because `tests/licence/test_admin_machine_can_relicense_itself.py::test_it_agrees_with_the_two_sources_it_replaces` exists to stop those two drifting, and it caught the drift the moment only one was changed. It lives under `config/licence/` next to `fingerprint.py`, not under `services/`, because `config/` is the bottom of the import stack and `guard.py` may not reach up. **Every fixture that builds "the admin machine" must now declare the fingerprint too**, or the test passes only on the owner's Mac -- four did, in three files. Pinned by `tests/licence/test_only_the_issuer_machine_is_the_admin.py`. Background: `docs/simon-handover/035-a-client-mac-promoted-itself-to-admin-server.md`.


- **`node_roles` is one exclusion expressed twice, and exactly one side must
  answer True.** `is_bot_command_authority()` decides who long-polls the
  Telegram bot token; two True answers is the 409-Conflict cycle where each
  side's `deleteWebhook` kicks the other. The VPS branch keys off
  `get_app_config("sync_server_enabled") == "1"` -- **the string**, since
  app_config stores text and an int `1` falls through to the client branch,
  finds no host and answers True unconditionally, which is the loop again.
  `tests/core/test_node_roles.py` asserts the pair-wide property directly for
  both switch positions rather than only the four branches.
- **`is_active_trader_node()` does NOT fail open, despite its docstring
  saying it does.** Both try blocks catch `ImportError` only, so a database
  error out of `get_active_trader()` propagates. Its caller wraps it, so the
  observed effect is the paid AI fallback being skipped -- fail-CLOSED, the
  opposite of what is written. Pinned by a test named for the mismatch. The
  sibling `is_bot_command_authority()` catches broad `Exception` and does fail
  open as described; the asymmetry looks unintended but changing an error path
  on a live gate was left as its own decision.

- **`_do_restart()` re-execs in place on macOS/Linux; only Windows spawns a
  relaunch child.** Every automatic restart -- licence activation, admin
  revoke, admin-pushed git update -- goes through it, and if it fails the app
  is simply gone: the process has already exited and the browser sits on
  "Licence Activated / Loading..." forever. The POSIX side used to spawn a
  detached `bash -c "sleep 3 && python run.py"` and hard-exit one second
  later, so the only route back was a grandchild that had to outlive its
  parent's session teardown, with its only diagnostics going to
  `restart.log`. On a fresh macOS install (2026-09-04) that lost -- approved,
  licence verified and stored, log ends on "Licence received — signalling UI
  then restarting", app never returned, user relaunched by hand. `os.execv`
  keeps the same PID, session, parent and Terminal window, and the port-8888
  socket is released by exec (Python sets close-on-exec on sockets), so
  nothing has to be waited out. `guard.py`'s "Activate Manually" button had
  always used execv here; the automatic path had not. Windows keeps
  spawn-then-`os._exit(_RESTART_EXIT_CODE)` because the bat launcher's loop
  reads that exit code and `os.execv` on Windows is a spawn-and-exit
  emulation that would hand it the wrong one. Pinned by
  `tests/remote/test_do_restart.py`.
- **The `/licence-activated` wait page polls a probe path, not `/`, and
  leaves via `location.replace('/')`, not `location.reload()`.** It is plain
  HTML with no socket.io so it survives the process dying underneath it, and
  its only job is to notice the replacement process and go there. It had two
  ways of failing that, both ending in the user relaunching by hand.
  (1) It polled `/` and navigated on the first 200 — but the process serving
  this page also serves `/` and answers 200 until it exits, and the guard
  navigates here, sleeps 0.6 s, then restarts, while the first poll fires
  800 ms after page load. ~200 ms of margin was the entire safety mechanism.
  `_ACTIVATION_PROBE_PATH` (`/licence-activated/probe`) is registered by
  `_show_registration_page` and nowhere else, so 200 means "still the
  activation screen" and 404 means "the app is up" — a distinction by
  construction rather than by timing. There is no catch-all route in the
  app, so the 404 is real. (2) It called `location.reload()`, but this page's
  URL is `/licence-activated`, which only the activation screen registers —
  so even when the timing worked, the reload re-requested a route the new app
  does not serve and landed on a 404. If the restarted process lands on the
  activation screen again the probe keeps answering 200 and the page keeps
  waiting, surfacing its manual link after ~10 s; that is deliberate, and
  better than silently reloading into the registration form. Pinned by
  `tests/licence/test_activation_wait_page.py`, which asserts over the script
  block with its `//` comments stripped — the comments there name the calls
  they warn against, so asserting over the raw document would only assert
  that the page agrees with its own prose.
- **The activation screen's "no licence yet" path is not an error.**
  `_show_error_and_exit("")` used to log `ERROR ... Licence check failed:`
  with an empty reason on every first install, one line after `enforce()`
  had already explained the same thing at INFO. The activation flow is the
  one part of this app a user watches in a terminal, so that line is what
  they point at when something else goes wrong. It now logs only when there
  is a reason, and the `nicegui` import moved below the `allow_register`
  branch (that branch never used it).

## The log file is shared by both checkouts (2026-09-20)

`~/Forex-Update` and `~/Forex-Gold` share one `USER_DATA_DIR` (rules/80), and
that includes `forex_trader.log`. Both apps append to the same file, so a
5-day export off this machine carries 1,494 lines naming `Forex-Update`
paths and 2,297 naming `Forex-React`, including NiceGUI's own stack traces.
(`Forex-React` was this checkout's folder name until the 2026-09-22 rename to
`Forex-Gold`; a log that old naturally carries the old path.)

Not filtered, deliberately: they are the same user, the same machine and the
same database, and a support bundle that hid half the machine's behaviour
would be worse. But it is why a line in an export can name a file that does
not exist in this checkout, and why "this app logged X" cannot be concluded
from the log alone -- check the module path.

It also cost a wrong diagnosis on the day it was found: ~14,000 lines
reporting two trades as "open in the database, and the broker has no record
of it" looked like a live reconciliation failure in this app. It was not.
The reconciliation throttle was working correctly -- ten WARNINGs in five
days -- and the rest were the BODY of its throttled DEBUG reports, kept by a
log filter that judged lines individually instead of records. See
`services/diagnostics/log_bundle.py`.


## The auto-restart watchdog is shared by both checkouts too (2026-09-21)

Same root cause as the shared log file, with teeth: there is **one** LaunchAgent
(`com.forextrader.watchdog`, in `~/Library/LaunchAgents/`) and one Windows task
name for both checkouts, because the label is fixed and the home directory is
shared. `core_autostart._launchd_plist()` bakes `repo_root()` into it at
`enable()` time, and `tools/watchdog.py` resolves its own `ROOT` from its own
file -- so the entry runs **whichever checkout enabled auto-restart last**,
at login and every 120s, with `--no-browser` so nothing visible happens.

Reported live 2026-09-21. A remote Mac was told to run the React checkout and
came up with the NiceGUI dashboard. The sequence:

1. `FOREX Start.command` kills whatever holds `:8888`, then does the first-run
   venv build -- minutes on a cold machine.
2. Inside that window the stale agent ticks, sees `:8888` down, and launches
   `~/Forex-Update/run.py --no-browser`.
3. The old app has a built venv, so it wins: it takes the single-instance lock
   and binds the port.
4. The new `run.py` reaches `_claim_single_instance()` and refuses -- correctly,
   loudly, into a Terminal window that then closes.
5. `localhost:8888` serves the old app, from a folder nobody launched.

`sync_from_setting()` could not repair this because it asked only whether an
entry EXISTS (`is_installed()`), which was true throughout -- so starting the
right app **re-armed the wrong one**. It now also asks
`points_at_this_checkout()`, which reads the installed entry back (the plist's
`ProgramArguments[-1]`; `schtasks /fo LIST /v`'s `Task To Run:`) and compares
the resolved path against `watchdog_script()`. A mismatch re-`enable()`s,
repointing the entry here and logging what it found. **An unreadable entry
counts as pointing here**, or a machine whose plist cannot be parsed would
reinstall the agent on every boot.

The other half is the race itself, closed in the launchers. **`FOREX Start.command`
and `Setup & Start FOREX.bat` now delete `data/watchdog.armed` before they do
anything slow**, mirroring what the stop scripts have always done. The app
re-arms itself through `sync_from_setting()` once it is genuinely up -- which
is also when it repoints a stale entry -- so the window that closes is exactly
the window in which the app is not up to re-arm. The cost, accepted: a launch
that fails for an unrelated reason leaves the machine unsupervised until
someone starts it by hand. Pinned by
`tests/core/test_launchers_disarm_the_watchdog.py`, which asserts the ORDERING
inside the four scripts, not merely that the string is present.

Two things this does NOT fix, both deliberate:

* Neither half runs until this checkout boots. On a machine already in the
  loop above, it never does, so the entry must be cleared by hand once:
  `launchctl bootout gui/$(id -u)/com.forextrader.watchdog`, delete the plist
  and `data/watchdog.armed`, then start the app you want.
* The armed flag and `watchdog.last_launch` live in the shared data dir, so
  either checkout's stop script still disarms the other's watchdog, and either
  one's Start script now does too. That is the existing intent-vs-entry design
  (see the module docstring), not a bug.

Pinned by `tests/core/test_autostart.py::TestTheEntryPointsAtThisCheckout`.
The module and the test are identical in both checkouts and must change
together (rules/80).


## Open questions

- `controllers/remote/` (licence-token issuance, admin authority) has limited tests — the largest known gap (see `docs/todo/refactor/stage0/OPEN_QUESTIONS.md`).
- The by-layer split of the websocket transports in `controllers/{remote,sync}` is "still to come".
- The installer's firewall rules use the live app's ports (8888/9000) while this checkout defaults the EA bridge to 9111 — not reconciled. (The UI port matches at 8888; the 8890 previously recorded here was never the default.)


## Updating this install (2026-09-20)

Three things about the update path, all found by using it:

* **`POST /api/node/update` is not a route.** Applying an update is
  `POST /api/node/update/apply`. The Settings button posted to the former and
  told the operator nothing, so the update it claimed to start never ran.
* **`GET /api/node/update` runs `git fetch`** and, when an update exists, a
  paid model call for the plain-English summary. Nothing polls it. The
  header's badge reads `system_ctl.cached_update_check()` instead — the last
  answer, refreshed behind the caller at most every ten minutes — and only the
  popup the operator opens asks for the summary (`include_summary`, default
  true; the Settings card passes false and lists the commit subjects, which it
  already has for free).
* **A check must look like it is happening.** It takes as long as a fetch
  takes, and a button with no visible state is indistinguishable from a dead
  one. That is precisely how this was reported.

The version string does not answer "am I on the current build?" — this app
self-updates by commit, and the string only moves when someone bumps it. Show
the installed commit against origin's.


## A standalone install could get stuck "stood down" (2026-09-20)

`get_active_trader()` **defaults to `remote_vps`**, on the sound reasoning
that a paired Mac must not assume it is in charge. On an install with no peer
at all, that default was a trap in two directions at once:

* it was **inert** for trading, because `open_trade`'s gate reads
  `if _host and get_active_trader() == TRADER_REMOTE_VPS` and there is no
  host, so the node traded normally while its own header said REMOTE; and
* it was **unreachable**, because the only control that clears it is Take
  over locally, which required a connected peer that does not exist.

`take_over_locally` now takes the local-only path when `_paired_host()` is
empty, which is the same question the order path asks. A **configured** peer
still has to acknowledge whether it is reachable or not: an unreachable peer
may still be trading the same account, and that guarantee is not weakened.
`_paired_host` treats an unreadable config as PAIRED for the same reason.

The default itself is unchanged. Changing it would mean revisiting
`test_the_active_trader_DEFAULTS_TO_THE_VPS`, which is a deliberate safety
pin, so an unpaired install still reads REMOTE until someone takes over once.


## An unreachable backend is not a signed-out operator (2026-09-21)

`AuthContext.refresh` caught every failure the same way and fell back to "no
session". A `fetch` that cannot connect throws a TypeError; the client throws
`ApiError` only when the server actually ANSWERED. Conflating them meant that
every restart put the login form in front of an install with auto-login on.

The two are now told apart, and the difference does double duty: while the
backend is unreachable the shell says it is reconnecting and keeps retrying,
and when it answers again the page reloads itself -- so restarting the app no
longer needs a manual refresh.

## The active-trader default, again: BOTH roles count (2026-09-21)

`get_active_trader()` now defaults to local on a standalone install. The first
attempt tested only `sync_remote_host`, which is the CLIENT half of a pairing.
A VPS never sets it -- it is the server, and its half is `sync_server_enabled`
-- so every VPS looked standalone, defaulted to local, and
`SyncServer.is_standing_down()` would have answered True and **stopped the VPS
trading altogether**. Caught by
`tests/core/test_sync_server_auth.py::TestStandDown::test_the_TRADE_GATE_FOLLOWS`,
which exists for exactly that. A standalone install is one that is in neither
role.

## The Local/Remote pair after the React port: an audit (2026-09-23)

Compared against `~/Forex-Update` (the NiceGUI app, which worked). The
cluster services (`services/cluster/**`), the settings forwarding in
`risk_settings_repo`, `schedule`, `strategy_params` and `channels/repo`, the
boot-time sync server/client start in `app.py` and the headless entry point
in `run.py` are the same code in both. Every gap was in the API and the
dashboard.

Fixed in this change:

- **VPS-opened positions were "untracked".** Both nodes trade one MT5
  account, so every position the VPS opens has no row on the Mac. NiceGUI
  looked each such ticket up in the sync heartbeat
  (`get_remote_open_position`); the port did not, so the Mac told the
  operator to close VPS trades in MetaTrader. `positions/live_view.py` now
  does the lookup and marks the row `remote`. Still `untracked`, still no
  `trade_id`, still not closable here.
- **The Remote tab read the link once.** "Save and connect" showed
  "connecting" for ever. It now re-reads every 3 s while open, and shows the
  VPS's CPU, memory, engines and EA state from the heartbeat.
- **MT5 terminal path per account** had no field. The bridge launches MT5
  from it when no terminal is running, which is a headless VPS after a
  reboot. `PUT /api/settings/mt5/terminal-path`, separate from the
  credentials so it needs no password and cannot blank one.
- **Wine prefix and Wine binary** had no fields, though the Backend hint
  pointed at "the bottle path below".

Still open, and why each was left:

- **The engines banner is wrong.** `ControlTargetBanner` says tunables other
  than the AI switch "have no route between nodes". False: ~50 keys in
  `sync/server.py::_SYNCED_SETTINGS_KEYS` are forwarded, including
  `bo_live_execution`, `re_live_execution` and `sg_live_execution`. An
  operator told a switch is local-only may flip live execution on the VPS.
  `EnginesPanel.test.tsx` pins the false sentence, so correcting it means
  changing a test: an owner call.
- **Bridge Start/Stop/Restart/Status and "Setup Bridge Dependencies"** are
  not on any screen. The watchdog restarts the bridge on its own
  (`runtime.start_bridge_process`), so nothing is stuck without them, but
  restarting the Wine session kills the MT5 terminal and the EA with it:
  `/safe-change` territory.
- **Save credentials no longer pushes them to a running bridge**, and there
  is no "Test connection". NiceGUI called `bridge.send_credentials`; the port
  writes only the bridge file, which takes effect on the next bridge start.
- **The Mac can restart and upgrade the VPS; it still cannot un-headless it.** (Upgrade added 2026-09-27, below.)
  Settings > Remote node > **Restart VPS** (owner, 2026-09-26) sends
  `MSG_RESTART_NODE`, and the VPS restarts exactly as `/restartapp` does,
  through `TradingRuntime.restart_app` (bot offset persisted, launcher hand-back,
  headless exit), then answers `MSG_RESTART_NODE_ACK {ok, note}`
  (`sync/_restart_sync.py`, `POST /api/remote/restart-vps`). It closes
  nothing; the confirmation counts the VPS's open positions from the heartbeat,
  because none is managed until it is back. **An older VPS has no handler and
  never answers**: the Mac times out after 10 s and says to update the VPS
  once. Update and headless-off still go through Telegram
  (`/headless`) or RDP. Pinned by `tests/core/test_restart_vps_over_sync.py`,
  `tests/api/routers/test_remote_restart_vps.py` and
  `RemoteRestartSection.test.tsx`.

Queued for the owner as
[043](../../../simon-handover/043-controlling-a-headless-vps-from-the-mac.md).

## An open-build install is admitted, not queued for approval (2026-09-23)

The licence gate was switched off on 2026-09-22 (`config/edition.py`), but the
admin server still treated every unknown client as a registration request:
Approve/Reject buttons on Telegram, and a client retrying every ~20 s until
somebody pressed one. The first install from GitHub did it 160 times over two
and a half hours.

Now the client's registration says `licence_required` (the value of
`edition.licence_required()`), and a registration saying the boolean `False`
is admitted by `remote/_admission.py`: listed in Remote Clients with
subscription "Open source", one Telegram with no buttons ("New install"), and
nothing left pending. On its next connection the hello path welcomes it like
any approved client.

- **Admission is not a licence.** Nothing is signed, and the record stores no
  `machine_id`. That second part is load-bearing: `resign_all_licences` runs on
  every console start and signs a key for every approved client that HAS a
  machine id. Pinned by `test_resigning_every_licence_does_not_issue_it_one`.
- **Only the open build.** A missing field, `True`, or anything but the boolean
  `False` goes through approval as before. That is every licensed build and
  every build older than this change, including the one that prompted it.
- **Revoked stays revoked.** A revoked token is not re-admitted by itself.
- **Both intake paths.** The server takes a registration in its own message
  and as a follow-up on the connection that was just told `invalid_token`. The
  check sits in the condition of each queueing branch, which is why the
  queueing code is still in `server.py`.
- **The admin server has to be running this code.** The change is on the
  server's side. A server running `~/Forex-Update` still prompts.

## Stalls and latency: the 2026-09-24 audit

Measured from 14 days of logs, MetaTrader's own logs and live timings. The
dashboard API answers in 1–60 ms and the bridge in 1–2 ms. What was slow:

- **A backtest froze the whole process**: 86 s twice, 35 s three times. The
  route called the walk inside `async def`. Each heavy step is now
  `asyncio.to_thread`, so the loop keeps running, slower, because of the GIL.
- **The ORB chart** (1.8 s at 08:15, and on every dashboard ORB refresh) is
  drawn on a worker thread, and with matplotlib's object API rather than
  pyplot. pyplot's figure registry is global and not thread-safe, and the two
  callers can draw at once.
- **The Reversal Engine retrain.** See the engines domain file.
- **The 22:00 signal-scanner stall (1–7 s nightly) is still unattributed.**
  The scanner does ~200 synchronous DB calls a cycle, and the worst stall
  (4.9 s) sits just under `busy_timeout=5000`. That suggests a write waiting
  on a lock, but the DB is WAL and it is unproven. `LoopMonitor` now finds out:
  a sampler thread reads the loop thread's stack while it is stuck, and the
  warning says `blocked in: file:line fn < caller ...`. Read the first 22:00
  warning after this ships before changing the scanner.
- **The bot token was in the local log** on every getUpdates poll (httpx logs
  full URLs). `run._SecretScrubber` now scrubs every record before any handler
  writes it. The 2026-09-12 fix only scrubbed the diagnostics upload.
- **Broker execution got slow from the week of 14 Sep.** p90 went from
  0.2–1.1 s to 7–9 s on the demo server, with the median unchanged. That is
  outside the app. `python -m tools.order_latency_report` reads it from
  MetaTrader's logs. Its effect on EA opens is
  [045](../../../simon-handover/045-a-slow-broker-fill-leaves-a-trade-unmanaged-for-25-seconds.md).
- Not changed: asyncio debug mode stays on (`loop_monitor.start`) for
  slow-callback attribution. It records a creation traceback for every task,
  which has a cost; the stack sampler may make it unnecessary.

## Settings > Latency: where a signal's time goes (2026-09-26)

Owner request: see if and where delays are hurting. Spec:
`docs/todo/006-latency-checker.md`. Two checkers, each a list of hops:

- **Telegram signal -> MT5**: Telegram post (msg.date) -> arrival -> queue ->
  buffer -> scanner pick-up -> parse + decide -> order confirmed. Stamped by
  `utils/latency_trace` (t0..t8), keyed by Telegram message id.
- **Signal generator -> MT5**: Breakout `created_at` -> execution start ->
  order confirmed; Reversal from execution start only (its creation-to-trigger
  gap is price reaching the zone, i.e. market time, not delay). The polling
  waits built into the engines (60 s analysis cycle, 5 s trigger check) are
  stated beside it, read from the engines' own constants.

**Run check** adds live, read-only probes: event-loop lag, DB worker round
trip, bridge health, a fresh tick, the EA's ping->pong, one Telegram
`help.getNearestDc`, and the broker's own execution times from the terminal
logs (`services/diagnostics/broker_exec_log.py`, which
`tools/order_latency_report` now imports). When paired, the Mac<->VPS round
trip and the VPS's own report ride on the EXISTING ping/pong (`probe_id` in
the ping; `sync/_latency_sync.py`). An older VPS answers a plain pong and
the tab says to update it. The VPS stamps its half of every forwarded order
(`fwd:<signal_id>`, pipeline `forwarded`).

Things worth knowing:

- **The stamps sit in the callers, never inside `open_trade`,
  `open_trade_from_signal`, `EABridge.open_trade` or the close path.** So the
  "order" hop is one number (gates, sizing, EA/bridge, broker fill, ack).
  Splitting it needs stamps inside the order path: owner sign-off.
- **The first stamp of a stage wins.** `scan_messages` re-reads the whole
  buffer every pass, so `t6_scanning` used to be overwritten on every rescan,
  which moved "pick-up" after the order and made "decide" negative.
- The first hop (Telegram post -> arrival) is +/-1 s: Telegram stamps whole
  seconds and this machine's clock is not Telegram's. Negative values clamp
  to 0.
- Traces are in memory (1000, oldest quarter dropped) and reset on restart.
  Persisting them is an open decision in the spec.
- First real reading, this Mac, 2026-09-26: VantageMarkets-Demo executed 742
  orders in 7 days with a median of 0.22 s, p90 12.6 s, worst 84.9 s, 145
  over 5 s. That is the broker, not this app, and it dwarfs every hop we own.

## Upgrade VPS, and are both nodes on the same commit (2026-09-27)

Settings > Remote node > **Upgrade VPS**, beside Restart VPS. The Mac sends
`MSG_UPDATE_NODE`; the VPS runs `core_app_update.apply_update(restart=True)`,
the same call as its own Settings > Update (fetch + force-checkout
origin/main, pip, pycache sweep, EA deploy, restart). It acks AT ONCE
(`MSG_UPDATE_NODE_ACK`) because the update takes minutes and ends in a
restart that drops the link; a failure before the restart follows as
`MSG_UPDATE_NODE_RESULT` and is shown on the tab as the last update's error.
One at a time: a second request while one runs is refused
(`sync/_update_sync.py`, `_updating`). An older VPS has no handler: the Mac
times out after 10 s and says to update it once by other means.

The status heartbeat now carries `commit` (full SHA) and `git_version`, so
`GET /api/remote/versions` compares the two nodes. A VPS that sends no
commit is **unknown, never "out of sync"**. Controllers:
`vps_update_controller.py` (its own file: `sync_controller.py` sits at the
200-line controller ceiling). Pinned by `tests/core/test_update_vps_over_sync.py`,
`tests/api/routers/test_remote_update_vps.py` and `RemoteUpgradeSection.test.tsx`.

## "VPS unknown" while connected: an older build, now said so (2026-09-28)

The Remote tab read "VPS unknown ... (not connected, or an older version)"
while the VPS was connected and trading. It ran bcd8c92, from before e613be5
put `commit` in the heartbeat; the admin channel's record
(`remote/allowed_tokens.json`, `commit_sha`) had the real commit. A connected
VPS without a commit and no link need different fixes, so
`_update_sync.current_version_report()` now returns `remote_reason`
(`reported` / `older_build` / `not_connected`) and the line names the fix:
update the VPS once from the admin console or its own Settings > Update, after
which Upgrade VPS works from the Mac. **Nothing updates a VPS on its own**:
"Setup & Start FOREX.bat" never pulls, so a reboot comes back on the same
commit. The Upgrade button's timeout text said "update it once by Telegram";
there is no Telegram update command, and it now names the two real routes.
Pinned by `tests/core/test_version_report_says_why_unknown.py` and
`VersionLineReason.test.tsx`.

## Upgrade VPS on a headless VPS never restarted; "not in sync" now says why (2026-09-29)

**A headless node pulled and kept running the old code.** Upgrade VPS ends in
`os_utils.restart_app`, which spawns the relaunch (or asks the launcher for
exit 42) and then stops the process with `shutdown_ui()`. Headless mode
registered no stopper, so that was a no-op: the process kept running and the
relaunch met the single-instance lock. `/restartapp` (and so Restart VPS)
never had the gap, because `bot_infra._delayed_app_shutdown` calls `os._exit`
itself in headless mode. This is the likeliest answer to the 2026-09-28 "why
did the VPS not restart after its update" above. `run._run_headless` now
registers `_stop_headless_on_request`, which ends its wait (thread-safe), so
the normal shutdown runs and run.py exits with the requested code. Pinned by
`tests/test_headless_stops_for_an_upgrade.py`. It takes effect on the VPS only
after one restart onto a build that has it: until then, Upgrade VPS then
Restart VPS.

**"Not in sync" read as "the upgrade did not take" when the Mac was ahead.**
Upgrade VPS pulls origin/main. On 2026-09-29 the Mac ran two unpushed commits,
the VPS was on origin/main (`restart_pending` false: it had restarted), and
the tab still said "the nodes run different commits". `version_report` now
carries `origin_commit` (this checkout's last-fetched `origin/main`, no
fetch), and the line says which side is behind: push first, Upgrade VPS, or
Restart VPS for a pulled-but-not-restarted VPS. Pinned by
`tests/core/test_version_report_names_unpushed_commits.py` and
`VersionLinePushFirst.test.tsx`.

**The Restart/Upgrade notes never cleared.** They now clear once the link has
dropped and come back (`settings/hooks/useNoteUntilPeerReturns`), with
`Notice`'s timeout and dismiss button as the fallback. Pinned by
`RemoteNotesClearWhenBack.test.tsx`.

## A stand-down must not persist an engine as user-stopped (2026-09-28)

Found on the owner's VPS over WinRM. At 2026-09-25 23:19 a STAND_DOWN called
the Reversal Engine's `stop()`, whose default `persist=True` writes
`re_user_stopped=1`. The next RESUME restarted nothing, and every start since
logged "Reversal Engine skipped (user manually stopped)": three days with the
engine off and no one had chosen it. `_handle_stand_down` now calls
`stop(persist=False)` (falling back to `stop()` for engines without the
argument). A VPS already in that state needs the engine started once: the
Remote Node page now has Start/Stop per engine, routed through
`/api/engines/running`. Bounce is gone from the heartbeat (`_sub_engines`) and
from that page. Breakout's start/stop still persists nothing
(`bo_engine_enabled` is read at startup, never written).

**Reaching the VPS.** WinRM over HTTPS on 5986 with client-certificate auth
(`~/Documents/FOREX.nosync/.claude_winrm`, CN=forex-mac-admin); SSH on 22
takes no key from this Mac. pywinrm is not a project dependency: use a
scratch venv. The app runs from `C:\Users\Administrator\AppData\Local\FOREX
Trader` and its database is the per-account
`%APPDATA%\ForexTrader\data\forex_trader_demo_26004592.db`.

**The VPS has no EA templates** (2026-09-28): `ea_trade_templates` is empty in
both of its databases, and templates are not synced, yet its channels and the
Reversal Engine trade `template:30 TP1 SL50 and Trail`. Rows opened that way
carry no TP levels, so a restore after an EA reconnect re-adopts the position
with no ladder. Ticket 2103965158 ran from 4122.29 past every template TP
untouched. Answered 2026-09-29, next section.

## EA templates reach the VPS, and a missing one refuses the order (2026-09-29)

Measured on the VPS that morning: 38 trades on `template:30 TP1 SL50 and
Trail` since 07:43 on 09-28, **0 partial closes**. 18 reached the template's
TP1 (+$4); 15 of those closed at breakeven or +$0.35 and 3 at a loss, two of
them after +$18 and +$20. `open_trade` found no template, and sent the order to
the EA with none, so the EA had no ladder to run. Owner's decision: "always
sync the templates to the VPS and refuse missing-template orders".

- **Sync** (`sync/_ea_templates_sync.py`, `MSG_EA_TEMPLATES`, Mac -> VPS). The
  Mac sends its whole library in the export shape on connect, within 5 s of any
  change and every 10 min regardless. Change is a digest of the library, not a
  hook per writer: templates are written by the Templates page, the EA panel,
  presets, rename and import. The VPS writes only what differs, through
  `save_ea_template`. **It keeps templates the Mac did not send**: an extra one
  never un-ladders a trade, while deleting one a VPS channel names would refuse
  that channel's orders. So a template deleted or renamed on the Mac lingers on
  the VPS under its old name. A VPS-side edit is overwritten by the Mac's copy
  on the next send. No ack; a lost send repeats on reconnect. **Both nodes need
  this version**: an older VPS ignores the message.
- **Refusal** (`broker/template_presence.py`, called beside
  `template_blocked_by_stale_build` in `open_trade`). A `template:<name>` order
  whose template this node lacks, or whose library cannot be read, raises
  before the EA is asked, and alerts on Telegram at most once per template per
  30 min.
- `open_trade.py` and `sync/client.py` are both at exactly 800 lines after
  this. The next line added to either needs an offsetting shrink.

Pinned by `tests/core/test_ea_templates_sync.py` and
`tests/trading/test_missing_template_refuses_the_order.py`. **Not yet through
a demo session.**

## Engine names, QuickEdit and the heartbeat's git call (2026-09-28, evening)

- **One engine, two names.** The registry, `/api/engines/*` and
  `remote_control` call it `reversal`; the sync server's `_sub_engines`, and
  so the VPS heartbeat, call it `reversal_engine`. Nothing mapped them, so the
  VPS's Reversal engine could not be started from the Mac at all: the Remote
  tab posted `reversal_engine` (400 "Unknown engine") and the Signal Generator
  tab's `reversal` reached the VPS as "unknown engine: reversal". Now
  `registry.canonical()` maps the heartbeat name at the API, the sync server
  maps `reversal` via `_ENGINE_ALIASES`, and `/api/engines/state` reports the
  peer's heartbeat in Remote mode (`remote_control.engines_running`) instead
  of this node's stood-down copies. A near-miss name is still refused.
- **Windows QuickEdit freezes the app.** Selecting text in a console window
  suspends every write to it; the console log handler runs on the event-loop
  thread, so the loop stops. Two VPS stalls of 13.7 s and 15.5 s were both
  sampled inside logging `emit` and each dropped the EA link. `run.main()`
  turns QuickEdit off (`utils/win_console.py`); Edit > Mark still selects.
  Likely cause, not proven: nothing records a selection.
- **The heartbeat read git on the loop.** `heartbeat_fields()` and
  `running_commit()` run `git rev-parse` every 3 s beat; one spawn stalled the
  VPS 4.9 s after boot. Both now run in `asyncio.to_thread`.
- **Engine settings do reach the VPS.** Every Signal Generator switch is a
  risk-settings column and is proposed to the peer on write; the VPS logged
  "applied settings from Mac: {'htf_bias_asian_exempt': 0}" at 20:44. The
  Signal Generator banner said "no route between nodes", stale since the
  2026-09-25 completion of `SYNCED_SETTINGS_KEYS`. With the owner's approval
  (2026-09-29) it now says a saved switch is sent to the remote node, and
  `EnginesPanel.test.tsx` pins that instead.

## Telegram and the engines run on the node that trades (2026-09-29)

Owner: when the VPS is active it reads and parses Telegram itself, because it
is nearer the broker; the Mac only edits the settings. Spec:
`docs/todo/010-telegram-parses-on-the-active-node.md`.

- **Telegram follows the active trader, whatever `centralized_signal_gen_enabled`
  says.** `scan_messages` no longer reads `should_generate_signals_here()`; it
  asks `node_roles.is_active_trader_node()`. The other node runs
  `signals/standby_record.py`: pure parsers, one `vantage_tg_signals` row with
  status `standby`, no order, no alert, no AI call, no CLOSE ALL/RISK FREE/SL
  adjustment, no edit handling. A separate path, not flags through the
  pipeline, because nearly every step of that pipeline can act. The row also
  stops a backlog firing on hand-over: the promoted node's dedup probe sees it.
- **The engines were generating nowhere with centralized mode off.** Breakout,
  Reversal and Trend PA each returned at `is_remote_node()` on the VPS
  unconditionally, and the Mac's orders were refused by open_trade's stand-down
  gate. All three now ask `node_roles.engines_generate_here()`: the active VPS
  when centralized is off, the Mac (forwarding) when it is on, the Mac in Local
  mode. Exactly one node answers True in every mode (pinned). It fails CLOSED.
  The research timers (`is_remote_node()` in research, study_schedule,
  excursion_sweep, meta_label_schedule) are unchanged and still Mac-only, so
  **models trained on the Mac reach the VPS only through the manual model
  snapshot upload.**
- **Channel set-up now reaches the VPS**: `sync/_channel_setup_sync.py`
  (`MSG_CHANNEL_SETUP`, answered with `MSG_CHANNEL_SETUP_ACK`). Slot channels,
  `channel_parser_config` and the Logic Keywords lexicons, sent like the EA
  templates (connect, change by digest, every 10 min). The VPS writes what
  differs, selects and starts a slot's listener when its channel differs or
  has stopped, and never clears a slot or removes a config the Mac did not
  send (a Mac never logged in to Telegram sends no slots). One bad part refuses
  the whole payload. The answer shows on Settings > Remote node.
- **Two more trading switches ride the same message (2026-09-29, after
  ticket 2108608418 traded from a channel switched off on the Mac):** channel
  pauses set by hand (`channel_performance` rows with `manual_override = 1`;
  a scorecard auto-pause is not sent, each node pauses from its own results)
  and the news blackout (four `config.yaml` keys, so the settings sync never
  carried it; validated against `news_calendar._IMPACT_SETS` and its 0-240
  minute clamp, written with `save_to_yaml`). A Mac that omits a part leaves
  it alone, and the ack names only the parts sent, so an older Mac or VPS
  still interoperates. Pinned by
  `tests/core/test_channel_setup_sync_pauses_and_news.py`.
- **Still per node after that audit:** `trade_pause_until` (the bot's /pause,
  owner undecided whether it should cover both nodes), the strategy-parameter
  preset library, and `vantage_fee_settings`.
- `client.py` is at the 800-line ceiling: the new loop cost one line, offset by
  folding one import line. `test_ea_templates_sync` pins the literal
  `self._ea_templates_sync_loop()` call in `_connect_once`, so the loops are
  started there side by side, not through a helper.
- **Not yet through a demo session.** Nothing here has run against the
  owner's VPS.

## Feedback: customer install to owner (2026-10-03)

The **Feedback** button after the About tab opens a popup (feature request,
bug, general feedback). It is not a tab: it opens over the current screen.

The path, and why each step is there:

- `POST /api/feedback` -> `feedback_controller.submit` -> `services/feedback/service.py`.
- **A customer install** writes the entry to `remote/feedback_outbox.json` and
  the remote client sends `MSG_FEEDBACK` (flush after WELCOME, and again on
  each server ping). The entry leaves the outbox **only on `MSG_FEEDBACK_ACK`**,
  so feedback written while the admin server is unreachable is delivered on
  the next connection rather than lost. The hooks live in
  `cluster/remote/_feedback.py` because `server.py` is LOC-baselined.
- **The issuer machine** (`is_licence_issuer_machine`) records the entry
  directly, without the socket.
- **The server** (`_feedback.handle`) stores it in `remote/feedback.json`,
  keyed on the sender-generated id, then announces it by Telegram and email
  (`feedback/notify.py`). Each channel is tried independently, store first, so
  a down channel never loses the entry. A repeat id is acked but not announced
  again. A malformed entry is acked too, or the client would resend it on
  every connection for ever.
- **The admin console** (`~/forex-admin`, `api/feedback.py`) lists the store and
  flips `status` open/completed. It imports `services/feedback/store.py`, the
  same way the fleet routes import the remote server, and 503s elsewhere.
- Email uses the existing Settings > Email configuration; with none
  configured the Telegram alert and the console entry still happen and the
  log says the email was not sent.

**Telling the sender it is done (2026-11-16).** Marking an entry Completed
shows the sender a "Feedback noted and completed" popup. It is a pull, not a
push, because the server has no way to address "whoever sent entry X":

- `submit` also records the id on this install's sent list
  (`remote/feedback_sent.json`, `feedback/sent.py`), issuer included.
- On each server ping `_feedback.flush` sends `MSG_FEEDBACK_ASK` with the
  awaiting ids; the server answers `MSG_FEEDBACK_DONE` with the ones its store
  has as `completed` right now. Ids are random uuid4s, so an install can only
  learn about its own feedback. Completed then reopened before the next ping
  is never reported.
- The issuer's own feedback never crosses the wire, so `completed_notices`
  checks its awaiting ids against the local store instead.
- The notices ride `/api/system/header` as `feedback_done` (no new poll);
  Close posts `/api/feedback/notices/{id}/seen`, which drops the row, so it
  shows once. A later reopen-and-complete does not show it again.
- Hooks in `client.py` and `server.py` stayed one line each (`CLIENT_TYPES`,
  `SERVER_TYPES`): both files are LOC-baselined.
- Tests that call `service.submit` must redirect `sent._PATH` too, or they
  write the real data directory. `tests/feedback/conftest.py` does it for that
  folder; anything else calling `submit` needs the same.

**The owner's new-feedback alert (2026-11-17).** On the admin node the title
bar shows "N NEW FEEDBACK" until the owner reads it:

- Gated twice: the frontend renders it only when `useAdminConsole` says the
  console is mounted, and `service.unread_count` returns 0 off the issuer.
- `store.add` writes `read: False`. Only an explicit `False` is unread, so
  entries stored before the alert existed do not light it up on upgrade.
- The header carries the count only (`feedback_unread`); the entries are
  fetched when clicked, because a message can be 4000 characters and the
  header is polled every 5 s.
- Opening the popup marks exactly the ids it showed (`POST
  /api/feedback/inbox/read`), so feedback arriving meanwhile keeps the alert
  lit. Read is not Completed: that switch stays in the admin console, and the
  console's `FeedbackRow` model ignores the extra field.

**Reply email (2026-11-18; required since 2026-12-04).** Owner's call to
make it required. `service.submit` refuses a blank one, after the message and
kind checks so a blank message still says so. Only the local submit path
enforces it: feedback relayed from other installs goes through `receive`, so
an older version that sends no reply address is still stored, never dropped.
The address overwrites `email` on the entry rather than
adding a field: the admin console's `FeedbackRow` keeps only known fields, so a
new one would never reach it without a forex-admin change. The stored
licence email is not kept when one is typed. `email_service.send_email` has
no Reply-To, so the alert email links the address as `mailto:` instead. The
router passes `email` to the controller only when given; the model defaults it
to "" so a body without one gets the service's reason, not a 422. Shape check
only (`service.reply_email`).

## Reversal has two names, and the wire keeps the old one (2026-09-28)

The engine registry (`services/engines/registry.py`) and the Signal Generator
tab call Reversal `reversal`. The sync wire has always called it
`reversal_engine`: `SyncServer._sub_engines()`, the heartbeat's `engines`, the
stood-down lists, `signal_gen_stats` and the `MSG_ENGINE_CONTROL` comment in
`sync/protocol.py`. `remote_control._send` forwarded the registry name as it
was, so every Remote-mode Start/Stop for Reversal from the Mac was acked
`unknown engine: reversal` and the tab said "The remote node refused". Found
by reading the code; reproduced by the new test before the fix.

The translation is at the wire boundary, in one table:
`protocol.ENGINE_WIRE_NAMES`, applied by `protocol.engine_wire_name()` inside
`SyncClient.send_engine_control`. `remote_control` still hands the client the
registry name (as `tests/services/cluster/test_remote_control.py` pins). **The
wire key is not renamed**, because a VPS on an older build knows only
`reversal_engine`. A name missing from the table goes out unchanged, and a
peer that does not know it refuses it with nothing started. The ack echoes the
wire name back; nothing on the Mac reads the ack's `engine`. Pinned end to end
(router, remote_control, the real client, the real server dispatch and its
real `_sub_engines` keys) by
`tests/api/routers/test_engine_control_wire_names.py`.

## The LAN-discovery scan never runs from a public address (2026-10-12)

The remote client tries the admin server's UDP beacon, then (`client.py`,
`_scan_lan_for_server`) TCP-probes every host on its local /24 for port 8443,
then falls back to the WAN address. On a VPS the adapter carries the public
address itself (`38.253.124.25/23` on the owner's), so that "local /24" is the
hosting provider's other customers. With the admin server unreachable, the
scan ran on every retry, about 76 seconds apart: roughly 3,000 connection
attempts between 15:52 and 16:12 UTC, the provider's security systems cut the
VPS off the network (SSH, WinRM and RDP included), and an outbound 8443 block
stayed in place until the scan was fixed.

`_lan_scan.is_scannable()` now gates the scan: only a private or loopback
address is swept, and a public, empty or unparseable one is not. The beacon and
the WAN fallback are untouched. Pinned, with the real scan and a probe counter,
by `tests/remote/test_lan_scan_stays_on_private_networks.py`.

**Still open:** a VPS on a *private* provider network (an RFC1918 address)
would still sweep its /24, and the scan is not rate-limited. The 10.30.17.85:443
attempt the provider reported is not in this repo or the VPS's app log; its
source is unidentified. The reason the VPS could not reach the admin server on
217.155.25.160:8443 (it had been failing with `WinError 121` since at least
2026-10-12 00:02) was not diagnosed.

## A launch ran pip every time, and a source-only release stopped the VPS (2026-11-05)

The VPS rebooted unexpectedly at 14:42 (System events 41 and 6008; cause not
known) and the app did not come back: `Setup & Start FOREX.bat` failed on
`cryptg`, whose 0.6.1 release of 2026-11-04 has a source archive and no wheels,
so pip tried to compile it with no Rust on the machine. 0.6.0 was installed and
working the whole time.

The requirements hash should have skipped that install, and did not: an
unescaped `)` in an `echo` closed the `if DO_INSTALL` block early, so **the
install ran on every launch**. cmd.exe confirmed it on the VPS with a probe
script. Each restart was also moving every unpinned package to its newest
version. **In a `.bat`, a `(` or `)` in text inside a parenthesised block must
be written `^(` and `^)`.**

The launcher now escapes that line and sets `PIP_PREFER_BINARY=1`, as does
`FOREX Start.command`, because a first install or a requirements change still
runs `--upgrade` and would otherwise hit the same release. Pinned by
`tests/core/test_launcher_dependency_install.py`.

`Stop FOREX.bat` and `Windows Uninstall.bat` have the same unescaped `)` in
`echo` lines inside blocks and have not been changed.

**A VPS with no listener on 8888 is not necessarily down.** The log line "FOREX
Trader started on port 8888" prints in headless mode too, where
`headless_mode_enabled = 1` in the account database means no web UI at all.
