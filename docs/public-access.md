# Private network or public access

By default, Epub Voice Reader runs in **Private network** mode. It serves
your library without an app sign-in, so use this mode only on a trusted LAN
or VPN. The app does not change your firewall, router, or Docker networking.

For internet-facing use, choose **Public with sign-in**. You configure HTTPS
on your server, then create one owner account in the reader. The owner can
use a password and optionally link a Google account. Public mode blocks the
library, covers, audio, bookmarks, and progress until sign-in succeeds.

## Ports

| Port | Where | Use |
| --- | --- | --- |
| `8080` | Inside the reader container | HTTP connection from the host or reverse proxy |
| `8085` | Default Docker host port | Private LAN/VPN access, or a loopback-only proxy upstream. Change **Web UI port** in Unraid or `READER_PORT` in Compose if it is already in use. |
| `443` | Public HTTPS reverse proxy | Internet-facing reader URL |
| `80` | Reverse proxy, when needed | HTTP redirects and some certificate challenges |

## Use the reader's built-in HTTPS

In **Preferences → Access and sign-in**, choose **Public HTTPS with sign-in**,
enter the HTTPS address, upload a PEM certificate chain and its matching
unencrypted PEM private key, and create the owner username and password. Use a
certificate your clients already trust. The reader verifies the hostname,
validity period, and key match before it restarts. For example,
`https://reader.example.com:8443` listens on port `8443` in the standalone app.
In Docker, the reader listens on container port `8080`; map the HTTPS host
port to that container port. Leave `READER_PUBLIC_URL` unset for this mode.
For Docker, first configure a private `READER_SETUP_TOKEN` so only an
authorized operator can change settings. Complete initial setup over loopback
or a trusted LAN/VPN before making the port reachable from the internet.

The reader can serve imported certificates, but renewal is up to the operator.
Upload the replacement certificate and key when they are renewed, or use a
reverse proxy that handles renewal automatically.

## Use an HTTPS reverse proxy

1. Choose a DNS name, such as `reader.example.com`, and configure your
   HTTPS reverse proxy to serve it. For example, if Caddy runs on the host
   and the reader publishes only to loopback, use:

   ```caddyfile
   reader.example.com {
       reverse_proxy 127.0.0.1:8085
   }
   ```

   Caddy can obtain and renew the certificate for a qualifying public DNS
   name. See [Caddy's HTTPS prerequisites](https://caddyserver.com/docs/automatic-https).
   If your proxy runs in Docker, connect it and the reader to the same private
   Docker network, use the reader container name and port `8080` as the
   upstream, and omit host port publishing on the reader. This also avoids
   conflicts on the Unraid host. Only the reverse proxy should receive
   internet traffic.

2. Set these container variables. In the Unraid Docker editor, add the
   `READER_PUBLIC_URL`, `READER_TRUST_PROXY`, and `READER_SETUP_TOKEN` variables.
   For the loopback Compose example, set these in `.env`:

   ```dotenv
   READER_BIND=127.0.0.1
   READER_PORT=8085
   READER_PUBLIC_URL=https://reader.example.com
   READER_TRUST_PROXY=1
   READER_SETUP_TOKEN=
   ```

   Fill in `READER_SETUP_TOKEN` with a random value, for example the output
   of `openssl rand -hex 32`. Keep it in the server settings. With plain
   Docker, pass the variables with `--env-file` and use
   `-p 127.0.0.1:8085:8080` for a host-local proxy. In Unraid, configure the
   container so only your proxy can reach its upstream port. Enable
   `READER_TRUST_PROXY=1` only when one trusted proxy connects to the reader
   and sets the forwarded scheme and client address.

3. Restart the container and visit the configured HTTPS address. The
   initial screen asks for the setup token and a username and password.
   Creating the owner account disables first-time setup. You can remove
   the setup token from the container configuration after that.

4. Open **Preferences → Access and sign-in** to change the password, manage
   Google sign-in, or confirm the active access mode. Preserve and back up
   the `/data` mount. It contains the owner account, password hash, bookmarks,
   and progress in separate SQLite files. Restrict filesystem access to this directory.

## Optional Google sign-in

1. In Google Cloud, set up the consent screen and create a Web application
   OAuth client. Add the callback for your public hostname as an authorized
   redirect URI, for example
   `https://reader.example.com/auth/google/callback`. If the app is in Google
   testing mode, add the account you plan to link as a test user.
   [Google OpenID Connect setup](https://developers.google.com/identity/openid-connect/openid-connect)
2. Set `READER_GOOGLE_CLIENT_ID` and `READER_GOOGLE_CLIENT_SECRET` in the
   container and restart. Store the secret only in your server configuration.
3. Sign in with the owner password, open **Preferences → Access and sign-in**,
   and select **Link Google account**. Only that linked account can use
   Google sign-in. The local password remains available for recovery.

Google sign-in requests only identity and email verification. The reader
does not retain Google access tokens. If you unlink Google, the reader
invalidates its existing sign-in sessions.

## Check your configuration

Use a private browser window to visit your HTTPS URL. Confirm that you see
the sign-in page and that a direct book URL also requires sign-in. Test
the owner password before linking Google. If you moved from an HTTP LAN URL
to a different HTTPS origin, add a fresh home-screen shortcut for the HTTPS
site. Browser-local preferences and recent books belong to their origin.
