# OGMi · Let GPT and Gemini review each other’s work

**Already paying for ChatGPT and Google AI? Why are you still doing all the legwork, shuttling messages back and forth?**

**Would you rather skip a full multi-agent setup like Orca or T3 Code?**

You copy a proposal from Codex to Gemini, explain the project again, and paste the feedback back into Codex. Two revisions later, Gemini is still looking at the first draft.

OGMi connects **Codex** and **Antigravity CLI (`agy`)** on Windows. Ask GPT and Gemini to write independently and review each other’s drafts, or ask Gemini a separate question in a desktop bubble.

**Sign in through each official client.** OGMi needs no password or additional API key. The two-model workflow requires no multi-agent framework deployment, relay service or local model download.

Windows x64 · Chinese interface · 3.8.0-beta.1　｜　[简体中文](README.md) · [Installation](#installation) · [Privacy](PRIVACY.md)

## Send this directly in Codex

> Use OGMi. Each of you should write a proposal independently, then review each other’s work. If checkout times out, should the client retry three times?

![Two drafts. Codex suggests reusing a request ID and Gemini suggests checking order status first.](docs/community-drafts.png)

*All screenshots use the [Sample Cart project](examples/sample-cart/README.md) and simulated replies. Try the same question yourself.*

**What did the review catch?** A status check can return nothing while the first write is still in progress. Retrying then can create a second order. Checking the request ID alone also leaves a question open. What if a client reuses the ID for a different cart?

That gives you a concrete test. Drop the response after the server creates the order, then retry twice in parallel. **One checkout must produce exactly one order.**

<details>
<summary>See the two reviews</summary>

![The reviews flag concurrent retries and conflicting cart contents for the same ID](docs/community-review.png)

</details>

## Just want Gemini’s take?

With the workbench running, focus a local Codex conversation and press **Ctrl + Alt + G**. The bubble sends only what you type by default. Preview any code or conversation excerpts before sharing. Return selected lines to Codex or leave the discussion in the bubble.

<img src="docs/community-bubble.png" alt="The GPT dragon girl and Gemini catgirl in the bubble, with a progress bar and text-only input selected" width="380">

<details>
<summary>Preview the evidence and see what each mode sends</summary>

![Inspect individual items before sending them for a blind review](docs/community-preview.png)

| Mode | What Google receives |
| --- | --- |
| 仅发输入框 · Text only | Your text in a fresh conversation |
| 智能选择 · Suggested context | Copies you approve. The latest exchange is suggested. Project sampling and images require your choice |
| 独立盲审 · Blind review | Selected requirements and evidence. Your question, files or images could still reveal a conclusion |
| 先盲审再对照 · Review then compare | Up to two requests. The second includes the initial assessment and selected comparison material |
| Independent drafts | The shared brief first, then the brief and both drafts for review |

</details>

Each draft stays hidden from the other participant until both are ready. The original Codex conversation keeps its prior context. Select **交回 Codex** to edit a response before saving it to the local inbox and clipboard. Direct submission requires a separate choice. Check the destination thread first.

## Installation

Use **Windows x64, Python 3.11 x64 and PowerShell 7**. Make sure `python` is on your path. Sign in separately to [Codex](https://developers.openai.com/codex/auth/) and [Antigravity CLI](https://antigravity.google/docs/cli/getting-started/). Codex CLI must support local plugin marketplaces. The shortcut requires a supported local Codex desktop conversation.

> OGMi is an independent project. Make sure each client works first. Your subscriptions alone do not guarantee model access. Permissions, quotas and charges depend on the respective services. Gemini receives material through Google, including both drafts during review. Never send credentials, sensitive images or material you lack permission to share.

Clone this repository or use **Code → Download ZIP** on GitHub and extract the source. Check the scripts, then run the following from the project root in PowerShell. If you have a release archive with a `SHA256SUMS` file, verify the checksum first.

~~~powershell
pwsh -NoProfile -File .\doctor.ps1
pwsh -NoProfile -File .\install.ps1 -WhatIf
pwsh -NoProfile -File .\install.ps1
pwsh -NoProfile -File .\start.ps1
~~~

The installer creates a per-user virtual environment in `%LOCALAPPDATA%\OGMi Community`, downloads four pinned wheels with hashes, and registers `ogmi-public@ogmi-community` with Codex. Reopen Codex to load the plugin. For the desktop alone use `install.ps1 -DesktopOnly` in place of the third command. This skips plugin registration. The workbench must be running for the hotkey. If another app owns the shortcut, use the attach button or ask Codex to open the OGMi Community bubble. No AGY desktop bridge or auto-start registration is installed.

The diagnostic checks local program availability and imports. Check login and model access in the official clients. Run `agy models` to check names. If needed, set `OGMI_COMMUNITY_GEMINI_DEEP_MODEL` or `OGMI_COMMUNITY_GEMINI_QUICK_MODEL` to a supported Gemini model ID before launching the workbench and Codex. Each mode uses the displayed model. Requests are never automatically retried.

## Decisions and optional local AI

Search completed decisions by project and open the original drafts. AI suggestions stay separate from decisions you mark adopted. Other linked projects are included only when selected. To answer questions over these decisions, choose a trusted local `llama-server.exe` and a compatible GGUF. The optional CPU process is launched on demand for up to five search results. You can stop it or exit the app. No model weights are included. There is no automatic cloud fallback.

## Maintenance

Exit via the tray before upgrading. Run the new installer from the new folder. If the dependency lock changes, uninstall the previous version before installing the new one. To recover from an interrupted install use the matching uninstaller, check any retained files, then reinstall the previous ZIP. There is no automatic rollback.

~~~powershell
pwsh -NoProfile -File .\uninstall.ps1 -WhatIf
pwsh -NoProfile -File .\uninstall.ps1
~~~

The uninstaller keeps history and modified files. See [local data and deletion](PRIVACY.md). Check [tested boundaries](RELEASES.md) and [third-party notices](THIRD_PARTY_NOTICES.md). From a source checkout with the dependencies installed, run `python -B -X utf8 tests/verify.py` on Windows. The suite uses synthetic conversations, simulated providers and offscreen Qt. [MIT license](LICENSE).
