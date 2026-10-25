# Optional: disable automatic sleep

Choose this procedure when the user wants an unattended host to remain awake. This option changes power policy; reading the skill does not enable it. Screen blanking, screen locking and system sleep are different: retain locking and normal display power saving unless requested otherwise.

## Inspect first

Record `systemctl --version`, the active desktop/session users (`loginctl list-sessions`, then `loginctl show-session SESSION -p Name -p Type -p Desktop`), and existing overrides:

```bash
systemd-analyze cat-config systemd/sleep.conf
systemd-analyze cat-config systemd/logind.conf
systemctl is-enabled sleep.target suspend.target hibernate.target hybrid-sleep.target suspend-then-hibernate.target
```

A nonzero `is-enabled` exit or missing target is a result to interpret, not a reason to run sleep. Check each relevant desktop account; an SSH shell may not be the active desktop user's settings session.

## Apply the authorized policy

Back up files and record the prior mask state before editing. Do not overwrite an existing administrator drop-in. On systemd 240 or later, an administrator-owned file such as `/etc/systemd/sleep.conf.d/90-unattended-no-sleep.conf` can contain:

```ini
[Sleep]
AllowSuspend=no
AllowHibernation=no
AllowHybridSleep=no
AllowSuspendThenHibernate=no
```

For a policy that must also reject explicit sleep requests, mask the existing sleep targets. This is stronger than disabling idle sleep: use it only when that host-wide scope is authorized. `disable` alone does not block a target requested by another unit.

```bash
sudo systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target suspend-then-hibernate.target
sudo systemctl daemon-reload
```

Do not use `--now`, stop user sessions, restart logind, or reboot merely to apply this configuration. Inspect later drop-ins for overrides. For logind-managed inactivity, set `IdleAction=ignore` in a separate administrator drop-in if currently configured to sleep. Lid and power-button behavior is a separate choice, especially on laptops: change `HandleLidSwitch*` or `HandlePowerKey*` only when included in the request. Do not restart logind over an active remote session just to reload it; report a pending reload when needed.

### GNOME session

In the **actual desktop user's** session, record the existing values and set the applicable power source to do nothing on inactivity:

```bash
gsettings get org.gnome.settings-daemon.plugins.power sleep-inactive-ac-type
gsettings set org.gnome.settings-daemon.plugins.power sleep-inactive-ac-type 'nothing'
```

If battery-powered operation is also in scope, independently record and set `sleep-inactive-battery-type` to `nothing`. Do not change battery policy by assuming an AC-powered server request includes it. Check `gsettings writable` / `gsettings range`; managed dconf settings can override user values. A successful call as root does not prove the desktop user's policy changed. Inspect the display manager's login-screen policy separately if sleep occurs before login.

### KDE Plasma session

Use System Settings → Power Management → Suspend Session and disable idle suspension for the authorized AC/battery profile. Plasma 6 stores these settings in `powerdevilrc`; older releases use different layouts. Inspect the installed PowerDevil schema/version before scripting keys, rather than copying another release's key names. Display blanking is independent and can remain enabled.

## Verify and undo

Read back the merged system configuration, existing target mask states and the actual desktop user's values. Compare journal suspend/resume entries over the previous idle-trigger interval. Report configuration verification separately from an observed idle interval; do not claim the latter until it has elapsed, and do not shorten the user's existing interval just to obtain a pass.

To undo, restore the recorded desktop values, restore/remove only the drop-in created by this run, and remove only masks created by this run. Preserve pre-existing masks and administrator policies. Reload systemd's unit configuration and read back the result. Do not blanket-unmask targets that were already masked.

Sources: [systemd sleep configuration](https://www.freedesktop.org/software/systemd/man/latest/systemd-sleep.conf.html), [GNOME power keys](https://teams.pages.gitlab.gnome.org/Websites/help.gnome.org/system-admin-guide/logout-automatic.html), [Plasma Power Management](https://docs.kde.org/stable_kf6/en/powerdevil/kcontrol/powerdevil/).
