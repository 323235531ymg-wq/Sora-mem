# Sora Backend Frontend API Notes

This document is generated from the current backend routes and includes frontend integration notes.

## Base

- HTTP base URL: `http://127.0.0.1:8000` in local/VPS internal tests.
- WebSocket events path: `/ws/events`.
- JSON request bodies use `Content-Type: application/json` unless an endpoint is an upload endpoint.
- API keys are never returned by status endpoints. Use `*_configured` booleans.

## Frontend Priority Endpoints

### Admin Status

`GET /admin/status`

Use this for settings/status pages. It returns service state, model configuration flags, proactive message settings, latest backup info, and WebSocket path.

Important fields:

- `model_config.chat_api_key_configured`
- `model_config.embedding_api_key_configured`
- `model_config.tavily_api_key_configured`
- `proactive.enabled`
- `proactive.sleep_start` / `proactive.sleep_end` / `proactive.sleep_timezone`
- `websocket.events_path`

### API Config

`GET /admin/api-config`

`PATCH /admin/api-config`

Request:

```json
{"values":{"chat_model":"deepseek-ai/DeepSeek-V3.2","chat_api_key":"sk-..."}}
```

### Generic Setting Update

`PATCH /admin/settings/{key}`

Request:

```json
{"value":"00:30"}
```

Useful proactive settings:

- `proactive_enabled`: `true` / `false`
- `proactive_idle_minutes`: default `90`
- `proactive_cooldown_minutes`: default `90`
- `proactive_sleep_enabled`: default `true`
- `proactive_sleep_start`: default `00:30`
- `proactive_sleep_end`: default `08:30`
- `proactive_sleep_timezone`: default `Asia/Shanghai`

### Conversations

`GET /conversations/`

Query params:

- `project_id`: optional
- `archived`: optional boolean. `true` returns archived conversations, `false` returns active conversations.
- `include_archived`: optional boolean. `true` returns all conversations.
- `limit`: default `20`

`POST /conversations/`

Request:

```json
{"title":"新会话","project_id":null}
```

`PATCH /conversations/{conv_id}`

Request:

```json
{"title":"新标题","pinned":true,"archived":false}
```

`DELETE /conversations/{conv_id}`

`GET /conversations/{conv_id}/messages`

`POST /conversations/{conv_id}/chat`

Chat request fields include:

- `message`
- `project_id`
- `image_context`
- `web_search`
- `web_search_api_key`
- `web_search_max_results`

Assistant messages include `meta` with injected memory/tool information.

### WebSocket Events

Connect to:

```text
ws://HOST:8000/ws/events
```

Initial message:

```json
{"type":"connected","channel":"events"}
```

Proactive message event:

```json
{"type":"proactive_message","conversation_id":"...","message_id":"...","content":"...","created_at":"..."}
```

Proactive test event:

```json
{"type":"proactive_test","conversation_id":"...","message_id":"...","content":"...","created_at":"..."}
```

### Proactive Test

`POST /admin/proactive/send_test`

This bypasses sleep time and returns:

```json
{"ok":true,"type":"proactive_test","bypasses_sleep":true,"conversation_id":"...","message_id":"...","message":"..."}
```

### Backup / Restore

`GET /admin/export`

`POST /admin/import`

`POST /admin/rebuild-embeddings`

Rebuild missing embeddings after import:

```json
{"target":"all","only_missing":true,"limit":100}
```

Manual server backup command:

```bash
/root/sora/backup.sh
```

## All Current Routes

- `GET /`
  - Root
- `GET /admin/api-config`
  - Get Api Config [admin]
- `PATCH /admin/api-config`
  - Update Api Config [admin]
- `POST /admin/debug/ws/test_broadcast`
  - Test Ws Broadcast [admin]
- `GET /admin/export`
  - Export All Data [admin]
- `POST /admin/import`
  - Import All Data [admin]
- `POST /admin/proactive/send_test`
  - Send Test Proactive Message [admin]
- `POST /admin/rebuild-embeddings`
  - Rebuild Embeddings [admin]
