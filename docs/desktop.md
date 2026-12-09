# Standalone installation and background services

Install the package for your platform from [GitHub Releases](https://github.com/abnormalus/Epub-Voice-Reader/releases).
You need an existing Calibre library folder containing `metadata.db` and at
least one EPUB. The reader needs internet access on first run to download
and verify the Kokoro files. The downloads total about 340 MiB and are reused.

## Windows x64

Run `Epub-Reader-Windows-x64.exe`. The installer asks for the Calibre folder.
You can leave it blank and choose the folder on first run. The optional
**Run Epub Reader in the background when I sign in** task starts the reader
without opening a browser. If the background task is running, visit
`http://127.0.0.1:8085` directly. Otherwise, open Epub Reader from Start.

Settings, model files, and logs are kept under
`%LOCALAPPDATA%\Epub Reader`. The app itself defaults to
`%LOCALAPPDATA%\Programs\Epub Reader`.

## macOS

Open the Apple Silicon (`macos-arm64`) or Intel (`macos-x64`) DMG and drag
**Epub Reader** to Applications. Open it and enter the Calibre folder when
the browser setup page appears. Find the processor type in **About This Mac**.

Local data and logs are under `~/Library/Application Support/Epub Reader`.
The app opens `http://127.0.0.1:8085` by default.

The installers are not publisher-signed or notarized. Your operating system
may display a security prompt. Verify the download against `SHA256SUMS.txt` in
the release before running it, and follow your organization’s software policies.

## Change settings

Open the gear on the library home page, then **Access and sign-in**.
You can change the library folder, use private loopback access, or configure
HTTPS with an owner username and password. See the
[public access guide](public-access.md) for certificate and network details.
To quit a standalone instance, use **Stop reader** on the same page.

The private standalone listener is available only on the host computer.
To use a different private port, start the executable with
`--port 8185` or another available port. In public mode, the standalone
listener uses the port from the configured HTTPS address.

## Run in the background

### Windows services

For startup after sign-in, select the installer’s optional background task.
For an actual Windows service that starts without a desktop login,
use [WinSW](https://github.com/winsw/winsw). Point its configuration at the
installed `Epub Reader.exe` and pass `--no-browser`. For example, in WinSW 3:

```xml
<service>
  <id>EpubReader</id>
  <name>Epub Reader</name>
  <executable>C:\Users\Alice\AppData\Local\Programs\Epub Reader\Epub Reader.exe</executable>
  <arguments>--no-browser</arguments>
  <env name="READER_DATA_DIR" value="C:\Users\Alice\AppData\Local\Epub Reader"/>
</service>
```

Replace the example paths. Configure the service to run as a dedicated or
normal user with access to the application files, data directory, and library.
Use the UNC path for a network library because a Windows service may not
inherit logged-in drive mappings. Stop any existing desktop instance before
starting the service. Use an elevated terminal to install and start it with
`winsw install epub-reader.xml` and `winsw start epub-reader.xml`.

### macOS background agent

For startup after sign-in, save this as
`~/Library/LaunchAgents/net.epubreader.app.plist` after installing the app
in Applications:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "https://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>net.epubreader.app</string>
  <key>ProgramArguments</key>
  <array>
    <string>/Applications/Epub Reader.app/Contents/MacOS/Epub Reader</string>
    <string>--no-browser</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
</dict>
</plist>
```

Stop any existing desktop instance, then run:

```sh
launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/net.epubreader.app.plist"
```

To unload the agent, use `launchctl bootout` with the same domain and path.
For startup before login, an administrator can install a system LaunchDaemon
with an explicit non-root `UserName` and a `READER_DATA_DIR` owned by that user.
The service account must also be able to access the Calibre library.
