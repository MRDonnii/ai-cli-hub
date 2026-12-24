# Privacy Policy for AI CLI Hub Browser Extension

**Last updated:** December 24, 2026  
**Extension version:** 1.3.0

## Summary

The AI CLI Hub browser extension connects **only** to the self-hosted AI CLI Hub server that you explicitly configure and pair with. The extension developer does not run a central service for this extension, does not collect telemetry or analytics, and does not sell, rent, or share your data with any third party.

## 1. Network Communication

By design and verified in the extension source code:

- The extension makes **no** network requests before you enter your hub address and approve the connection.
- Once paired, all HTTP requests and WebSocket connections go exclusively to the single AI CLI Hub server origin that you chose (`https://` or `http://`, and `wss://` or `ws://` for local network setups).
- The extension contains **no** third-party trackers, advertising SDKs, analytics scripts, crash reporters, external fonts, or remotely hosted code.
- The extension side panel sets `referrer` to `no-referrer` and locks its Content Security Policy to `script-src 'self'` and `style-src 'self'`.

## 2. Data Processed by the Extension

Depending on the features you choose to use, the extension transmits the following data **only to your own AI CLI Hub server**:

- **Pairing information:** During initial pairing, the extension sends a short browser label (such as "Chrome on Windows" or "Edge on Mac") and a cryptographic pairing proof to your hub. Your hub issues an authentication token after you confirm the matching pairing code on your hub.
- **Conversations and attachments:** Messages you type, files or images you attach, and conversation metadata retrieved from your hub so the side panel stays in sync with your hub.
- **Voice dictation (optional):** Only when you click the microphone button, audio from your microphone is encoded locally as short WAV segments and sent to your own hub (`/api/browser/voice`) for speech-to-text transcription. Microphone access is never used in the background.
- **Page content you share or approve (optional):**
  - When you click to attach the current page or selected text, the visible text, title, and URL path of that tab are added to your message to your hub.
  - When you explicitly approve browser control for a conversation, the extension can read visible text, click, type, navigate, or take screenshots **only** on tabs and websites you have approved.
- **Activity log:** During approved browser control, short summaries of actions taken (timestamp, site hostname, and action such as "Opened page" or "Clicked button") are sent to your hub so you can review them in Settings. Text typed into input fields is intentionally masked and never recorded in the activity log.

## 3. Built-in Privacy and Safety Protections

The extension enforces local technical safeguards before any page data leaves your browser:

- **Blocked sensitive domains:** Online banking, national eID portals, government self-service sites, tax portals, pension and insurance portals, payment processors, cryptocurrency exchanges, and password managers are blocked locally (`spaerret.json`) and cannot be read or controlled by an agent.
- **Secret and payment redaction:** Password inputs, one-time verification codes (OTP), and Luhn-valid payment card numbers are blocked from reading and writing in `side.js`, and sensitive fields and third-party iframes are visually covered before any screenshot is captured.
- **Minimal, revocable permissions:** The extension has no host permissions when installed. Website permissions are requested only when needed and automatically returned to the browser when a temporary session ends.
- **Immediate stop controls:** Browser control stops automatically when you click Stop (in the panel, on the page, or in the browser banner), drag a tab out of the agent's tab group, lock your screen, remain inactive for 30 minutes, or lose connection to your hub.

## 4. Local Storage on Your Device

The extension stores the following settings locally in your browser using `chrome.storage.local` (restricted to `TRUSTED_CONTEXTS` so web pages cannot access it) and `chrome.storage.session`:

- Your configured AI CLI Hub address, hub display name, and pairing token.
- The ID of the last opened conversation in the side panel.
- The list of websites you explicitly chose to "always allow" (if any) and your prompt preference.
- Short-lived session state (such as recently stopped chats), cleared when the browser closes.

## 5. Your Self-Hosted AI CLI Hub and AI Providers

The extension itself never contacts any AI vendor directly. However, your own AI CLI Hub server may forward messages and attached page content to the AI models or providers that **you** have configured on your hub. Data handling by your server and your chosen AI providers is governed by your own server configuration and those providers' privacy policies.

## 6. Data Retention and Deletion

- You can disconnect the extension at any time under **Settings -> Kobl browseren fra**. This deletes the stored hub address, pairing token, and saved site permissions from the browser, revokes granted host permissions, and notifies your hub to delete the browser pairing.
- You can clear the browser action log at any time from Settings.
- Uninstalling the extension removes all locally stored extension data from your browser.

## 7. Compliance with Store Policies

The use of information received from browser APIs adheres to the Chrome Web Store User Data Policy, including the Limited Use requirements, and the Microsoft Edge Add-ons Developer Policies. User data is never sold, never used for advertising, and never transferred to third parties.

## 8. Contact

For questions about this privacy policy or the AI CLI Hub extension, please open an issue in the AI CLI Hub project repository or contact the maintainer listed on the extension's store page.
