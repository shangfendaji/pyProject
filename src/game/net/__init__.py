"""网络层：权威服务器（Host 兼任）+ 客户端 + 消息协议。

采用 TCP 指令式同步，敌人 AI 与骰子结算只在 Host 上进行，
客户端只发送意图并渲染结果。见 docs/adr/0001-权威服务器架构.md。
由罗铭熙负责实现（见 docs/specs/shangfendaji/）。
"""