- `GET /admin/settings`
  - List Settings [admin]
- `PATCH /admin/settings/{key}`
  - Update Setting [admin]
- `GET /admin/status`
  - Admin Status [admin]
- `GET /conversations/`
  - List Conversations [conversations]
- `POST /conversations/`
  - Create Conversation [conversations]
- `DELETE /conversations/{conv_id}`
  - Delete Conversation [conversations]
- `PATCH /conversations/{conv_id}`
  - Update Conversation [conversations]
- `GET /conversations/{conv_id}/attachments`
  - List Conversation Attachments [conversations]
- `POST /conversations/{conv_id}/attachments/upload`
  - Upload Conversation Attachment [conversations]
- `DELETE /conversations/{conv_id}/attachments/{attachment_id}`
  - Delete Conversation Attachment [conversations]
- `POST /conversations/{conv_id}/chat`
  - Chat [conversations]
- `GET /conversations/{conv_id}/files`
  - List Conversation Files [conversations]
- `POST /conversations/{conv_id}/files/{file_id}/attach`
  - Attach File To Conversation [conversations]
- `DELETE /conversations/{conv_id}/files/{file_id}/detach`
  - Detach File From Conversation [conversations]
- `GET /conversations/{conv_id}/messages`
  - Get Messages [conversations]
- `POST /conversations/{conv_id}/summarize`
  - Summarize Conversation [conversations]
- `GET /diary/`
  - List Diary [diary]
- `POST /diary/`
  - Create Diary [diary]
- `POST /diary/consolidate_monthly`
  - Consolidate Monthly Diary [diary]
- `POST /diary/consolidate_weekly`
  - Consolidate Weekly Diary [diary]
- `POST /diary/consolidate_yearly`
  - Consolidate Yearly Diary [diary]
- `POST /diary/from_conversation`
  - Create Diary From Conversation [diary]
- `POST /diary/generate_daily`
  - Generate Daily Diary [diary]
- `GET /diary/search`
  - Search Diary [diary]
- `DELETE /diary/{diary_id}`
  - Delete Diary [diary]
- `GET /diary/{diary_id}`
  - Get Diary [diary]
- `PATCH /diary/{diary_id}`
  - Update Diary [diary]
- `GET /health`
  - Health
- `GET /memories/`
  - List Memories [memories]
- `POST /memories/`
  - Create Memory [memories]
- `POST /memories/consolidate`
  - Consolidate Memories [memories]
- `GET /memories/search`
  - Search Memories [memories]
- `DELETE /memories/{memory_id}`
  - Delete Memory [memories]
- `PATCH /memories/{memory_id}`
  - Update Memory [memories]
- `GET /project-files/`
  - List Project Files [project-files]
- `GET /project-files/search/`
  - Search Project Files [project-files]
- `POST /project-files/upload`
  - Upload Project File Binary [project-files]
- `POST /project-files/upload_text`
  - Upload Project File [project-files]
- `DELETE /project-files/{file_id}`
  - Delete Project File [project-files]
- `GET /project-files/{file_id}`
  - Get Project File [project-files]
- `PATCH /project-files/{file_id}`
  - Update Project File [project-files]
- `GET /projects/`
  - List Projects [projects]
- `POST /projects/`
  - Create Project [projects]
- `DELETE /projects/{project_id}`
  - Delete Project [projects]
- `GET /projects/{project_id}`
  - Get Project [projects]
- `PATCH /projects/{project_id}`
  - Update Project [projects]
- `POST /tools/notion_create_page`
  - Notion Create Page [tools]
- `POST /tools/vision_describe`
  - Vision Describe [tools]
- `POST /tools/web_search`
  - Web Search [tools]

## Notes

- Daily conversations use `project_id = null`.
- Project conversations should always pass their `project_id`.
- Archived conversations are hidden by default from `GET /conversations/`.
- API key values should be saved with admin config/settings endpoints and should not be displayed after saving.
- Embedding remains `BAAI/bge-large-zh-v1.5` with database vector size 1024.
