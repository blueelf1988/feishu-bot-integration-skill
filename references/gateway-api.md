# 网关与 API 速查

基址：`https://open.feishu.cn/open-apis`

## 1. tenant_access_token

```http
POST /auth/v3/tenant_access_token/internal
{"app_id": "cli_xxx", "app_secret": "xxx"}

→ {"code":0,"tenant_access_token":"t-xxx","expire":7200}
```

缓存到过期前 5 分钟；`code != 0` 说明 App ID/Secret 错，或应用未发版。

## 2. 列机器人所在群

```http
GET /im/v1/chats?page_size=20
Authorization: Bearer t-xxx

→ data.items[].{chat_id, name, external, chat_mode, owner_id}
```

`external: true` = 外部群。

## 3. 建群

```http
POST /im/v1/chats?user_id_type=open_id
{"name":"告警群","description":"...","owner_id":"ou_xxx",
 "user_id_list":["ou_xxx"],"chat_mode":"group","chat_type":"private","external":false}

→ data.chat_id = "oc_xxx"
```

需要 `im:chat:create`。`owner_id` 要真实成员的 open_id，可从 `GET /contact/v3/users?department_id=0` 取。

## 4. 发消息

```http
POST /im/v1/messages?receive_id_type=chat_id
{"receive_id":"oc_xxx","msg_type":"text","content":"{\"text\":\"hello\"}"}
```

`receive_id_type` 可选 `chat_id` / `open_id` / `user_id` / `union_id` / `email`。
`content` 是**字符串化的 JSON**，不是对象——这是最常见的 400 来源。

卡片：

```json
{
  "receive_id": "oc_xxx",
  "msg_type": "interactive",
  "content": "{\"config\":{\"wide_screen_mode\":true},\"header\":{\"template\":\"blue\",\"title\":{\"tag\":\"plain_text\",\"content\":\"标题\"}},\"elements\":[{\"tag\":\"div\",\"text\":{\"tag\":\"lark_md\",\"content\":\"**正文**\"}},{\"tag\":\"action\",\"actions\":[{\"tag\":\"button\",\"text\":{\"tag\":\"plain_text\",\"content\":\"打开\"},\"url\":\"https://...\",\"type\":\"primary\"},{\"tag\":\"button\",\"text\":{\"tag\":\"plain_text\",\"content\":\"刷新\"},\"type\":\"default\",\"value\":{\"cmd\":\"daily\"}}]}]}"
}
```

`header.template`：`blue` 信息、`green` 正常、`orange` 警告、`red` 严重。
按钮带 `value` 才会触发回调，回调里 `event.action.value` 就是这个对象。

## 5. 事件：im.message.receive_v1

```json
{
  "schema": "2.0",
  "header": {"event_id":"xxx","event_type":"im.message.receive_v1","token":"","app_id":"cli_xxx"},
  "event": {
    "sender": {"sender_id":{"open_id":"ou_xxx"},"sender_type":"user"},
    "message": {"message_id":"om_xxx","chat_id":"oc_xxx","chat_type":"group",
                "message_type":"text","content":"{\"text\":\"@_user_1 /日报\"}","mentions":[...]}
  }
}
```

- 群消息里 @ 会被替换成 `@_user_1` 这类占位符，处理前用正则 `@_user_\d+` 去掉。
- `sender_type == "app"` 的是机器人自己或别的机器人，直接丢弃，否则会自问自答死循环。
- `chat_type`：`p2p` 单聊、`group` 群聊。

## 6. 回调：card.action.trigger

```json
{
  "schema": "2.0",
  "header": {"event_type":"card.action.trigger","token":"","app_id":"cli_xxx"},
  "event": {
    "operator": {"open_id":"ou_xxx"},
    "action": {"value":{"cmd":"daily"},"tag":"button"},
    "context": {"open_message_id":"om_xxx","open_chat_id":"oc_xxx"}
  }
}
```

**chat_id 在 `event.context.open_chat_id`，不在 `event.action` 里**——放错就取不到会话。

同步返回：

```json
{"toast": {"type": "success", "content": "已更新"}}
```

也可以返回 `{"card": {"type":"raw","data":{...}}}` 直接替换卡片内容。超 3 秒不返回，用户端会报"操作失败"。

## 7. url_verification

```json
{"type":"url_verification","challenge":"abc","token":""}
→ {"challenge":"abc"}
```

必须原样返回，配置地址时才保存得进去。

## 8. 错误码

| code | 含义 | 处理 |
|---|---|---|
| 0 | 成功 | — |
| 99991663 / 99991664 | token 无效/过期 | 重新取 token |
| 99991672 | 缺 scope | 按提示链接开通并**发版** |
| 230027 | 读消息缺 `im:message.group_msg` | 开通该权限 |
| 230013 | 机器人不在该群 | 先把机器人拉进群 |
| 19021 | 签名校验失败 | 检查自定义机器人安全设置 |
| 230098 | 外部群不支持该操作 | 降级为文本，或申请认证 |

## 9. 去重与幂等

飞书在没收到 200 前会重试（秒级多次）。用 `header.event_id` 做内存集合去重，保留 2 小时即可；进程重启丢失可接受。
