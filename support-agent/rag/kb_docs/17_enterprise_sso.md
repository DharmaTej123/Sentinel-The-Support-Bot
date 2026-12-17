---
title: Enterprise SSO and SAML setup
category: technical
---
Enterprise plans support SSO via SAML 2.0, compatible with Okta, Azure AD, Google Workspace, and OneLogin as identity providers. Setup requires exchanging metadata between your IdP and Cloudnest -- your account manager will provide the Cloudnest SP metadata URL and ACS URL. Once configured, you can enforce SSO-only login for your organization, disabling password-based login entirely. SSO configuration changes should be tested with a non-admin test account before enforcing organization-wide, since a misconfiguration can lock out all users simultaneously.
