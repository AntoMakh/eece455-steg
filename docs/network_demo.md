# Network demo

One computer runs the Python server and stores the accounts, messages, files,
and optional diffusion model. Other devices open that computer's address in
their browsers. Each person creates an account on the same server. Both can
hide, send, analyze, and recover messages.

## Same Wi-Fi or a personal hotspot

From the repository root on the host computer:

```powershell
.\Start-Lackrypt.ps1 -Lan
```

If needed, select the Python environment where the project is installed:

```powershell
.\Start-Lackrypt.ps1 -Lan -Python C:\path\to\python.exe
```

The Python equivalent is `python web/server.py --lan`. It listens on IPv4
interfaces and prints HTTPS addresses, including an address such as
`https://192.168.1.9:8000/`. Choose the host's Wi-Fi adapter address. The host
and the other device must both open that same address. `127.0.0.1` refers to
the device on which it is entered.

LAN mode creates a self-signed HTTPS certificate under `data/local/tls/`.
Browsers show a certificate warning until it is trusted. Check that the IP
is the host's address before accepting the demo certificate. If the browser
requires it, install/trust `lan-cert.pem` on the client. Keep `lan-key.pem`
on the host. Browser LSB encryption requires HTTPS, including on Wi-Fi.
Certificates are reused while valid and regenerated when network addresses
change. A different certificate may need to be trusted at university.

For a certificate already trusted by your devices, use:

```powershell
.\Start-Lackrypt.ps1 -Lan -TlsCert C:\certs\cert.pem -TlsKey C:\certs\key.pem
```

Keep the terminal and host computer running. If Windows Firewall blocks the
connection, permit the demo port from the local subnet. An administrator can
create a limited rule with:

```powershell
New-NetFirewallRule -DisplayName 'Lackrypt LAN demo' -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8000 -RemoteAddress LocalSubnet -Profile Any
```

Remove that optional rule after the demo with
`Remove-NetFirewallRule -DisplayName 'Lackrypt LAN demo'`.

If another device cannot open the address, first try
`https://HOST-IP:8000/api/health`. Both devices need access to the same network,
and a VPN or Wi-Fi client isolation can interfere. AUB Wi-Fi must be tested
on site. A personal hotspot or an HTTPS tunnel is another demo route.

## Free HTTPS tunnel

[Cloudflare Quick Tunnels](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/)
can publish the local service at a temporary HTTPS address without an account
or domain. Install `cloudflared` and run:

```powershell
cloudflared tunnel --url http://127.0.0.1:8000
```

Copy the actual HTTPS address printed by that command. Stop any previous
Lackrypt server, then start it in a second terminal using that exact address:

```powershell
.\Start-Lackrypt.ps1 -PublicUrl https://YOUR-ADDRESS.trycloudflare.com
```

Every participant opens the HTTPS tunnel URL. This uses a browser-trusted
certificate and works between different networks when the tunnel is reachable.
The laptop still runs the server and diffusion inference. Keep both terminals
open. If the tunnel URL changes, restart Lackrypt with the new `-PublicUrl`.
Only explicitly configured addresses pass the server's Host and Origin checks.
HTTPS sessions receive Secure cookies. CSRF and participant access checks
also apply to network sessions.

[Tailscale Funnel](https://tailscale.com/docs/features/tailscale-funnel) is another
HTTPS tunnel option. Configure its exact public URL with `-PublicUrl` as well.
Always-on hosting can be considered separately. This app persists its SQLite
database and attachments on disk, so a host with ephemeral storage needs a
different storage setup.

## Two-device checklist

1. Open the same HTTPS server URL on both devices and create separate accounts.
2. Complete Learn on each account, open Chats, and select each other.
3. Send text in both directions. The open conversation should update in about
   two seconds without a page refresh.
4. Hide a short secret with LSB in Studio. Send the exported PNG in chat and
   send the recovery key in a separate message.
5. On the second device, use Reveal on the received file, paste the key, and
   check that the recovered message matches exactly.
6. Lock or background the second device, send another message, and return to
   Chats. It should catch up. Disconnect/reconnect Wi-Fi and check again.

## Automated verification

Install the `browser-benchmark` extra, then run:

```powershell
python experiments/browser/verify_network_chat.py --browser-executable 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
```

The check starts a temporary HTTPS server, opens two independent browser
processes through a LAN IP, creates temporary accounts, verifies live messages
in both directions, deliberately stalls a poll, and verifies catch-up. It sends
another message while the receiver is offline and checks reconnection. It sends
an LSB PNG, checks identical received bytes, and decrypts it in the receiver's
browser. This checks application behavior on one computer. The physical
two-device checklist checks the actual Wi-Fi and client certificate setup.

Chat updates run every 1.8 seconds in an active conversation. Read requests
time out after ten seconds so a stuck request releases the polling guard.
Returning to the tab or reconnecting also triggers synchronization. Sends
have a separate sixty-second timeout. If a send times out, check the thread
before resending because the server may already have saved it.
