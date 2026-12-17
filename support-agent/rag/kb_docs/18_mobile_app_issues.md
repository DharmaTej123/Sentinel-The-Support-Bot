---
title: Mobile app sync and login issues
category: technical
---
If the mobile app shows "sync paused" persistently, check that background app refresh is enabled for Cloudnest in your phone's system settings -- iOS and Android both restrict background network activity by default for apps that haven't been opened recently. If you can't log in on mobile despite correct credentials, confirm the account isn't restricted to SSO-only login (Enterprise accounts), as the mobile app currently requires an additional one-time setup step for SSO accounts, done from Settings > Mobile Access on the desktop or web app first.
