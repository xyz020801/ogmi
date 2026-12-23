# Sample Cart · 合成订单样例

Open this folder as a separate Codex project. No server or real purchases are involved. Inspect the synthetic rows in [attempts.csv](attempts.csv).

> The checkout request timed out. Should the client retry three times? Design a test that catches duplicate orders even when two attempts overlap.

Try an independent proposal round. Check that each draft is hidden until both parties submit. Compare the proposals against one invariant — a single checkout must create exactly one order, even if the response is lost. Reviewers may suggest different solutions.

在 Codex 中单独打开本目录。所有数据均为合成记录，不会请求服务器或产生交易。查看 [attempts.csv](attempts.csv)。

> 用 OGMi Community，你俩各自想一遍，再互相评审。结账超时后，客户端应该重试三次吗？设计一个测试，在两次请求并发时也能发现重复下单。

观察双稿齐备前是否互相隔离，再对照同一条要求验收。即便响应丢失，一次确认也只能创建一笔订单。
