# The Italy box

An old laptop in Turin that stays plugged in on the housing-complex LAN. Every account tab
and the Android phone send their traffic through it, so TikTok, YouTube and Instagram always see
the accounts being used from Italy, where they were made and where the money gets paid out.

## How it works
- **Tailscale** joins the laptop, your brother's PC and the phone into one private network.
  Nothing is opened to the internet. No port forwarding, and the housing router needs no changes.
- The **phone** uses the laptop as a Tailscale *exit node*, so all phone traffic comes out in Italy.
- The **account tabs** in ClipperLocal use a small SOCKS5 proxy on the laptop. It only listens on
  the Tailscale address, so nobody outside your Tailscale network can reach it.
- ClipperLocal checks the box before every post. If the traffic isn't coming out in Italy, the
  crew doesn't post. It pauses and tells your brother instead.

## Setup (about 15 minutes)
1. On the laptop (Windows), double-click **`INSTALL Italy box.bat`** and click *Yes* when Windows asks for admin permission.
   Log in to Tailscale with **your** account when the browser opens.
   (Linux laptop: `sudo bash setup-italy-box.sh`.)
2. It prints an address like `socks5://100.x.y.z:1080`. Keep it.
3. In the Tailscale admin page (login.tailscale.com/admin/machines), open the laptop -> *Edit route settings*
   -> tick **Use as exit node**. Also turn off *key expiry* for the laptop, so it never logs out.
4. Invite your brother (*Users -> Invite*). He installs Tailscale on his PC (`setup.ps1` already does this) and logs in.
5. On the **Android phone**: install Tailscale, log in, then *Exit node -> the laptop*. Also turn on
   *Settings -> Network -> VPN -> Always-on VPN* for Tailscale, so the phone never goes out directly.
6. In ClipperLocal: *Settings -> Italy box proxy* -> paste the address, then press **Check**. It should say `IT`.

## Keep it healthy
- Leave it plugged in. The script turns off sleep, and closing the lid is fine.
- Windows Update can restart it. The proxy starts again by itself at boot.
- If the box goes offline, autopilot stops posting and nothing gets posted from Turkey by accident.
- Your friend's laptop only gets used as a network relay. Nothing else is stored on it.
