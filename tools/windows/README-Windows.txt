STEEL YIELD - WINDOWS TEST BUILD
================================

Starting it
-----------
1. Unzip the folder somewhere of your own, e.g. Documents\Steel Yield App.
   Keep everything in the folder together.
2. Double-click "Steel Yield.exe".
   - Windows may say "Windows protected your PC": this build is not code-signed.
     Click "More info", then "Run anyway".
   - The first time, Windows asks whether to install a certificate for
     "localhost". Click Yes. It is this PC's own certificate, made on first
     start; it lets Edge and Chrome open the app over HTTPS without a warning.
     If you click No, the browser warns once instead: choose Advanced, then
     continue to localhost.
3. Your browser opens on https://localhost:8780. A black console window stays
   open while it runs; close it to stop Steel Yield.

First start
-----------
The first person to open it creates the admin account (10+ character
password). Admins add other users under Settings > Users; each new user
picks their own password at first sign-in.

Two-factor sign-in
------------------
Click your name at the top right > Set up two-factor. Add it to an
authenticator app (Microsoft Authenticator, Google Authenticator, 1Password...)
by choosing "enter a setup key", then type the 6-digit code. Keep the ten
recovery codes somewhere safe: each signs you in once if the phone is lost.
An admin can require two-factor for everyone under Settings > Users.

Where things are kept
---------------------
Quotes, the database, rates and the certificate: Documents\Steel Yield Quotes.
Nothing is sent anywhere: the app only listens on this PC (localhost).

Not in this build
-----------------
DWG files: they need LibreDWG's dwg2dxf, which is not included. DWG shows as
unavailable; save DWGs as DXF instead.

If something goes wrong, copy the text in the console window and send it back.
