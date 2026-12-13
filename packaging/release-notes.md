Free and open source (AGPL-3.0). Runs on your own computer; nothing is sent anywhere unless you choose it.

## Install in one line

**Windows** (PowerShell):

```powershell
irm https://raw.githubusercontent.com/Metis-Aegis-LLC/OMEGA-AI-for-All/main/install.ps1 | iex
```

**Linux (x86-64) and macOS (Apple Silicon)** (Terminal):

```sh
curl -fsSL https://raw.githubusercontent.com/Metis-Aegis-LLC/OMEGA-AI-for-All/main/install.sh | sh
```

Both download the file for your system from this release, check it against `SHA256SUMS.txt`, and install it
for you only: no admin rights, nothing that starts by itself.

## Or download a file

| System | File |
|---|---|
| Windows 10/11, 64-bit | `Omega-Lab-Setup.exe` |
| macOS, Apple Silicon | `Omega-Lab.dmg` |
| Linux x86-64 | `Omega_Lab-x86_64.AppImage` or `Omega-Lab.flatpak` |

The apps aren't code-signed (that costs money). The one-line installers avoid the warnings; with a downloaded
file, Windows may say "Windows protected your PC" (choose **More info → Run anyway**), and macOS may say the
app "can't be opened" (right-click it → **Open**, or System Settings → Privacy & Security → **Open Anyway**).

Asking an AI agent to install it for you? Point it at
[AGENT-INSTALL.md](https://github.com/Metis-Aegis-LLC/OMEGA-AI-for-All/blob/main/AGENT-INSTALL.md).
