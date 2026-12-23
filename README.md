# OGMi · 让 GPT 和 Gemini 互相挑错

**ChatGPT 和 Google AI 的会员都开了，怎么还得我吭哧吭哧来回传话？**

**不想用Orca/T3code这类很重的多Agent协作？**

在 Codex 里写好一版方案，复制给 Gemini，补一遍项目背景，再把意见贴回去。改了两轮才发现，Gemini 还在评第一版。

OGMi 把 Windows 上的 **Codex** 和 **Antigravity CLI（`agy`）** 连起来。你可以让 GPT 和 Gemini 先各写一稿，再互相评审，也可以在独立气泡里单独问 Gemini 一句。

**各自在官方客户端登录**，无需向 OGMi 提供密码或另填 API Key。双模型协作不需要部署多智能体框架、搭建中转服务或下载本地模型。

Windows x64 · 中文界面 · 3.8.0-beta.1　｜　[English](README.en.md) · [安装](#安装) · [隐私说明](PRIVACY.md)

## 在 Codex 里直接发

> 用 OGMi ，你俩各自想一遍，再互相评审。订单提交超时了，客户端能直接重试三次吗？

![GPT 龙娘和 Gemini 猫娘的两份原稿。Codex 建议重用请求编号，Gemini 建议先查订单状态。](docs/community-drafts.png)

*截图使用[虚构购物车项目](examples/sample-cart/README.md)和模拟回复。你可以用同一道题试一遍。*

**互评多找出了什么？** 先查订单状态，可能正好赶上第一笔订单还没写完。此时查不到，立刻重发，仍可能创建两笔订单。反过来，只看请求编号也不够，还要检查同一个编号有没有被用来买不同的商品。

最后能写出一条具体的验收用例：让服务端创建订单后丢掉响应，再并发重试两次。**同一次结账，最终只能有一笔订单。**

<details>
<summary>看双方怎样评对方的方案</summary>

![互评记录分别列出并发重复下单和同一编号对应不同商品的风险](docs/community-review.png)

</details>

## 只想问问 Gemini 单独什么看法？

工作台运行时，聚焦本机 Codex 对话，按 **Ctrl + Alt + G** 打开气泡。默认只发你输入的文字。想让 Gemini 看代码或对话，可以先预览材料，再决定发哪些。聊完只把选中的几句话交回 Codex，或把讨论留在气泡里。

<img src="docs/community-bubble.png" alt="GPT 龙娘和 Gemini 猫娘的独立气泡，顶部显示协作进度，下方默认仅发输入框" width="380">

<details>
<summary>看材料预览和每种模式的发送范围</summary>

![独立盲审的材料预览，发送前可逐项核对](docs/community-preview.png)

| 用法 | 交给 Google 的内容 |
| --- | --- |
| 仅发输入框 | 本次输入的文字，每次使用新会话 |
| 智能选择 | 你确认的材料副本。优先勾选最近一轮，项目取样和原图需主动选择 |
| 独立盲审 | 选中的需求和证据。问题、文件或原图仍可能透露已有结论 |
| 先盲审再对照 | 最多两次请求，第二次包含初判和选定的对照材料 |
| 双稿互评 | 先发共同题面，互评时再发共同题面和双方原稿 |

</details>

双稿互评时，双方交齐前看不到对方本轮的稿件。原 Codex 窗口仍保留之前的上下文。气泡里的「交回 Codex」可以先编辑，普通交回写入本机收件箱和剪贴板。直接提交原窗需要另选，请核对目标线程。

## 安装

准备 **Windows x64、Python 3.11 x64、PowerShell 7**。确保 `python` 可用，在 [Codex](https://developers.openai.com/codex/auth/) 和 [Antigravity CLI](https://antigravity.google/docs/cli/getting-started/) 分别登录。Codex CLI 需支持本地插件市场，热键依赖可识别的本机 Codex 桌面对话。

> OGMi 是独立项目。请先确认两个客户端都能正常使用。订阅名称不能保证具体模型可用，权限、额度和费用以各自服务为准。发给 Gemini 的内容会交给 Google，互评会交换两份原稿。不要发送密钥、未脱敏的原图或无权分享的资料。

从 GitHub 的 **Code → Download ZIP** 下载源码并解压，或克隆本仓库。检查脚本后，在项目根目录用 PowerShell 依次运行。若使用附带 `SHA256SUMS` 的发行包，请先核对校验值。

~~~powershell
pwsh -NoProfile -File .\doctor.ps1
pwsh -NoProfile -File .\install.ps1 -WhatIf
pwsh -NoProfile -File .\install.ps1
pwsh -NoProfile -File .\start.ps1
~~~

安装器在 `%LOCALAPPDATA%\OGMi Community` 建独立环境，下载并校验四个固定版本依赖，向 Codex 注册 `ogmi-public@ogmi-community`。重新打开 Codex 加载插件。只需桌面版时在第三条命令末尾添加 `-DesktopOnly`，跳过插件注册。热键要求工作台正在运行。热键冲突时用「关联当前 Codex 窗口」，也可在 Codex 中说「用 OGMi Community 打开气泡」。不会安装 AGY 桌面桥接或注册开机自启。

自检只查本机程序和依赖，登录及模型权限请在各自官方客户端核对。可用 `agy models` 检查可用名称。需要切换型号时，在启动工作台和 Codex 前，将 `OGMI_COMMUNITY_GEMINI_DEEP_MODEL` 或 `OGMI_COMMUNITY_GEMINI_QUICK_MODEL` 设为账号可用的 Gemini 模型 ID。核对界面提示的模型。失败不会自动重发。

## 项目决定和本地 AI

用关键词搜索已完成的项目决定，回看原稿与取舍。AI 建议和用户已采纳的决定分别标记。勾选后才跨已关联项目查询。可手选可信的本机 `llama-server.exe` 和兼容的 GGUF，点击本地回答时以 CPU 启动，最多整理前五条命中的决定。可主动停用或退出程序。安装包不附权重，失败不会自动改用云端。

## 更新与卸载

更新前从托盘退出，用新版目录运行安装器。如果依赖锁文件变化，先卸载旧版。安装中断时用对应版本的卸载脚本撤销已管理的改动，检查保留文件后可重装上一版 ZIP。没有自动回滚。

~~~powershell
pwsh -NoProfile -File .\uninstall.ps1 -WhatIf
pwsh -NoProfile -File .\uninstall.ps1
~~~

卸载保留历史和修改过的文件，详见[数据清理说明](PRIVACY.md)。另见[验证范围](RELEASES.md)和[第三方声明](THIRD_PARTY_NOTICES.md)。开发者可在装好依赖的 Windows 环境进入源码目录运行 `python -B -X utf8 tests/verify.py`。测试采用合成对话、模拟模型与离屏 Qt。[MIT 许可](LICENSE)。
